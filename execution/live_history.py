"""Live deal reconciliation. Exness history is read with GET only.

This path does not read ``exness_closed_deals`` and does not run the backfill.
A failed read leaves the last published deals in place and does not raise.
The account id is used only to build the request path and is never logged.
"""
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import json
import logging
import time
from threading import Lock

from execution.combo_history import (
    HISTORY_START, LONDON_SYMBOL, NY, _deal_side, _deal_time, _dec, cache_deals_from,
    fetch_deals_result, history_client, profit_amount,
)
from execution.exness_client import safe_detail


LOG = logging.getLogger("ai_floor.session_combo")
ORIGIN = "manual/huérfana"
LIVE_DEALS_FLAG = "exness_live_deals"
LIVE_HISTORY_ENV = "AI_FLOOR_LIVE_HISTORY"
TTL_SECONDS = 60.0
# A cent or two of rounding is not a broken balance. Larger than this is a real gap.
TOLERANCE = Decimal("0.05")
_CASH_TYPES = frozenset({
    "balance", "transfer", "deposit", "withdrawal", "credit", "cash",
    "correction", "inout", "in", "out",
})
_FEE_TYPES = frozenset({"commission", "swap"})
_PUBLIC = ("id", "type", "position_id", "price", "profit", "instrument",
           "direction", "volume", "create_time", "event_time", "open_time")
_LOCK = Lock()
_CACHE = {"mono": None, "deals": None, "error": None}


def live_history_enabled(env):
    """Exactly ``AI_FLOOR_LIVE_HISTORY=1``. Unset is off: no read and no write."""
    if env is None:
        return False
    try:
        return env.get(LIVE_HISTORY_ENV) == "1"
    except Exception:  # noqa: BLE001 - a bad env mapping is off
        return False


def reset_live_history_cache():
    """Test hook. Drops the in-process TTL so the next call reads again."""
    with _LOCK:
        _CACHE["mono"] = None
        _CACHE["deals"] = None
        _CACHE["error"] = None


def _log(status, **detail):
    parts = " ".join(f"{key}={value}" for key, value in detail.items() if value is not None)
    LOG.info("component=session_combo event=LIVE_HISTORY status=%s%s%s",
             status, " " if parts else "", parts)


def _aware(value):
    from execution.combo_history import _aware as parse
    return parse(value)


def group_deals(deals):
    """``(trades_by_position, cash, other)``. A missing ``position_id`` is not a trade group."""
    grouped, cash, other = {}, [], []
    for deal in deals or ():
        if not isinstance(deal, dict):
            other.append(deal)
            continue
        ticket = str(deal.get("position_id") or "").strip()
        kind = str(deal.get("type") or "").strip().lower()
        if ticket:
            grouped.setdefault(ticket, []).append(deal)
            continue
        if kind in _CASH_TYPES:
            cash.append(deal)
            continue
        other.append(deal)
    return grouped, cash, other


def _close_pnl(items):
    closes = [item for item in items if isinstance(item, dict) and item.get("type") == "close"]
    if not closes:
        return None
    amounts = []
    for deal in closes:
        amount = profit_amount(deal.get("profit"))
        if amount is None:
            return None
        amounts.append(amount)
    return sum(amounts, Decimal(0))


def confirmed_transfers(deals):
    """Sum of cash deals with a readable amount.

    ``Decimal(0)`` when there is no cash deal. ``None`` when a cash deal has no amount,
    so the balance check is not claimed from a partial sum.
    """
    _grouped, cash, _other = group_deals(deals)
    total = Decimal(0)
    for deal in cash:
        amount = profit_amount(deal.get("profit"))
        if amount is None:
            return None
        total += amount
    return total


def unshown_closed_pnl(deals, shown):
    """Realized P/L of closed positions whose ticket is not already in ``shown``.

    Includes closes before the Historial table. Tickets already counted are left out.
    """
    taken = {str(item) for item in shown or () if item}
    grouped, _cash, _other = group_deals(deals)
    total = Decimal(0)
    for ticket, items in grouped.items():
        if not ticket or ticket in taken:
            continue
        pnl = _close_pnl(items)
        if pnl is None:
            continue
        total += pnl
    return total


def combo_tickets(flags):
    """Position ids already stored on a ``combo_lon_`` or ``combo_fix_`` flag."""
    found = set()
    if not isinstance(flags, dict):
        return found
    for key, raw in flags.items():
        if not isinstance(key, str) or not key.startswith(("combo_lon_", "combo_fix_")):
            continue
        if not isinstance(raw, str):
            continue
        try:
            state = json.loads(raw)
        except (TypeError, ValueError):
            continue
        if not isinstance(state, dict):
            continue
        ticket = str(state.get("position_id") or "").strip()
        if ticket:
            found.add(ticket)
    return found


