"""Cuenta 2 env names and the off switch. Values stay in the process environment.

The flag is off unless ``AI_FLOOR_ACCOUNT_2_ENABLED`` is exactly ``1`` (entries and exits)
or ``exits`` (exits and manual closes only). Account 1 keeps the unsuffixed names.
"""
from pathlib import Path


FLAG = "AI_FLOOR_ACCOUNT_2_ENABLED"
ROLE = "AI_FLOOR_ACCOUNT_ROLE"
MODE = "AI_FLOOR_ACCOUNT_2_MODE"
FLATTEN = "AI_FLOOR_ACCOUNT_2_FLATTEN_ON_STOP"
SIGNAL = "AI_FLOOR_COMBO_SIGNAL_PATH"
ON = ("1", "exits")
STRIP = (
    "EXN_API_KEY", "EXN_PRIVATE_KEY", "EXN_ACCOUNT_ID", "EXN_DISCOVERY_BASE_URL",
    "AI_FLOOR_EXNESS_STATE_DB_PATH", "AI_FLOOR_EXNESS_RESUME", "AI_FLOOR_LAUNCH_RESET_TOKEN",
    FLAG,
)
MAPPED = (
    ("EXN_API_KEY", "EXN_API_KEY_2"),
    ("EXN_PRIVATE_KEY", "EXN_PRIVATE_KEY_2"),
    ("EXN_ACCOUNT_ID", "EXN_ACCOUNT_ID_2"),
    ("EXN_DISCOVERY_BASE_URL", "EXN_DISCOVERY_BASE_URL_2"),
    ("AI_FLOOR_EXNESS_REAL_EXECUTION", "AI_FLOOR_EXNESS_REAL_EXECUTION_2"),
    ("AI_FLOOR_EXNESS_REAL_CONFIRM", "AI_FLOOR_EXNESS_REAL_CONFIRM_2"),
    ("AI_FLOOR_EXNESS_STATE_DB_PATH", "AI_FLOOR_EXNESS_STATE_DB_PATH_2"),
    ("AI_FLOOR_EXNESS_DAILY_LOSS_USD", "AI_FLOOR_EXNESS_DAILY_LOSS_USD_2"),
    ("AI_FLOOR_EXNESS_MAX_DRAWDOWN_USD", "AI_FLOOR_EXNESS_MAX_DRAWDOWN_USD_2"),
    ("AI_FLOOR_EXNESS_RISK_CAP", "AI_FLOOR_EXNESS_RISK_CAP_2"),
    ("AI_FLOOR_EXNESS_START_BALANCE", "AI_FLOOR_EXNESS_START_BALANCE_2"),
    ("AI_FLOOR_EXNESS_COMMISSION_PER_LOT_SIDE", "AI_FLOOR_EXNESS_COMMISSION_PER_LOT_SIDE_2"),
    ("AI_FLOOR_EXNESS_MIN_INTERVAL_MS", "AI_FLOOR_EXNESS_MIN_INTERVAL_MS_2"),
    ("AI_FLOOR_EXNESS_QUOTE_STALE_SECONDS", "AI_FLOOR_EXNESS_QUOTE_STALE_SECONDS_2"),
    ("AI_FLOOR_EXNESS_M5_FEED", "AI_FLOOR_EXNESS_M5_FEED_2"),
    ("AI_FLOOR_EXNESS_RESUME", "AI_FLOOR_EXNESS_RESUME_2"),
    ("AI_FLOOR_CHART_CACHE", "AI_FLOOR_CHART_CACHE_2"),
    ("AI_FLOOR_LAUNCH_RESET_TOKEN", "AI_FLOOR_LAUNCH_RESET_TOKEN_2"),
)
REQUIRED = (
    "EXN_API_KEY_2", "EXN_PRIVATE_KEY_2", "EXN_ACCOUNT_ID_2", "EXN_DISCOVERY_BASE_URL_2",
    "AI_FLOOR_EXNESS_STATE_DB_PATH_2", "AI_FLOOR_SESSION_COMBO_2",
)


def _text(env, name):
    try:
        raw = env.get(name)
    except Exception:  # noqa: BLE001 - a broken mapping is off
        return ""
    return raw.strip() if isinstance(raw, str) else ""


