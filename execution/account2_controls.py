"""Account 2 portfolio gates. Off unless the flag is exactly ``1``.

Account 1 never imports the entry check. A missing equity or an unreadable book
blocks a new Account 2 entry and does not close anything.
"""
from decimal import Decimal


PORTFOLIO_FLAG = "AI_FLOOR_ACCOUNT_2_PORTFOLIO"
SWING_FLAG = "AI_FLOOR_ACCOUNT_2_SWING"
ROLE = "AI_FLOOR_ACCOUNT_ROLE"
TOTAL_RISK_CAP = Decimal("0.02")
JPY_RISK_CAP = Decimal("0.015")
SWING_RISK = Decimal("0.0025")
FIX_RISK = Decimal("0.01")
SWING_PREFIX = "swing-"


def _exact(env, name):
    try:
        return env.get(name) == "1"
    except Exception:  # noqa: BLE001
        return False


def portfolio_enabled(env):
    return _exact(env, PORTFOLIO_FLAG) and str((env or {}).get(ROLE) or "") == "cuenta2"


def swing_enabled(env):
    return _exact(env, SWING_FLAG) and str((env or {}).get(ROLE) or "") == "cuenta2"


def allowed_symbols(env):
    """Account 1 stays on the three combo symbols. CADJPY is Account 2 swing only."""
    base = ("EURUSD", "GBPUSD", "USDJPY")
    if swing_enabled(env):
        return base + ("CADJPY",)
    return base


def is_swing_comment(comment):
    return str(comment or "").startswith(SWING_PREFIX)


SWING_TICKET_FLAG = "swing_ticket"


def is_swing_position(row, env, tickets=()):
    """True for a CADJPY swing, including a snapshot whose comment is empty."""
    comment = getattr(row, "comment", None) if not isinstance(row, dict) else row.get("comment")
    if is_swing_comment(comment):
        return True
    ticket = getattr(row, "ticket", None) if not isinstance(row, dict) else row.get("ticket")
    tracked = {str(item) for item in tickets or () if item}
    if ticket is not None and str(ticket) in tracked:
        return True
    symbol = getattr(row, "symbol", None) if not isinstance(row, dict) else row.get("symbol")
    return swing_enabled(env) and str(symbol or "").upper() == "CADJPY"


def strategy_of(comment, symbol=None):
    text = str(comment or "")
    if text.startswith(SWING_PREFIX) or str(symbol or "").upper() == "CADJPY":
        return "swing"
    if text.startswith("combo-lon-") or str(symbol or "").upper() == "USDJPY":
        return "london"
    if text.startswith("combo-fix-") or str(symbol or "").upper() in ("GBPUSD", "EURUSD"):
        return "fix"
    return "other"


def jpy_direction(symbol, side):
    """``short`` when the trade is short JPY, ``long`` when it is long JPY, else None.

    USDJPY long and CADJPY long are both short JPY.
    """
    name = str(symbol or "").upper()
    way = str(side or "").upper()
    if not name.endswith("JPY") or way not in ("LONG", "SHORT"):
        return None
    return "short" if way == "LONG" else "long"


def position_risk(position, equity):
    """Cash risk from entry to stop, or None when the stop or equity is missing."""
    if equity is None or equity <= 0:
        return None
    entry = getattr(position, "price", None)
    stop = getattr(position, "stop", None)
    volume = getattr(position, "volume", None)
    if entry is None or stop is None or volume is None:
        return None
    try:
        distance = abs(Decimal(entry) - Decimal(stop))
        lots = Decimal(volume)
    except Exception:  # noqa: BLE001
        return None
    # FX cash risk uses the same 1 lot = contract already sized by the broker.
    # Without a contract the stored stop distance times lots is not invented:
    # the caller passes contract and profit rate when it has them.
    return distance * lots


def entry_block(env, positions, *, strategy, symbol, side, new_risk, equity, contract=None, profit_rate=None):
    """None when the Account 2 entry may proceed. A reason string blocks it.

    Flag off: always None, so Account 1 and a dark Account 2 stay unchanged.
    """
    if not portfolio_enabled(env):
        return None
    if equity is None:
        return "equity_unread"
    try:
        equity = Decimal(equity)
    except Exception:  # noqa: BLE001
        return "equity_unread"
    if equity <= 0:
        return "equity_unread"
    rows = list(positions or ())
    same = [row for row in rows if strategy_of(getattr(row, "comment", ""), getattr(row, "symbol", None)) == strategy]
    if same:
        return "strategy_open"
    total = Decimal(0)
    jpy = Decimal(0)
    wanted = jpy_direction(symbol, side)
    for row in rows:
        risk = _cash_risk(row, contract, profit_rate)
        if risk is None:
            return "risk_unread"
        total += risk
        if wanted and jpy_direction(getattr(row, "symbol", None), getattr(row, "side", None)) == wanted:
            jpy += risk
    add = _cash_risk_values(new_risk, equity)
    if add is None:
        return "risk_unread"
    if total + add > equity * TOTAL_RISK_CAP:
        return "total_risk"
    if wanted and jpy + add > equity * JPY_RISK_CAP:
        return "jpy_risk"
    return None


def _cash_risk(row, contract, profit_rate):
    """Cash risk in the same unit as equity. Missing contract or profit rate is unread."""
    raw = position_risk(row, Decimal(1))
    if raw is None or contract is None or profit_rate is None:
        return None
    try:
        factor = Decimal(contract) * Decimal(profit_rate)
    except Exception:  # noqa: BLE001
        return None
    if factor <= 0 or not factor.is_finite():
        return None
    return raw * factor


def _cash_risk_values(new_risk, equity):
    if new_risk is None:
        return None
    try:
        amount = Decimal(new_risk)
    except Exception:  # noqa: BLE001
        return None
    if amount < 0 or not amount.is_finite():
        return None
    # A fraction of equity (0.01) is converted. A cash amount stays as cash.
    if amount <= 1:
        return equity * amount
    return amount
