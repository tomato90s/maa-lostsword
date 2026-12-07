import re
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agent.maze_actions import MazeDaily, choose_resource, resource_kind


class MazePreferenceTests(unittest.TestCase):
    def test_stone_is_preferred_regardless_of_card_order(self):
        self.assertEqual(choose_resource(["金币宝箱", "经验宝箱", "石头"]), "石头")

    def test_missing_stone_uses_experience_then_gold(self):
        self.assertEqual(choose_resource(["金币宝箱", "经验宝箱"]), "经验宝箱")
        self.assertEqual(choose_resource(["金币宝箱"]), "金币宝箱")

    def test_other_resources_require_the_fallback_switch(self):
        self.assertEqual(choose_resource(["其他资源"]), "其他资源")
        self.assertIsNone(choose_resource(["其他资源"], allow_other=False))

    def test_user_can_change_the_preference_order(self):
        self.assertEqual(choose_resource(["石头", "金币宝箱"], ("金币宝箱", "石头")), "金币宝箱")

    def test_no_available_resource_does_not_create_a_choice(self):
        self.assertIsNone(choose_resource([]))

    def test_live_resource_names_map_to_the_user_preferences(self):
        for text, kind in (("铁矿石4个", "石头"), ("石料8个", "石头"),
                           ("经验值宝箱5个", "经验宝箱"), ("金币宝箱3个", "金币宝箱")):
            self.assertEqual(resource_kind(text), kind)
        self.assertIsNone(resource_kind("攻击力提升30%"))

    def test_story_choices_are_checked_before_any_dialogue_click(self):
        action = MazeDaily()
        magic = NS(text="魔法卡！")
        action.find = lambda pattern, roi: magic if "魔法卡" in pattern else None
        action.click_row = lambda row, delay: self.assertIs(row, magic)
        action.click = lambda *args: self.fail("Must not click through a choice")
        action.advance_story()

    def test_one_verified_but_unreadable_choice_stops_without_input(self):
        action = MazeDaily()
        action.allow_other = True
        action.find = lambda *args: None
        action.ocr = lambda *args: [NS(text="未知交易")]
        action.story_options = lambda rows: rows
        action.click = lambda *args: self.fail("Unknown choices must remain untouched")
        with self.assertRaisesRegex(RuntimeError, "未识别"):
            action.advance_story()

    def test_well_event_declines_water_before_advancing_dialogue(self):
        for allow_other in (False, True):
            with self.subTest(allow_other=allow_other):
                action = MazeDaily()
                action.allow_other = allow_other
                choices = [NS(text="喝井水。"), NS(text="不喝。")]
                body = NS(text="迷宫探索中发现了水井。")
                action.find = lambda pattern, roi: next((row for row in
                    ([body] if roi == (30,595,1170,55) else choices)
                    if re.search(pattern, row.text)), None)
                records, selected = [], []
                action.journal = lambda **record: records.append(record)
                action.log = lambda *args: None
                action.click_row = lambda row, delay: selected.append(row.text)
                action.click = lambda *args: self.fail("Must choose the explicit decline button")
                action.advance_story()
                self.assertEqual(selected, ["不喝。"])
                self.assertEqual(records[-1]["event"], "well")

    def test_incomplete_well_choices_stop_without_input(self):
        for missing in ("喝井水。", "不喝。"):
            with self.subTest(missing=missing):
                action = MazeDaily()
                rows = [NS(text=text) for text in
                        ("迷宫探索中发现了水井。", "喝井水。", "不喝。") if text != missing]
                action.find = lambda pattern, roi: next((row for row in rows
                    if re.search(pattern, row.text)), None)
                action.click_row = action.click = lambda *args: self.fail("Incomplete choices must remain untouched")
                with self.assertRaisesRegex(RuntimeError, "水井剧情选项未识别完整"):
                    action.advance_story()

    def test_well_introduction_advances_before_the_choices_appear(self):
        action = MazeDaily()
        action.allow_other = True
        phase, clicked, selected, records = ["introduction"], [], [], []
        body = NS(text="迷宫探索中发现了水井。")
        choices = [NS(text="喝井水。"), NS(text="不喝。")]
        def find(pattern, roi):
            rows = [body] if roi == (30,595,1170,55) else (choices if phase[0] == "choices" else [])
            return next((row for row in rows if re.search(pattern, row.text)), None)
        def click(*args):
            clicked.append(args)
            phase[0] = "choices"
        action.find = find
        action.ocr = lambda *args: []
        action.dialogue_continue = lambda: True
        action.click, action.click_row = click, lambda row, delay: selected.append(row.text)
        action.journal = lambda **record: records.append(record)
        action.log = lambda *args: None
        action.advance_story()
        self.assertEqual(clicked, [(640,625,1.2)])
        self.assertEqual((selected, records), ([], []))
        action.advance_story()
        self.assertEqual(selected, ["不喝。"])
        self.assertEqual(records[-1]["event"], "well")

    def test_colored_buttons_introduction_advances_before_choices_appear(self):
        action = MazeDaily()
        action.allow_other = True
        phase, clicked, selected, records = ["introduction"], [], [], []
        body = NS(text="黑暗的空间...有三个不同颜色的按键。")
        choices = [NS(text="按下红色按键。"), NS(text="按下蓝色按键。"), NS(text="按下黄色按键。")]
        def find(pattern, roi):
            rows = [body] if roi == (30,595,1170,55) else (choices if phase[0] == "choices" else [])
            return next((row for row in rows if re.search(pattern, row.text)), None)
        def click(*args):
            clicked.append(args)
            phase[0] = "choices"
        action.find = find
        action.ocr = lambda *args: []
        action.dialogue_continue = lambda: True
        action.click, action.click_row = click, lambda row, delay: selected.append(row.text)
        action.journal = lambda **record: records.append(record)
        action.log = lambda *args: None
        action.advance_story()
        self.assertEqual(clicked, [(640, 625, 1.2)])
        self.assertEqual((selected, records), ([], []))
        action.advance_story()
        self.assertEqual(selected, ["按下蓝色按键。"])
        self.assertEqual(records[-1]["event"], "colored_buttons")

    def test_well_text_without_choices_or_continue_marker_stops(self):
        action = MazeDaily()
        body = NS(text="迷宫探索中发现了水井。")
        action.find = lambda pattern, roi: body if re.search(pattern, body.text) else None
        action.ocr = lambda *args: []
        action.dialogue_continue = lambda: False
        action.click = action.click_row = lambda *args: self.fail("Unverified page must not receive input")
        with self.assertRaisesRegex(RuntimeError, "水井剧情选项未识别完整"):
            action.advance_story()

    def test_connection_wait_inside_dialogue_does_not_count_as_a_frozen_maze(self):
        action = MazeDaily()
        action.param, action.clock, action.connection_wait_used = {}, 0., 0.
        finished = [False]
        action.completed = lambda: finished[0]
        action.page = action.cards = action.final_team = action.in_battle = lambda: False
        action.story = lambda: not finished[0]
        action.find = lambda *args: None
        action.ocr = lambda *args: [NS(text="迷宫剧情")]
        action.capture = lambda: setattr(action, "clock", action.clock + 1)
        def advance():
            action.clock += 180
            action.connection_wait_used += 180
            finished[0] = True
        action.advance_story = advance
        action.journal = action.log = lambda *args, **kwargs: None
        with patch("agent.maze_actions.time.monotonic", lambda: action.clock):
            self.assertTrue(action.execute())

    def test_well_decline_reply_without_speaker_continues_dialogue(self):
        action = MazeDaily()
        action.allow_other = True
        body = NS(text="不喝。")
        action.find = lambda pattern, roi: body if roi == (30,595,1170,55) and re.search(pattern, body.text) else None
        action.ocr = lambda *args: []
        action.dialogue_continue = lambda: True
        selected = []
        action.click = lambda *args: selected.append(args)
        action.click_row = lambda *args: self.fail("There are no choice buttons on the reply page")
        self.assertTrue(action.story())
        action.advance_story()
        self.assertEqual(selected, [(640,625,1.2)])

    def test_speakerless_narration_requires_the_dialogue_continue_marker(self):
        for arrow, expected in ((True, True), (False, False)):
            with self.subTest(arrow=arrow):
                action = MazeDaily()
                body = NS(text="稍作休息后，我们继续前进。")
                action.find = lambda pattern, roi: body if roi == (30,595,1170,55) else None
                action.dialogue_continue = lambda: arrow
                self.assertEqual(action.story(), expected)

    def test_continue_marker_without_dialogue_text_is_not_a_story(self):
        action = MazeDaily()
        action.find = lambda *args: None
        action.dialogue_continue = lambda: True
        self.assertFalse(action.story())

    def test_combat_ocr_noise_cannot_pose_as_a_dialogue_speaker(self):
        action = MazeDaily()
        action.find = lambda pattern, roi: NS(text="17.0" if roi == (30,595,1170,55) else "SaN")
        action.dialogue_continue = lambda: False
        self.assertFalse(action.story())

    def test_trap_selects_stay_instead_of_losing_health(self):
        action = MazeDaily()
        rows = [NS(text=text) for text in ("最大生命值减少。", "受到伤害。", "保持不动。")]
        action.find = lambda pattern, roi: next((row for row in rows if re.search(pattern, row.text)), None)
        selected, records = [], []
        action.click_row = lambda row, delay: selected.append(row.text)
        action.click = lambda *args: self.fail("Must select the recognized stay button")
        action.journal = lambda **record: records.append(record)
        action.log = lambda *args: None
        action.advance_story()
        self.assertEqual(selected, ["保持不动。"])
        self.assertEqual(records[-1]["event"], "trap")

    def test_partial_trap_choices_stop_without_input(self):
        action = MazeDaily()
        rows = [NS(text=text) for text in ("受到伤害。", "保持不动。")]
        action.find = lambda pattern, roi: next((row for row in rows if re.search(pattern, row.text)), None)
        action.click_row = action.click = lambda *args: self.fail("Partial choices must remain untouched")
        with self.assertRaisesRegex(RuntimeError, "陷阱剧情选项未识别完整"):
            action.advance_story()

    def test_colored_buttons_choose_blue_after_confirming_the_whole_event(self):
        action = MazeDaily()
        body = NS(text="黑暗的空间...有三个不同颜色的按键。")
        buttons = [NS(text="按下" + color + "色按键。") for color in ("红", "蓝", "黄")]
        action.find = lambda pattern, roi: next((row for row in
            ([body] if roi == (30,595,1170,55) else buttons) if re.search(pattern, row.text)), None)
        selected, records = [], []
        action.click_row = lambda row, delay: selected.append(row.text)
        action.click = lambda *args: self.fail("Must select the recognized blue button")
        action.journal = lambda **record: records.append(record)
        action.log = lambda *args: None
        action.advance_story()
        self.assertEqual(selected, ["按下蓝色按键。"])
        self.assertEqual(records[-1]["event"], "colored_buttons")

    def test_partial_colored_buttons_stop_without_input(self):
        action = MazeDaily()
        rows = [NS(text=text) for text in ("三个不同颜色的按键。", "按下蓝色按键。")]
        action.find = lambda pattern, roi: next((row for row in rows if re.search(pattern, row.text)), None)
        action.click_row = action.click = lambda *args: self.fail("Partial choices must remain untouched")
        with self.assertRaisesRegex(RuntimeError, "三色按键剧情选项未识别完整"):
            action.advance_story()

    def test_unclassified_well_story_can_use_the_visible_random_choices(self):
        action = MazeDaily()
        action.allow_other = True
        choices = [NS(text="喝井水。"), NS(text="不喝。")]
        action.find = lambda pattern, roi: next((row for row in choices
            if roi != (30,595,1170,55) and re.search(pattern, row.text)), None)
        action.ocr = lambda *args: choices
        action.story_options = lambda rows: rows
        selected = []
        action.click_row = lambda row,delay: selected.append(row.text)
        action.click = lambda *args: self.fail("Must choose one of the two visible choices")
        action.journal = lambda **record: None
        action.log = lambda *args: None
        action.advance_story()
        self.assertEqual(len(selected),1)
        self.assertIn(selected[0],[row.text for row in choices])

    def test_card_fallback_excludes_paid_choices_and_sacrifices(self):
        action = MazeDaily()
        action.priorities, action.allow_other = list(("石头", "经验宝箱", "金币宝箱")), True
        rows = [NS(text=text, box=NS(x=x-60,w=120)) for x,text in (
            (340,"随机使1名存活的我军阵亡"),(640,"钻石100个 购买"),(940,"攻击力提升20% 增益型"))]
        action.ocr = lambda *args: rows
        action.find = lambda *args: NS(text="选择")
        action.cards = lambda: True
        action.log = lambda *args: None
        action.journal = lambda **kwargs: None
        sent = []
        action.click = lambda *args: sent.append(args[:2])
        action.click_row = lambda *args: None
        action.select_card()
        self.assertEqual(sent, [(940,410)])

    def test_completion_requires_both_the_end_title_and_final_boss_route(self):
        action = MazeDaily()
        action.find = lambda pattern, roi: NS(text="完成") if pattern == "^完成$" else None
        self.assertFalse(action.completed())
        action.find = lambda pattern, roi: NS(text="matched")
        self.assertTrue(action.completed())

    def test_completed_weekly_maze_never_starts_another_challenge(self):
        action = MazeDaily()
        action.param = {}
        action.completed = lambda: True
        records = []
        action.journal = lambda **record: records.append(record)
        action.log = lambda *args: None
        action.open_maze = action.start_auto = action.depart_final = lambda: self.fail("Must skip")
        self.assertTrue(action.execute())
        self.assertEqual(records[-1]['status'],'skipped')

    def test_completed_maze_found_after_navigation_is_an_explicit_skip(self):
        action = MazeDaily()
        action.param = {}
        arrived = [False]
        action.completed = lambda: arrived[0]
        action.page = action.story = action.cards = action.final_team = action.in_battle = lambda: False
        action.find = lambda *args: None
        action.open_maze = lambda: arrived.__setitem__(0,True)
        action.start_auto = action.depart_final = lambda: self.fail("No new challenge after completion")
        records = []
        action.journal = lambda **record: records.append(record)
        action.log = lambda *args: None
        self.assertTrue(action.execute())
        self.assertEqual(records[-1]['reason'],'weekly_completed')

    def test_actual_auto_settings_caption_is_used_without_changing_difficulty(self):
        action = MazeDaily()
        action.priorities, action.allow_other = list(("石头","经验宝箱","金币宝箱")), True
        start = NS(text="自动进行")
        action.find = lambda pattern, roi: start if pattern == "^自动进行$" else NS(text="自动进行迷宫 优先级1")
        action.journal = lambda **kwargs: None
        sent = []
        action.click_row = lambda row, delay: sent.append(row.text)
        action.click = lambda *args: self.fail("Route and difficulty settings should be preserved")
        action.start_auto()
        self.assertEqual(sent,["自动进行"])


if __name__ == "__main__":
    unittest.main()
