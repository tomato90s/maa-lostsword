import re
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace as NS

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from agent.seasonal_actions import BingoCraft


class BingoNavigationTests(unittest.TestCase):
    def model(self):
        action = BingoCraft()
        action.capture = lambda: None
        action.pause = lambda delay: None
        action.daily_counter = lambda: 0
        action.recipe_locked = lambda: False
        return action

    def test_tab_ignored_during_transition_is_retried_without_crafting(self):
        action = self.model()
        clicks = []
        def find(pattern, roi=None):
            text = "活动" if roi == (1030, 60, 195, 75) else (
                "宾果票券" if len(clicks) == 2 else "经验值宝箱15个")
            return NS(text=text) if re.search(pattern, text) else None
        action.find = find
        action.click_row = lambda row, delay=.5: clicks.append(row.text)
        self.assertEqual(action.select_activity_ticket().text, "宾果票券")
        self.assertEqual(clicks, ["活动", "活动"])

    def test_unconfirmed_recipe_is_not_reported_as_completed(self):
        action = self.model()
        action.find = lambda pattern, roi=None: NS(text="活动") if roi == (1030, 60, 195, 75) else None
        action.click_row = lambda *args: None
        with self.assertRaisesRegex(RuntimeError, "未确认.*配方"):
            action.select_activity_ticket()

    def test_detected_material_survives_a_recognition_only_miss(self):
        action = self.model()
        action.ocr = lambda pattern, roi, only_rec=False: [NS(text="13700/20" if not only_rec else "1370020")]
        self.assertEqual(action.material(), (13700, 20))

    def test_five_done_is_skipped_even_when_locked_label_is_legible(self):
        action = self.model()
        clicks = []
        action.find = lambda pattern, roi=None: NS(text="活动" if roi == (1030,60,195,75) else "宾果票券")
        action.click_row = lambda row, delay=.5: clicks.append(row.text)
        action.daily_counter = lambda: 5
        self.assertIsNone(action.select_activity_ticket())
        self.assertEqual(clicks, ["活动"])

    def test_material_reading_waits_for_transition_without_guessing(self):
        action = self.model()
        frames = [0]
        action.capture = lambda: frames.__setitem__(0, frames[0] + 1)
        action.ocr = lambda *args, **kwargs: [NS(text="13700/20" if frames[0] else "13700")]
        self.assertEqual(action.material(), (13700, 20))

    def test_conflicting_material_readings_are_rejected(self):
        action = self.model()
        action.ocr = lambda pattern, roi, only_rec=False: [NS(text="13700/20" if only_rec else "1370/20")]
        with self.assertRaisesRegex(RuntimeError, "识别冲突"):
            action.material()

    def test_material_conflict_is_rechecked_on_a_fresh_frame(self):
        action = self.model()
        captures = []
        action.capture = lambda: captures.append(True)
        action.ocr = lambda pattern, roi, only_rec=False: [NS(
            text="3770/20" if only_rec and not captures else "37770/20")]
        self.assertEqual(action.material(), (37770, 20))
        self.assertEqual(len(captures), 1)

    def test_locked_bingo_row_skips_even_when_counter_is_obscured(self):
        action = self.model()
        clicks = []
        action.find = lambda pattern, roi=None: NS(text="活动" if roi == (1030,60,195,75) else "宾果票券")
        action.click_row = lambda row, delay=.5: clicks.append(row.text)
        action.recipe_locked = lambda: True
        def obscured(): raise AssertionError("Lock already confirms recipe unavailable")
        action.daily_counter = obscured
        self.assertIsNone(action.select_activity_ticket())
        self.assertEqual(clicks, ["活动"])

    def test_recipe_accepts_reindeer_and_pumpkin_coins_but_rejects_diamond_and_gold(self):
        for coin, allowed in (("驯鹿币", True), ("南瓜币", True), ("夏日币", True),
                              ("钻石", False), ("金币", False), ("未知材料", False)):
            with self.subTest(coin=coin):
                action = self.model()
                action.find = lambda pattern, roi=None: NS(text="宾果票券") if roi == (570, 135, 210, 65) else None
                action.ocr = lambda pattern, roi=None, _coin=coin: [NS(text=_coin)] if roi == (960, 190, 220, 55) else []
                self.assertEqual(action.recipe(), allowed)
                if allowed:
                    self.assertEqual(action._currency_name, coin)

    def test_draw_bingo_event_draws_until_zero_and_skips_when_absent(self):
        action = self.model()
        action.log = lambda *args: None
        action.close_reward = lambda: False
        action.open_menu = lambda label: None
        action.swipe = lambda *args: None
        # Absent event skips cleanly
        action.find = lambda pattern, roi=None: NS(text="特别活动") if "特别活动" in pattern else None
        self.assertEqual(action.draw_bingo_event(), 0)

        # Active event: 10 -> 5 -> 0 via 全部抽取
        tickets = [10]
        clicks = []
        action.open_bingo_event = lambda: True
        action.bingo_page = lambda: True
        action.bingo_tickets = lambda: tickets[0]
        action.find = lambda pattern, roi=None: NS(text="全部抽取") if "全部抽取" in pattern else None
        def click_row(row, delay=.5):
            clicks.append(row.text)
            tickets[0] = max(0, tickets[0] - 5)
        action.click_row = click_row
        self.assertEqual(action.draw_bingo_event(), 2)
        self.assertEqual(clicks, ["全部抽取", "全部抽取"])
        self.assertEqual(tickets[0], 0)

    def test_bingo_task_draw_option_uses_separate_policy_node(self):
        import json
        root = Path(__file__).resolve().parents[1]
        task_data = json.loads((root / "assets/resource/tasks/daily/bingo_task.json").read_text("utf-8"))
        pipeline = json.loads((root / "assets/resource/pipeline/seasonal.json").read_text("utf-8"))
        self.assertIn("Local_BingoDraw", task_data["task"][0]["option"])
        self.assertIn("Local_BingoDrawPolicy", pipeline)
        opt = task_data["option"]["Local_BingoDraw"]
        self.assertEqual(opt["default_case"], "开启")
        cases = {c["name"]: c["pipeline_override"] for c in opt["cases"]}
        self.assertTrue(cases["开启"]["Local_BingoDrawPolicy"]["action"]["param"]["custom_action_param"]["draw"])
        self.assertFalse(cases["关闭"]["Local_BingoDrawPolicy"]["action"]["param"]["custom_action_param"]["draw"])
