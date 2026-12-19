"""One entry decision, shared by both accounts. No order is sent here.

Account 1 publishes. Account 2 reads. The file has no account id, key or host.
A signal older than five minutes is stale and must not be acted on.
"""
from datetime import datetime, time, timedelta
import json
import os
from pathlib import Path

MAX_SIGNAL_AGE = timedelta(minutes=5)

from execution.account_env import account2_enabled
from execution.session_combo import (FIX_SYMBOLS, LONDON, LONDON_SYMBOL, NY, asian_range, fix_move,
                                     live_cross, london_fill)


def _floor_m5(at, zone):
    local = at.astimezone(zone).replace(second=0, microsecond=0)
    return local.replace(minute=(local.minute // 5) * 5)


def capture(at, bars):
    """The live cross, or None when this bar is not an entry. Same pure functions as the combo."""
    if not isinstance(at, datetime) or at.tzinfo is None or at.utcoffset() is None:
        return None
    bars = tuple(bars or ())
    ny = at.astimezone(NY)
    if ny.weekday() < 5 and time(2, 0) <= ny.time() < time(5, 0):
        day = ny.date()
        high, low, _window, reason = asian_range(bars, day)
        if reason or high is None:
            return None
        _side, skip = london_fill(bars, day, high, low)
        if skip:
            return _signal("london", day.isoformat(), LONDON_SYMBOL, None, at, NY, high, low, "skip")
        opened = _floor_m5(at, NY)
        live = next((bar for bar in bars if bar.symbol == LONDON_SYMBOL and bar.open_time.astimezone(NY) == opened), None)
        side, live_skip = live_cross(live, high, low)
        if live_skip:
            return _signal("london", day.isoformat(), LONDON_SYMBOL, None, at, NY, high, low, "skip")
        if side not in ("LONG", "SHORT"):
            return None
        return _signal("london", day.isoformat(), LONDON_SYMBOL, side, at, NY, high, low, "enter")
    lon = at.astimezone(LONDON)
    if lon.weekday() < 5 and time(16, 0) <= lon.time() < time(16, 5):
        for symbol in FIX_SYMBOLS:
            outcome = fix_move(bars, symbol, at)
            if outcome == "incomplete":
                return None
            if outcome == "below":
                continue
            if outcome == "closed":
                return None
            side, _move = outcome
            return _signal("fix", lon.date().isoformat(), symbol, side, at, LONDON, None, None, "enter")
    return None


def _signal(kind, day, symbol, side, at, zone, high, low, action):
    opened = _floor_m5(at, zone)
    return {
        "signal_id": f"{kind}-{day}-{opened.isoformat()}",
        "action": action,
        "kind": kind,
        "symbol": symbol,
        "side": side,
        "trigger_at": opened.isoformat(),
        "high": None if high is None else format(high, "f"),
        "low": None if low is None else format(low, "f"),
    }


def publish(path, signal):
    if not isinstance(signal, dict) or not signal.get("signal_id"):
        return False
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    blob = json.dumps(signal, sort_keys=True).encode("utf-8")
    temporary = target.with_suffix(".json.tmp")
    temporary.write_bytes(blob)
    os.replace(temporary, target)
    return True


def load(path):
    try:
        raw = Path(path).read_text(encoding="utf-8")
        parsed = json.loads(raw)
    except (OSError, ValueError):
        return None
    if not isinstance(parsed, dict) or not isinstance(parsed.get("signal_id"), str):
        return None
    if parsed.get("action") not in ("enter", "skip"):
        return None
    return parsed


def signal_fresh(signal, now):
    """False when ``trigger_at`` is missing, naive, in the future, or older than five minutes."""
    if not isinstance(signal, dict) or not isinstance(now, datetime) or now.tzinfo is None:
        return False
    raw = signal.get("trigger_at")
    if not isinstance(raw, str):
        return False
    try:
        opened = datetime.fromisoformat(raw)
    except ValueError:
        return False
    if opened.tzinfo is None or opened.utcoffset() is None:
        return False
    age = (now - opened).total_seconds()
    return 0 <= age <= MAX_SIGNAL_AGE.total_seconds()


def publish_live(env, at, bars, path):
    """Write the decision only while cuenta 2 is enabled. Off does not create the file."""
    if not account2_enabled(env):
        return None
    signal = capture(at, bars)
    if signal is None:
        return None
    publish(path, signal)
    return signal
