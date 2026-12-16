"""Regressions for a sent guild-tab tap that did not change the shop page."""
import unittest
from types import SimpleNamespace as NS
from unittest.mock import Mock

from maa.define import Rect
from agent.shop_actions import ShopBatch, ShopCategoryScroll


class ShopNavigationTests(unittest.TestCase):
    def action(self, states):
        action = ShopBatch()
        action.category = "公会"
        action.param = {"category": "公会"}
        action.clock, action.index = 0., -1
        action.capture = Mock(side_effect=lambda: setattr(action, "index", min(action.index + 1, len(states) - 1)))
        action.pause = lambda seconds=.4: setattr(action, "clock", action.clock + seconds)
        action.log = Mock()
        action.category_ready = lambda: states[action.index] == "公会"
        action.exchange_page = lambda: True
        action.selected_category = lambda: states[action.index]
        action.find = lambda *args: NS(text="公会", box=Rect(147, 351, 47, 31))
        action.click_row = Mock()
        return action

    def test_two_fresh_confirmations_are_separated_by_two_seconds(self):
        action = self.action(["公会", "公会"])
        self.assertTrue(action.wait_category())
        self.assertEqual(action.capture.call_count, 2)
        self.assertEqual(action.clock, 2)
        action.click_row.assert_not_called()

    def test_reconnected_old_page_resets_the_confirmation_count(self):
        action = self.action(["公会", "消耗品", "公会", "公会"])
        self.assertTrue(action.wait_category())
        self.assertEqual(action.capture.call_count, 4)
        action.click_row.assert_not_called()

    def test_missed_category_tap_is_retried_only_after_observing_the_old_page(self):
        action = self.action(["消耗品"])
        action.selected_category = lambda: "公会" if action.click_row.call_count >= 2 else "消耗品"
        action.category_ready = lambda: action.selected_category() == "公会"
        action.select_category()
        self.assertEqual(action.click_row.call_count, 2)

    def test_unknown_page_does_not_receive_category_taps(self):
        action = self.action([None])
        with self.assertRaisesRegex(RuntimeError, "未确认.*公会"):
            action.select_category()
        action.click_row.assert_not_called()

    def test_matching_text_with_wrong_currency_is_not_a_ready_category(self):
        action = ShopBatch()
        action.category = "公会"
        action.exchange_page = lambda: True
        action.selected_category = lambda: "公会"
        action.template = Mock(return_value=None)
        self.assertFalse(action.category_ready())

    def test_currency_alone_cannot_pass_an_unselected_category(self):
        action = ShopBatch()
        action.category = "公会"
        action.exchange_page = lambda: True
        action.selected_category = lambda: "消耗品"
        action.template = Mock(return_value=True)
        self.assertFalse(action.category_ready())

    def test_hidden_reindeer_tab_uses_fresh_coordinates_after_sidebar_scroll(self):
        action = ShopBatch()
        action.category, action.param = "驯鹿币", {"category": "驯鹿币"}
        action.capture = Mock()
        action.pause = Mock()
        action.log = Mock()
        action.exchange_page = lambda: True
        action.selected_category = lambda: "驯鹿币" if action.click_row.called else "消耗品"
        action.category_ready = lambda: action.selected_category() == "驯鹿币"
        scrolls = []
        action.swipe = lambda *args: scrolls.append(args)
        tab = NS(text="驯鹿币", box=Rect(147, 478, 62, 26))
        action.find = lambda *args: tab if (171, 580, 171, 260) in scrolls else None
        action.click_row = Mock()
        action.select_category()
        action.click_row.assert_called_once_with(tab, .8)
        self.assertEqual(scrolls, [(171, 220, 171, 580), (171, 580, 171, 260)])

    def test_sidebar_search_does_not_scroll_an_unknown_page(self):
        action = ShopBatch()
        action.capture = Mock()
        action.exchange_page = lambda: False
        action.swipe = Mock()
        with self.assertRaisesRegex(RuntimeError, "不滚动分类"):
            action.find_category_tab("^驯鹿币$")
        action.swipe.assert_not_called()

    def test_pending_hidden_category_is_found_before_optional_tabs_are_skipped(self):
        for found in (True, False):
            action = ShopCategoryScroll()
            action.context = NS(get_node_data=lambda name: {"enabled": name == "商品-交易所-驯鹿币"},
                                override_pipeline=Mock(return_value=True))
            action.argv = NS(node_name="Local_ShopScrollCategories")
            action.find_category_tab = Mock(return_value=NS() if found else None)
            self.assertTrue(action.execute())
            action.find_category_tab.assert_called_once_with("^(?:驯鹿币)$")
            if found:
                action.context.override_pipeline.assert_not_called()
            else:
                action.context.override_pipeline.assert_called_once_with({"Local_ShopScrollCategories": {"enabled": False}})

    def test_dropped_exchange_tab_click_after_opening_shop_retries_once(self):
        action = ShopBatch()
        action.category = "公会"
        action.log = Mock()
        action.select_category = Mock()
        clicks = []
        shop_row = NS(text="商店", box=Rect(780, 210, 50, 30))
        exchange_row = NS(text="交易所", box=Rect(630, 82, 70, 30))
        action.find = lambda pattern, roi: shop_row if "商店" in pattern else exchange_row
        action.click_row = lambda row, delay=.5: clicks.append(row.text)
        def wait_for(predicate, attempts=12, stable=1):
            if predicate == action.exchange_page:
                return clicks.count("交易所") >= 2
            return bool(predicate())
        action.wait_for = wait_for
        action.open_category()
        self.assertEqual(clicks, ["商店", "交易所", "交易所"])
        action.select_category.assert_called_once()

    def test_dropped_shop_menu_click_targets_icon_and_retries_once(self):
        action = ShopBatch()
        action.category = "突袭"
        action.log = Mock()
        action.select_category = Mock()
        clicks = []
        shop_row = NS(text="商店", box=Rect(789, 221, 34, 18))
        menu_row = NS(text="游戏专属编号1706134", box=Rect(888, 69, 183, 20))
        exchange_row = NS(text="交易所", box=Rect(629, 84, 73, 28))
        def find(pattern, roi):
            if "商店" in pattern:
                return shop_row
            if "游戏专属编号" in pattern:
                return menu_row if len(clicks) < 2 else None
            if "交易所" in pattern:
                return exchange_row if len(clicks) >= 2 else None
            return None
        action.find = find
        action.click_row = lambda row, delay=.5: clicks.append((row.text, row.box.y))
        def wait_for(predicate, attempts=12, stable=1):
            if predicate == action.exchange_page:
                return any(name == "交易所" for name, _ in clicks)
            return bool(predicate())
        action.wait_for = wait_for
        action.open_category()
        self.assertEqual(clicks, [("商店", 196), ("商店", 196), ("交易所", 84)])
        action.select_category.assert_called_once()

    def test_quest_menu_click_dismisses_delayed_reward_popup(self):
        import json
        from pathlib import Path
        quest = json.loads((Path(__file__).resolve().parents[1] / "assets/resource/pipeline/quest.json").read_text("utf-8"))
        self.assertEqual(quest["Quest_MenuClick"]["next"][0], "[JumpBack]Quest_RewardPopup")

    def test_walk_tolerates_minor_y_jitter_at_bottom_of_batch_list(self):
        action = ShopBatch()
        action.category = "公会"
        action.log = Mock()
        action.scroll = Mock()
        pages = [
            [{"name": "金币宝箱", "currency": "公会币", "selected": True, "quantity": 1, "maximum": 1, "price": 120, "y": 379},
             {"name": "领主召唤券：巨石阵", "currency": "公会币", "selected": True, "quantity": 3, "maximum": 3, "price": 360, "y": 467}],
            [{"name": "金币宝箱", "currency": "公会币", "selected": True, "quantity": 1, "maximum": 1, "price": 120, "y": 378},
             {"name": "领主召唤券：巨石阵", "currency": "公会币", "selected": True, "quantity": 3, "maximum": 3, "price": 360, "y": 466}],
            [{"name": "金币宝箱", "currency": "公会币", "selected": True, "quantity": 1, "maximum": 1, "price": 120, "y": 379},
             {"name": "领主召唤券：巨石阵", "currency": "公会币", "selected": True, "quantity": 3, "maximum": 3, "price": 360, "y": 468}],
        ]
        idx = [0]
        def rows():
            out = pages[min(idx[0], len(pages) - 1)]
            idx[0] += 1
            return out
        action.rows = rows
        items = action.walk(configure=False)
        self.assertEqual(len(items), 2)
        self.assertEqual(idx[0], 3)

    def test_select_category_recovers_from_soul_tab_without_batch_button(self):
        action = ShopBatch()
        action.category = "驯鹿币"
        action.capture = Mock()
        action.pause = Mock()
        action.log = Mock()
        action.popup = lambda: False
        state = {"tab": "灵魂"}
        action.exchange_page = lambda: state["tab"] == "驯鹿币"
        action.selected_category = lambda: state["tab"]
        action.category_ready = lambda: state["tab"] == "驯鹿币"
        reindeer_tab = NS(text="驯鹿币", box=Rect(138, 418, 63, 24))
        shop_title = NS(text="商店", box=Rect(70, 20, 50, 25))
        scrolled = []
        action.swipe = lambda *args: scrolled.append(args)
        def find(pattern, roi):
            if "商店" in pattern:
                return shop_title
            if "驯鹿币" in pattern:
                return reindeer_tab if (171, 580, 171, 260) in scrolled else None
            return None
        action.find = find
        action.click_row = lambda row, delay=.5: state.__setitem__("tab", row.text)
        action.select_category()
        self.assertEqual(state["tab"], "驯鹿币")


if __name__ == "__main__": unittest.main()
