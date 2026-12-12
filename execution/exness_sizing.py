"""Position size from an Exness instrument condition. Pure Decimal.

The public reference names ``volume_min``, ``volume_max``, ``volume_step`` and ``point_digits``.
The formulas page sizes money as ``volume * price_distance * contractSize * ProfitRate``
(https://www.exness-api.com/trading/guides/formulas-calculations). This module uses that identity.
It does not invent a contract size. ``ProfitRate`` is 1 only when the payload says the quote currency
and the account currency are the same, or when the payload already carries ``profitRate``.
"""
from dataclasses import dataclass
from decimal import ROUND_FLOOR, Decimal
import logging
import os
from typing import Optional


LOG = logging.getLogger("ai_floor.exness")
RISK_FRACTION_CAP = Decimal("0.01")
USD_RISK_CAP = Decimal("5")
USC_RISK_CAP = Decimal("100")
RISK_CAP_ENV = "AI_FLOOR_EXNESS_RISK_CAP"
UNIFIED_SIZING_ENV = "AI_FLOOR_UNIFIED_SIZING"


def unified_sizing_enabled(env=None):
    """Exact ``1`` uses one sizing path. Unset keeps ``size_lots`` and ``capped_lots`` as they are."""
    try:
        raw = (os.environ if env is None else env).get(UNIFIED_SIZING_ENV)
    except Exception:  # noqa: BLE001 - a broken mapping stays on the frozen path
        return False
    return raw == "1"


def _unified_on(unified, env=None):
    """``True`` / ``False`` win. A passed mapping is next. Otherwise the process environment."""
    if unified is True:
        return True
    if unified is False:
        return False
    if env is not None:
        return unified_sizing_enabled(env)
    return unified_sizing_enabled()


def unified_lots(equity, balance, entry, stop, spec, fraction=RISK_FRACTION_CAP, risk_cap=None):
    """One size for every call site when unified sizing is on.

    Budget is the lesser of ``fraction`` of equity, of balance, and ``risk_cap``
    (``AI_FLOOR_EXNESS_RISK_CAP``, else 5 USD or 100 USC). Lots are floored to ``volume_step``,
    never raised to ``volume_min``, and never left above ``volume_max``.
    """
    return _one_path(equity, balance, entry, stop, spec, fraction, risk_cap)


def _pos(value):
    if isinstance(value, bool) or not isinstance(value, Decimal) or not value.is_finite() or value <= 0:
        return None
    return value


@dataclass(frozen=True)
class InstrumentSpec:
    volume_min: Decimal
    volume_step: Decimal
    point_digits: int
    contract_size: Decimal
    profit_rate: Decimal
    volume_max: Optional[Decimal] = None

    def __post_init__(self):
        for name in ("volume_min", "volume_step", "contract_size", "profit_rate"):
            if _pos(getattr(self, name)) is None:
                raise ValueError(f"{name} must be a finite positive Decimal")
        if type(self.point_digits) is not int or not 0 <= self.point_digits <= 10:
            raise ValueError("point_digits must be an int in 0..10")
        if self.volume_max is not None and _pos(self.volume_max) is None:
            raise ValueError("volume_max must be a finite positive Decimal")


def floor_to_step(amount, step):
    amount = _pos(amount) if amount != 0 else Decimal(0)
    step = _pos(step)
    if amount is None or step is None:
        return Decimal(0)
    count = (amount / step).to_integral_value(rounding=ROUND_FLOOR)
    if count <= 0:
        return Decimal(0)
    return (count * step).quantize(step)


def _one_path(equity, balance, entry, stop, spec, fraction, usd_cap):
    """Lesser of equity, balance, and the money cap, then ``volume_max``. One path for both callers."""
    if not isinstance(spec, InstrumentSpec):
        return Decimal(0), "symbol_spec_missing"
    equity, balance = _pos(equity), _pos(balance)
    entry, stop = _pos(entry), _pos(stop)
    fraction = _pos(fraction) if not isinstance(fraction, bool) else None
    cap = _pos(usd_cap) if not isinstance(usd_cap, bool) else None
    if (equity is None or balance is None or fraction is None or fraction > RISK_FRACTION_CAP or cap is None
            or entry is None or stop is None or entry == stop):
        return Decimal(0), "sizing_invalid"
    budget = min(equity * fraction, balance * fraction, cap)
    unit = abs(entry - stop) * spec.contract_size * spec.profit_rate
    if unit <= 0:
        return Decimal(0), "sizing_invalid"
    if spec.volume_min * unit > budget:
        return Decimal(0), "min_volume_over_cap"
    lots = floor_to_step(budget / unit, spec.volume_step)
    if spec.volume_max is not None and lots > spec.volume_max:
        lots = floor_to_step(spec.volume_max, spec.volume_step)
    if lots < spec.volume_min:
        return Decimal(0), "min_volume_over_cap"
    return lots, None


