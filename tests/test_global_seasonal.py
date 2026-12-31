"""Replay the global client's material confirmation and first-challenge notice."""
import re
import unittest
from types import SimpleNamespace as NS
from unittest.mock import patch

from test_seasonal_tasks import CraftReplay, RaidReplay


def caption(pattern, roi, text, x, y):
    left, top, width, height = roi
    if (left <= x < left + width and top <= y < top + height
            and re.search(pattern, text)):
        return NS(text=text)


class GlobalCraft(CraftReplay):
    def __init__(self, prompt="确定使用制作材料制作该道具吗？", button="确认", stuck=False):
        super().__init__(coins=160, initial=1, receipt=False)
        self.prompt, self.button, self.stuck = prompt, button, stuck
        self.modal = False
        self.confirmations = 0

    def find(self, pattern, roi=None):
        if self.modal:
            match = (caption(pattern, roi, self.prompt, 640, 339)
                     or caption(pattern, roi, self.button, 640, 515)
                     or caption(pattern, roi, "本次登录期间不再询问", 640, 452))
            if match:
                return match
        return super().find(pattern, roi)  # Recipe remains visible behind the modal.

    def click_row(self, row, delay=.5):
        if row.text == "制作":
            super().click_row(row, delay)
            self.modal = True
        elif row.text == "确认":
            assert self.modal and self.commits == 1
            self.confirmations += 1
            if not self.stuck:
                self.modal = False
                self.tickets += self.quantity
                self.coins -= self.quantity * 20
        else:
            assert row.text in ("宾果票券", "活动"), row.text


class GlobalRaid(RaidReplay):
    def __init__(self, existing=False, prompt="尚未进行过挑战。", button="确认", previous=None):
        super().__init__(receipt=False, previous=previous)
        self.tickets = 1
        self.notice, self.prompt, self.button = existing, prompt, button
        self.confirmations = 0

    def find(self, pattern, roi=None):
        if self.notice:
            match = (caption(pattern, roi, self.prompt, 640, 360)
                     or caption(pattern, roi, self.button, 640, 470)
                     or caption(pattern, roi, "进入", 1120, 660))
            if match:
                return match
        return super().find(pattern, roi)

    def click_row(self, row, delay=.5):
        if row.text == "确认":
            assert self.notice
            self.confirmations += 1
            self.notice = False
        else:
            assert row.text.startswith("扫荡") and not self.notice
            super().click_row(row, delay)
            self.notice = True


class GlobalSeasonalTests(unittest.TestCase):
    def replay(self, model):
        with patch("agent.seasonal_actions.time.monotonic", lambda: model.clock):
            return model.execute()

    def test_bingo_confirms_once_and_verifies_both_balances(self):
        model = GlobalCraft()
        self.assertTrue(self.replay(model))
        self.assertEqual((model.commits, model.confirmations), (1, 1))
        self.assertEqual((model.tickets, model.coins), (5, 60))

    def test_bingo_rejects_a_preexisting_prompt(self):
        model = GlobalCraft()
        model.modal = True
        with self.assertRaisesRegex(RuntimeError, "已有未处理"):
            self.replay(model)
        self.assertEqual((model.commits, model.confirmations), (0, 0))

    def test_bingo_never_confirms_another_prompt_or_clicks_a_checkbox(self):
        for model in (GlobalCraft(prompt="确定使用钻石制作该道具吗？"), GlobalCraft(button="")):
            with self.subTest(prompt=model.prompt, button=model.button):
                with self.assertRaisesRegex(RuntimeError, "结果尚未确认"):
                    self.replay(model)
                self.assertEqual((model.commits, model.confirmations), (1, 0))

    def test_bingo_stuck_confirmation_is_never_replayed(self):
        model = GlobalCraft(stuck=True)
        with self.assertRaisesRegex(RuntimeError, "结果尚未确认"):
            self.replay(model)
        self.assertEqual((model.commits, model.confirmations), (1, 1))

    def test_bingo_requires_material_and_ticket_changes_even_after_confirmation(self):
        for roi in ((1000, 15, 70, 40), (1120, 15, 90, 40)):
            with self.subTest(roi=roi):
                model = GlobalCraft()
                number, original = model.number, model.number(roi)
                model.number = lambda requested: original if requested == roi else number(requested)
                with self.assertRaisesRegex(RuntimeError, "结果尚未确认"):
                    self.replay(model)
                self.assertEqual((model.commits, model.confirmations), (1, 1))

    def test_raid_rejection_stops_after_one_sweep_without_claiming_success(self):
        model = GlobalRaid()
        with self.assertRaisesRegex(RuntimeError, "请先手动挑战一次"):
            self.replay(model)
        self.assertLess(model.clock, 10)
        self.assertEqual((model.commits, model.confirmations, model.free, model.tickets), (1, 1, 3, 1))
        self.assertEqual([row["status"] for row in model.records], ["unknown", "cancelled"])

    def test_raid_existing_notice_never_submits_and_retires_only_pending_attempts(self):
        for status in (None, "unknown", "reward_observed"):
            with self.subTest(status=status):
                previous = {"status": status, "before_tickets": 1, "before_free": 3} if status else None
                model = GlobalRaid(existing=True, previous=previous)
                with self.assertRaisesRegex(RuntimeError, "请先手动挑战一次"):
                    self.replay(model)
                self.assertEqual((model.commits, model.confirmations), (0, 1))
                self.assertEqual(model.records[-1]["status"] if model.records else None,
                                 "cancelled" if status == "unknown" else status)

    def test_raid_incomplete_or_unrelated_notice_never_authorizes_confirmation(self):
        for model in (GlobalRaid(button=""), GlobalRaid(prompt="确定使用门票挑战？")):
            with self.subTest(prompt=model.prompt, button=model.button):
                with self.assertRaises(RuntimeError):
                    self.replay(model)
                self.assertEqual((model.commits, model.confirmations), (1, 0))
                self.assertEqual(model.records[-1]["status"], "unknown")


if __name__ == "__main__":
    unittest.main()
