"""Delayed screenshots and dropped navigation must not repeat resource commits."""
import unittest
from types import SimpleNamespace as NS
from unittest.mock import patch

from agent.local_actions import DailySweep
from agent.seasonal_actions import DailyFreeSummon
from test_free_gift import GiftReplay


class NavigationWaitTests(unittest.TestCase):
    def checkbox_model(self, delay=3, dropped=0):
        action = DailySweep()
        action.image = False
        action.frames, action.clicks = 0, 0
        action.pause = lambda *args: None
        action.dialog = lambda: True
        action.check_controls = lambda: None
        def click(x, y):
            action.clicks += 1
            action.frames = 0
        def capture():
            action.frames += 1
            if action.clicks > dropped and action.frames >= delay:
                action.image = True
        action.click, action.capture = click, capture
        return action

    def test_delayed_checkbox_is_clicked_only_once(self):
        action = self.checkbox_model()
        with patch("agent.local_actions.checkbox_on", lambda image, x, y: image):
            action.set_checkbox(132, 580, True)
        self.assertEqual(action.clicks, 1)

    def test_dropped_selection_is_retried_only_after_fresh_unchanged_frames(self):
        action = self.checkbox_model(dropped=1)
        with patch("agent.local_actions.checkbox_on", lambda image, x, y: image):
            action.set_checkbox(132, 580, True)
        self.assertEqual(action.clicks, 2)

    def test_missing_checkbox_response_stops_after_two_configuration_clicks(self):
        action = self.checkbox_model(dropped=2)
        with patch("agent.local_actions.checkbox_on", lambda image, x, y: image):
            with self.assertRaisesRegex(RuntimeError, "勾选状态未确认"):
                action.set_checkbox(132, 580, True)
        self.assertEqual(action.clicks, 2)

    def test_menu_animation_finishes_before_diamonds_are_read(self):
        action = DailyFreeSummon()
        action.home = lambda: None
        action.visible, action.target, action.frames = False, False, 0
        action.clicks = []
        action.pause = lambda *args: None
        action.find = lambda *args: NS() if action.visible else None
        action.node = lambda *args: not action.visible
        def capture():
            action.frames += 1
            if action.frames >= 4:
                action.visible = action.target
        def click(x, y, delay=.5):
            action.clicks.append((x, y))
            action.target, action.frames = not action.visible, 0
        def number(roi):
            self.assertTrue(action.visible)
            self.assertGreaterEqual(action.frames, 5)
            return 123456
        action.capture, action.click, action.number = capture, click, number
        self.assertEqual(action.diamond_balance(), 123456)
        self.assertEqual(len(action.clicks), 2)
        self.assertFalse(action.visible)

    def test_diamond_balance_closes_menu_via_close_button_template_and_fallback_center(self):
        from maa.define import Rect
        for with_template in (True, False):
            with self.subTest(with_template=with_template):
                action = DailyFreeSummon()
                action.home = lambda: None
                action.visible = False
                action.clicks = []
                action.pause = lambda *args: None
                action.capture = lambda: None
                action.find = lambda *args: NS() if action.visible else None
                def node(name):
                    if name == "HomeFlagCloseReturnMain":
                        return not action.visible
                    if name == "全局-关闭菜单" and with_template and action.visible:
                        return NS(best_result=NS(box=Rect(1212, 25, 45, 45)))
                    return None
                def click(x, y, delay=.5):
                    action.clicks.append((x, y))
                    action.visible = not action.visible
                action.node = node
                action.click = click
                action.number = lambda roi: 123227
                self.assertEqual(action.diamond_balance(), 123227)
                self.assertEqual(action.clicks, [(1236, 36), (1234, 47)])
                self.assertFalse(action.visible)

    def test_dropped_weekly_tab_does_not_skip_weekly_or_repeat_daily_purchase(self):
        action = GiftReplay(periods=["每日", "每周"])
        action.weekly_clicks = 0
        original = action.click_row
        def click(row, delay=.5):
            if row.text == "每周":
                action.weekly_clicks += 1
                if action.weekly_clicks == 1:
                    action.pause(delay)
                    return
            original(row, delay)
        action.click_row = click
        with patch("agent.daily_actions.time.monotonic", lambda: action.clock):
            self.assertTrue(action.execute())
        self.assertEqual(action.weekly_clicks, 2)
        self.assertEqual(action.commits, 2)
        self.assertEqual(action.sold_periods, {"每日": True, "每周": True})

    def test_dungeon_sweep_reclears_master_checkbox_if_still_checked_after_scroll(self):
        action = DailySweep()
        action.image = {"master": False, "free": False}
        calls = []
        action.open_dialog = action.check_controls = action.capture = action.leave_dialog = lambda: None
        action.scroll = lambda top=False: calls.append(("scroll", top))
        def set_checkbox(x, y, wanted):
            calls.append(("set", x, y, wanted))
            if (x, y) == (132, 580):
                # Simulate first False being fooled by a brief dimmed overlay
                if wanted is False and calls.count(("set", 132, 580, False)) == 1:
                    action.image["master"] = True
                else:
                    action.image["master"] = wanted
            elif (x, y) == (360, 580):
                action.image["free"] = wanted
        action.set_checkbox = set_checkbox
        action.read_rows = lambda: ([NS(text="每日免费", box=NS(x=460, y=220, w=80, h=20))],
                                    [NS(text="0/0", box=NS(x=720, y=220, w=40, h=20))])
        ctx = NS(tasker=NS(stopping=False), get_node_data=lambda name: {"enabled": True})
        argv = NS(node_name="Local_DungeonSweep", custom_action_param="{}")
        with patch("agent.local_actions.checkbox_on",
                   lambda image, x, y: image["master"] if x == 132 else image["free"]):
            self.assertTrue(action.run(ctx, argv))
        self.assertEqual(calls.count(("set", 132, 580, False)), 2)
        self.assertFalse(action.image["master"])

    def test_dungeon_sweep_ignores_icon_noise_and_minor_y_jitter_at_bottom(self):
        action = DailySweep()
        action.image = False
        action.open_dialog = action.check_controls = action.capture = action.leave_dialog = lambda: None
        action.set_checkbox = lambda *args: None
        action.scroll = lambda top=False: None
        pages = [
            ([NS(text="8", box=NS(x=420, y=296, w=10, h=12)),
              NS(text="每日免费", box=NS(x=460, y=250, w=80, h=20)),
              NS(text="火焰属性副本", box=NS(x=142, y=254, w=120, h=20))],
             [NS(text="0/0", box=NS(x=720, y=250, w=40, h=20))]),
            ([NS(text="9", box=NS(x=420, y=293, w=10, h=12)),
              NS(text="<", box=NS(x=630, y=313, w=12, h=12)),
              NS(text="每日免费", box=NS(x=460, y=251, w=80, h=20)),
              NS(text="火焰属性副本", box=NS(x=142, y=256, w=120, h=20))],
             [NS(text="0/0", box=NS(x=720, y=251, w=40, h=20))]),
        ]
        idx = [0]
        def read_rows():
            out = pages[min(idx[0], len(pages) - 1)]
            idx[0] += 1
            return out
        action.read_rows = read_rows
        ctx = NS(tasker=NS(stopping=False), get_node_data=lambda name: {"enabled": True})
        argv = NS(node_name="Local_DungeonSweep", custom_action_param="{}")
        with patch("agent.local_actions.checkbox_on", lambda *args: False):
            self.assertTrue(action.run(ctx, argv))
        self.assertEqual(idx[0], 2)

    def test_dungeon_sweep_ignores_top_edge_clipped_sliver_flicker_at_bottom(self):
        action = DailySweep()
        action.image = False
        action.open_dialog = action.check_controls = action.capture = action.leave_dialog = lambda: None
        action.set_checkbox = lambda *args: None
        action.scroll = lambda top=False: None
        pages = [
            ([NS(text="经验全所第区", box=NS(x=144, y=170, w=112, h=9)),
              NS(text="紫色门票", box=NS(x=486, y=170, w=72, h=18)),
              NS(text="自然属性副本", box=NS(x=144, y=265, w=120, h=21)),
              NS(text="每日免费", box=NS(x=486, y=260, w=72, h=22)),
              NS(text="来自过去的邀请函", box=NS(x=143, y=415, w=159, h=21)),
              NS(text="每日免费", box=NS(x=485, y=407, w=74, h=25))],
             [NS(text="0/100", box=NS(x=732, y=170, w=62, h=20)),
              NS(text="0/0", box=NS(x=744, y=260, w=38, h=23)),
              NS(text="0/0", box=NS(x=744, y=409, w=38, h=24))]),
            ([NS(text="紫色门票", box=NS(x=486, y=170, w=71, h=18)),
              NS(text="自然属性副本", box=NS(x=144, y=264, w=120, h=21)),
              NS(text="每日免费", box=NS(x=486, y=259, w=72, h=21)),
              NS(text="来自过去的邀请函", box=NS(x=143, y=414, w=159, h=21)),
              NS(text="每日免费", box=NS(x=486, y=408, w=73, h=22))],
             [NS(text="0/100", box=NS(x=732, y=170, w=62, h=19)),
              NS(text="0/0", box=NS(x=745, y=260, w=36, h=20)),
              NS(text="0/0", box=NS(x=745, y=409, w=36, h=21))]),
        ]
        idx = [0]
        def read_rows():
            out = pages[min(idx[0], len(pages) - 1)]
            idx[0] += 1
            return out
        action.read_rows = read_rows
        ctx = NS(tasker=NS(stopping=False), get_node_data=lambda name: {"enabled": True})
        argv = NS(node_name="Local_DungeonSweep", custom_action_param="{}")
        with patch("agent.local_actions.checkbox_on", lambda *args: False):
            self.assertTrue(action.run(ctx, argv))
        self.assertEqual(idx[0], 2)

    def test_dungeon_sweep_selects_new_seasonal_event_name_when_only_event_enabled(self):
        action = DailySweep()
        action.image = False
        action.open_dialog = action.check_controls = action.capture = action.leave_dialog = lambda: None
        action.scroll = lambda top=False: None
        toggled = []
        action.set_checkbox = lambda x, y, wanted: toggled.append((x, y, wanted))
        rows = (
            [NS(text="来自过去的邀请函", box=NS(x=143, y=414, w=159, h=21)),
             NS(text="每日免费", box=NS(x=486, y=408, w=73, h=22))],
            [NS(text="0/3", box=NS(x=745, y=409, w=36, h=21))],
        )
        action.read_rows = lambda: rows
        ctx = NS(tasker=NS(stopping=False),
                 get_node_data=lambda name: {"enabled": name == "Local_Dungeon_event_Policy"})
        argv = NS(node_name="Local_DungeonSweep", custom_action_param="{}")
        with patch("agent.local_actions.checkbox_on", lambda *args: False):
            self.assertTrue(action.run(ctx, argv))
        self.assertIn((406, 419, True), toggled)

    def test_dungeon_sweep_skips_exhausted_zero_of_zero_free_row_checkbox(self):
        action = DailySweep()
        action.image = False
        action.open_dialog = action.check_controls = action.capture = action.leave_dialog = lambda: None
        action.scroll = lambda top=False: None
        toggled = []
        def set_checkbox(x, y, wanted):
            toggled.append((x, y, wanted))
            if x == 406:
                self.fail("Must not click disabled 0/0 daily-free checkbox")
        action.set_checkbox = set_checkbox
        rows = (
            [NS(text="来自过去的邀请函", box=NS(x=143, y=414, w=159, h=21)),
             NS(text="每日免费", box=NS(x=486, y=408, w=73, h=22))],
            [NS(text="0/0", box=NS(x=745, y=409, w=36, h=21))],
        )
        action.read_rows = lambda: rows
        ctx = NS(tasker=NS(stopping=False),
                 get_node_data=lambda name: {"enabled": name == "Local_Dungeon_event_Policy"})
        argv = NS(node_name="Local_DungeonSweep", custom_action_param="{}")
        with patch("agent.local_actions.checkbox_on", lambda *args: False):
            self.assertTrue(action.run(ctx, argv))
        self.assertFalse(any(x == 406 for x, _, _ in toggled))


if __name__ == "__main__": unittest.main()
