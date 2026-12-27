"""Recover a missing game during a running queue without replaying purchases."""
import ctypes
import json
import time
from pathlib import Path

from maa.custom_action import CustomAction
from maa.custom_recognition import CustomRecognition
from maa.define import MaaBool, MaaControllerHandle, MaaCtrlId, MaaStringBufferHandle
from maa.library import Library
from maa.pipeline import JOCR

from agent import speed_mode


PACKAGE = "com.wemadeconnect.aos.lostdgl"
CHECK_COMMAND = (
    "if pidof " + PACKAGE + " >/dev/null 2>&1; "
    "then echo LOSTSWORD_RUNNING; else echo LOSTSWORD_MISSING; fi"
)
FATAL_ERROR_RE = r"PRESTO.*FAIL|INITIALIZE.*FAIL|服务器维护|正在维护|请更新游戏|版本.*过低"
FATAL_ERROR_ROI = [280, 160, 720, 380]
DISCONNECT_TEXT_RE = r"服务器断开连接|尝试重新连接"
DISCONNECT_TEXT_ROI = [380, 260, 520, 180]
DISCONNECT_RESTART_RE = r"重新开始"
DISCONNECT_RESTART_ROI = [430, 455, 420, 90]
RECOVERY_SETTINGS = {"enabled": True}


def preference_from_config(config, instance_id=None):
    instance_id = instance_id or config.get("lastActiveInstanceId")
    instances = config.get("instances", [])
    instance = next((item for item in instances if item.get("id") == instance_id),
                    instances[0] if len(instances) == 1 else {})
    startup = next((item for item in instance.get("tasks", [])
                    if item.get("taskName") == "启动游戏"), {})
    option = startup.get("optionValues", {}).get("Local_AutoRecovery")
    if option is None:
        return True
    return option.get("caseName") == "开启"


def initialize_preferences(root):
    speed_mode.initialize_speed_preferences(root)
    try:
        config = json.loads((Path(root) / "config/mxu-maa-lostsword.json").read_text(
            encoding="utf-8-sig"))
        RECOVERY_SETTINGS["enabled"] = preference_from_config(config)
    except Exception as exc:
        RECOVERY_SETTINGS["enabled"] = False
        print(f"[自动拉起] 无法读取设置，已关闭: {exc}", flush=True)


class SetRecoveryPolicy(CustomAction):
    def run(self, context, argv):
        param = json.loads(argv.custom_action_param or "{}")
        enabled = param.get("enabled", True)
        if not isinstance(enabled, bool):
            return False
        RECOVERY_SETTINGS["enabled"] = enabled
        ACTIONS["LocalCrashRecovery"].restart_count = 0
        ACTIONS["LocalCrashRecovery"].disconnect_restart_count = 0
        print(f"[自动拉起] 本轮{'开启' if enabled else '关闭'}", flush=True)
        get_node = getattr(context, "get_node_data", None)
        if callable(get_node):
            node = get_node("Local_SpeedPolicy") or {}
            action = node.get("action", {}) if isinstance(node, dict) else {}
            sparam = (action.get("param") or {}).get("custom_action_param") if isinstance(action, dict) else None
            if isinstance(sparam, str):
                sparam = json.loads(sparam or "{}")
            if isinstance(sparam, dict) and isinstance(sparam.get("fast"), bool):
                speed_mode.set_fast(sparam["fast"])
        print(f"[运行速度] 本轮{'快速模式' if speed_mode.is_fast() else '保守模式'}", flush=True)
        if speed_mode.is_fast():
            speed_mode.apply_fast_pipeline(context)
        return True


def configure_shell_api():
    # Bundled maafw 5.10.5 exposes post_shell but omits its ctypes signatures.
    # Without these, a 64-bit controller handle is truncated before the call.
    # Signatures match v5.10.5 include/MaaFramework/Instance/MaaController.h.
    framework = Library.framework()
    framework.MaaControllerPostShell.restype = MaaCtrlId
    framework.MaaControllerPostShell.argtypes = [
        MaaControllerHandle, ctypes.c_char_p, ctypes.c_int64]
    framework.MaaControllerGetShellOutput.restype = MaaBool
    framework.MaaControllerGetShellOutput.argtypes = [
        MaaControllerHandle, MaaStringBufferHandle]


