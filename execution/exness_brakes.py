"""Brakes for an Exness account. Floor side. Amounts are in account currency.

USD defaults: 10 day, 50 from the start. USC defaults: 200 day, 1000 from the start
(100 USC = 1 USD; the same 2% and 10% of a 10,000 USC balance as 10 and 50 USD on 500 USD).
Both halt until ``clear_halt`` is called with ``RESUME_EXNESS``. Any other currency is refused.
"""
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
import json
import logging
import os
from pathlib import Path
import sqlite3
from typing import Optional, Protocol

from execution.daily_loss_limit import day_key


LOG = logging.getLogger("ai_floor.exness")
BRAKE_LOG = logging.getLogger("ai_floor.exness_brakes")
DAILY_ENV, DRAWDOWN_ENV = "AI_FLOOR_EXNESS_DAILY_LOSS_USD", "AI_FLOOR_EXNESS_MAX_DRAWDOWN_USD"
START_ENV = "AI_FLOOR_EXNESS_START_BALANCE"
DEFAULT_DAILY, DEFAULT_DRAWDOWN = Decimal("10"), Decimal("50")
USC_DAILY, USC_DRAWDOWN = Decimal("200"), Decimal("1000")
ACCOUNT_CURRENCIES = ("USD", "USC")
RESUME_PHRASE = "RESUME_EXNESS"
HALT_FLAG, REASON_FLAG = "exness_brake_halt", "exness_brake_reason"
DAY_FLAG, DAY_EQUITY_FLAG = "exness_brake_day", "exness_brake_day_equity"
# Written only while AI_FLOOR_EXNESS_DAILY_BASE is exactly "1". The off path never reads it.
DAY_TRANSFERS_FLAG = "exness_brake_day_transfers"
DAILY_BASE_ENV = "AI_FLOOR_EXNESS_DAILY_BASE"
_CASH_TYPES = frozenset({"balance", "deposit", "withdrawal", "transfer", "credit"})
LAST_BALANCE_FLAG = "exness_last_balance"
LAST_EQUITY_FLAG = "exness_last_equity"
LAST_CURRENCY_FLAG = "exness_last_currency"
LAST_READ_FLAG = "exness_last_read_at"
START_FLAG = "exness_brake_start"
STATE_FLAG = "exness_brake_state"
LINK_FLAG = "exness_link"
LINK_AT_FLAG = "exness_link_at"
LIVE_FLAG = "exness_live_marks"


class FlagStore(Protocol):
    def get_flag(self, key: str) -> Optional[str]: ...

    def set_flag(self, key: str, value: Optional[str]) -> None: ...


