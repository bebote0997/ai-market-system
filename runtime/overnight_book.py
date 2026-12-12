"""Live book during 17:00–03:00 ET. Off unless ``AI_FLOOR_OVERNIGHT_BOOK_POLL`` is exactly ``\"1\"``."""
from datetime import datetime, time
import os
from zoneinfo import ZoneInfo


FLAG = "AI_FLOOR_OVERNIGHT_BOOK_POLL"
DESK_FLAG = "exness_overnight_book"
NY = ZoneInfo("America/New_York")
_OPEN = time(17, 0)
_CLOSE = time(3, 0)


def enabled(env):
    """True only for the exact string ``\"1\"``. ``env`` is any Mapping, including ``os.environ``."""
    if env is None:
        env = os.environ
    try:
        return env.get(FLAG) == "1"
    except Exception:  # noqa: BLE001 - a broken mapping stays off
        return False


def in_window(at):
    """True from 17:00 ET inclusive until 03:00 ET exclusive. DST-aware. Every calendar day."""
    if not isinstance(at, datetime) or at.tzinfo is None or at.utcoffset() is None:
        return False
    local = at.astimezone(NY).time()
    return local >= _OPEN or local < _CLOSE
