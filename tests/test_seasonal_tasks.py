"""Seasonal resource guards and uncertain-write behavior, without game inputs."""
import re
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from agent.seasonal_actions import BingoCraft, RaidSweep, RouletteFree, SeasonalScreen, material_ratio, unsigned_number
from agent.daily_actions import ScreenAction


class CraftReplay(BingoCraft):
    def __init__(self, coins=100, limit=5, cap=5, receipt=True, valid_recipe=True, initial=0, step=1):
        super().__init__()
        self.param = {"limit": limit}
        self.clock, self.deadline = 0, 1000
        self.context = NS(tasker=NS(stopping=False))
        self.coins, self.tickets, self.quantity = coins, 0, initial
        self.cap, self.receipt, self.valid_recipe = cap, receipt, valid_recipe
        self.step = step
        self.used = 5 - cap
        self.commits, self.clicks, self.messages = 0, [], []

    def capture(self):
        self.check()

    def pause(self, seconds=.4):
        self.clock += seconds

    def log(self, message):
        self.messages.append(message)

    def open_menu(self, label):
        assert label == "制作"

    def recipe(self):
        return self.valid_recipe

    def recipe_locked(self): return False

    def material(self):
        return self.coins, 20 * max(1, self.quantity)

    def daily_counter(self): return self.used

    def selected_quantity(self): return self.quantity

    def number(self, roi):
        return {(1000, 15, 70, 40): self.tickets, (1120, 15, 90, 40): self.coins,
                (800, 650, 120, 50): self.quantity}[roi]

    def find(self, pattern, roi=None):
        for text in ("活动", "宾果票券", "制作"):
            if re.search(pattern, text):
                return NS(text=text)
        return None

    def click_row(self, row, delay=.5):
        if row.text == "制作":
            self.commits += 1
            if self.receipt:
                self.tickets += self.quantity
                self.coins -= self.quantity * 20
                self.used += self.quantity

    def click(self, x, y, delay=.5):
        assert (x, y) == (973, 678)
        self.clicks.append((x, y))
        self.quantity = min(self.quantity + self.step, self.cap)

    def close_reward(self):
        return False


class RaidReplay(RaidSweep):
    def __init__(self, quantity=1, receipt=True, valid=True, initial_dialog=False, previous=None, free=3, limit=3):
        super().__init__()
        self.param = {"limit": limit}
        self.clock, self.deadline = 0, 1000
        self.context = NS(tasker=NS(stopping=False))
        self.quantity, self.receipt, self.valid = quantity, receipt, valid
        self.tickets, self.commits, self.reward_closed = 403, 0, False
        self.initial_dialog, self.records = initial_dialog, [] if previous is None else [previous]
        self.free = free
        self.rewards = 0

    def free_remaining(self): return self.free

    def ocr(self, *args, **kwargs):
        return [NS(text=f"扫荡{self.free}/3", box=NS(x=921))] if self.free is not None else []

    def ledger(self, record=None):
        if record is not None: self.records.append(record)
        return self.records[-1] if self.records else None

    def capture(self):
        self.check()

    def pause(self, seconds=.4):
        self.clock += seconds

    def log(self, message):
        pass

    def dialog(self):
        return self.initial_dialog and self.valid and (not self.commits or not self.receipt)

    def number(self, roi):
        return self.quantity if roi == (620, 373, 45, 36) else self.tickets

    def ticket_balance(self): return self.tickets

    def find(self, pattern, roi=None):
        if not self.valid:
            return None
        choices = ("取消", "扫荡") if self.dialog() else ("队伍编排", f"扫荡{self.free}/3")
        return next((NS(text=text) for text in choices if re.search(pattern, text)), None)

    def click_row(self, row, delay=.5):
        if row.text == "取消":
            self.initial_dialog = False
            return
        self.commits += 1
        if self.receipt:
            if self.free:
                self.free -= 1
            else:
                self.tickets -= 1

    def close_reward(self):
        if self.commits > self.rewards and self.receipt:
            self.rewards = self.commits
            self.reward_closed = True
            return True
        return False