def size_lots(balance, risk_fraction, entry, stop, spec, *, unified=None, equity=None, currency=None, env=None,
              risk_cap=None):
    """``(lots, reason)``. Lots are floored to ``volume_step`` and never raised to ``volume_min``.

    With unified sizing on, this is ``unified_lots``: the account risk cap and the symbol volume limits.
    ``unified=False`` keeps the formula below even if the flag is set. A missing cap and currency keeps
    the previous unified path (the fraction of balance is the money cap) so an older caller still sizes.
    """
    if _unified_on(unified, env):
        used_equity = balance if equity is None else equity
        cap = risk_cap
        if cap is None and currency is not None:
            cap = account_risk_cap(currency, env)
        if cap is None:
            balance_ok = _pos(balance)
            fraction = _pos(risk_fraction) if not isinstance(risk_fraction, bool) else None
            if balance_ok is None or fraction is None:
                return Decimal(0), "sizing_invalid"
            cap = balance_ok * fraction
        return unified_lots(used_equity, balance, entry, stop, spec, risk_fraction, cap)
    if not isinstance(spec, InstrumentSpec):
        return Decimal(0), "symbol_spec_missing"
    balance, entry, stop = _pos(balance), _pos(entry), _pos(stop)
    fraction = _pos(risk_fraction) if not isinstance(risk_fraction, bool) else None
    if (balance is None or fraction is None or fraction > RISK_FRACTION_CAP or entry is None or stop is None
            or entry == stop):
        return Decimal(0), "sizing_invalid"
    raw = balance * fraction / (abs(entry - stop) * spec.contract_size * spec.profit_rate)
    lots = floor_to_step(raw, spec.volume_step)
    if spec.volume_max is not None and lots > spec.volume_max:
        lots = floor_to_step(spec.volume_max, spec.volume_step)
    if lots < spec.volume_min:
        return Decimal(0), "below_volume_min"
    return lots, None


def capped_lots(equity, balance, entry, stop, spec, fraction=RISK_FRACTION_CAP, usd_cap=USD_RISK_CAP, *,
                unified=None, currency=None, env=None):
    """``(lots, reason)``. Budget is the lesser of ``fraction`` of equity, of balance, and ``usd_cap``.

    Lots are floored to ``volume_step`` and never raised to ``volume_min``. ``entry`` and ``stop`` are the
    prices the order will actually use. ``unified=True`` (or ``AI_FLOOR_UNIFIED_SIZING=1``) also applies
    ``volume_max`` through ``unified_lots``. ``unified=False`` leaves this function byte-identical to the
    live path, including ignoring ``volume_max``.
    """
    if _unified_on(unified, env):
        return unified_lots(equity, balance, entry, stop, spec, fraction, usd_cap)
    if not isinstance(spec, InstrumentSpec):
        return Decimal(0), "symbol_spec_missing"
    equity, balance = _pos(equity), _pos(balance)
    entry, stop = _pos(entry), _pos(stop)
    fraction = _pos(fraction) if not isinstance(fraction, bool) else None
    cap = _pos(usd_cap) if not isinstance(usd_cap, bool) else None
    if (equity is None or balance is None or fraction is None or fraction > RISK_FRACTION_CAP or cap is None
            or entry is None or stop is None or entry == stop):
        return Decimal(0), "sizing_invalid"
    budget = min(equity * fraction, balance * fraction, cap)
    unit = abs(entry - stop) * spec.contract_size * spec.profit_rate
    if unit <= 0:
        return Decimal(0), "sizing_invalid"
    if spec.volume_min * unit > budget:
        return Decimal(0), "min_volume_over_cap"
    lots = floor_to_step(budget / unit, spec.volume_step)
    if lots < spec.volume_min:
        return Decimal(0), "min_volume_over_cap"
    return lots, None


def on_step(volume, spec):
    if not isinstance(spec, InstrumentSpec) or _pos(volume) is None:
        return False
    count = volume / spec.volume_step
    return count == count.to_integral_value()


