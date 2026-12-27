"""Optional fast-mode timing switch; conservative delays remain the default."""
import json
from pathlib import Path

from maa.custom_action import CustomAction


SPEED_SETTINGS = {"fast": False}
_ROOT = Path(__file__).resolve().parent.parent
_PIPELINE_CACHE = {}

# Never alter startup/login/recovery/policy nodes when fast mode is enabled.
_SKIP_PIPELINE_NODES = frozenset({
    "startup",
    "StartApp",
    "LinkStart",
    "Local_SpeedPolicy",
    "LocalCrashRecovery",
    "LocalDisconnectRecovery",
    "LocalTaskFailed",
    "LocalGameMissing",
})


def is_fast():
    return bool(SPEED_SETTINGS["fast"])


def set_fast(enabled):
    SPEED_SETTINGS["fast"] = bool(enabled)


def scale_delay(seconds, *, factor=0.4, minimum=0.12):
    """Shorten routine waits only when fast mode is enabled."""
    if not is_fast() or seconds <= 0:
        return seconds
    return min(seconds, max(minimum, round(seconds * factor, 3)))


def fast_preference_from_config(config, instance_id=None):
    instance_id = instance_id or config.get("lastActiveInstanceId")
    instances = config.get("instances", [])
    instance = next((item for item in instances if item.get("id") == instance_id),
                    instances[0] if len(instances) == 1 else {})
    startup = next((item for item in instance.get("tasks", [])
                    if item.get("taskName") == "启动游戏"), {})
    option = startup.get("optionValues", {}).get("Local_FastMode")
    if not isinstance(option, dict):
        return False
    return option.get("caseName") == "快速模式"


def initialize_speed_preferences(root):
    global _ROOT
    _ROOT = Path(root)
    try:
        config = json.loads((_ROOT / "config/mxu-maa-lostsword.json").read_text(
            encoding="utf-8-sig"))
        set_fast(fast_preference_from_config(config))
    except Exception:
        set_fast(False)


def _pipeline_dir(root=None):
    base = Path(root) if root else _ROOT
    for rel in ("resource/pipeline", "assets/resource/pipeline"):
        candidate = base / rel
        if candidate.is_dir():
            return candidate
    return None


def build_fast_pipeline_overrides(pipeline_dir):
    key = str(pipeline_dir)
    cached = _PIPELINE_CACHE.get(key)
    if cached is not None:
        return cached
    overrides = {}
    for path in sorted(Path(pipeline_dir).glob("*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        for name, node in data.items():
            if (name.startswith("$") or name in _SKIP_PIPELINE_NODES
                    or name.endswith("Policy") or not isinstance(node, dict)):
                continue
            patch = {}
            rate = node.get("rate_limit")
            if rate is None or (isinstance(rate, (int, float)) and 250 < rate < 2000):
                patch["rate_limit"] = 250
            post_delay = node.get("post_delay")
            if isinstance(post_delay, (int, float)) and post_delay > 400:
                patch["post_delay"] = max(350, int(post_delay * 0.35))
            if patch:
                overrides[name] = patch
    _PIPELINE_CACHE[key] = overrides
    return overrides


def apply_fast_pipeline(context, root=None):
    if not is_fast():
        return False
    override_fn = getattr(context, "override_pipeline", None)
    if not callable(override_fn):
        return False
    pdir = _pipeline_dir(root)
    if not pdir:
        return False
    overrides = build_fast_pipeline_overrides(pdir)
    if not overrides:
        return False
    return bool(override_fn(overrides))


class SetSpeedPolicy(CustomAction):
    def run(self, context, argv):
        param = json.loads(argv.custom_action_param or "{}")
        fast = param.get("fast", False)
        if not isinstance(fast, bool):
            return False
        set_fast(fast)
        print(f"[运行速度] 本轮{'快速模式' if fast else '保守模式'}", flush=True)
        return True


ACTIONS = {"LocalSetSpeedPolicy": SetSpeedPolicy()}
