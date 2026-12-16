import json
import re
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch

from agent.seasonal_actions import ACTIONS, CardMatch

ROOT = Path(__file__).resolve().parents[1]


class CardMatchReplay(CardMatch):
    def __init__(self, tickets=24, task_reward=6, skip_cost=8, event_present=True, unexpected_dialog=False):
        self.param = {}
        self.clock = 0.0
        self.ticket_count = tickets
        self.task_reward = task_reward
        self.cost = skip_cost
        self.event_present = event_present
        self.unexpected_dialog = unexpected_dialog
        self.screen = "lobby"
        self.reward_open = False
        self.tasks_claimed = task_reward == 0
        self.events = []

    def open_menu(self, label):
        assert label == "活动"
        self.screen = "activity"

    def capture(self): pass
    def pause(self, seconds=.4): self.clock += seconds
    def log(self, message): pass
    def swipe(self, *args): self.events.append("swipe")

    def close_reward(self):
        if self.reward_open:
            self.reward_open = False
            self.events.append("close_reward")
            return True
        return False

    def number(self, roi):
        assert roi == (1110, 15, 95, 40)
        return self.ticket_count

    def ocr(self, pattern, roi, only_rec=False):
        if self.screen == "card_match" and roi == (700, 230, 250, 50):
            return [NS(text=f"距离自动完成 {self.cost}次")]
        return []

    def find(self, pattern, roi=None):
        if self.screen == "activity":
            items = ["特别活动"] + (["卡牌配对"] if self.event_present else [])
        elif self.screen == "card_match":
            if roi == (540, 50, 200, 60):
                items = []
            else:
                items = ["卡牌配对", "回合完成奖励", "任务信息", "全部跳过"]
        elif self.screen == "task_popup":
            items = ["任务信息", "全部领取"] + ([] if self.tasks_claimed else ["领取"])
        elif self.screen == "confirm_dialog":
            items = ["取消", "确认"]
        else:
            items = []
        return next((NS(text=t) for t in items if re.search(pattern, t)), None)

    def click_row(self, row, delay=.5):
        self.events.append(row.text)
        if row.text == "卡牌配对":
            self.screen = "card_match"
        elif row.text == "任务信息":
            self.screen = "task_popup"
        elif row.text in ("全部领取", "领取"):
            self.tasks_claimed = True
            self.ticket_count += self.task_reward
            self.reward_open = True
        elif row.text == "全部跳过":
            if self.unexpected_dialog:
                self.screen = "confirm_dialog"
            else:
                self.ticket_count -= self.cost
                self.reward_open = True
        elif row.text == "取消":
            self.screen = "card_match"
        self.pause(delay)

    def click(self, x, y, delay=.5):
        if (x, y) == (1055, 83) and self.screen == "task_popup":
            self.screen = "card_match"
            self.events.append("close_tasks")
        self.pause(delay)


class CardMatchTests(unittest.TestCase):
    def test_card_match_task_is_registered_and_imported(self):
        interface = json.loads((ROOT / "assets/interface.json").read_text("utf-8"))
        self.assertIn("resource/tasks/daily/card_match_task.json", interface["import"])
        task_cfg = json.loads((ROOT / "assets/resource/tasks/daily/card_match_task.json").read_text("utf-8"))
        self.assertEqual(task_cfg["task"][0]["name"], "卡牌配对")
        self.assertEqual(task_cfg["task"][0]["entry"], "LocalCardMatch_Entry")
        pipeline = json.loads((ROOT / "assets/resource/pipeline/seasonal.json").read_text("utf-8"))
        self.assertEqual(pipeline["LocalCardMatch_Entry"]["action"]["param"]["custom_action"], "LocalCardMatch")
        self.assertIn("LocalCardMatch", ACTIONS)

    def test_missing_expired_event_skips_cleanly(self):
        model = CardMatchReplay(event_present=False)
        with patch("agent.seasonal_actions.time.monotonic", lambda: model.clock):
            self.assertTrue(model.execute())
        self.assertNotIn("全部跳过", model.events)
        self.assertNotIn("任务信息", model.events)

    def test_claims_task_rewards_then_skips_rounds_until_tickets_below_cost(self):
        model = CardMatchReplay(tickets=24, task_reward=6, skip_cost=8)
        with patch("agent.seasonal_actions.time.monotonic", lambda: model.clock):
            self.assertTrue(model.execute())
        # 24 + 6 = 30 -> 22 -> 14 -> 6 (< 8, stop)
        self.assertEqual(model.events.count("全部领取"), 1)
        self.assertEqual(model.events.count("全部跳过"), 3)
        self.assertEqual(model.ticket_count, 6)

    def test_unexpected_confirm_dialog_cancels_and_stops(self):
        model = CardMatchReplay(tickets=16, task_reward=0, skip_cost=8, unexpected_dialog=True)
        with patch("agent.seasonal_actions.time.monotonic", lambda: model.clock):
            with self.assertRaisesRegex(RuntimeError, "额外确认弹窗"):
                model.execute()
        self.assertIn("取消", model.events)
        self.assertEqual(model.ticket_count, 16)


if __name__ == "__main__":
    unittest.main()
