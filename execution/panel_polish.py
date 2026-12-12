"""Week 3 panel polish. Off unless the value is exactly ``1``.

``AI_FLOOR_PANEL_POLISH`` covers the read-only panel, the chart poll, tick freshness,
the empty-book line, the short commit label, the cuenta 2 resume phrase, path
canonicalization, and the history-backfill throttle.

``AI_FLOOR_UNIFIED_DAY_CLOCK`` aligns «Día del ciclo» with the 17:00 ET rollover.

``env`` is any mapping (``os.environ`` included). A broken mapping stays off.
"""
import os

POLISH_ENV = "AI_FLOOR_PANEL_POLISH"
UNIFIED_DAY_ENV = "AI_FLOOR_UNIFIED_DAY_CLOCK"
TICK_FRESH_SECONDS = 12


def _exact(env, name):
    try:
        raw = (os.environ if env is None else env).get(name)
    except Exception:  # noqa: BLE001 - a broken mapping stays off
        return False
    return raw == "1"


def polish_enabled(env=None):
    """True only when ``AI_FLOOR_PANEL_POLISH`` is exactly ``1``."""
    return _exact(env, POLISH_ENV)


def unified_day_enabled(env=None):
    """True only when ``AI_FLOOR_UNIFIED_DAY_CLOCK`` is exactly ``1``."""
    return _exact(env, UNIFIED_DAY_ENV)
