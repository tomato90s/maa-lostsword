import json
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from agent import crash_recovery, my_action, speed_mode

STARTUP_TASK = json.loads((ROOT / "assets/resource/tasks/system/startup_task.json").read_text("utf-8"))
STARTUP_PIPE = json.loads((ROOT / "assets/resource/pipeline/startup.json").read_text("utf-8"))


class SpeedModeTests(unittest.TestCase):
    def tearDown(self):
        speed_mode.set_fast(False)

    def test_startup_option_defaults_to_conservative_and_is_disjoint_from_recovery(self):
        task = STARTUP_TASK["task"][0]
        self.assertIn("Local_FastMode", task["option"])
        option = STARTUP_TASK["option"]["Local_FastMode"]
        self.assertEqual(option["default_case"], "保守（默认）")
        cases = {case["name"]: case["pipeline_override"] for case in option["cases"]}
        self.assertEqual(set(cases), {"保守（默认）", "快速模式"})
        recovery_nodes = set(STARTUP_TASK["option"]["Local_AutoRecovery"]["cases"][0]["pipeline_override"])
        for name, override in cases.items():
            self.assertEqual(set(override), {"Local_SpeedPolicy"})
            self.assertTrue(set(override).isdisjoint(recovery_nodes))
            expected = name == "快速模式"
            self.assertIs(override["Local_SpeedPolicy"]["action"]["param"]["custom_action_param"]["fast"], expected)
        self.assertIs(STARTUP_PIPE["Local_SpeedPolicy"]["action"]["param"]["custom_action_param"]["fast"], False)

    def test_scale_delay_is_identity_in_conservative_mode_and_bounded_in_fast_mode(self):
        speed_mode.set_fast(False)
        for value in (0, 0.4, 0.6, 1.0, 2.0):
            self.assertEqual(speed_mode.scale_delay(value), value)
        speed_mode.set_fast(True)
        self.assertEqual(speed_mode.scale_delay(0), 0)
        self.assertEqual(speed_mode.scale_delay(0.4), 0.16)
        self.assertEqual(speed_mode.scale_delay(0.2), 0.12)
        self.assertEqual(speed_mode.scale_delay(1.0), 0.4)
        self.assertEqual(speed_mode.scale_delay(2.0), 0.8)

    def test_config_reader_defaults_false_and_reads_fast_case(self):
        self.assertFalse(speed_mode.fast_preference_from_config({}))
        cfg = {
            "lastActiveInstanceId": "a",
            "instances": [
                {"id": "a", "tasks": [{"taskName": "启动游戏", "optionValues": {
                    "Local_FastMode": {"caseName": "快速模式"}}}]},
                {"id": "b", "tasks": [{"taskName": "启动游戏", "optionValues": {
                    "Local_FastMode": {"caseName": "保守（默认）"}}}]},
            ],
        }
        self.assertTrue(speed_mode.fast_preference_from_config(cfg))
        self.assertFalse(speed_mode.fast_preference_from_config(cfg, "b"))

    def test_set_recovery_policy_reads_speed_policy_and_logs(self):
        overrides = []
        ctx = NS(
            get_node_data=lambda name: {
                "action": {"param": {"custom_action_param": {"fast": True}}}
            } if name == "Local_SpeedPolicy" else {},
            override_pipeline=lambda data: overrides.append(data) or True,
        )
        argv = NS(custom_action_param=json.dumps({"enabled": True}))
        with patch.object(speed_mode, "_ROOT", ROOT):
            self.assertTrue(crash_recovery.SetRecoveryPolicy().run(ctx, argv))
        self.assertTrue(speed_mode.is_fast())
        self.assertEqual(len(overrides), 1)
        self.assertNotIn("StartApp", overrides[0])
        self.assertNotIn("Local_SpeedPolicy", overrides[0])
        self.assertEqual(overrides[0]["Quest_ClaimAll"]["post_delay"], 700)
        self.assertEqual(overrides[0]["Quest_ClaimAll"]["rate_limit"], 250)

    def test_node_override_applies_fast_pipeline_only_when_fast_mode_enabled(self):
        ctx = NS(override_pipeline=Mock(return_value=True))
        argv = NS(custom_action_param=json.dumps({"HomeFlagCloseReturnMain": {"next": ["X"]}}))
        speed_mode.set_fast(False)
        self.assertTrue(my_action.NodeOverride().run(ctx, argv).success)
        self.assertEqual(ctx.override_pipeline.call_count, 1)

        ctx.override_pipeline.reset_mock()
        speed_mode.set_fast(True)
        with patch.object(speed_mode, "_ROOT", ROOT):
            self.assertTrue(my_action.NodeOverride().run(ctx, argv).success)
        self.assertEqual(ctx.override_pipeline.call_count, 2)
        # Task's own routing override runs AFTER fast timing override so routing always wins.
        self.assertEqual(ctx.override_pipeline.call_args_list[1].args[0],
                         {"HomeFlagCloseReturnMain": {"next": ["X"]}})


if __name__ == "__main__":
    unittest.main()
