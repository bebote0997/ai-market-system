"""CADJPY D1 RSI(2) pullback. Account 2 only, flag exactly ``1``.

Closed D1 bars run 17:00–17:00 America/New_York. A missing bar is ``NO_DATA``
and does not open or close. Risk is 0.25% of equity. The order comment starts
with ``swing-``. Entries and exits run at 18:00 NY, never from 16:55 to 18:00.
"""
from datetime import datetime, time, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from execution.account2_controls import SWING_PREFIX, SWING_RISK, SWING_TICKET_FLAG, swing_enabled


EMA_SPAN = 100
EMA_EXIT = 5
RSI_SPAN = 2
ATR_SPAN = 20
ATR_STOP = Decimal("3")
MAX_HOLD = 10
RSI_LONG = Decimal("10")
RSI_SHORT = Decimal("90")
NY = ZoneInfo("America/New_York")
SWING_STATE_FLAG = "swing_state"


def ema(values, span):
    if not values or span < 1 or len(values) < span:
        return None
    seed = sum(values[:span], Decimal(0)) / Decimal(span)
    alpha = Decimal(2) / Decimal(span + 1)
    current = seed
    for value in values[span:]:
        current = (value - current) * alpha + current
    return current


def rsi(values, span=RSI_SPAN):
    """Wilder RSI on the close."""
    if not values or len(values) < span + 1:
        return None
    gains = Decimal(0)
    losses = Decimal(0)
    for index in range(1, span + 1):
        delta = values[index] - values[index - 1]
        if delta >= 0:
            gains += delta
        else:
            losses -= delta
    avg_gain = gains / Decimal(span)
    avg_loss = losses / Decimal(span)
    for index in range(span + 1, len(values)):
        delta = values[index] - values[index - 1]
        gain = delta if delta > 0 else Decimal(0)
        loss = -delta if delta < 0 else Decimal(0)
        avg_gain = (avg_gain * Decimal(span - 1) + gain) / Decimal(span)
        avg_loss = (avg_loss * Decimal(span - 1) + loss) / Decimal(span)
    if avg_loss == 0:
        return Decimal(100) if avg_gain > 0 else Decimal(50)
    rs = avg_gain / avg_loss
    return Decimal(100) - (Decimal(100) / (Decimal(1) + rs))


def atr(bars, span=ATR_SPAN):
    """Simple mean of the last ``span`` true ranges. None when a bar is incomplete."""
    rows = list(bars or ())
    if len(rows) < span + 1:
        return None
    ranges = []
    for index in range(1, len(rows)):
        high, low, prev = _hlc(rows[index])[0:2] + (_hlc(rows[index - 1])[2],)
        if high is None or low is None or prev is None:
            return None
        ranges.append(max(high - low, abs(high - prev), abs(low - prev)))
    window = ranges[-span:]
    if len(window) < span:
        return None
    return sum(window, Decimal(0)) / Decimal(span)


def _hlc(bar):
    if isinstance(bar, dict):
        high, low, close = bar.get("high"), bar.get("low"), bar.get("close")
    else:
        high = getattr(bar, "high", None)
        low = getattr(bar, "low", None)
        close = getattr(bar, "close", None)
        if close is None and not hasattr(bar, "high"):
            close = bar
    try:
        high = None if high is None else Decimal(high)
        low = None if low is None else Decimal(low)
        close = None if close is None else Decimal(close)
    except Exception:  # noqa: BLE001
        return None, None, None
    return high, low, close


def _closes(bars):
    closes = []
    for bar in bars or ():
        close = _hlc(bar)[2]
        if close is None:
            return None
        closes.append(close)
    return closes


def swing_signal(closes):
    """``LONG``, ``SHORT`` or None. ``None`` when the series is too short."""
    prices = [Decimal(item) for item in closes or ()]
    average = ema(prices, EMA_SPAN)
    strength = rsi(prices, RSI_SPAN)
    if average is None or strength is None:
        return None
    last = prices[-1]
    if last > average and strength < RSI_LONG:
        return "LONG"
    if last < average and strength > RSI_SHORT:
        return "SHORT"
    return None