def _symbol(deal):
    text = str((deal or {}).get("instrument") or "").strip().upper()
    if len(text) == 6 and text.isalpha():
        return text
    return None


def orphan_legs(deals, taken, now, open_ids=()):
    """Closed trades whose ticket is not already represented. One ticket, one row.

    A ticket still open on the book is not a closed trade, even after a partial close.
    The origin is always ``manual/huérfana``. No ticket is special-cased.
    """
    if not isinstance(now, datetime) or now.tzinfo is None:
        return []
    skip = {str(item) for item in taken or () if item}
    skip.update(str(item) for item in open_ids or () if item)
    grouped, _cash, _other = group_deals(deals)
    rows = []
    for ticket, items in grouped.items():
        if not ticket or ticket in skip:
            continue
        opens = [item for item in items if item.get("type") == "open"]
        closes = [item for item in items if item.get("type") == "close"]
        if not closes:
            continue
        closes.sort(key=lambda item: _deal_time(item) or datetime.min.replace(tzinfo=timezone.utc))
        closed = _deal_time(closes[-1])
        if closed is None or closed > now:
            continue
        day = closed.astimezone(NY).date()
        if day < HISTORY_START:
            continue
        sample = opens[0] if opens else closes[-1]
        symbol = _symbol(sample)
        if symbol is None:
            continue
        pnl = _close_pnl(items)
        opened = _deal_time(opens[0]) if opens else None
        rows.append({
            "key": "deal_" + ticket,
            "kind": "london" if symbol == LONDON_SYMBOL else "fix",
            "day": day, "status": "done", "symbol": symbol,
            "_side": _deal_side(opens[0].get("direction")) if opens else None,
            "position_id": ticket,
            "volume": _dec(opens[0].get("volume")) if opens else None,
            "opened_at": opened, "exit_at": closed, "exited": True,
            "entry": _dec(opens[0].get("price")) if opens else None,
            "exit_price": _dec(closes[-1].get("price")),
            "exit_reason": ORIGIN, "origin": ORIGIN, "pnl": pnl,
        })
    return rows


def _public(deal):
    if not isinstance(deal, dict):
        return None
    out = {}
    for key in _PUBLIC:
        value = deal.get(key)
        if value in (None, ""):
            continue
        if isinstance(value, Decimal):
            value = format(value, "f")
        out[key] = value
    return out or None


def _window(store, now):
    start = cache_deals_from()
    raw = None
    try:
        raw = store.get_flag("exness_launch_start") if store is not None else None
    except Exception:  # noqa: BLE001 - a missing launch stamp does not block the read
        raw = None
    stamp = _aware(raw)
    if stamp is not None and stamp < start:
        start = stamp
    return start, now + timedelta(hours=1)


def _deal_rows(deals):
    return [row for row in (_public(deal) for deal in deals or ()) if row]


def _deals_text(rows):
    return json.dumps(rows, sort_keys=True)


def _same_deals(stored, rows):
    """True when the published deals match ``rows``. The ``at`` stamp is ignored."""
    if not isinstance(stored, str) or not stored.strip():
        return False
    try:
        parsed = json.loads(stored)
    except (TypeError, ValueError):
        return False
    old = parsed.get("deals") if isinstance(parsed, dict) else parsed
    if not isinstance(old, list):
        return False
    return _deals_text(old) == _deals_text(rows)


def _publish(store, deals, now):
    """Write the snapshot only when the deals changed. Returns True on a write."""
    if store is None or not callable(getattr(store, "set_flag", None)):
        return False
    rows = _deal_rows(deals)
    previous = None
    try:
        previous = store.get_flag(LIVE_DEALS_FLAG) if callable(getattr(store, "get_flag", None)) else None
    except Exception:  # noqa: BLE001 - a failed read still allows one write of this snapshot
        previous = None
    if _same_deals(previous, rows):
        return False
    payload = {"at": now.astimezone(timezone.utc).isoformat(), "deals": rows}
    store.set_flag(LIVE_DEALS_FLAG, json.dumps(payload, sort_keys=True))
    return True


