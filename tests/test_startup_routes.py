import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
COMMON = json.loads((ROOT / "assets/resource/pipeline/common.json").read_text("utf-8"))
STARTUP = json.loads((ROOT / "assets/resource/pipeline/startup.json").read_text("utf-8"))
SLIME = json.loads((ROOT / "assets/resource/pipeline/slime_race.json").read_text("utf-8"))
RECOVERY = json.loads((ROOT / "assets/resource/pipeline/local_recovery.json").read_text("utf-8"))


class StartupRouteTests(unittest.TestCase):
    def test_global_resource_only_overrides_the_login_recognizer(self):
        interface = json.loads((ROOT / "assets/interface.json").read_text("utf-8"))
        resources = {r["name"]: r["path"] for r in interface["resource"]}
        self.assertEqual(resources["韩服"], ["./resource"])
        self.assertEqual(resources["全球服"][:-1], resources["韩服"])
        overlay = ROOT / "assets" / resources["全球服"][-1] / "pipeline/startup.json"
        overrides = json.loads(overlay.read_text("utf-8"))
        self.assertEqual(set(overrides), {"LinkStart"})
        self.assertEqual(set(overrides["LinkStart"]), {"recognition"})
        self.assertEqual(STARTUP["LinkStart"]["recognition"]["param"]["expected"], ["韩国"])
        patterns = overrides["LinkStart"]["recognition"]["param"]["expected"]
        for text in ("全球", "全 球 服", "全球服务器", "Global", "GLOBAL"):
            self.assertTrue(any(re.search(p, text) for p in patterns), text)
        for text in ("韩国", "全球公告", "全球排行榜", "全球服维护", "Global Chat", ""):
            self.assertFalse(any(re.search(p, text) for p in patterns), text)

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
        nodes = {**COMMON, **SLIME, **RECOVERY}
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

    def test_return_main_can_exit_stonehenge_and_click_menu_check_retries(self):
        nodes = COMMON["ReturnMain"]["next"]
        self.assertIn("[JumpBack]LocalStonehenge_Exit", nodes)
        self.assertIn("[JumpBack]LocalStonehenge_OpenMenu", nodes)
        self.assertLess(nodes.index("[JumpBack]LocalStonehenge_Exit"), nodes.index("[JumpBack]LocalStonehenge_OpenMenu"))
        dungeon = json.loads((ROOT / "assets/resource/pipeline/副本.json").read_text("utf-8"))
        check = dungeon["副本_巨石阵_点击主菜单_Check"]
        self.assertIn("巨石阵", check["recognition"]["param"]["expected"][0])
        self.assertGreaterEqual(check.get("max_hit", 0), 3)

    def test_disconnect_recovery_guards_home_recognition_in_startup_and_return_main(self):
        for nodes in (STARTUP["StartApp"]["next"], COMMON["ReturnMain"]["next"]):
            self.assertIn("[JumpBack]LocalDisconnectRecovery", nodes)
            self.assertLess(
                nodes.index("[JumpBack]LocalDisconnectRecovery"),
                nodes.index("HomeFlagCloseReturnMain"),
            )
        rec = RECOVERY["LocalDisconnectRecovery"]
        self.assertEqual(rec["recognition"]["type"], "OCR")
        self.assertIn("服务器断开连接", rec["recognition"]["param"]["expected"][0])
        self.assertEqual(rec["action"]["param"]["custom_action"], "LocalDisconnectRecovery")

    def test_return_main_includes_story_advance_escape(self):
        nodes = COMMON["ReturnMain"]["next"]
        self.assertIn("[JumpBack]LocalStoryAdvance", nodes)
        self.assertLess(nodes.index("[JumpBack]LocalStoryAdvance"), nodes.index("[JumpBack]CloseX"))
        story = COMMON["LocalStoryAdvance"]
        self.assertEqual(story["recognition"]["type"], "OCR")
        self.assertEqual(story["action"]["param"]["custom_action"], "LocalStoryAdvance")


if __name__ == "__main__":
    unittest.main()