def swing_exit(side, closes):
    """True on the first D1 close through EMA(5)."""
    prices = [Decimal(item) for item in closes or ()]
    average = ema(prices, EMA_EXIT)
    if average is None or not prices:
        return False
    last = prices[-1]
    if side == "LONG":
        return last > average
    if side == "SHORT":
        return last < average
    return False


def in_rollover(at):
    """True from 16:55 inclusive to 18:00 exclusive, America/New_York."""
    if not isinstance(at, datetime) or at.tzinfo is None:
        return True
    local = at.astimezone(NY)
    clock = local.time()
    return time(16, 55) <= clock < time(18, 0)


def ny_week(at):
    """NY week id: the Sunday date of the week that contains ``at``."""
    local = at.astimezone(NY).date()
    return (local - timedelta(days=(local.weekday() + 1) % 7)).isoformat()


def swing_comment(day):
    return f"{SWING_PREFIX}cadjpy-{day}"


def _store(broker):
    return getattr(broker, "flag_store", None)


def _read_state(broker):
    store = _store(broker)
    if store is None:
        return {}
    try:
        raw = store.get_flag(SWING_STATE_FLAG)
    except Exception:  # noqa: BLE001
        return {}
    if not raw:
        return {}
    import json
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _write_state(broker, state):
    store = _store(broker)
    if store is None:
        return
    import json
    try:
        store.set_flag(SWING_STATE_FLAG, json.dumps(state, separators=(",", ":")))
        ticket = state.get("ticket")
        if ticket:
            store.set_flag(SWING_TICKET_FLAG, str(ticket))
    except Exception:  # noqa: BLE001
        pass


def sync_swing_ticket(broker):
    """Store the live CADJPY position ticket. ``broker_ref`` is an operation id, not that ticket.

    A single CADJPY row is enough, including when the snapshot comment is empty.
    Zero rows or two rows leave the stored ticket unchanged.
    """
    try:
        opens = list(broker.open_trades())
    except Exception:  # noqa: BLE001
        return None
    held = [row for row in opens if str(getattr(row, "symbol", "") or "").upper() == "CADJPY"]
    if len(held) != 1:
        return None
    ticket = getattr(held[0], "ticket", None)
    if ticket is None or str(ticket).strip() == "":
        return None
    ticket = str(ticket).strip()
    state = _read_state(broker)
    state["ticket"] = ticket
    _write_state(broker, state)
    return ticket


def _order_kept(opened):
    """True when the order was accepted or left unconfirmed. A reject does not count."""
    status = str(getattr(opened, "status", None) or "").upper()
    return status in ("ACCEPTED", "UNKNOWN")


def _bars_of(broker, bars):
    if bars:
        return list(bars)
    reader = getattr(broker, "daily_bars", None)
    if callable(reader):
        try:
            return list(reader("CADJPY") or ())
        except Exception:  # noqa: BLE001
            return []
    return []