def game_missing(context):
    """None means ADB state is unknown; an unknown state must not start apps."""
    if context.tasker.stopping:
        return None
    try:
        job = context.tasker.controller.post_shell(CHECK_COMMAND, timeout=3000).wait()
        if not job.succeeded:
            return None
        output = job.get().strip()
        if output == "LOSTSWORD_MISSING":
            return True
        if output == "LOSTSWORD_RUNNING":
            return False
    except Exception as exc:
        print(f"[闪退恢复] 无法确认游戏进程: {exc}", flush=True)
    return None


def _box_center(box):
    if hasattr(box, "x"):
        return int(box.x + box.w // 2), int(box.y + box.h // 2)
    x, y, w, h = box
    return int(x + w // 2), int(y + h // 2)


def check_fatal_error(context, image):
    if image is None or not callable(getattr(context, "run_recognition_direct", None)):
        return
    error = context.run_recognition_direct("OCR", JOCR(
        expected=[FATAL_ERROR_RE], roi=FATAL_ERROR_ROI), image)
    if error and error.hit:
        message = " / ".join(row.text for row in error.filtered_results)
        raise RuntimeError(f"游戏启动报错 {message}，请处理后重新开始任务")


def has_disconnect_dialog(context, image):
    if image is None or not callable(getattr(context, "run_recognition_direct", None)):
        return False
    match = context.run_recognition_direct("OCR", JOCR(
        expected=[DISCONNECT_TEXT_RE], roi=DISCONNECT_TEXT_ROI), image)
    return bool(match and match.hit)


def find_disconnect_restart_button(context, image):
    if image is None or not callable(getattr(context, "run_recognition_direct", None)):
        return None
    match = context.run_recognition_direct("OCR", JOCR(
        expected=[DISCONNECT_RESTART_RE], roi=DISCONNECT_RESTART_ROI), image)
    if not match or not match.hit:
        return None
    rows = getattr(match, "filtered_results", None) or []
    for row in rows:
        text = getattr(row, "text", "") or ""
        if "重新开始" in text and "退出" not in text and getattr(row, "box", None) is not None:
            return _box_center(row.box)
    box = getattr(match, "box", None)
    if box is not None and not rows:
        return _box_center(box)
    return None


class GameMissing(CustomRecognition):
    def analyze(self, context, argv):
        if not RECOVERY_SETTINGS["enabled"]:
            return None
        missing = game_missing(context)
        if missing is True:
            return CustomRecognition.AnalyzeResult(
                box=(0, 0, 1, 1), detail={"game_process": "missing"})
        if missing is False:
            image = getattr(argv, "image", None)
            if image is not None:
                try:
                    check_fatal_error(context, image)
                except RuntimeError:
                    return None
                if has_disconnect_dialog(context, image):
                    return CustomRecognition.AnalyzeResult(
                        box=(0, 0, 1, 1), detail={"game_process": "disconnected"})
        return None


class CrashRecovery(CustomAction):
    # One Agent is started for a queue. Share the budget across all its tasks,
    # so a repeatedly crashing client cannot restart once for every queued task.
    def __init__(self, max_restarts=2, login_timeout=180,
                 max_disconnect_restarts=3, disconnect_grace=15,
                 disconnect_retry_interval=20):
        super().__init__()
        self.max_restarts = max_restarts
        self.login_timeout = login_timeout
        self.max_disconnect_restarts = max_disconnect_restarts
        self.disconnect_grace = disconnect_grace
        self.disconnect_retry_interval = disconnect_retry_interval
        self.restart_count = 0
        self.disconnect_restart_count = 0

    def _sleep_interruptible(self, context, seconds):
        steps = max(1, int(round(seconds / 0.2)))
        for _ in range(steps):
            if context.tasker.stopping:
                return False
            time.sleep(0.2)
        return True

    def _click_disconnect_restart(self, context, image):
        center = find_disconnect_restart_button(context, image)
        if center is None:
            return "no_button"
        if self.disconnect_restart_count >= self.max_disconnect_restarts:
            print(f"[断线恢复] 本轮已达断线重连上限 {self.max_disconnect_restarts}，停止重试",
                  flush=True)
            return "exhausted"
        if context.tasker.stopping:
            return "stopped"
        self.disconnect_restart_count += 1
        print(f"[断线恢复] 自动重连未恢复，点击重新开始 "
              f"({self.disconnect_restart_count}/{self.max_disconnect_restarts})", flush=True)
        if not context.tasker.controller.post_click(center[0], center[1]).wait().succeeded:
            return "failed"
        return "clicked"

    def run(self, context, argv):
        if not RECOVERY_SETTINGS["enabled"]:
            return False
        try:
            success = self.recover(context)
        except Exception as exc:
            print(f"[闪退恢复] 恢复失败，停止当前任务: {exc}", flush=True)
            success = False
        return success

    def recover_disconnect(self, context, *, require_home=False):
        if not RECOVERY_SETTINGS["enabled"] or context.tasker.stopping:
            return False
        deadline = time.monotonic() + self.login_timeout
        disconnect_seen_at = None
        last_click_at = None
        clicked_restart = False
        clear_streak = 0
        while time.monotonic() < deadline:
            if context.tasker.stopping:
                return False
            controller = context.tasker.controller
            if not controller.post_screencap().wait().succeeded:
                return False
            image = controller.cached_image
            check_fatal_error(context, image)
            if has_disconnect_dialog(context, image):
                clear_streak = 0
                now = time.monotonic()
                if disconnect_seen_at is None:
                    disconnect_seen_at = now
                    print(f"[断线恢复] 检测到服务器断线弹窗，先等待 "
                          f"{int(self.disconnect_grace)} 秒自动重连", flush=True)
                ready = (
                    (now - disconnect_seen_at >= self.disconnect_grace)
                    if last_click_at is None
                    else (now - last_click_at >= self.disconnect_retry_interval)
                )
                if ready:
                    outcome = self._click_disconnect_restart(context, image)
                    if outcome in ("exhausted", "stopped", "failed"):
                        return False
                    if outcome == "clicked":
                        clicked_restart = True
                        last_click_at = time.monotonic()
                        disconnect_seen_at = last_click_at
                        if not self._sleep_interruptible(context, 2.0):
                            return False
                        continue
            else:
                clear_streak += 1
                if clicked_restart or require_home:
                    return self.wait_for_home(context)
                if clear_streak >= 2:
                    print("[断线恢复] 断线弹窗已自动恢复，继续当前流程", flush=True)
                    return True
            if not self._sleep_interruptible(context, 1.0):
                return False
        return False

    def recover(self, context):
        if context.tasker.stopping:
            return False
        # Recheck immediately before starting; the user may have reopened it.
        missing = game_missing(context)
        if missing is None:
            return False
        if missing is False:
            return self.wait_for_home(context)
        while self.restart_count < self.max_restarts:
            if context.tasker.stopping:
                return False
            self.restart_count += 1
            print(f"[闪退恢复] 游戏进程已退出，自动拉起 "
                  f"({self.restart_count}/{self.max_restarts})", flush=True)
            if not context.tasker.controller.post_start_app(PACKAGE).wait().succeeded:
                continue
            if self.wait_for_home(context):
                print("[闪退恢复] 已回到大厅；中断项保留失败状态，继续后续队列", flush=True)
                return True
            if context.tasker.stopping:
                return False
            # A live client stuck at login is not another crash. Do not relaunch
            # it repeatedly or click through network/account/payment prompts.
            if game_missing(context) is not True:
                print("[闪退恢复] 游戏已启动但未到大厅，当前任务结束，请检查登录画面", flush=True)
                return False
        print(f"[闪退恢复] 本轮已到自动拉起上限 {self.max_restarts}，停止重试", flush=True)
        return False

    def wait_for_home(self, context):
        deadline = time.monotonic() + self.login_timeout
        next_process_check = time.monotonic() + 8
        # These are the existing startup/login and close-reward actions only.
        # run_action deliberately ignores their business-task next lists.
        safe_nodes = (
            "LinkStart", "Startup_CloseMaidPopup", "CardReward", "CloseX",
            "Startup_CloseTopRight", "Global_ItemObtained",
            "全局-关闭宝藏探索弹框", "全局-关闭菜单",
        )
        last_click = {}
        disconnect_seen_at = None
        last_disconnect_click = None
        saw_disconnect = False
        while time.monotonic() < deadline:
            if context.tasker.stopping:
                return False
            controller = context.tasker.controller
            if not controller.post_screencap().wait().succeeded:
                return False
            image = controller.cached_image
            check_fatal_error(context, image)
            if has_disconnect_dialog(context, image):
                saw_disconnect = True
                now = time.monotonic()
                if disconnect_seen_at is None:
                    disconnect_seen_at = now
                    print(f"[断线恢复] 检测到服务器断线弹窗，先等待 "
                          f"{int(self.disconnect_grace)} 秒自动重连", flush=True)
                ready = (
                    (now - disconnect_seen_at >= self.disconnect_grace)
                    if last_disconnect_click is None
                    else (now - last_disconnect_click >= self.disconnect_retry_interval)
                )
                if ready:
                    outcome = self._click_disconnect_restart(context, image)
                    if outcome in ("exhausted", "stopped", "failed"):
                        return False
                    if outcome == "clicked":
                        last_disconnect_click = time.monotonic()
                        disconnect_seen_at = last_disconnect_click
                        if not self._sleep_interruptible(context, 2.0):
                            return False
                        continue
                if not self._sleep_interruptible(context, 1.0):
                    return False
                continue
            disconnect_seen_at = None
            home = context.run_recognition("HomeFlagCloseReturnMain", image)
            if home and home.hit:
                if saw_disconnect:
                    print("[断线恢复] 已恢复连接并回到大厅", flush=True)
                return True
            now = time.monotonic()
            if now >= next_process_check:
                missing = game_missing(context)
                if missing is not False:
                    return False
                next_process_check = now + 5
            for name in safe_nodes:
                if context.tasker.stopping:
                    return False
                if now - last_click.get(name, -10) < 3:
                    continue
                match = context.run_recognition(name, image)
                if match and match.hit:
                    if context.tasker.stopping:
                        return False
                    result = context.run_action(name, match.box)
                    if not result or not result.success:
                        return False
                    last_click[name] = time.monotonic()
                    break
            # Small waits keep manual Stop responsive while the client loads.
            if not self._sleep_interruptible(context, 1.0):
                return False
        return False


class DisconnectRecovery(CustomAction):
    def run(self, context, argv):
        if not RECOVERY_SETTINGS["enabled"]:
            print("[断线恢复] 自动恢复已关闭，停止当前任务", flush=True)
            return False
        try:
            return ACTIONS["LocalCrashRecovery"].recover_disconnect(
                context, require_home=False)
        except Exception as exc:
            print(f"[断线恢复] 恢复失败，停止当前任务: {exc}", flush=True)
            return False


class TaskFailed(CustomAction):
    def run(self, context, argv):
        # An interrupted task was not completed. Never report recovery as a
        # successful purchase/battle or silently replay its entry point.
        return False


RECOGNITIONS = {"LocalGameMissing": GameMissing()}
ACTIONS = {"LocalCrashRecovery": CrashRecovery(),
           "LocalDisconnectRecovery": DisconnectRecovery(),
           "LocalTaskFailed": TaskFailed(),
           "LocalSetRecoveryPolicy": SetRecoveryPolicy()}
