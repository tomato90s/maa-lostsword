import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
COMMON = json.loads((ROOT / "assets/resource/pipeline/common.json").read_text("utf-8"))
STARTUP = json.loads((ROOT / "assets/resource/pipeline/startup.json").read_text("utf-8"))
SLIME = json.loads((ROOT / "assets/resource/pipeline/slime_race.json").read_text("utf-8"))


class StartupRouteTests(unittest.TestCase):
    def test_existing_village_and_its_menu_have_a_route_to_lobby(self):
        for nodes in (STARTUP["StartApp"]["next"], COMMON["ReturnMain"]["next"]):
            self.assertIn("[JumpBack]LocalVillageGoLobby", nodes)
            self.assertIn("[JumpBack]LocalVillageOpenMenu", nodes)
            if "[JumpBack]全局-关闭菜单" in nodes:
                self.assertLess(nodes.index("[JumpBack]LocalVillageGoLobby"), nodes.index("[JumpBack]全局-关闭菜单"))
        self.assertIn("LinkStart", STARTUP["StartApp"]["next"])
        self.assertIn("HomeFlagCloseReturnMain", STARTUP["StartApp"]["next"])

    def test_village_exit_identifies_controls_and_uses_the_menu(self):
        village = COMMON["LocalVillageOpenMenu"]
        self.assertEqual(village["recognition"]["type"], "And")
        self.assertEqual(len(village["recognition"]["param"]["all_of"]), 2)
        self.assertEqual(village["action"]["param"]["target"], [1236, 36, 1, 1])
        self.assertEqual(COMMON["LocalVillageGoLobby"]["recognition"]["param"]["expected"], ["^前往大厅$"])
        self.assertGreaterEqual(COMMON["ReturnMain"]["timeout"], 60000)

    def test_return_candidates_do_not_share_ocr_batch_cache_names(self):
        # Maa 5.10's batch planner keys inline OCR by sub_name. Reusing its
        # default "OCR" makes the village caption read another node's crop.
        nodes = {**COMMON, **SLIME}
        names = []
        def collect(recognition, name):
            kind = recognition["type"]
            param = recognition.get("param", {})
            if kind == "OCR":
                names.append(name)
            for child in param.get("all_of", param.get("any_of", [])):
                if isinstance(child, str):
                    collect(nodes[child]["recognition"], child)
                else:
                    collect({"type": child["recognition"], "param": child},
                            child.get("sub_name", child["recognition"]))
        for name in COMMON["ReturnMain"]["next"]:
            name = name.removeprefix("[JumpBack]")
            node = nodes.get(name)
            if node and "recognition" in node:
                collect(node["recognition"], name)
        self.assertGreaterEqual(len(names), 5)
        self.assertEqual(len(names), len(set(names)), names)

    def test_return_main_dismisses_battle_result_before_close_x(self):
        nodes = COMMON["ReturnMain"]["next"]
        self.assertIn("[JumpBack]LocalBattleResultDismiss", nodes)
        self.assertLess(nodes.index("[JumpBack]LocalBattleResultDismiss"), nodes.index("[JumpBack]CloseX"))
        dismiss = COMMON["LocalBattleResultDismiss"]
        self.assertEqual(dismiss["recognition"]["type"], "OCR")
        self.assertEqual(dismiss["recognition"]["param"]["expected"], ["请点击屏幕"])


if __name__ == "__main__":
    unittest.main()
