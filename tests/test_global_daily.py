"""Offline replays of the global client's favor, café and squad screens."""
import unittest
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

from agent.daily_actions import FavorTalk, SquadDaily, TalkCountUnavailable, squad_free_status
from agent.maid_cafe_actions import FOODS, MaidCafe
from test_daily_actions import SquadModel, row
from test_daily_recovery import FavorReplay


class GlobalDailyTests(unittest.TestCase):
    def test_favor_tight_crop_and_split_counter_both_require_a_real_fraction(self):
        action = FavorTalk()
        action.ocr = lambda pattern, roi, only_rec=False: (
            [row("2／7")] if only_rec and roi == (1049, 22, 51, 28) else [])
        self.assertEqual(action.remaining(detail=True), 2)
        for second in ("/7", "17"):
            action.ocr = lambda pattern, roi, only_rec=False: [] if only_rec else [
                NS(text=second, box=NS(x=1069)), NS(text="2", box=NS(x=1054))]
            if second == "/7":
                self.assertEqual(action.remaining(detail=True), 2)
            else:
                with self.assertRaises(TalkCountUnavailable):
                    action.remaining(detail=True)

    def test_favor_refreshes_after_story_without_replaying_or_guessing(self):
        for misses in (2, 20):
            model = FavorReplay(["success"], limit=1)
            model.names, model.total = ["贝尔西"], 3
            reads = []

            def remaining(detail=False):
                if model.done:
                    reads.append(model.clock)
                    if len(reads) <= misses:
                        raise TalkCountUnavailable("未读到 2/7")
                return model.total

            model.remaining = remaining
            with patch("agent.daily_actions.time.monotonic", lambda: model.clock):
                if misses == 2:
                    self.assertTrue(model.execute())
                    self.assertEqual(len(reads), 3)
                else:
                    with self.assertRaises(TalkCountUnavailable):
                        model.execute()
                    self.assertEqual(len(reads), 4)
            self.assertEqual(model.events, ["贝尔西"])
            self.assertEqual(model.total, 2)

    def test_cafe_reads_entire_price_from_each_gold_icon(self):
        action = MaidCafe()
        for food in FOODS:
            y = food[4]
            icon = (1034 if food[0] == "coffee" else 1025, y-12, 28, 25)
            action.match = Mock(return_value=icon)
            action.ocr = Mock(return_value=[row(f"{food[3]:,}")])
            self.assertEqual(action.price(food), food[3])
            self.assertEqual(action.match.call_args.args[2], .9)
            x, top, width, height = action.ocr.call_args.args[1]
            self.assertEqual(x, icon[0] + icon[2])
            self.assertEqual(x + width, 1161)
            self.assertTrue(top < y < top + height)

    def test_cafe_stops_if_a_leading_digit_is_split_or_the_two_reads_conflict(self):
        for detected, whole in ((["1", "50,000"], "50,000"), (["50,000"], "150,000"),
                                (["150,000"], "50,000"), ([], "")):
            action = MaidCafe()
            action.match = Mock(return_value=(1025, 355, 28, 25))
            action.ocr = Mock(side_effect=[[row(t) for t in detected], [row(whole)]])
            with self.assertRaisesRegex(RuntimeError, "固定金币价格"):
                action.price(FOODS[0])

    def test_cafe_rejects_wrong_currency_and_higher_price_before_order(self):
        for coin, text in ((None, "50,000"), ((1025, 355, 28, 25), "150,000")):
            action = MaidCafe()
            action.match = Mock(return_value=coin)
            action.ocr = Mock(return_value=[row(text)])
            action.click = action.journal = Mock()
            with self.assertRaisesRegex(RuntimeError, "固定金币价格"):
                action.purchase(FOODS[0], 0)
            action.click.assert_not_called()

    def test_squad_single_ticket_digit_and_free_suffix_recovered_without_extra_match(self):
        model = SquadModel()
        model.ticket_balance = lambda: SquadDaily.ticket_balance(model)
        model.node = lambda name: name == "LocalSquad_TicketBalance"

        def ocr(pattern, roi, only_rec=False):
            if roi == (950, 640, 250, 50):
                return [row("开始匹配")]
            if only_rec and roi == (1089, 644, 62, 40):
                return [row("1/1" if model.free else "0/1")]
            if only_rec and roi == (1140, 21, 63, 28):
                return [row("3")]
            return []

        model.ocr = ocr
        self.assertTrue(model.execute())
        self.assertEqual(model.events, ["match", "确认", "返回"])

    def test_squad_rejects_ambiguous_and_paid_entries(self):
        for text in ("开始匹配 11/1", "开始匹配1/10", "0/1 1/1", "开始匹配 ?/1"):
            self.assertIsNot(squad_free_status(text), True)
        model = SquadModel()
        model.node = lambda name: name == "LocalSquad_TicketMode"
        self.assertTrue(model.execute())
        self.assertEqual(model.events, [])

    def test_squad_requires_a_ticket_icon_and_three_matching_frames(self):
        for flag in (False, True):
            model = SquadModel()
            model.ticket_balance = lambda: SquadDaily.ticket_balance(model)
            model.node = lambda name: flag and name == "LocalSquad_TicketBalance"
            readings = iter("33233233")

            def ocr(pattern, roi, only_rec=False):
                if roi == (950, 640, 250, 50):
                    return [row("开始匹配 1/1")]
                return [row(next(readings))] if only_rec else []

            model.ocr = ocr
            with self.assertRaisesRegex(RuntimeError, "门票数量尚未稳定"):
                model.execute()
            self.assertEqual(model.events, [])


if __name__ == "__main__":
    unittest.main()