def maybe_exit(env, broker, bars, now):
    """Close a swing on the EMA(5) rule or after 10 D1 bars. Flag off sends nothing."""
    if not swing_enabled(env):
        return {"status": "off"}
    sync_swing_ticket(broker)
    if in_rollover(now):
        return {"status": "rollover"}
    if now.astimezone(NY).time() < time(18, 0):
        return {"status": "wait"}
    rows = _bars_of(broker, bars)
    closes = _closes(rows)
    if not closes:
        return {"status": "no_data"}
    try:
        opens = list(broker.open_trades())
    except Exception:  # noqa: BLE001
        return {"status": "book_unread"}
    held = [row for row in opens if getattr(row, "symbol", "") == "CADJPY"]
    if not held:
        return {"status": "flat"}
    state = _read_state(broker)
    side = state.get("side") or getattr(held[0], "side", None)
    held_bars = int(state.get("bars_held") or 0)
    last_bar = state.get("last_bar")
    stamp = None
    last = rows[-1]
    stamp = getattr(last, "open_time", None) or (last.get("open_time") if isinstance(last, dict) else None)
    stamp_text = stamp.isoformat() if hasattr(stamp, "isoformat") else (str(stamp) if stamp else None)
    if stamp_text and stamp_text != last_bar:
        held_bars += 1
        state["bars_held"] = held_bars
        state["last_bar"] = stamp_text
        _write_state(broker, state)
    reason = None
    if swing_exit(side, closes):
        reason = "ema5"
    elif held_bars >= MAX_HOLD:
        reason = "max_hold"
    if reason is None:
        return {"status": "hold", "bars_held": held_bars}
    ticket = getattr(held[0], "ticket", None)
    closed = broker.close_market(ticket, reason=reason, client_id=f"swing-exit-{ticket}")
    return {"status": getattr(closed, "status", None) or "sent", "reason": reason}


def maybe_enter(env, broker, closes, day, *, equity=None, now=None, bars=None):
    """Open at most one CADJPY swing. Flag off returns immediately and sends nothing."""
    if not swing_enabled(env):
        return {"status": "off"}
    sync_swing_ticket(broker)
    at = now
    if at is None:
        clock = getattr(broker, "_now", None)
        at = clock() if callable(clock) else None
    if at is not None and in_rollover(at):
        return {"status": "rollover"}
    if at is not None and at.astimezone(NY).time() < time(18, 0):
        return {"status": "wait"}
    rows = list(bars or ())
    prices = _closes(rows) if rows else [Decimal(item) for item in closes or ()]
    if not prices:
        return {"status": "no_data"}
    side = swing_signal(prices)
    if side is None:
        return {"status": "no_setup"}
    state = _read_state(broker)
    if at is not None and state.get("week") == ny_week(at):
        return {"status": "week_limit"}
    try:
        opens = list(broker.open_trades())
    except Exception:  # noqa: BLE001
        return {"status": "book_unread"}
    if any(str(getattr(row, "comment", "")).startswith(SWING_PREFIX) or getattr(row, "symbol", "") == "CADJPY"
           for row in opens):
        return {"status": "already_open"}
    quote = None
    try:
        quote = broker.get_quote("CADJPY")
    except Exception:  # noqa: BLE001
        quote = None
    if not quote:
        return {"status": "quote_missing"}
    _fresh, bid, ask = quote
    entry = ask if side == "LONG" else bid
    width = atr(rows) if rows else None
    if width is None or width <= 0:
        return {"status": "no_data", "reason": "atr"}
    stop = entry - ATR_STOP * width if side == "LONG" else entry + ATR_STOP * width
    lots, reason, spec = broker.preview_size("CADJPY", entry, stop, SWING_RISK)
    if lots is None or lots <= 0:
        return {"status": "size_skip", "reason": reason}
    from execution.account2_controls import entry_block, portfolio_enabled
    if portfolio_enabled(env):
        contract = None if spec is None else getattr(spec, "contract_size", None)
        profit_rate = None if spec is None else getattr(spec, "profit_rate", None)
        blocked = entry_block(env, opens, strategy="swing", symbol="CADJPY", side=side,
                              new_risk=SWING_RISK, equity=equity, contract=contract, profit_rate=profit_rate)
        if blocked:
            return {"status": "blocked", "reason": blocked}
    opened = broker.open_market(symbol="CADJPY", side=side, quantity=lots, entry=entry, stop=stop,
                                client_id=swing_comment(day), source_run_id="swing",
                                risk_fraction=SWING_RISK)
    status = getattr(opened, "status", None)
    if not _order_kept(opened):
        return {"status": status or "REJECTED", "side": side, "lots": lots}
    saved = {"side": side, "bars_held": 0, "week": ny_week(at) if at is not None else day}
    _write_state(broker, saved)
    sync_swing_ticket(broker)
    return {"status": status or "sent", "side": side, "lots": lots}
