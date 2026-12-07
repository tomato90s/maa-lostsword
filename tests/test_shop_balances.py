import re
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from agent.shop_actions import ShopBatch


class BalanceReplay(ShopBatch):
    def __init__(self, text="18万", title="领主突袭币"):
        self.category, self.text, self.title = "突袭", text, title
        self.clicks, self.closed = [], False
    def capture(self): pass
    def pause(self, *args): pass
    def log(self, *args): pass
    def exchange_page(self): return True
    def selected_category(self): return self.category
    def template(self, name, roi, threshold): return True
    def ocr(self, *args, **kwargs): return [NS(text=self.text)]
    def click(self, x, y, delay=.5): self.clicks.append((x, y))
    def number(self, roi):
        assert roi == (825, 195, 95, 45)
        return 181500
    def find(self, pattern, roi=None):
        return next((NS(text=text) for text in (self.title, "说明", "确认") if re.search(pattern, text)), None)
    def click_row(self, row, delay=.5):
        assert row.text == "确认"
        self.closed = True


class ShopBalanceTests(unittest.TestCase):
    def test_event_currency_amount_and_details_use_the_slot_with_its_icon(self):
        for category, icon in (("南瓜币", "local_shop_top_pumpkin.png"), ("驯鹿币", "local_shop_top_reindeer.png")):
            for balance_region in ((980, 12, 90, 44), (1114, 18, 87, 30)):
                with self.subTest(category=category, region=balance_region):
                    action = BalanceReplay(text="1,670", title=category)
                    action.category = category
                    action.template = lambda name, roi, threshold, _icon=icon, _region=balance_region: (
                        name == _icon
                        and roi[0] == _region[0] - 55 and threshold == .88)
                    action.ocr = Mock(wraps=action.ocr)
                    self.assertEqual(action.category_balance(), 1670)
                    self.assertTrue(all(call.args[1] == balance_region for call in action.ocr.call_args_list))
                    self.assertEqual(action.clicks, [])
                    action.text = "18万"
                    self.assertEqual(action.category_balance(), 181500)
                    self.assertEqual(action.clicks, [(balance_region[0] - 20, 34)])

    def test_abbreviated_balance_uses_exact_item_details(self):
        action = BalanceReplay()
        self.assertEqual(action.category_balance(), 181500)
        self.assertEqual(action.clicks, [(1090, 34)])
        self.assertTrue(action.closed)

    def test_exact_balance_needs_no_popup(self):
        action = BalanceReplay("181,500")
        self.assertEqual(action.category_balance(), 181500)
        self.assertEqual(action.clicks, [])

    def test_wrong_currency_popup_cannot_supply_a_balance(self):
        action = BalanceReplay(title="钻石")
        with self.assertRaisesRegex(RuntimeError, "未确认分类代币详情"):
            action.category_balance()

    def test_plus_suffix_does_not_get_stripped_or_abort_before_details(self):
        action = BalanceReplay("1,637+")
        self.assertEqual(action.category_balance(), 181500)
        self.assertEqual(action.clicks, [(1090, 34)])
        self.assertTrue(action.closed)

    def test_changed_detail_balance_stops_before_closing_or_purchasing(self):
        action = BalanceReplay("1,637+")
        action.number = Mock(side_effect=[181500, 181501])
        with self.assertRaisesRegex(RuntimeError, "两次余额不一致"):
            action.category_balance()
        self.assertFalse(action.closed)

    def test_wrong_page_stops_before_reading_or_opening_any_currency(self):
        action = BalanceReplay("1,637+")
        action.wait_category = lambda: False
        action.ocr = Mock(side_effect=AssertionError("Wrong page cannot supply a balance"))
        with self.assertRaisesRegex(RuntimeError, "分类及币种"):
            action.category_balance()
        self.assertEqual(action.clicks, [])


if __name__ == "__main__": unittest.main()
