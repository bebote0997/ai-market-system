"""CADJPY D1 RSI(2) pullback with EMA(100). Account 2 only, flag exactly ``1``.

The signal uses closed D1 bars only. A missing bar is ``NO_DATA`` and does not
open a trade. Risk is 0.25% of equity. The order comment starts with ``swing-``.
"""
from decimal import Decimal

from execution.account2_controls import SWING_PREFIX, SWING_RISK, swing_enabled


EMA_SPAN = 100
RSI_SPAN = 2
RSI_LONG = Decimal("10")
RSI_SHORT = Decimal("90")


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


def swing_signal(closes):
    """``LONG``, ``SHORT`` or None. ``None`` when the series is too short."""
    prices = [Decimal(item) for item in closes or ()]
    average = ema(prices, EMA_SPAN)
    strength = rsi(prices, RSI_SPAN)
    if average is None or strength is None:
        return None
    last = prices[-1]
    if last > average and strength <= RSI_LONG:
        return "LONG"
    if last < average and strength >= RSI_SHORT:
        return "SHORT"
    return None


def swing_comment(day):
    return f"{SWING_PREFIX}cadjpy-{day}"


def maybe_enter(env, broker, closes, day, *, equity=None):
    """Open at most one CADJPY swing. Flag off returns immediately and sends nothing."""
    if not swing_enabled(env):
        return {"status": "off"}
    side = swing_signal(closes)
    if side is None:
        return {"status": "no_setup"}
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
    stop = entry * (Decimal("0.99") if side == "LONG" else Decimal("1.01"))
    from execution.account2_controls import entry_block, portfolio_enabled
    if portfolio_enabled(env):
        blocked = entry_block(env, opens, strategy="swing", symbol="CADJPY", side=side,
                              new_risk=SWING_RISK, equity=equity)
        if blocked:
            return {"status": "blocked", "reason": blocked}
    lots, reason, _spec = broker.preview_size("CADJPY", entry, stop, SWING_RISK)
    if lots is None or lots <= 0:
        return {"status": "size_skip", "reason": reason}
    opened = broker.open_market(symbol="CADJPY", side=side, quantity=lots, entry=entry, stop=stop,
                                client_id=swing_comment(day), source_run_id="swing",
                                risk_fraction=SWING_RISK)
    return {"status": getattr(opened, "status", None) or "sent", "side": side, "lots": lots}