def window_amounts(deals, start):
    """Closed P/L, confirmed transfers and commission/swap strictly after ``start``.

    ``None`` when a cash or fee deal in that window has no readable amount.
    Deals before the cycle start are not part of the balance change since then.
    """
    if start is None:
        return None
    closed = transfers = fees = Decimal(0)
    grouped = {}
    for deal in deals or ():
        if not isinstance(deal, dict):
            continue
        stamp = _deal_time(deal)
        if stamp is None or stamp < start:
            continue
        kind = str(deal.get("type") or "").strip().lower()
        ticket = str(deal.get("position_id") or "").strip()
        if kind in _FEE_TYPES and not ticket:
            amount = profit_amount(deal.get("profit"))
            if amount is None:
                return None
            fees += amount
            continue
        if ticket:
            grouped.setdefault(ticket, []).append(deal)
            continue
        if kind in _CASH_TYPES:
            amount = profit_amount(deal.get("profit"))
            if amount is None:
                return None
            transfers += amount
    for items in grouped.values():
        pnl = _close_pnl(items)
        if pnl is None:
            continue
        closed += pnl
    return closed, transfers, fees


def published_deals(flags):
    """Deals the session published after a live GET. ``None`` when that read is absent."""
    if not isinstance(flags, dict):
        return None
    raw = flags.get(LIVE_DEALS_FLAG)
    if not isinstance(raw, str) or not raw.strip():
        return None
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError):
        return None
    if isinstance(parsed, list):
        return parsed
    if isinstance(parsed, dict) and isinstance(parsed.get("deals"), list):
        return parsed["deals"]
    return None


def _cached(mono, ttl):
    with _LOCK:
        seen = _CACHE["mono"]
        if seen is None or not 0 <= mono - seen < ttl:
            return None
        return {"fetched": False, "deals": _CACHE["deals"], "error": _CACHE["error"], "cached": True}


def _keep_previous(clock_mono, error):
    """Remember the failure and leave the last good deals in memory."""
    with _LOCK:
        _CACHE["mono"] = clock_mono
        previous = _CACHE["deals"]
        _CACHE["error"] = error
    return previous


def refresh_live_history(broker, *, now=None, get_json=None, mono=None, ttl=TTL_SECONDS, force=False):
    """One deals GET per ``ttl`` seconds when the flag is on. Never raises.

    Does not read the backfill cache. An incomplete or failed read does not replace
    the last good published snapshot. An unchanged deal list is not written again.
    """
    result = {"fetched": False, "deals": None, "error": None, "cached": False, "complete": False, "wrote": False}
    if not live_history_enabled(getattr(broker, "_env", None)):
        return result
    try:
        clock_mono = time.monotonic() if mono is None else float(mono)
    except (TypeError, ValueError):
        clock_mono = time.monotonic()
    try:
        if not isinstance(now, datetime) or now.tzinfo is None:
            clock = getattr(broker, "_clock", None)
            now = clock() if callable(clock) else datetime.now(timezone.utc)
        if not isinstance(now, datetime) or now.tzinfo is None:
            now = datetime.now(timezone.utc)
        if not force:
            cached = _cached(clock_mono, ttl)
            if cached is not None:
                return cached
        client = history_client(broker)
        if client is None:
            return result
        store = getattr(broker, "flag_store", None)
        start, end = _window(store, now)
        deals, complete = fetch_deals_result(
            client, start, end, get_json=get_json, keep_unpositioned=True, log=True, now=now)
    except Exception as exc:  # noqa: BLE001 - the session and the panel keep running
        LOG.warning("component=session_combo event=LIVE_HISTORY status=failed reason=read_failed "
                    "error_type=%s detail=%s", type(exc).__name__, safe_detail(exc))
        previous = _keep_previous(clock_mono, type(exc).__name__)
        return {"fetched": False, "deals": previous, "error": type(exc).__name__,
                "cached": False, "complete": False, "wrote": False}
    if not complete:
        previous = _keep_previous(clock_mono, "incomplete")
        return {"fetched": False, "deals": previous, "error": "incomplete",
                "cached": False, "complete": False, "wrote": False}
    wrote = False
    try:
        wrote = _publish(store, deals, now)
    except Exception as exc:  # noqa: BLE001 - the read succeeded; the previous snapshot stays
        LOG.warning("component=session_combo event=LIVE_HISTORY status=failed reason=publish_failed "
                    "error_type=%s detail=%s", type(exc).__name__, safe_detail(exc))
    cash = group_deals(deals)[1]
    with _LOCK:
        _CACHE["mono"] = clock_mono
        _CACHE["deals"] = deals
        _CACHE["error"] = None
    _log("ok", deals=len(deals), cash=len(cash), wrote="yes" if wrote else "no")
    return {"fetched": True, "deals": deals, "error": None, "cached": False, "complete": True, "wrote": wrote}