def _exact(env, name):
    """The raw string. Spaces are not ``1`` and not ``exits``."""
    try:
        raw = env.get(name)
    except Exception:  # noqa: BLE001 - a broken mapping is off
        return None
    return raw if isinstance(raw, str) else None


def account2_mode(env):
    """``full``, ``exits`` or ``off``. Anything other than the two exact values is off."""
    value = _exact(env, FLAG)
    if value == "1":
        return "full"
    if value == "exits":
        return "exits"
    return "off"


def account2_enabled(env):
    return account2_mode(env) != "off"


def flatten_disabled(env):
    """Exact ``0`` never flattens, even when the operator asked for a stop."""
    return _text(env, FLATTEN) == "0"


def _canonical(env, raw):
    """Absolute path with symlinks resolved. The flag off returns the text unchanged."""
    if not raw:
        return raw
    from execution.panel_polish import polish_enabled
    if not polish_enabled(env):
        return raw
    try:
        return str(Path(raw).expanduser().resolve())
    except (OSError, RuntimeError, ValueError):
        return raw


def signal_path(env):
    raw = _text(env, SIGNAL)
    if raw:
        return _canonical(env, raw)
    state = _text(env, "AI_FLOOR_EXNESS_STATE_DB_PATH") or "data/runtime/exness_state.db"
    return _canonical(env, str(Path(state).with_name("combo_signal.json")))


def account2_state_path(env):
    """The cuenta 2 file.

    The child remaps that file onto ``AI_FLOOR_EXNESS_STATE_DB_PATH`` and drops the
    ``_2`` name, so the role is what selects it. The parent keeps both names and
    this returns ``_2`` only when it differs from the cuenta 1 file.
    """
    if _text(env, ROLE) == "cuenta2":
        path = _canonical(env, _text(env, "AI_FLOOR_EXNESS_STATE_DB_PATH"))
        return path or None
    path = _canonical(env, _text(env, "AI_FLOOR_EXNESS_STATE_DB_PATH_2"))
    other = _canonical(env, _text(env, "AI_FLOOR_EXNESS_STATE_DB_PATH"))
    if not path or path == other:
        return None
    return path


def child_environ(base):
    """Env for the cuenta 2 process. None when the flag is off or a required name is empty.

    Account 1's four ``EXN_*`` values are removed. The ``_2`` values are copied onto the
    unsuffixed names the existing client already reads. Nothing here is logged.
    """
    if not account2_enabled(base):
        return None
    for name in REQUIRED:
        if not _text(base, name):
            return None
    if _exact(base, "AI_FLOOR_SESSION_COMBO_2") != "1":
        return None
    state = account2_state_path(base)
    if state is None:
        return None
    out = {key: value for key, value in dict(base).items() if key not in STRIP}
    for dest, src in MAPPED:
        raw = _text(base, src)
        if raw:
            out[dest] = raw
        else:
            out.pop(dest, None)
    # A copied parent value must not survive under the unsuffixed name.
    for dest, src in MAPPED:
        parent = _text(base, dest)
        if parent and out.get(dest) == parent and _text(base, src) != parent:
            out.pop(dest, None)
    out["AI_FLOOR_BROKER"] = "exness"
    out["AI_FLOOR_SESSION_COMBO"] = "1"
    out[ROLE] = "cuenta2"
    out[MODE] = "exits" if account2_mode(base) == "exits" else "full"
    out[SIGNAL] = signal_path(base)
    out["AI_FLOOR_EXNESS_STATE_DB_PATH"] = state
    # The child has one state file. Leaving the _2 name equal to it made
    # account2_state_path refuse every close, flatten and signal mark.
    out.pop("AI_FLOOR_EXNESS_STATE_DB_PATH_2", None)
    out.pop("AI_FLOOR_DB_PATH", None)
    # Empty ``_2`` keeps cuenta 1's cap. Both empty use the currency default in code.
    if not _text(out, "AI_FLOOR_EXNESS_RISK_CAP"):
        parent_cap = _text(base, "AI_FLOOR_EXNESS_RISK_CAP")
        if parent_cap:
            out["AI_FLOOR_EXNESS_RISK_CAP"] = parent_cap
    leaked = _text(base, "EXN_API_KEY")
    if leaked and leaked in out.values():
        return None
    return out
