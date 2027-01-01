import re
import unittest
from types import SimpleNamespace as NS

from agent.slime_race_actions import SlimeRace


def tag(text, x, y, w=56, score=.95):
    return NS(text=text, score=score, box=NS(x=x, y=y, w=w, h=20))


def village(*rows):
    action = SlimeRace()
    action.username = "小星光"

    def ocr(pattern, roi):
        x, y, w, h = roi
        return [row for row in rows if re.search(pattern, row.text)
                and x <= row.box.x <= x + w - row.box.w and y <= row.box.y <= y + h - row.box.h]

    action.ocr = ocr
    action.village = lambda: True
    return action


class GlobalFinnTests(unittest.TestCase):
    def test_edge_name_and_short_player_tag_move_toward_finn_before_chat(self):
        action = village(tag("速向导]", 0, 244, 66), tag("芬 恩", 12, 270, 47),
                         tag("装备商店", 330, 236), tag("杂货商店", 760, 256),
                         tag("小星先", 592, 350))
        moves = []
        action.enter = action.ensure_street = action.leave_spawn = action.capture = lambda: None
        action.dialogue = action.selection = action.result = action.other_dialogue = lambda: False
        action.phase = lambda: "betting" if moves else None
        action.move = lambda *args: moves.append(args)
        action.click = lambda *args: self.fail("must not open dialogue from across the street")
        action.open_race()
        self.assertEqual(len(moves), 1)
        dx, dy, duration = moves[0]
        self.assertLess(dx, -500)
        self.assertLess(dy, 0)
        self.assertLessEqual(duration, 220)

    def test_clipped_title_needs_an_aligned_name_at_the_left_edge(self):
        title = tag("向导]", 0, 242)
        name = tag("芬思", 10, 268, 44)
        self.assertIs(village(title, name).finn_anchor()[0], name)
        self.assertIs(village(tag("速向导】", 0, 242), name).finn_anchor()[0], name)
        for rows in ((title,), (title, tag("杂货商店", 5, 269)),
                     (title, tag("芬思", 12, 267, score=.40)),
                     (title, tag("芬思", 10, 350)), (title, tag("芬思", 105, 268)),
                     (tag("向导]", 75, 242), tag("芬思", 84, 268))):
            with self.subTest(rows=rows):
                self.assertIsNone(village(*rows).finn_anchor()[0])

    def test_short_player_fallback_requires_a_single_confident_match_and_finn(self):
        finn = tag("芬恩", 8, 270)
        player = tag("小星先", 592, 350)
        self.assertEqual(village(finn, player).player(), (620, 605))
        for rows in ((player,), (finn, player, tag("小兴光", 690, 350)),
                     (finn, tag("小星先", 600, 350, score=.45)),
                     (finn, tag("小开花", 600, 350)), (finn, tag("小星先", 60, 350))):
            with self.subTest(rows=rows):
                self.assertIsNone(village(*rows).player())

    def test_no_chat_when_only_the_hud_has_the_player_name(self):
        action = village(tag("芬恩", 595, 270), tag("小星光", 150, 64))
        action.enter = action.ensure_street = action.leave_spawn = action.capture = lambda: None
        action.pause = lambda delay: None
        action.click = action.move = lambda *args: self.fail("player position is unknown")
        with self.assertRaisesRegex(RuntimeError, "未确认芬恩"):
            action.open_race()

    def test_full_title_still_handles_overlapping_long_player_name(self):
        title = tag("[竞速向导]", 580, 300, 120)
        action = village(title, tag("Ro芬恩56", 595, 320, 90))
        action.username = "Ronot256"
        self.assertEqual(action.finn_anchor(), (title, 275))
        self.assertEqual(action.player(), (640, 575))


if __name__ == "__main__":
    unittest.main()
