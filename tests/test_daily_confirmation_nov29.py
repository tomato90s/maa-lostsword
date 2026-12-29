"""Replay the Nov 29 receipts, fading rewards, and ignored navigation clicks."""
import re
import unittest
from types import SimpleNamespace as NS
from unittest.mock import patch

import numpy as np

from agent.daily_actions import GemOpenMenu, GuildClaimReward, ScreenAction, SquadDaily
from test_daily_actions import SquadModel, row
from test_daily_recovery import MenuReplay
from test_seasonal_tasks import RaidReplay


class RewardReplay(ScreenAction):
    reward_roi = (480, 260, 320, 75)

    def __init__(self, stuck=False, external_close=False):
        self.clock, self.deadline = 0, 100
        self.context = NS(tasker=NS(stopping=False))
        self.state, self.fade_until = "reward", None
        self.stuck, self.external_close = stuck, external_close
        self.clicks = []

    def pause(self, seconds=.4):
        self.clock += seconds
        self.check()

    def capture(self):
        self.check()
        if ((self.external_close and self.clock >= 1)
                or (self.fade_until is not None and self.clock >= self.fade_until)):
            self.state = "page"

    def find(self, pattern, roi=None):
        if self.state == "reward" and re.search(pattern, "已获得道具。"):
            return row("已获得道具。")
        return None

    def click(self, x, y, delay=.5):
        self.clicks.append((x, y))
        assert (x, y) == (640, 550), "reward dismissal overlaps bottom controls"
        if not self.stuck:
            self.fade_until = self.clock + 2.2
        self.pause(delay)
        self.capture()


class GuildReplay(RewardReplay, GuildClaimReward):
    def __init__(self):
        super().__init__()
        self.state, self.claims = "guild", 0
        self.deadline = 25

    def claim(self):
        self.clock += .2
        return row("领取奖励") if self.state == "guild" else None

    def stage(self):
        self.clock += .2
        return 6 if self.state == "guild" else 7

    def find(self, pattern, roi=None):
        if "已获得道具" in pattern and roi != (480, 260, 320, 75):
            self.clock += 11.5  # Actual cost when scanning the activity feed.
        if pattern == "简介" and self.state in ("guild", "page"):
            return row("简介")
        return super().find(pattern, roi)

    def click_row(self, item, delay=.5):
        self.claims += 1
        self.state = "reward"
        self.pause(delay)

    def log(self, message):
        pass


class GemMenuReplay(GemOpenMenu):
    def __init__(self, ignored=0, loading_delay=0):
        self.clock, self.deadline = 0, 100
        self.context = NS(tasker=NS(stopping=False))
        self.ignored, self.loading_delay = ignored, loading_delay
        self.state, self.ready_at = "menu", None
        self.clicks = []

    def pause(self, seconds=.4):
        self.clock += seconds

    def capture(self):
        if self.ready_at is not None and self.clock >= self.ready_at:
            self.state = "ready"

    def find(self, pattern, roi=None):
        visible = {"menu": ["游戏专属编号", "宝石"], "loading": [],
                   "ready": ["宝石合成"]}[self.state]
        return next((NS(text=text, box=NS(x=892, y=604, w=31, h=18))
                     for text in visible if re.search(pattern, text)), None)

    def click(self, x, y, delay=.5):
        self.clicks.append((x, y))
        assert (x, y) == (907, 579), "click the icon, not its caption"
        if len(self.clicks) > self.ignored:
            self.state = "loading"
            self.ready_at = self.clock + self.loading_delay
        self.pause(delay)


class SquadRepeatReplay(SquadModel):
    def __init__(self, ignored=False):
        super().__init__()
        self.repeat, self.ignored = True, ignored

    def node(self, name):
        if name == "LocalSquad_AutoRepeatChecked" and self.state == "result" and self.repeat:
            return NS(best_result=row("5秒后将自动前往", tag="repeat-off"))
        return None

    def find(self, pattern, roi=None):
        if self.state == "result" and re.search(pattern, "5秒后将自动前往"):
            return row("5秒后将自动前往")
        if self.state == "result" and pattern == r"^返回$":
            assert "repeat-off" in self.events, "cancel the five-second timer before return OCR"
        return super().find(pattern, roi)

    def click_row(self, item, delay=.5):
        if item.tag == "repeat-off":
            self.events.append(item.tag)
            if not self.ignored:
                self.repeat = False
            return
        super().click_row(item, delay)