def floating_pnl(side, entry, mark, volume, spec):
    """P/L flotante en la divisa de la cuenta. LONG se marca al bid, SHORT al ask. Sin precio o sin contrato, None."""
    entry, mark, volume = _pos(entry), _pos(mark), _pos(volume)
    if side not in ("LONG", "SHORT") or not isinstance(spec, InstrumentSpec):
        return None
    if entry is None or mark is None or volume is None:
        return None
    diff = (mark - entry) if side == "LONG" else (entry - mark)
    return diff * spec.contract_size * spec.profit_rate * volume


def spread_cost(bid, ask, lots, spec):
    """Account-currency cost of the spread on ``lots``, using the documented PnL identity. None if unusable."""
    bid, ask, lots = _pos(bid), _pos(ask), _pos(lots)
    if not isinstance(spec, InstrumentSpec) or bid is None or ask is None or lots is None or ask < bid:
        return None
    return (ask - bid) * spec.contract_size * spec.profit_rate * lots


def account_risk_cap(currency, env=None):
    """Hard cap in account currency. Defaults: 5 USD, or 100 USC (1 USD) on a 10,000 USC balance.

    ``AI_FLOOR_EXNESS_RISK_CAP``, when it is a positive finite decimal, replaces that default. The number
    is in the account currency. Empty keeps the default. Any other value is logged and the default is kept.
    """
    code = currency.strip().upper() if isinstance(currency, str) else ""
    default = USD_RISK_CAP if code == "USD" else USC_RISK_CAP if code == "USC" else None
    if default is None:
        return None
    try:
        raw = (os.environ if env is None else env).get(RISK_CAP_ENV)
    except Exception:  # noqa: BLE001 - a broken env mapping keeps the default
        LOG.warning("component=exness event=RISK_CAP_INVALID")
        return default
    if raw is None or (isinstance(raw, str) and not str(raw).strip()):
        return default
    parsed = _dec(raw)
    if parsed is None or parsed <= 0:
        LOG.warning("component=exness event=RISK_CAP_INVALID")
        return default
    return parsed


def _dec(value):
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, float):
        if value != value or value in (float("inf"), float("-inf")):
            return None
        value = str(value)
    try:
        out = Decimal(value) if isinstance(value, int) else Decimal(str(value).strip())
    except (ArithmeticError, ValueError):
        return None
    return out if out.is_finite() else None


def spec_from_conditions(payload, account_currency=None, usd_jpy_price=None):
    """Build a spec from a conditions object. Missing contract size or profit rate -> ``(None, reason)``.

    Live conditions use ``contract_size`` (string). ``contractSize`` is still accepted.
    There is no ``profitRate`` on the cent account. The rate is 1 when ``quote_currency`` matches the
    account, 100 when the quote is USD and the account is USC, and ``100 / USDJPY`` when the quote is
    JPY and the account is USC and that price is already in hand. Anything else is unavailable.
    """
    if not isinstance(payload, dict):
        return None, "symbol_spec_missing"
    volume_min, volume_step = _dec(payload.get("volume_min")), _dec(payload.get("volume_step"))
    digits = payload.get("point_digits")
    contract = _dec(payload.get("contract_size"))
    if contract is None:
        contract = _dec(payload.get("contractSize"))
    if (volume_min is None or volume_min <= 0 or volume_step is None or volume_step <= 0
            or isinstance(digits, bool) or type(digits) is not int or contract is None or contract <= 0):
        return None, "contract_size_unavailable" if contract is None else "symbol_spec_missing"
    rate = _dec(payload.get("profitRate"))
    quote = payload.get("quote_currency") if isinstance(payload.get("quote_currency"), str) else None
    account = account_currency.strip().upper() if isinstance(account_currency, str) else ""
    quote_code = quote.strip().upper() if isinstance(quote, str) else ""
    if rate is None and quote_code and account and quote_code == account:
        rate = Decimal(1)
    if rate is None and quote_code == "USD" and account == "USC":
        rate = Decimal(100)
    if rate is None and quote_code == "JPY" and account == "USC":
        price = usd_jpy_price if isinstance(usd_jpy_price, Decimal) else _dec(usd_jpy_price)
        if price is None or price <= 0:
            return None, "profit_rate_unavailable"
        rate = Decimal(100) / price
    if rate is None or rate <= 0:
        return None, "profit_rate_unavailable"
    maximum = None if payload.get("volume_max") in (None, "") else _dec(payload.get("volume_max"))
    try:
        return InstrumentSpec(volume_min, volume_step, digits, contract, rate, maximum), None
    except ValueError:
        return None, "symbol_spec_missing"
