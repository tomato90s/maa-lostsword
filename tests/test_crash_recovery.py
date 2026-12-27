import re
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from agent.crash_recovery import (
    ACTIONS, RECOVERY_SETTINGS, CrashRecovery, DisconnectRecovery, GameMissing,
    TaskFailed, configure_shell_api, game_missing)


class Context:
    def __init__(self, outputs=("LOSTSWORD_MISSING",), shell_ok=True, stopping=False):
        self.outputs = iter(outputs)
        self.starts = []
        self.commands = []
        self.stops = []
        self.tasker = NS(stopping=stopping, controller=NS(
            post_shell=self.shell, post_start_app=self.start),
            post_stop=lambda: self.stops.append(True))
        self.shell_ok = shell_ok

    def shell(self, cmd, timeout):
        self.commands.append((cmd, timeout))
        output = next(self.outputs)
        return NS(wait=lambda: NS(succeeded=self.shell_ok, get=lambda: output))

    def start(self, package):
        self.starts.append(package)
        return NS(wait=lambda: NS(succeeded=True))


class RecoveryTests(unittest.TestCase):
    def test_bundled_shell_api_uses_pointer_width_handles(self):
        from maa.define import MaaControllerHandle, MaaCtrlId
        framework = NS(MaaControllerPostShell=NS(), MaaControllerGetShellOutput=NS())
        with patch('agent.crash_recovery.Library.framework', return_value=framework):
            configure_shell_api()
        self.assertEqual(framework.MaaControllerPostShell.restype, MaaCtrlId)
        self.assertEqual(framework.MaaControllerPostShell.argtypes[0], MaaControllerHandle)

    def test_only_missing_process_matches(self):
        reco = GameMissing()
        self.assertIsNotNone(reco.analyze(Context(), None))
        self.assertIsNone(reco.analyze(Context(("LOSTSWORD_RUNNING",)), None))
        self.assertIsNone(reco.analyze(Context(("unexpected",)), None))
        self.assertIsNone(reco.analyze(Context(shell_ok=False), None))

    def test_stop_never_reads_or_restarts(self):
        context = Context(stopping=True)
        self.assertIsNone(game_missing(context))
        self.assertFalse(CrashRecovery().run(context, None))
        self.assertEqual(context.commands, [])
        self.assertEqual(context.starts, [])

    def test_unknown_adb_state_never_restarts(self):
        context = Context(shell_ok=False)
        self.assertFalse(CrashRecovery().run(context, None))
        self.assertEqual(context.starts, [])

    def test_recovery_waits_for_home(self):
        context = Context()
        recovery = CrashRecovery()
        with patch.object(recovery, "wait_for_home", return_value=True) as wait:
            self.assertTrue(recovery.run(context, None))
        self.assertEqual(len(context.starts), 1)
        wait.assert_called_once_with(context)

    def test_restart_budget_shared_across_tasks(self):
        recovery = CrashRecovery()
        context = Context(("LOSTSWORD_MISSING",) * 3)
        with patch.object(recovery, "wait_for_home", return_value=True):
            self.assertTrue(recovery.run(context, None))
            self.assertTrue(recovery.run(context, None))
            self.assertFalse(recovery.run(context, None))
        self.assertEqual(len(context.starts), 2)

    def test_live_login_timeout_does_not_repeat_launch(self):
        context = Context(("LOSTSWORD_MISSING", "LOSTSWORD_RUNNING"))
        recovery = CrashRecovery()
        with patch.object(recovery, "wait_for_home", return_value=False):
            self.assertFalse(recovery.run(context, None))
        self.assertEqual(len(context.starts), 1)

    def test_recovered_task_is_not_reported_complete(self):
        self.assertFalse(TaskFailed().run(Context(), None))

    def test_startup_error_never_clicks_or_restarts(self):
        # The real bundled OCR turns underscores into spaces on this dialog.
        for text in ("PRESTO_INITIALIZE_FAILED", "PRESTO INITIALIZE FAILED"):
            with self.subTest(text=text):
                context = Context()
                context.tasker.controller.post_screencap = lambda: NS(wait=lambda: NS(succeeded=True))
                context.tasker.controller.cached_image = object()
                context.run_recognition = lambda *args: NS(hit=False)
                def recognize(kind, param, image):
                    self.assertTrue(re.search(param.expected[0], text))
                    return NS(hit=True, filtered_results=[NS(text=text)])
                context.run_recognition_direct = recognize
                with patch('agent.crash_recovery.game_missing', return_value=False):
                    self.assertFalse(CrashRecovery().run(context, None))
                self.assertEqual(context.starts, [])
                self.assertEqual(context.stops, [])

    def test_game_missing_matches_disconnect_dialog_when_process_alive(self):
        reco = GameMissing()
        context = Context(("LOSTSWORD_RUNNING",))
        def recognize(kind, param, image):
            if "服务器断开连接" in param.expected[0]:
                return NS(hit=True, filtered_results=[NS(text="与服务器断开连接。正在尝试重新连接。")])
            return NS(hit=False, filtered_results=[])
        context.run_recognition_direct = recognize
        result = reco.analyze(context, NS(image=object()))
        self.assertIsNotNone(result)
        self.assertEqual(result.detail, {"game_process": "disconnected"})

    def test_game_missing_ignores_disconnect_when_fatal_error_present(self):
        reco = GameMissing()
        context = Context(("LOSTSWORD_RUNNING",))
        def recognize(kind, param, image):
            if "PRESTO" in param.expected[0]:
                return NS(hit=True, filtered_results=[NS(text="服务器维护中")])
            return NS(hit=True, filtered_results=[NS(text="与服务器断开连接。")])
        context.run_recognition_direct = recognize
        self.assertIsNone(reco.analyze(context, NS(image=object())))

    def test_wait_for_home_does_not_false_match_dimmed_lobby_and_clicks_restart(self):
        # First 2 frames show disconnect modal over dimmed lobby (HomeFlag would hit!);
        # after clicking 重新开始 (739, 498), frame 3 clears modal and reaches live lobby.
        frames = ["disconnect", "disconnect", "home"]
        idx = {"i": 0}
        clicks = []
        class Ctrl(NS):
            @property
            def cached_image(self):
                cur = frames[min(idx["i"], len(frames) - 1)]
                idx["i"] += 1
                return cur

        context = Context(("LOSTSWORD_RUNNING",) * 5)
        context.tasker.controller = Ctrl(
            post_shell=context.shell,
            post_start_app=context.start,
            post_screencap=lambda: NS(wait=lambda: NS(succeeded=True)),
            post_click=lambda x, y: (clicks.append((x, y)) or NS(wait=lambda: NS(succeeded=True))),
        )
        # Dimmed lobby matches HomeFlagCloseReturnMain even during disconnect!
        context.run_recognition = lambda name, image: NS(hit=(name == "HomeFlagCloseReturnMain"))
        def recognize(kind, param, image):
            if image == "disconnect":
                if "服务器断开连接" in param.expected[0]:
                    return NS(hit=True, filtered_results=[NS(text="与服务器断开连接。正在尝试重新连接。")])
                if "重新开始" in param.expected[0]:
                    return NS(hit=True, filtered_results=[
                        NS(text="退出", box=(457, 477, 165, 43)),
                        NS(text="重新开始", box=(657, 477, 165, 43)),
                    ])
            return NS(hit=False, filtered_results=[])
        context.run_recognition_direct = recognize

        clock = {"t": 100.0}
        def fake_monotonic():
            return clock["t"]
        def fake_sleep(dt):
            clock["t"] += dt

        recovery = CrashRecovery(disconnect_grace=1.0, disconnect_retry_interval=5.0)
        with patch("agent.crash_recovery.time.monotonic", side_effect=fake_monotonic), \
                patch("agent.crash_recovery.time.sleep", side_effect=fake_sleep):
            self.assertTrue(recovery.wait_for_home(context))
        self.assertEqual(clicks, [(739, 498)])
        self.assertEqual(recovery.disconnect_restart_count, 1)

    def test_disconnect_recovery_auto_recovers_without_clicking_during_grace(self):
        frames = ["disconnect", "clear", "clear"]
        idx = {"i": 0}
        clicks = []
        class Ctrl(NS):
            @property
            def cached_image(self):
                cur = frames[min(idx["i"], len(frames) - 1)]
                idx["i"] += 1
                return cur

        context = Context(("LOSTSWORD_RUNNING",) * 5)
        context.tasker.controller = Ctrl(
            post_shell=context.shell,
            post_start_app=context.start,
            post_screencap=lambda: NS(wait=lambda: NS(succeeded=True)),
            post_click=lambda x, y: (clicks.append((x, y)) or NS(wait=lambda: NS(succeeded=True))),
        )
        def recognize(kind, param, image):
            if image == "disconnect" and "服务器断开连接" in param.expected[0]:
                return NS(hit=True, filtered_results=[NS(text="正在尝试重新连接。")])
            return NS(hit=False, filtered_results=[])
        context.run_recognition_direct = recognize
        clock = {"t": 10.0}
        recovery = CrashRecovery(disconnect_grace=15.0)
        with patch("agent.crash_recovery.time.monotonic", side_effect=lambda: clock["t"]), \
                patch("agent.crash_recovery.time.sleep", side_effect=lambda dt: clock.__setitem__("t", clock["t"] + dt)):
            self.assertTrue(recovery.recover_disconnect(context, require_home=False))
        self.assertEqual(clicks, [])
        self.assertEqual(recovery.disconnect_restart_count, 0)

    def test_disconnect_recovery_respects_budget_and_disabled_setting(self):
        clicks = []
        context = Context(("LOSTSWORD_RUNNING",) * 10)
        context.tasker.controller.post_screencap = lambda: NS(wait=lambda: NS(succeeded=True))
        context.tasker.controller.cached_image = "disconnect"
        context.tasker.controller.post_click = lambda x, y: (
            clicks.append((x, y)) or NS(wait=lambda: NS(succeeded=True)))
        def recognize(kind, param, image):
            if "服务器断开连接" in param.expected[0]:
                return NS(hit=True, filtered_results=[NS(text="与服务器断开连接。")])
            if "重新开始" in param.expected[0]:
                return NS(hit=True, filtered_results=[NS(text="重新开始", box=(657, 477, 165, 43))])
            return NS(hit=False, filtered_results=[])
        context.run_recognition_direct = recognize

        clock = {"t": 0.0}
        recovery = CrashRecovery(
            max_disconnect_restarts=2, disconnect_grace=1.0, disconnect_retry_interval=1.0)
        with patch("agent.crash_recovery.time.monotonic", side_effect=lambda: clock["t"]), \
                patch("agent.crash_recovery.time.sleep", side_effect=lambda dt: clock.__setitem__("t", clock["t"] + dt)):
            self.assertFalse(recovery.recover_disconnect(context, require_home=False))
        self.assertEqual(len(clicks), 2)

        old = RECOVERY_SETTINGS["enabled"]
        try:
            RECOVERY_SETTINGS["enabled"] = False
            self.assertFalse(DisconnectRecovery().run(context, None))
        finally:
            RECOVERY_SETTINGS["enabled"] = old


if __name__ == '__main__':
    unittest.main(verbosity=2)