class SqliteFlags:
    """Halt flags on the durable runtime disk. A restart does not clear a brake."""

    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(self.path, timeout=5) as con:
            con.execute("CREATE TABLE IF NOT EXISTS flags (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        try:
            os.chmod(self.path, 0o600)
        except OSError:
            pass

    def get_flag(self, key):
        with sqlite3.connect(self.path, timeout=5) as con:
            row = con.execute("SELECT value FROM flags WHERE key = ?", (key,)).fetchone()
        return None if row is None else row[0]

    def set_flag(self, key, value):
        with sqlite3.connect(self.path, timeout=5) as con:
            if value is None:
                con.execute("DELETE FROM flags WHERE key = ?", (key,))
            else:
                con.execute("INSERT INTO flags(key, value) VALUES(?, ?) "
                            "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (key, str(value)))


def flag_store_from_env(env):
    raw = (env.get("AI_FLOOR_EXNESS_STATE_DB_PATH") or "").strip()
    return SqliteFlags(raw or "data/runtime/exness_state.db")


class MemoryFlags:
    def __init__(self):
        self._flags = {}

    def get_flag(self, key):
        return self._flags.get(key)

    def set_flag(self, key, value):
        if value is None:
            self._flags.pop(key, None)
        else:
            self._flags[key] = str(value)


def _money(value):
    if isinstance(value, bool) or value is None:
        return None
    try:
        out = value if isinstance(value, Decimal) else Decimal(str(value).strip())
    except (ArithmeticError, ValueError):
        return None
    return out if out.is_finite() else None


def _flow_money(value):
    """``_money`` plus a deal profit object ``{\"amount\": ...}``. Flags and equity stay on ``_money``."""
    if isinstance(value, dict):
        return _money(value.get("amount"))
    return _money(value)


def flag_is_on(env, name):
    """True only when ``env.get(name)`` is exactly ``\"1\"``. ``env`` is any Mapping, including ``os.environ``."""
    if env is None:
        env = os.environ
    try:
        return env.get(name) == "1"
    except Exception:  # noqa: BLE001 - a broken mapping stays off
        return False


def _deal_when(deal):
    raw = None
    if isinstance(deal, dict):
        raw = deal.get("event_time") or deal.get("create_time")
    if isinstance(raw, datetime):
        parsed = raw
    elif isinstance(raw, str) and raw.strip():
        text = raw.strip()
        if text.endswith(("Z", "z")):
            text = text[:-1] + "+00:00"
        try:
            parsed = datetime.fromisoformat(text)
        except ValueError:
            return None
    else:
        return None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return None
    return parsed.astimezone(timezone.utc)


def close_deal_net(deal):
    """Profit plus commission and swap. None when profit is missing or a present number will not parse.

    A missing commission or swap is not invented as a charge: only a present value is added.
    An unreadable present value makes the deal incomplete.
    """
    if not isinstance(deal, dict) or "profit" not in deal:
        return None
    amount = _flow_money(deal.get("profit"))
    if amount is None:
        return None
    for name in ("commission", "swap"):
        if name not in deal or deal.get(name) in (None, ""):
            continue
        part = _flow_money(deal.get(name))
        if part is None:
            return None
        amount += part
    return amount


def summarize_day_flows(deals, since):
    """``(closed_net, transfers)`` at or after ``since``, or None when a row in range is incomplete.

    Closed net is profit + commission + swap. Confirmed cash transfers are not P/L.
    An empty list is ``(0, 0)``: the read happened and nothing moved. ``None`` means do not
    invent a daily base from the current equity.
    """
    if not isinstance(since, datetime) or since.tzinfo is None or since.utcoffset() is None:
        return None
    if deals is None:
        return None
    since = since.astimezone(timezone.utc)
    closed = Decimal(0)
    transfers = Decimal(0)
    try:
        rows = list(deals)
    except TypeError:
        return None
    for deal in rows:
        if not isinstance(deal, dict):
            return None
        when = _deal_when(deal)
        if when is None:
            return None
        if when < since:
            continue
        kind = str(deal.get("type") or "").strip().lower()
        ticket = str(deal.get("position_id") or "").strip()
        if kind in _CASH_TYPES or not ticket:
            amount = _flow_money(deal.get("profit")) if "profit" in deal else None
            if amount is None:
                return None
            transfers += amount
            continue
        if kind != "close":
            continue
        net = close_deal_net(deal)
        if net is None:
            return None
        closed += net
    return closed, transfers


def reconstruct_daily_base(balance, closed_pnl, transfers):
    """Real balance at the 17:00 ET boundary.

    ``balance_now = base + closed_net + transfers`` with a deposit positive, so
    ``base = balance_now - closed_net - transfers``. None when any input is missing:
    the caller must not substitute the equity of this restart.
    """
    balance = _money(balance)
    closed = _money(closed_pnl)
    moved = _money(transfers)
    if balance is None or closed is None or moved is None:
        return None
    base = balance - closed - moved
    if not base.is_finite() or base <= 0:
        return None
    return base


def day_base_missing(store, now):
    """True when this trading day has no stored daily base yet. Does not write."""
    if not isinstance(now, datetime) or now.tzinfo is None or now.utcoffset() is None:
        return True
    try:
        key = day_key(now.astimezone(timezone.utc))
    except (ValueError, OverflowError):
        return True
    try:
        same = store.get_flag(DAY_FLAG) == key
        amount = _money(store.get_flag(DAY_EQUITY_FLAG))
    except Exception:  # noqa: BLE001 - an unreadable store is an empty one
        return True
    return not same or amount is None


def _env_amount(raw, default):
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return default
    parsed = _money(raw)
    return parsed if parsed is not None and parsed > 0 else None


@dataclass(frozen=True)
class BrakeStatus:
    entry_allowed: bool
    flatten: bool
    reason: Optional[str]


class ExnessBrakes:
    def __init__(self, store, *, daily_usd=DEFAULT_DAILY, drawdown_usd=DEFAULT_DRAWDOWN, start_balance=None):
        self._store = store
        self.daily_usd = daily_usd
        self.drawdown_usd = drawdown_usd
        self._configured_start = start_balance

    @classmethod
    def from_env(cls, store, env):
        daily = _env_amount(env.get(DAILY_ENV), None)
        drawdown = _env_amount(env.get(DRAWDOWN_ENV), None)
        raw = env.get(START_ENV)
        start = None if raw is None or str(raw).strip() == "" else _money(raw)
        explicit_daily = env.get(DAILY_ENV) not in (None, "")
        explicit_drawdown = env.get(DRAWDOWN_ENV) not in (None, "")
        if (explicit_daily and daily is None) or (explicit_drawdown and drawdown is None):
            return None
        if raw not in (None, "") and (start is None or start <= 0):
            return None
        return cls(store, daily_usd=daily, drawdown_usd=drawdown, start_balance=start)

    def _limits(self, currency):
        code = currency.strip().upper() if isinstance(currency, str) else ""
        if code not in ACCOUNT_CURRENCIES:
            return None
        daily = self.daily_usd if self.daily_usd is not None else (USC_DAILY if code == "USC" else DEFAULT_DAILY)
        drawdown = self.drawdown_usd if self.drawdown_usd is not None else (
            USC_DRAWDOWN if code == "USC" else DEFAULT_DRAWDOWN)
        return daily, drawdown

    def halted(self):
        return self._store.get_flag(HALT_FLAG) == "1"

    def clear_halt(self, confirm):
        if confirm != RESUME_PHRASE:
            LOG.warning("component=exness event=RESUME_REFUSED reason=phrase_mismatch")
            return False
        self._store.set_flag(HALT_FLAG, None)
        self._store.set_flag(REASON_FLAG, None)
        LOG.info("component=exness event=BRAKE_RESUMED")
        return True

    def _halt(self, reason):
        if self._store.get_flag(REASON_FLAG) != reason:
            LOG.warning("component=exness event=BRAKE_HALT reason=%s", reason)
        self._store.set_flag(HALT_FLAG, "1")
        self._store.set_flag(REASON_FLAG, reason)

    def evaluate(self, equity, currency, now, *, env=None, balance=None, closed_pnl=None, transfers=None):
        if not isinstance(now, datetime) or now.tzinfo is None or now.utcoffset() is None:
            return BrakeStatus(False, self.halted(), "invalid_time")
        if self.halted():
            return BrakeStatus(False, True, self._store.get_flag(REASON_FLAG) or "brake_halt")
        equity = _money(equity)
        limits = self._limits(currency)
        if limits is None:
            return BrakeStatus(False, False, "currency_unsupported")
        if equity is not None and equity <= 0:
            self._halt("drawdown")
            return BrakeStatus(False, True, "drawdown")
        if equity is None or equity <= 0:
            return BrakeStatus(False, False, "equity_unavailable")
        daily_limit, drawdown_limit = limits
        try:
            key = day_key(now.astimezone(timezone.utc))
        except (ValueError, OverflowError):
            return BrakeStatus(False, False, "invalid_time")
        daily_base_on = flag_is_on(env, DAILY_BASE_ENV)
        day_transfers = None
        day_open = None
        defer_daily = False
        if self._store.get_flag(DAY_FLAG) != key or _money(self._store.get_flag(DAY_EQUITY_FLAG)) is None:
            if daily_base_on:
                # Empty or restarted state. Never copy the current equity: that hides today's loss.
                # A missing deal read defers only this daily base. Drawdown still runs below.
                base = reconstruct_daily_base(balance, closed_pnl, transfers)
                if base is None:
                    defer_daily = True
                else:
                    day_transfers = _money(transfers)
                    self._store.set_flag(DAY_FLAG, key)
                    self._store.set_flag(DAY_EQUITY_FLAG, format(base, "f"))
                    self._store.set_flag(DAY_TRANSFERS_FLAG, format(day_transfers, "f"))
                    day_open = base
            else:
                self._store.set_flag(DAY_FLAG, key)
                self._store.set_flag(DAY_EQUITY_FLAG, format(equity, "f"))
                day_open = equity
        else:
            day_open = _money(self._store.get_flag(DAY_EQUITY_FLAG))
            if daily_base_on:
                day_transfers = _money(self._store.get_flag(DAY_TRANSFERS_FLAG))
        start = _money(self._store.get_flag(START_FLAG))
        if start is None:
            start = self._configured_start if self._configured_start is not None else equity
            self._store.set_flag(START_FLAG, format(start, "f"))
        if start is None or start <= 0:
            return BrakeStatus(False, False, "equity_unavailable")
        if not defer_daily:
            if day_open is None or day_open <= 0:
                return BrakeStatus(False, False, "equity_unavailable")
            loss = day_open - equity
            if daily_base_on:
                # Transfers since 17:00 are in both the balance and the equity. Adding them back
                # keeps a deposit from hiding the loss that the reconstructed base already removed.
                loss += Decimal(0) if day_transfers is None else day_transfers
            if loss >= daily_limit:
                self._halt("daily_loss")
                return BrakeStatus(False, True, "daily_loss")
        if start - equity >= drawdown_limit:
            self._halt("drawdown")
            return BrakeStatus(False, True, "drawdown")
        if defer_daily:
            return BrakeStatus(False, False, "equity_unavailable")
        return BrakeStatus(True, False, None)


def _stored(store, key):
    try:
        value = store.get_flag(key)
    except Exception:  # noqa: BLE001 - the startup log must not raise
        return "none"
    if not isinstance(value, str):
        return "none"
    text = value.strip()
    if not text or any(ch.isspace() for ch in text):
        return "none"
    return text


def _equity_fields(reader):
    try:
        got = reader() if reader is not None else None
    except Exception:  # noqa: BLE001 - a failed equity read still logs the stored brakes
        return "none", "none"
    if not isinstance(got, tuple) or len(got) != 2:
        return "none", "none"
    amount = _money(got[0])
    code = got[1].strip().upper() if isinstance(got[1], str) else ""
    equity = "none" if amount is None else format(amount, "f")
    currency = code if code in ACCOUNT_CURRENCIES else "none"
    return equity, currency


def _daily_text(currency, daily_limit):
    amount = _money(daily_limit)
    if amount is not None:
        return format(amount, "f")
    if currency in ACCOUNT_CURRENCIES:
        brakes = ExnessBrakes.from_env(MemoryFlags(), os.environ)
        if brakes is not None:
            limits = brakes._limits(currency)
            if limits is not None:
                return format(limits[0], "f")
    return "none"


def log_brake_state(store, equity_reader, daily_limit=None):
    """Una línea INFO del equity, el límite diario y el freno guardado. No escribe. Nunca lanza."""
    try:
        equity, currency = _equity_fields(equity_reader)
        BRAKE_LOG.info(
            "component=exness_brakes event=BRAKE_STATE equity=%s currency=%s brake_start=%s "
            "day_base=%s day=%s halt=%s halt_reason=%s daily_limit=%s",
            equity, currency, _stored(store, START_FLAG), _stored(store, DAY_EQUITY_FLAG),
            _stored(store, DAY_FLAG), "true" if _stored(store, HALT_FLAG) == "1" else "false",
            _stored(store, REASON_FLAG), _daily_text(currency, daily_limit))
    except Exception:  # noqa: BLE001 - el arranque sigue si el log falla
        return


def touch_link(store, *, fresh, at):
    """Solo el enlace y su hora. No lee el broker ni reescribe el freno."""
    try:
        stamp = at.isoformat() if hasattr(at, "isoformat") else None
        if not stamp:
            return
        store.set_flag(LINK_FLAG, "1" if fresh else "0")
        store.set_flag(LINK_AT_FLAG, stamp)
    except Exception:  # noqa: BLE001 - un fallo al guardar no corta el ciclo
        return


def publish_runtime_state(store, *, equity, currency, fresh, at, marks, daily_limit, log=True):
    """Deja BRAKE_STATE en el log y en la bandera, más el enlace y las marcas. No cambia el freno ni manda órdenes."""
    if log:
        log_brake_state(store, lambda: (equity, currency), daily_limit=daily_limit)
    try:
        code = currency.strip().upper() if isinstance(currency, str) else ""
        if code not in ACCOUNT_CURRENCIES:
            code = "none"
        stamp = at.isoformat() if hasattr(at, "isoformat") else None
        amount = _money(equity)
        limit = _money(daily_limit)
        store.set_flag(STATE_FLAG, json.dumps({
            "equity": None if amount is None else format(amount, "f"),
            "currency": code, "daily": None if limit is None else format(limit, "f"),
            "halt": _stored(store, HALT_FLAG) == "1", "at": stamp,
        }, separators=(",", ":")))
        store.set_flag(LINK_FLAG, "1" if fresh else "0")
        if stamp:
            store.set_flag(LINK_AT_FLAG, stamp)
        store.set_flag(LIVE_FLAG, json.dumps({"at": stamp, "positions": marks}, separators=(",", ":")))
    except Exception:  # noqa: BLE001 - un fallo al guardar no corta el ciclo
        return