class RouletteReplay(RouletteFree):
    def __init__(self, free=1, receipt=True, spent=False, paid=False):
        super().__init__()
        self.clock, self.deadline = 0, 1000
        self.context = NS(tasker=NS(stopping=False))
        self.free, self.receipt, self.spent = free, receipt, spent
        self.paid = paid
        self.commits, self.reward_closed = 0, False

    def open_activity(self, label):
        assert label == "贝迪兔女郎轮盘"

    def page(self): return True
    def free_remaining(self):
        if self.commits and self.receipt:
            return None if self.paid else 0
        return self.free
    def paid_only(self): return self.paid and (self.free is None or bool(self.commits))
    def number(self, roi): return 243 if self.commits and self.spent else 244
    def find(self, pattern, roi=None): return NS(text="PUSH")
    def capture(self): self.check()
    def pause(self, seconds=.4): self.clock += seconds
    def log(self, message): pass

    def click_row(self, row, delay=.5):
        assert row.text == "PUSH"
        self.commits += 1

    def close_reward(self):
        if self.commits and self.receipt and not self.reward_closed:
            self.reward_closed = True
            return True
        return False


class SeasonalTests(unittest.TestCase):
    def test_bingo_counter_handles_split_ocr_rows(self):
        screen = BingoCraft()
        screen.ocr = lambda *args, **kwargs: [NS(text="每日可制作次数："), NS(text="0/5")]
        self.assertEqual(screen.daily_counter(), 0)
        screen.material = lambda: (13160, 100)
        self.assertEqual(screen.selected_quantity(), 5)

    def test_numeric_detection_reads_zero_without_accepting_punctuation(self):
        screen = SeasonalScreen()
        calls = []
        def recognize(pattern, roi, only_rec=False):
            calls.append(only_rec)
            return [NS(text="。" if only_rec else "0")]
        screen.ocr = recognize
        self.assertEqual(screen.number((800, 650, 120, 50)), 0)
        self.assertEqual(calls, [False])
        screen.ocr = lambda *args, **kwargs: [NS(text="0/5")]
        with self.assertRaises(RuntimeError):
            screen.number((800, 650, 120, 50))

    def run_craft(self, model):
        with patch("agent.seasonal_actions.time.monotonic", lambda: model.clock):
            return model.execute()

    def test_numeric_crops_do_not_accept_prices_or_labels(self):
        self.assertEqual(unsigned_number("143,077"), 143077)
        for value in ("免费1次", "US$3.79", "0/5", "-1", "1.5"):
            self.assertIsNone(unsigned_number(value))
        self.assertEqual(material_ratio("1,000 ／ 100"), (1000, 100))
        self.assertIsNone(material_ratio("南瓜币100/20"))

    def test_no_materials_never_selects_or_commits(self):
        model = CraftReplay(coins=19)
        self.assertTrue(self.run_craft(model))
        self.assertEqual((model.commits, model.clicks), (0, []))

    def test_daily_five_crafts_commit_once_and_verify_both_balances(self):
        model = CraftReplay()
        self.assertTrue(self.run_craft(model))
        self.assertEqual((model.commits, model.tickets, model.coins), (1, 5, 0))

    def test_default_one_is_counted_toward_the_requested_limit(self):
        for limit in (1, 5):
            with self.subTest(limit=limit):
                model = CraftReplay(coins=13160, limit=limit, initial=1)
                self.assertTrue(self.run_craft(model))
                self.assertEqual((model.commits, model.tickets, model.coins), (1, limit, 13160 - limit * 20))
                self.assertEqual(len(model.clicks), limit - 1)

    def test_unknown_initial_quantity_is_not_reused(self):
        model = CraftReplay(initial=2)
        with self.assertRaisesRegex(RuntimeError, "初始数量"):
            self.run_craft(model)
        self.assertEqual((model.commits, model.clicks), (0, []))

    def test_locked_bingo_recipe_does_not_consume_materials(self):
        model = CraftReplay(initial=1)
        model.recipe_locked = lambda: True
        self.assertTrue(self.run_craft(model))
        self.assertEqual((model.commits, model.coins), (0, 100))

    def test_repeat_button_may_jump_only_within_the_requested_limit(self):
        model = CraftReplay(initial=1, step=4)
        self.assertTrue(self.run_craft(model))
        self.assertEqual((model.commits, model.tickets), (1, 5))
        model = CraftReplay(initial=1, step=4, limit=2)
        with self.assertRaisesRegex(RuntimeError, "制作数量变化异常"):
            self.run_craft(model)
        self.assertEqual(model.commits, 0)

    def test_game_remaining_cap_and_materials_bound_the_quantity(self):
        for coins, cap, expected in ((40, 5, 2), (200, 3, 3), (200, 0, 0)):
            with self.subTest(coins=coins, cap=cap):
                model = CraftReplay(coins=coins, cap=cap)
                self.assertTrue(self.run_craft(model))
                self.assertEqual(model.tickets, expected)
                self.assertEqual(model.commits, int(expected > 0))

    def test_unconfirmed_craft_is_not_repeated(self):
        model = CraftReplay(receipt=False)
        with self.assertRaisesRegex(RuntimeError, "结果尚未确认"):
            self.run_craft(model)
        self.assertEqual(model.commits, 1)

    def test_craft_result_modal_is_closed_before_checking_balances(self):
        class ResultCraft(CraftReplay):
            result_open = False
            close_reward = ScreenAction.close_reward
            def recipe(self):
                return not self.result_open and super().recipe()
            def find(self, pattern, roi=None):
                if self.result_open:
                    return NS(text="制作结果") if re.search(pattern, "制作结果") else None
                return super().find(pattern, roi)
            def click_row(self, row, delay=.5):
                super().click_row(row, delay)
                if row.text == "制作": self.result_open = True
            def click(self, x, y, delay=.5):
                if self.result_open:
                    assert (x,y) == (640,550)
                    self.result_open = False
                else:
                    super().click(x,y,delay)
        model = ResultCraft(initial=1)
        self.assertTrue(self.run_craft(model))
        self.assertEqual((model.commits,model.tickets,model.coins,model.used),(1,5,0,5))

    def test_wrong_recipe_cannot_consume_anything(self):
        model = CraftReplay(valid_recipe=False)
        with self.assertRaisesRegex(RuntimeError, "配方名称"):
            self.run_craft(model)
        self.assertEqual(model.commits, 0)

    def test_zero_limit_and_invalid_budget_never_commit(self):
        model = CraftReplay(limit=0)
        self.assertTrue(self.run_craft(model))
        self.assertEqual(model.commits, 0)
        with self.assertRaisesRegex(RuntimeError, "0至5"):
            self.run_craft(CraftReplay(limit=6))

    def test_raid_paid_popup_is_cancelled_without_spending_tickets(self):
        model = RaidReplay(initial_dialog=True)
        self.assertTrue(self.run_craft(model))
        self.assertEqual((model.commits, model.tickets, model.reward_closed), (0, 403, False))

    def test_raid_without_confirmation_checks_ticket_before_the_first_click(self):
        model = RaidReplay(initial_dialog=False)
        self.assertTrue(self.run_craft(model))
        self.assertEqual((model.commits, model.tickets), (3, 403))
        self.assertEqual(model.records[-1]["status"], "confirmed")

    def test_raid_free_sweep_changes_daily_counter_without_spending_a_ticket(self):
        model = RaidReplay(initial_dialog=False, free=3)
        self.assertTrue(self.run_craft(model))
        self.assertEqual((model.commits, model.free, model.tickets), (3, 0, 403))

    def test_raid_previous_confirmed_sweep_resumes_the_remaining_two(self):
        model = RaidReplay(previous={"status": "confirmed", "after_free": 2}, free=2)
        self.assertTrue(self.run_craft(model))
        self.assertEqual((model.commits, model.free, model.tickets), (2, 0, 403))

    def test_raid_unknown_receipt_cannot_be_repeated(self):
        for status in ("unknown", "reward_observed"):
            model = RaidReplay(previous={"status":status})
            with self.assertRaisesRegex(RuntimeError,"已经提交过"):
                self.run_craft(model)
            self.assertEqual(model.commits,0)

    def test_raid_rejects_foreign_screen_or_unreadable_free_counter(self):
        for model in (RaidReplay(valid=False), RaidReplay(free=None)):
            with self.assertRaises(RuntimeError): self.run_craft(model)
            self.assertEqual(model.commits, 0)

    def test_raid_daily_limit_and_exhausted_free_counter(self):
        for free, limit, expected in ((3, 2, 2), (2, 2, 1), (0, 3, 0), (3, 0, 0)):
            model = RaidReplay(free=free, limit=limit)
            self.assertTrue(self.run_craft(model))
            self.assertEqual((model.commits, model.tickets), (expected, 403))

    def test_raid_unknown_write_cannot_loop_on_background_button(self):
        model = RaidReplay(receipt=False)
        with self.assertRaisesRegex(RuntimeError, "结果未确认"):
            self.run_craft(model)
        self.assertEqual(model.commits, 1)

    def test_raid_paid_button_with_icon_punctuation_noise_is_zero_free(self):
        screen = RaidSweep()
        for rows in (
            [NS(text="-366", box=NS(x=899)), NS(text="扫荡", box=NS(x=971))],
            [NS(text="南368", box=NS(x=899)), NS(text="扫荡", box=NS(x=971))],
            [NS(text="366", box=NS(x=899)), NS(text="扫荡", box=NS(x=971))],
            [NS(text="1,234扫荡", box=NS(x=899))],
        ):
            screen.ocr = lambda *args, _rows=rows, **kwargs: _rows
            self.assertEqual(screen.free_remaining(), 0)
            self.assertIsNone(screen.sweep_button())
        for rows in ([NS(text="扫荡", box=NS(x=971))], [NS(text="练习战斗", box=NS(x=510))]):
            screen.ocr = lambda *args, _rows=rows, **kwargs: _rows
            self.assertIsNone(screen.free_remaining())

    def test_raid_recovery_allows_tickets_gained_later_but_rejects_spent_tickets(self):
        pending = {"status": "reward_observed", "before_tickets": 366, "before_free": 1}
        model = RaidReplay(previous=pending, free=0, limit=3)
        model.tickets = 368
        self.assertTrue(self.run_craft(model))
        self.assertEqual((model.commits, model.records[-1]["status"], model.records[-1]["after_tickets"]),
                         (0, "counter_confirmed", 368))
        spent = RaidReplay(previous=pending, free=0, limit=3)
        spent.tickets = 365
        with self.assertRaisesRegex(RuntimeError, "门票变化"):
            self.run_craft(spent)
        self.assertEqual(spent.commits, 0)

    def test_raid_unknown_recovery_accepts_exact_free_decrement_without_modal(self):
        pending = {"status": "unknown", "before_tickets": 399, "before_free": 3}
        model = RaidReplay(previous=pending, free=2, limit=3)
        model.tickets = 399
        self.assertTrue(self.run_craft(model))
        self.assertEqual((model.commits, model.free, model.tickets), (2, 0, 399))
        self.assertEqual(model.records[1]["status"], "counter_confirmed")
        self.assertFalse(model.records[1]["reward_verified"])
        self.assertEqual(model.records[1]["after_free"], 2)

    def test_roulette_free_once_keeps_all_existing_tickets(self):
        for paid in (False, True):
            model = RouletteReplay(paid=paid)
            self.assertTrue(self.run_craft(model))
            self.assertEqual((model.commits, model.number(None), model.reward_closed), (1, 244, True))

    def test_roulette_without_explicit_free_chance_never_spends_tickets(self):
        for free in (0, None):
            model = RouletteReplay(free=free)
            if free == 0:
                self.assertTrue(self.run_craft(model))
            else:
                with self.assertRaisesRegex(RuntimeError, "免费1/1"):
                    self.run_craft(model)
            self.assertEqual(model.commits, 0)
        model = RouletteReplay(free=None, paid=True)
        self.assertTrue(self.run_craft(model))
        self.assertEqual(model.commits, 0)

    def test_roulette_single_paid_button_without_ten_draws_is_skipped(self):
        model = RouletteReplay(free=None, paid=True)
        model.paid_only = RouletteFree.paid_only.__get__(model)
        model.find = lambda pattern, roi=None: NS(text='PUSH') if re.search(pattern, 'PUSH') else None
        model.number = lambda roi: 1 if roi == (850, 355, 45, 40) else 0
        self.assertTrue(self.run_craft(model))
        self.assertEqual(model.commits, 0)

    def test_roulette_zero_tickets_is_not_proof_the_free_chance_is_used(self):
        model = RouletteReplay(free=None)
        model.paid_only = RouletteFree.paid_only.__get__(model)
        model.find = lambda pattern, roi=None: NS(text='PUSH') if re.search(pattern, 'PUSH') else None
        model.number = lambda roi: 0
        with self.assertRaisesRegex(RuntimeError, '免费1/1'):
            self.run_craft(model)
        self.assertEqual(model.commits, 0)

    def test_roulette_explicit_free_chance_works_with_zero_tickets(self):
        model = RouletteReplay(paid=True)
        model.paid_only = RouletteFree.paid_only.__get__(model)
        model.find = lambda pattern, roi=None: NS(text='PUSH') if re.search(pattern, 'PUSH') else None
        model.number = lambda roi: 1 if roi == (850, 355, 45, 40) else 0
        self.assertTrue(self.run_craft(model))
        self.assertEqual((model.commits, model.reward_closed), (1, True))

    def test_roulette_unknown_receipt_or_changed_balance_cannot_repeat(self):
        for model in (RouletteReplay(receipt=False), RouletteReplay(spent=True)):
            with self.assertRaises(RuntimeError):
                self.run_craft(model)
            self.assertEqual(model.commits, 1)

    def test_roulette_transient_counter_misread_is_not_a_spend(self):
        # 2026-11-05: the spin animation cut 251 to 25 once, then read 251.
        model = RouletteReplay()
        reads = iter([244, 24, 244, 244, 244, 244, 244, 244])
        def number(roi):
            value = next(reads, 244)
            if value is None:
                raise RuntimeError("unreadable")
            return value
        model.number = number
        self.assertTrue(self.run_craft(model))
        self.assertEqual((model.commits, model.reward_closed), (1, True))

    def test_roulette_unreadable_counter_never_confirms_or_repeats(self):
        model = RouletteReplay()
        reads = iter([244])
        def number(roi):
            value = next(reads, None)
            if value is None:
                raise RuntimeError("unreadable")
            return value
        model.number = number
        with self.assertRaisesRegex(RuntimeError, "尚未完全确认"):
            self.run_craft(model)
        self.assertEqual(model.commits, 1)

    def test_roulette_retries_tab_click_when_activity_entry_tap_drops(self):
        model = RouletteReplay(free=0)
        tab_clicks = [0]
        model.page = lambda: tab_clicks[0] >= 1
        def find(pattern, roi=None):
            if roi == (0, 175, 225, 500):
                return NS(text="贝迪兔女郎轮盘")
            return NS(text="PUSH")
        model.find = find
        orig_click = model.click_row
        def click_row(row, delay=.5):
            if row.text == "贝迪兔女郎轮盘":
                tab_clicks[0] += 1
                return
            orig_click(row, delay)
        model.click_row = click_row
        self.assertTrue(self.run_craft(model))
        self.assertEqual(tab_clicks[0], 1)
        self.assertEqual(model.commits, 0)


if __name__ == "__main__":
    unittest.main()