class Nov29ConfirmationTests(unittest.TestCase):
    def test_reward_fade_is_observed_without_second_click(self):
        model = RewardReplay()
        with patch("agent.daily_actions.time.monotonic", lambda: model.clock):
            self.assertTrue(model.close_reward())
        self.assertEqual(model.state, "page")
        self.assertEqual(model.clicks, [(640, 550)])

    def test_reward_that_already_disappeared_receives_no_input(self):
        model = RewardReplay(external_close=True)
        with patch("agent.daily_actions.time.monotonic", lambda: model.clock):
            self.assertTrue(model.close_reward())
        self.assertEqual(model.clicks, [])

    def test_stuck_reward_stops_without_repeated_dismissals(self):
        model = RewardReplay(stuck=True)
        with patch("agent.daily_actions.time.monotonic", lambda: model.clock):
            with self.assertRaisesRegex(RuntimeError, "奖励关闭后仍未消失"):
                model.close_reward()
        self.assertEqual(model.clicks, [(640, 550)])

    def test_fast_mode_reward_preserves_full_opening_settle_and_single_click(self):
        from agent import speed_mode

        class FastRewardReplay(RewardReplay):
            def __init__(self):
                super().__init__()
                self.waits = []

            def pause(self, seconds=.4):
                scaled = speed_mode.scale_delay(seconds)
                self.waits.append(scaled)
                self.clock += scaled
                self.check()

        model = FastRewardReplay()
        previous = speed_mode.is_fast()
        try:
            speed_mode.set_fast(True)
            with patch("agent.daily_actions.time.monotonic", lambda: model.clock):
                self.assertTrue(model.close_reward())
        finally:
            speed_mode.set_fast(previous)
        self.assertEqual(model.state, "page")
        self.assertEqual(model.clicks, [(640, 550)])
        self.assertEqual(model.waits[0], 1.0)

    def test_craft_result_modal_dismisses_via_bottom_close_caption(self):
        from maa.define import Rect
        class CraftModalReplay(RewardReplay):
            def find(self, pattern, roi=None):
                if self.state != "reward":
                    return None
                if "点击关闭画面" in pattern:
                    return NS(text="点击关闭画面。", score=1, box=Rect(561, 630, 146, 25)) if self.clock >= 1.8 else None
                if re.search(pattern, "制作结果"):
                    return row("制作结果")
                return None

            def click(self, x, y, delay=.5):
                self.clicks.append((x, y))
                if (x, y) == (634, 642):
                    self.fade_until = self.clock + 0.5
                self.pause(delay)
                self.capture()

        model = CraftModalReplay()
        with patch("agent.daily_actions.time.monotonic", lambda: model.clock):
            self.assertTrue(model.close_reward())
        self.assertEqual(model.state, "page")
        self.assertEqual(model.clicks, [(634, 642)])

    def test_guild_stage_6_to_7_confirms_without_scanning_activity_feed(self):
        model = GuildReplay()
        with patch("agent.daily_actions.time.monotonic", lambda: model.clock):
            self.assertTrue(model.execute())
        self.assertEqual((model.claims, model.state), (1, "page"))
        self.assertLess(model.clock, 25)

    def test_pending_raid_restores_practice_view_without_another_sweep(self):
        class PracticeRaid(RaidReplay):
            def __init__(self):
                super().__init__(free=1, limit=2, previous={"status": "reward_observed",
                    "before_free": 2, "before_tickets": 403})
                self.practice = True
                self.image = np.zeros((720, 1280, 3), np.uint8)
                self.image[659:670, 645:656] = 240
                self.navigation = []

            def free_remaining(self):
                return None if self.practice else self.free

            def find(self, pattern, roi=None):
                if self.practice and re.search(pattern, "练习战斗"):
                    return row("练习战斗")
                return super().find(pattern, roi)

            def click(self, x, y, delay=.5):
                self.navigation.append((x, y))
                assert (x, y) == (650, 664)
                self.practice = False
                self.image[659:670, 645:656] = 30
                self.pause(delay)

        model = PracticeRaid()
        with patch("agent.seasonal_actions.time.monotonic", lambda: model.clock):
            self.assertTrue(model.execute())
        self.assertEqual(model.commits, 0)
        self.assertEqual(model.navigation, [(650, 664)])
        self.assertEqual(model.records[0]["status"], "reward_observed")
        self.assertEqual(model.records[-1]["status"], "counter_confirmed")
        self.assertEqual(model.records[-1]["after_free"], 1)

    def test_slow_popup_ocr_does_not_expire_menu_before_confirmation(self):
        model = MenuReplay()
        find = model.find

        def slow_find(pattern, roi=None):
            if "载入" in pattern:
                model.clock += 11.5
            return find(pattern, roi)

        model.find = slow_find
        with patch("agent.daily_actions.time.monotonic", lambda: model.clock):
            self.assertTrue(model.execute())
        self.assertEqual(model.events, [(1236, 36)])

    def test_gem_retries_only_an_unchanged_open_menu(self):
        model = GemMenuReplay(ignored=1)
        with patch("agent.daily_actions.time.monotonic", lambda: model.clock):
            self.assertTrue(model.execute())
        self.assertEqual(len(model.clicks), 2)

    def test_gem_loading_does_not_receive_a_second_entry_click(self):
        model = GemMenuReplay(loading_delay=3)
        with patch("agent.daily_actions.time.monotonic", lambda: model.clock):
            self.assertTrue(model.execute())
        self.assertEqual(len(model.clicks), 1)

    def test_gem_persistent_ignored_entry_stops_before_combining(self):
        model = GemMenuReplay(ignored=10)
        with patch("agent.daily_actions.time.monotonic", lambda: model.clock):
            with self.assertRaisesRegex(RuntimeError, "两次点击"):
                model.execute()
        self.assertEqual(len(model.clicks), 2)

    def test_squad_changed_free_counter_stops_before_matching(self):
        model = SquadModel()
        reads = iter([True, True, False])
        model.free_status = lambda: next(reads)
        with self.assertRaisesRegex(RuntimeError, "免费次数已变化"):
            model.execute()
        self.assertEqual(model.events, [])

    def test_squad_direct_room_response_does_not_require_a_second_match(self):
        model = SquadModel()
        normal_click, normal_find = model.click, model.find
        model.node = lambda name: False

        def direct_room(x, y, delay=.5):
            normal_click(x, y, delay)
            model.state = "result"

        model.click = direct_room
        model.find = normal_find
        with patch("agent.daily_actions.time.monotonic", side_effect=[0, 1, 161]):
            self.assertTrue(model.execute())
        self.assertEqual(model.events, ["match", "返回"])

    def test_squad_resumes_existing_clear_without_matching_again(self):
        model = SquadModel()
        model.state = "result"
        self.assertTrue(model.execute())
        self.assertEqual(model.events, ["返回"])
        self.assertFalse(model.free)

    def test_squad_black_transition_does_not_count_as_returned(self):
        model = SquadModel()
        model.state, model.blank_frames = "result", 0
        normal_find, normal_click = model.find, model.click_row
        model.node = lambda name: False

        def click(item, delay=.5):
            normal_click(item, delay)
            model.state = "black"

        def capture():
            if model.state == "black":
                model.blank_frames += 1
                if model.blank_frames >= 4:
                    model.state = "returned"

        model.find = lambda pattern, roi=None: None if model.state == "black" else normal_find(pattern, roi)
        model.click_row, model.capture = click, capture
        self.assertTrue(model.execute())
        self.assertGreaterEqual(model.blank_frames, 4)
        self.assertEqual(model.state, "returned")
        self.assertEqual(model.events, ["返回"])

    def test_squad_cancels_auto_next_before_scanning_return_button(self):
        model = SquadRepeatReplay()
        self.assertTrue(model.execute())
        self.assertEqual(model.events, ["match", "确认", "repeat-off", "返回"])
        self.assertFalse(model.repeat)
        self.assertEqual(model.tickets, 4)

    def test_ignored_auto_next_toggle_still_exits_but_is_not_success(self):
        model = SquadRepeatReplay(ignored=True)
        with self.assertRaisesRegex(RuntimeError, "已退出小队，但未确认自动前往"):
            model.execute()
        self.assertEqual(model.state, "returned")
        self.assertEqual(model.events, ["match", "确认", "repeat-off", "返回"])

    def test_squad_unreadable_ticket_balance_prevents_matching(self):
        model = SquadModel()
        model.ticket_balance = lambda: None
        with self.assertRaisesRegex(RuntimeError, "门票数量尚未稳定"):
            model.execute()
        self.assertEqual(model.events, [])

    def test_squad_ticket_loss_cannot_be_reported_as_free_success(self):
        model = SquadModel()
        click = model.click_row

        def lose_tickets(item, delay=.5):
            click(item, delay)
            if item.tag == "返回":
                model.tickets = 0

        model.click_row = lose_tickets
        with self.assertRaisesRegex(RuntimeError, "小队门票发生消耗：4->0"):
            model.execute()
        self.assertEqual(model.events, ["match", "确认", "返回"])

    def test_auto_transition_to_another_room_is_not_an_exit(self):
        model = SquadModel()
        model.state = "result"
        click, find = model.click_row, model.find

        def next_room(item, delay=.5):
            click(item, delay)
            model.state = "next-room"

        model.click_row = next_room
        model.find = lambda pattern, roi=None: None if model.state == "next-room" else find(pattern, roi)
        model.node = lambda name: name == "LocalSquad_RoomExit" and model.state == "next-room"
        with self.assertRaisesRegex(RuntimeError, "未确认退场"):
            model.execute()
        self.assertEqual(model.events, ["返回"])

    def test_squad_ticket_ocr_requires_the_ticket_icon(self):
        model = SquadModel()
        model.ocr = lambda *args: [row("4")]
        self.assertIsNone(SquadDaily.ticket_balance(model))
        model.node = lambda name: name == "LocalSquad_TicketBalance"
        self.assertEqual(SquadDaily.ticket_balance(model), 4)
        model.ocr = lambda *args: [row("?")]
        self.assertIsNone(SquadDaily.ticket_balance(model))


if __name__ == "__main__":
    unittest.main()
