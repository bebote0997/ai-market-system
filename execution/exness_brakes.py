"""Brakes for an Exness account. Floor side. Amounts are in account currency.

USD defaults: 10 day, 50 from the start. USC defaults: 200 day, 1000 from the start
(100 USC = 1 USD; the same 2% and 10% of a 10,000 USC balance as 10 and 50 USD on 500 USD).
Both halt until ``clear_halt`` is called with ``RESUME_EXNESS``. Any other currency is refused.
"""
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
import hashlib
import json
import logging
import os
from pathlib import Path
import sqlite3
from typing import Optional, Protocol

from execution.daily_loss_limit import day_key, trading_pnl


LOG = logging.getLogger("ai_floor.exness")
BRAKE_LOG = logging.getLogger("ai_floor.exness_brakes")
try:
    from execution.account_log import install_account_filter
    install_account_filter()
except Exception:  # noqa: BLE001 - logging must not block the brakes
    pass
DAILY_ENV, DRAWDOWN_ENV = "AI_FLOOR_EXNESS_DAILY_LOSS_USD", "AI_FLOOR_EXNESS_MAX_DRAWDOWN_USD"
START_ENV = "AI_FLOOR_EXNESS_START_BALANCE"
DEFAULT_DAILY, DEFAULT_DRAWDOWN = Decimal("10"), Decimal("50")
USC_DAILY, USC_DRAWDOWN = Decimal("200"), Decimal("1000")
ACCOUNT_CURRENCIES = ("USD", "USC")
RESUME_PHRASE = "RESUME_EXNESS"
RESUME_PHRASE_2 = "RESUME_EXNESS_2"
HALT_FLAG, REASON_FLAG = "exness_brake_halt", "exness_brake_reason"
DAY_FLAG, DAY_EQUITY_FLAG = "exness_brake_day", "exness_brake_day_equity"
# Daily base writes this only while AI_FLOOR_EXNESS_DAILY_BASE is exactly "1".
# Transfer detection writes it only while AI_FLOOR_TRANSFER_DETECT is exactly "1".
# With both flags off, evaluate does not read it.
DAY_TRANSFERS_FLAG = "exness_brake_day_transfers"
DAILY_BASE_ENV = "AI_FLOOR_EXNESS_DAILY_BASE"
_CASH_TYPES = frozenset({"balance", "deposit", "withdrawal", "transfer", "credit"})
LAST_BALANCE_FLAG = "exness_last_balance"
LAST_EQUITY_FLAG = "exness_last_equity"
LAST_CURRENCY_FLAG = "exness_last_currency"
LAST_READ_FLAG = "exness_last_read_at"
START_FLAG = "exness_brake_start"
PCT_BRAKES_ENV = "AI_FLOOR_PCT_BRAKES"
DAILY_PCT_ENV = "AI_FLOOR_DAILY_LOSS_PCT"
DRAWDOWN_PCT_ENV = "AI_FLOOR_MAX_DRAWDOWN_PCT"
# Percent points of the real start base. Pending the CEO. 2 and 10 match 200/1000 on 10,000 USC.
DEFAULT_DAILY_LOSS_PCT = Decimal("2")
DEFAULT_MAX_DRAWDOWN_PCT = Decimal("10")
MAX_DAILY_LOSS_PCT = Decimal("20")
MAX_DRAWDOWN_PCT = Decimal("50")
# Percentage anchor. Never written into START_FLAG, so toggling the flag cannot move the fixed base.
PCT_START_FLAG = "exness_brake_pct_start"
BLOCK_FLAG = "exness_brake_block"
START_TRANSFERS_FLAG = "exness_brake_transfers"
TRANSFER_IDS_FLAG = "exness_brake_transfer_ids"
BALANCE_MARK_FLAG = "exness_brake_balance_mark"
DEAL_IDS_FLAG = "exness_brake_seen_deals"
DAY_UNRECONCILED_FLAG = "exness_brake_day_unreconciled"
START_UNRECONCILED_FLAG = "exness_brake_unreconciled"
ANOMALY_FLAG = "exness_brake_anomaly"
NOTICE_FLAG = "exness_brake_notice"
DETECT_ENV = "AI_FLOOR_TRANSFER_DETECT"
TRANSFER_MIN = Decimal("50")
CASH_TOLERANCE = Decimal("1")
SOURCE_FRESH_SECONDS = 60
CASH_TYPES = frozenset({"balance", "withdrawal", "deposit", "credit", "transfer", "inout"})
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


def transfer_detect_enabled(env=None):
    """Exactly ``AI_FLOOR_TRANSFER_DETECT=1``. Unset, or any other value, is off. Off writes nothing."""
    return flag_is_on(env, DETECT_ENV)


def transfer_identity(start, previous_balance, balance, amount):
    """Id of one balance move. It does not include the clock of the reading."""
    raw = "|".join((
        start.astimezone(timezone.utc).isoformat(),
        format(previous_balance, "f"),
        format(balance, "f"),
        format(amount, "f"),
    ))
    return hashlib.sha256(raw.encode("ascii")).hexdigest()[:32]


class DealSource:
    """A live deal read. A cache list is not a source."""

    def __init__(self, deals, fetched_at, *, live=False, complete=True):
        self.deals = list(deals) if isinstance(deals, (list, tuple)) else []
        self.fetched_at = fetched_at
        self.live = live is True
        self.complete = complete is True


def _stamp(value):
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        stamp = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if stamp.tzinfo is None or stamp.utcoffset() is None:
        return None
    return stamp.astimezone(timezone.utc)


def _balance_mark(store):
    try:
        raw = store.get_flag(BALANCE_MARK_FLAG)
    except Exception:  # noqa: BLE001
        return None
    if not isinstance(raw, str) or not raw.startswith("{"):
        return None
    try:
        parsed = json.loads(raw)
    except ValueError:
        return None
    if not isinstance(parsed, dict):
        return None
    balance = _money(parsed.get("balance"))
    stamp = _stamp(parsed.get("at"))
    if balance is None or stamp is None:
        return None
    return stamp, balance


def _leg(deal, key):
    raw = deal.get(key) if isinstance(deal, dict) else None
    if isinstance(raw, dict):
        raw = raw.get("amount")
    return _money(raw) or Decimal(0)


def _deal_pnl_between(deals, start, end):
    """Closed-deal profit + swap + commission with a time inside (start, end]."""
    total = Decimal(0)
    if not isinstance(deals, list):
        return total
    for deal in deals:
        if not isinstance(deal, dict):
            continue
        stamp = _stamp(deal.get("event_time") or deal.get("create_time"))
        if stamp is None or stamp < start or stamp > end:
            continue
        total += _leg(deal, "profit") + _leg(deal, "swap") + _leg(deal, "commission")
    return total


def _write_mark(store, balance, now):
    store.set_flag(BALANCE_MARK_FLAG, json.dumps(
        {"balance": format(balance, "f"), "at": now.astimezone(timezone.utc).isoformat()},
        separators=(",", ":")))


def _source_fresh(source, now):
    if not isinstance(source, DealSource) or not source.live or not source.complete:
        return False
    fetched = source.fetched_at
    if not isinstance(fetched, datetime) or fetched.tzinfo is None or fetched.utcoffset() is None:
        return False
    age = (now - fetched.astimezone(timezone.utc)).total_seconds()
    # A response a few seconds after the poll clock is still this reading.
    return -5 <= age <= SOURCE_FRESH_SECONDS


def anchor_deal_source(rows, received, *, complete):
    """Freshness is only the API response clock. An old deal does not age the read."""
    return DealSource(rows, received, live=True, complete=complete)


def _is_cash(deal):
    return str(deal.get("type") or "").strip().lower() in CASH_TYPES


def _deal_id(deal):
    raw = deal.get("deal_id") or deal.get("id")
    if raw not in (None, ""):
        return str(raw)
    parts = (
        str(deal.get("type") or ""),
        str(deal.get("event_time") or deal.get("create_time") or ""),
        str(deal.get("position_id") or ""),
        format(_leg(deal, "profit"), "f"),
        format(_leg(deal, "swap"), "f"),
        format(_leg(deal, "commission"), "f"),
    )
    return hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()[:24]


def _window_sums(deals, start, end, seen):
    """Trading P/L and cash moves with ``start <= t <= end``. Seen deal ids are skipped."""
    trading, cash, ids = Decimal(0), Decimal(0), []
    for deal in deals or ():
        if not isinstance(deal, dict):
            continue
        stamp = _stamp(deal.get("event_time") or deal.get("create_time"))
        if stamp is None or stamp < start or stamp > end:
            continue
        ident = _deal_id(deal)
        if ident in seen:
            continue
        amount = _leg(deal, "profit") + _leg(deal, "swap") + _leg(deal, "commission")
        ids.append(ident)
        if _is_cash(deal):
            cash += amount
        else:
            trading += amount
    return trading, cash, ids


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
    """``(closed_net, transfers, cash_deals)`` at or after ``since``, or None when a row is incomplete.

    Closed net is profit + commission + swap. Confirmed cash transfers are not P/L.
    ``cash_deals`` is ``(deal_id, amount)`` for each cash row in ``transfers``. An empty list is
    ``(0, 0, [])``: the read happened and nothing moved. ``None`` means do not invent a daily base.
    """
    if not isinstance(since, datetime) or since.tzinfo is None or since.utcoffset() is None:
        return None
    if deals is None:
        return None
    since = since.astimezone(timezone.utc)
    closed = Decimal(0)
    transfers = Decimal(0)
    cash_deals = []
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
            cash_deals.append((_deal_id(deal), amount))
            continue
        if kind != "close":
            continue
        net = close_deal_net(deal)
        if net is None:
            return None
        closed += net
    return closed, transfers, cash_deals


def _cash_deal_rows(transfer_deals, transfer_ids, reconstructed):
    """``(deal_id, amount)`` rows. One bare id uses the reconstructed total as its amount."""
    rows = []
    bare = []
    for item in list(transfer_deals or ()) + list(transfer_ids or ()):
        if isinstance(item, str) and item:
            bare.append(item)
            continue
        if isinstance(item, (tuple, list)) and len(item) == 2:
            ident, part = item
            part = _money(part)
            if isinstance(ident, str) and ident and part is not None:
                rows.append((ident, part))
    known = {ident for ident, _part in rows}
    if not rows and len(bare) == 1 and reconstructed is not None:
        return [(bare[0], reconstructed)]
    for ident in bare:
        if ident not in known:
            rows.append((ident, Decimal(0)))
    return rows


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


def pct_brakes_enabled(env):
    """Exact ``1`` only. ``env`` is a Mapping, including ``os.environ``."""
    try:
        return env.get(PCT_BRAKES_ENV) == "1"
    except Exception:  # noqa: BLE001 - a broken mapping stays on the fixed brakes
        return False


def _pcts_ok(daily_pct, drawdown_pct):
    """Daily loss in (0, 20], max drawdown in (0, 50], and daily does not exceed drawdown."""
    if daily_pct is None or drawdown_pct is None:
        return False
    if daily_pct <= 0 or daily_pct > MAX_DAILY_LOSS_PCT:
        return False
    if drawdown_pct <= 0 or drawdown_pct > MAX_DRAWDOWN_PCT:
        return False
    return daily_pct <= drawdown_pct


def _env_pct(raw, default, ceiling):
    """Percent points. Empty keeps ``default``. ``2`` means 2 percent. Outside (0, ceiling] is invalid."""
    if raw is None or (isinstance(raw, str) and not str(raw).strip()):
        return default
    parsed = _money(raw)
    if parsed is None or parsed <= 0 or parsed > ceiling:
        return None
    return parsed


@dataclass(frozen=True)
class BrakeStatus:
    entry_allowed: bool
    flatten: bool
    reason: Optional[str]


class ExnessBrakes:
    def __init__(self, store, *, daily_usd=DEFAULT_DAILY, drawdown_usd=DEFAULT_DRAWDOWN, start_balance=None,
                 pct_brakes=False, daily_pct=None, drawdown_pct=None, resume_phrase=None):
        self._store = store
        self.daily_usd = daily_usd
        self.drawdown_usd = drawdown_usd
        self._configured_start = start_balance
        self._pct_brakes = pct_brakes is True
        self._daily_pct = daily_pct
        self._drawdown_pct = drawdown_pct
        self._resume_phrase = resume_phrase if isinstance(resume_phrase, str) and resume_phrase else RESUME_PHRASE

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
        phrase = RESUME_PHRASE
        from execution.panel_polish import polish_enabled
        if polish_enabled(env):
            try:
                role = env.get("AI_FLOOR_ACCOUNT_ROLE")
            except Exception:  # noqa: BLE001 - a broken mapping keeps the account 1 phrase
                role = None
            if role == "cuenta2":
                phrase = RESUME_PHRASE_2
        if not pct_brakes_enabled(env):
            return cls(store, daily_usd=daily, drawdown_usd=drawdown, start_balance=start,
                       resume_phrase=phrase)
        daily_pct = _env_pct(env.get(DAILY_PCT_ENV), DEFAULT_DAILY_LOSS_PCT, MAX_DAILY_LOSS_PCT)
        drawdown_pct = _env_pct(env.get(DRAWDOWN_PCT_ENV), DEFAULT_MAX_DRAWDOWN_PCT, MAX_DRAWDOWN_PCT)
        explicit_daily_pct = env.get(DAILY_PCT_ENV) not in (None, "")
        explicit_drawdown_pct = env.get(DRAWDOWN_PCT_ENV) not in (None, "")
        if (explicit_daily_pct and daily_pct is None) or (explicit_drawdown_pct and drawdown_pct is None):
            return None
        if not _pcts_ok(daily_pct, drawdown_pct):
            return None
        return cls(store, daily_usd=daily, drawdown_usd=drawdown, start_balance=start,
                   pct_brakes=True, daily_pct=daily_pct, drawdown_pct=drawdown_pct,
                   resume_phrase=phrase)

    def confirmed_start_base(self, confirmed_deposit=None):
        """Real deposit for percentage brakes. The env start wins. Never ``START_FLAG`` and never live equity.

        ``AI_FLOOR_EXNESS_START_BALANCE`` is required for the running broker: it does not pass
        ``confirmed_deposit``. That argument is for a caller that already holds a confirmed deposit.
        A deposit seen once is kept on ``PCT_START_FLAG`` only.
        """
        if self._configured_start is not None and self._configured_start > 0:
            return self._configured_start
        deposit = _money(confirmed_deposit)
        if deposit is not None and deposit > 0:
            return deposit
        stored = _money(self._store.get_flag(PCT_START_FLAG))
        if stored is not None and stored > 0:
            return stored
        return None

    def percentage_limits(self, currency, start):
        """``(daily, drawdown)`` in account currency, or None when the currency, base, or percents are unusable."""
        code = currency.strip().upper() if isinstance(currency, str) else ""
        if code not in ACCOUNT_CURRENCIES:
            return None
        base = _money(start)
        if base is None or base <= 0:
            return None
        daily_pct = self._daily_pct if self._daily_pct is not None else DEFAULT_DAILY_LOSS_PCT
        drawdown_pct = self._drawdown_pct if self._drawdown_pct is not None else DEFAULT_MAX_DRAWDOWN_PCT
        if not _pcts_ok(daily_pct, drawdown_pct):
            return None
        return base * daily_pct / Decimal(100), base * drawdown_pct / Decimal(100)

    def effective_limits(self, currency, confirmed_deposit=None):
        """Limits ``evaluate`` will apply. Fixed amounts when percentage mode is off."""
        if not self._pct_brakes:
            return self._limits(currency)
        base = self.confirmed_start_base(confirmed_deposit)
        if base is None:
            return None
        return self.percentage_limits(currency, base)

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
        if confirm != self._resume_phrase:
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

    def evaluate(self, equity, currency, now, *, confirmed_deposit=None, env=None,
                 balance=None, closed_pnl=None, transfers=None, transfer_ids=None,
                 transfer_deals=None):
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
        pct_base = None
        if self._pct_brakes:
            daily_pct = self._daily_pct if self._daily_pct is not None else DEFAULT_DAILY_LOSS_PCT
            drawdown_pct = self._drawdown_pct if self._drawdown_pct is not None else DEFAULT_MAX_DRAWDOWN_PCT
            if not _pcts_ok(daily_pct, drawdown_pct):
                return BrakeStatus(False, False, "pct_config_invalid")
            pct_base = self.confirmed_start_base(confirmed_deposit)
            if pct_base is None:
                return self._block_unconfirmed()
            limits = self.percentage_limits(currency, pct_base)
            if limits is None:
                return BrakeStatus(False, False, "pct_config_invalid")
            self._remember_pct_base(pct_base)
        daily_limit, drawdown_limit = limits
        try:
            key = day_key(now.astimezone(timezone.utc))
        except (ValueError, OverflowError):
            return BrakeStatus(False, False, "invalid_time")
        detect = transfer_detect_enabled(env)
        daily_base_on = flag_is_on(env, DAILY_BASE_ENV)
        defer_daily = False
        day_transfers = Decimal(0)
        day_open = None
        missing_day = (self._store.get_flag(DAY_FLAG) != key
                       or _money(self._store.get_flag(DAY_EQUITY_FLAG)) is None)
        if missing_day:
            if daily_base_on:
                # Empty or restarted state. Never copy the current equity: that hides today's loss.
                # A missing deal read defers only this daily base. Drawdown still runs below.
                base = reconstruct_daily_base(balance, closed_pnl, transfers)
                if base is None:
                    defer_daily = True
                    day_transfers = None
                else:
                    day_transfers = _money(transfers)
                    if detect:
                        day_transfers = self._seed_reconstructed_transfers(
                            day_transfers, balance, now, transfer_deals, transfer_ids)
                    self._store.set_flag(DAY_FLAG, key)
                    self._store.set_flag(DAY_EQUITY_FLAG, format(base, "f"))
                    self._store.set_flag(DAY_TRANSFERS_FLAG, format(day_transfers, "f"))
                    day_open = base
                    if detect:
                        self._store.set_flag(DAY_UNRECONCILED_FLAG, "0")
            else:
                self._store.set_flag(DAY_FLAG, key)
                self._store.set_flag(DAY_EQUITY_FLAG, format(equity, "f"))
                if detect:
                    self._store.set_flag(DAY_TRANSFERS_FLAG, "0")
                    self._store.set_flag(DAY_UNRECONCILED_FLAG, "0")
                day_open = equity
                day_transfers = Decimal(0)
        else:
            day_open = _money(self._store.get_flag(DAY_EQUITY_FLAG))
            if daily_base_on:
                day_transfers = _money(self._store.get_flag(DAY_TRANSFERS_FLAG))
            elif detect:
                day_transfers = self._net_transfers(DAY_TRANSFERS_FLAG)
            else:
                day_transfers = Decimal(0)
        if self._pct_brakes:
            # Drawdown hangs on the deposit. The fixed-mode anchor in START_FLAG stays as it was.
            start = pct_base
        else:
            start = _money(self._store.get_flag(START_FLAG))
            if start is None:
                start = self._configured_start if self._configured_start is not None else equity
                self._store.set_flag(START_FLAG, format(start, "f"))
        if daily_base_on:
            if start is None or start <= 0:
                return BrakeStatus(False, False, "equity_unavailable")
            if not defer_daily:
                if day_open is None or day_open <= 0:
                    return BrakeStatus(False, False, "equity_unavailable")
                moved = Decimal(0) if day_transfers is None else day_transfers
                if detect:
                    credit, naked = self._notice_parts()
                    if credit > 0 and naked > 0:
                        moved = moved + credit
                loss = day_open - equity + moved
                if loss >= daily_limit:
                    self._halt("daily_loss")
                    return BrakeStatus(False, True, "daily_loss")
            if detect or self._pct_brakes:
                cycle_transfers = self._net_transfers(START_TRANSFERS_FLAG) if detect else Decimal(0)
                if cycle_transfers is None:
                    cycle_transfers = Decimal(0)
                cycle_pnl = trading_pnl(equity, start, cycle_transfers)
                if detect:
                    credit, naked = self._notice_parts()
                    if credit > 0 and naked > 0:
                        cycle_pnl = trading_pnl(equity, start, cycle_transfers + credit)
                if cycle_pnl is None:
                    return BrakeStatus(False, False, "equity_unavailable")
                if cycle_pnl <= -drawdown_limit:
                    self._halt("drawdown")
                    return BrakeStatus(False, True, "drawdown")
            elif start - equity >= drawdown_limit:
                self._halt("drawdown")
                return BrakeStatus(False, True, "drawdown")
            if defer_daily:
                return BrakeStatus(False, False, "equity_unavailable")
            return BrakeStatus(True, False, None)
        cycle_transfers = self._net_transfers(START_TRANSFERS_FLAG) if detect else Decimal(0)
        if day_open is None or start is None or day_open <= 0 or start <= 0:
            return BrakeStatus(False, False, "equity_unavailable")
        if day_transfers is None:
            day_transfers = Decimal(0)
        if cycle_transfers is None:
            cycle_transfers = Decimal(0)
        day_pnl = trading_pnl(equity, day_open, day_transfers)
        cycle_pnl = trading_pnl(equity, start, cycle_transfers)
        if detect:
            credit, naked = self._notice_parts()
            if credit > 0 and naked > 0:
                day_pnl = trading_pnl(equity, day_open, day_transfers + credit)
                cycle_pnl = trading_pnl(equity, start, cycle_transfers + credit)
        if day_pnl is None or cycle_pnl is None:
            return BrakeStatus(False, False, "equity_unavailable")
        if day_pnl <= -daily_limit:
            self._halt("daily_loss")
            return BrakeStatus(False, True, "daily_loss")
        if cycle_pnl <= -drawdown_limit:
            self._halt("drawdown")
            return BrakeStatus(False, True, "drawdown")
        return BrakeStatus(True, False, None)

    def _seed_reconstructed_transfers(self, reconstructed, balance, now, transfer_deals, transfer_ids):
        """Today's cash total replaces the day bucket. Fresh deals also enter the cycle bucket.

        ``DAY_TRANSFERS_FLAG`` is always today's reconstructed total. Yesterday's stored
        value is not reused. A deal id already in ``DEAL_IDS_FLAG`` was applied by
        ``note_balance`` and is not added to ``START_TRANSFERS_FLAG`` again. Every id is
        then remembered, and the balance mark moves forward when it is not already later.
        """
        amount = Decimal(0) if reconstructed is None else reconstructed
        rows = _cash_deal_rows(transfer_deals, transfer_ids, amount)
        seen = set(self._seen_deals())
        for ident, part in rows:
            if ident in seen or part == 0:
                continue
            self._credit_cycle_transfer(part, ident)
        self._remember_deals([ident for ident, _part in rows])
        bal = _money(balance)
        if bal is not None and isinstance(now, datetime) and now.tzinfo is not None and now.utcoffset() is not None:
            previous = _balance_mark(self._store)
            if previous is None or previous[0] <= now:
                _write_mark(self._store, bal, now)
        return amount

    def _credit_cycle_transfer(self, amount, transfer_id):
        """Cycle half of ``record_transfer``. Does not touch the day bucket.

        The anchor is ``START_FLAG`` or ``PCT_START_FLAG``. The same ``transfer_id`` is applied once.
        """
        seen = self._seen_transfer_ids()
        if transfer_id and transfer_id in seen:
            return False
        moved = False
        if (_money(self._store.get_flag(START_FLAG)) is not None
                or _money(self._store.get_flag(PCT_START_FLAG)) is not None):
            current = self._net_transfers(START_TRANSFERS_FLAG)
            if current is None:
                current = Decimal(0)
            self._store.set_flag(START_TRANSFERS_FLAG, format(current + amount, "f"))
            moved = True
        if transfer_id:
            seen.append(transfer_id)
            self._store.set_flag(TRANSFER_IDS_FLAG, json.dumps(seen[-80:]))
        if moved:
            LOG.info("component=exness event=TRANSFER_RECORDED amount=%s", format(amount, "f"))
        return moved

    def _remember_pct_base(self, start):
        stored = _money(self._store.get_flag(PCT_START_FLAG))
        if stored != start:
            self._store.set_flag(PCT_START_FLAG, format(start, "f"))
        if self._store.get_flag(BLOCK_FLAG) is not None:
            self._store.set_flag(BLOCK_FLAG, None)

    def _block_unconfirmed(self):
        """Entries stay closed. The fixed start flag is not written and nothing is flattened."""
        if self._store.get_flag(BLOCK_FLAG) != "start_base_unconfirmed":
            LOG.warning("component=exness event=BRAKE_BLOCK reason=start_base_unconfirmed")
            self._store.set_flag(BLOCK_FLAG, "start_base_unconfirmed")
        return BrakeStatus(False, False, "start_base_unconfirmed")

    def _net_transfers(self, key):
        try:
            raw = self._store.get_flag(key)
        except Exception:  # noqa: BLE001 - an unreadable flag is zero, and the brake still runs
            return None
        if raw is None or (isinstance(raw, str) and not raw.strip()):
            return Decimal(0)
        return _money(raw)

    def _seen_transfer_ids(self):
        try:
            raw = self._store.get_flag(TRANSFER_IDS_FLAG)
        except Exception:  # noqa: BLE001
            return []
        if not isinstance(raw, str) or not raw.startswith("["):
            return []
        try:
            parsed = json.loads(raw)
        except ValueError:
            return []
        if not isinstance(parsed, list):
            return []
        return [item for item in parsed if isinstance(item, str) and item]
    def record_transfer(self, amount, now, transfer_id=None):
        """Remember a deposit (+) or withdrawal (−) so the brakes and the P/L ignore it.

        The sign matches ``daily_loss_limit.record_transfer``. The same ``transfer_id`` is applied once.
        The day bucket moves only after that day's base exists. The cycle bucket moves once either the
        fixed start or the percentage anchor exists. With percentage mode off, only the fixed start counts.
        """
        amount = _money(amount)
        if amount is None or amount == 0:
            raise ValueError("amount must be a non-zero number")
        if not isinstance(now, datetime) or now.tzinfo is None or now.utcoffset() is None:
            raise ValueError("now must be a timezone-aware datetime")
        if transfer_id is not None and (not isinstance(transfer_id, str) or not transfer_id.strip()):
            raise ValueError("transfer_id")
        seen = self._seen_transfer_ids()
        if transfer_id and transfer_id in seen:
            return False
        moved = False
        key = day_key(now.astimezone(timezone.utc))
        if self._store.get_flag(DAY_FLAG) == key and _money(self._store.get_flag(DAY_EQUITY_FLAG)) is not None:
            current = self._net_transfers(DAY_TRANSFERS_FLAG)
            if current is None:
                current = Decimal(0)
            self._store.set_flag(DAY_TRANSFERS_FLAG, format(current + amount, "f"))
            moved = True
        if self._credit_cycle_transfer(amount, transfer_id):
            moved = True
        elif moved:
            LOG.info("component=exness event=TRANSFER_RECORDED amount=%s", format(amount, "f"))
        return moved

    def _seen_deals(self):
        try:
            raw = self._store.get_flag(DEAL_IDS_FLAG)
        except Exception:  # noqa: BLE001
            return []
        if not isinstance(raw, str) or not raw.startswith("["):
            return []
        try:
            parsed = json.loads(raw)
        except ValueError:
            return []
        return [item for item in parsed if isinstance(item, str) and item] if isinstance(parsed, list) else []

    def _remember_deals(self, ids):
        if not ids:
            return
        seen = self._seen_deals()
        for ident in ids:
            if ident not in seen:
                seen.append(ident)
        self._store.set_flag(DEAL_IDS_FLAG, json.dumps(seen[-200:]))

    def _close_window(self, balance, now, ids):
        self._remember_deals(ids)
        _write_mark(self._store, balance, now)

    def note_balance(self, balance, source, now):
        """Balance change versus live deals. Off, or a stale source, writes nothing new.

        Only an explicit cash deal is a transfer. A jump with no cash deal stays in P/L,
        raises a notice and blocks new entries. It does not close a position or move SL/TP.
        A later cash deal for that amount is a transfer. A later trade deal for that
        amount only clears the notice. A drop with no cash deal is a loss.
        """
        if not transfer_detect_enabled():
            return None
        balance = _money(balance)
        if balance is None:
            return None
        if not isinstance(now, datetime) or now.tzinfo is None or now.utcoffset() is None:
            return None
        previous = _balance_mark(self._store)
        if previous is None:
            _write_mark(self._store, balance, now)
            return None
        start, previous_balance = previous
        if now <= start:
            return None
        if not _source_fresh(source, now):
            LOG.info("component=exness event=TRANSFER_SOURCE_STALE")
            return None
        trading, cash, ids = _window_sums(source.deals, start, now, set(self._seen_deals()))
        change = balance - previous_balance
        # The balance already moved. A trade deal that was late explains that jump.
        if abs(change) <= CASH_TOLERANCE and self._clear_late_trade(source.deals, now):
            self._close_window(balance, now, ids)
            return None
        # The book has not caught up with a trading loss yet. Keep the window open.
        if trading < 0 and change > trading and change < TRANSFER_MIN:
            return None
        moved = change - trading
        if abs(cash) >= TRANSFER_MIN:
            if abs(moved) <= CASH_TOLERANCE and self._cash_explains_notice(cash):
                self._reconcile_cash(cash, now, start, previous_balance, balance, ids)
                return cash
            if abs(moved) <= CASH_TOLERANCE or (moved > 0) != (cash > 0) or abs(moved) < TRANSFER_MIN:
                self._store.set_flag(ANOMALY_FLAG, json.dumps(
                    {"amount": format(cash, "f"), "at": now.astimezone(timezone.utc).isoformat()},
                    separators=(",", ":")))
                LOG.info("component=exness event=TRANSFER_ANOMALY amount=%s moved=%s",
                         format(cash, "f"), format(moved, "f"))
                self._close_window(balance, now, ids)
                return None
            ident = transfer_identity(start, previous_balance, balance, cash)
            if ident not in self._seen_transfer_ids():
                self.record_transfer(cash, now, transfer_id=ident)
                LOG.info("component=exness event=TRANSFER_DETECTED amount=%s id=%s", format(cash, "f"), ident)
            self._clear_matched_notice(cash, now)
            self._close_window(balance, now, ids)
            return cash
        if abs(moved) >= TRANSFER_MIN:
            self._note_jump(moved, now, start)
            LOG.info("component=exness event=TRANSFER_UNRECONCILED amount=%s", format(moved, "f"))
            self._close_window(balance, now, ids)
            return None
        self._close_window(balance, now, ids)
        return None

    def entry_block_reason(self):
        """Why a new entry is refused. None when the flag is off or the book is reconciled.

        This does not flatten and does not touch an open position, its stop or its target.
        """
        if not transfer_detect_enabled():
            return None
        credit, naked = self._notice_parts()
        if credit == 0 and naked == 0:
            return None
        return "balance_unreconciled"

    def refuse_new_entry(self):
        """Log and return the entry block. Does not close, and does not move SL or TP."""
        reason = self.entry_block_reason()
        if reason:
            LOG.warning("component=exness event=ORDER_REFUSED reason=%s", reason)
        return reason

    def clear_unreconciled(self):
        """Operator clear when the cash deal never arrives. Also write LIBRO_AJUSTES, outside the DB."""
        self._store.set_flag(NOTICE_FLAG, None)
        LOG.info("component=exness event=BALANCE_UNRECONCILED_CLEARED actor=operator")

    def _notice_parts(self):
        try:
            raw = self._store.get_flag(NOTICE_FLAG)
        except Exception:  # noqa: BLE001
            return Decimal(0), Decimal(0)
        if not isinstance(raw, str) or not raw.startswith("{"):
            return Decimal(0), Decimal(0)
        try:
            parsed = json.loads(raw)
        except ValueError:
            return Decimal(0), Decimal(0)
        if not isinstance(parsed, dict):
            return Decimal(0), Decimal(0)
        credit = _money(parsed.get("credit"))
        naked = _money(parsed.get("naked_loss")) or Decimal(0)
        if credit is None and parsed.get("amount") is not None:
            amount = _money(parsed.get("amount")) or Decimal(0)
            credit = amount if amount > 0 else Decimal(0)
        if credit is None:
            credit = Decimal(0)
        return credit, naked

    def _notice_since(self):
        try:
            raw = self._store.get_flag(NOTICE_FLAG)
        except Exception:  # noqa: BLE001
            return None
        if not isinstance(raw, str) or not raw.startswith("{"):
            return None
        try:
            parsed = json.loads(raw)
        except ValueError:
            return None
        if not isinstance(parsed, dict):
            return None
        return _stamp(parsed.get("since"))

    def _write_notice(self, credit, naked, now, since=None):
        if credit == 0 and naked == 0:
            self._store.set_flag(NOTICE_FLAG, None)
            return
        stamp = since if isinstance(since, datetime) else (self._notice_since() or now)
        self._store.set_flag(NOTICE_FLAG, json.dumps(
            {"credit": format(credit, "f"), "naked_loss": format(naked, "f"),
             "at": now.astimezone(timezone.utc).isoformat(),
             "since": stamp.astimezone(timezone.utc).isoformat()},
            separators=(",", ":")))

    def _note_jump(self, moved, now, since):
        credit, naked = self._notice_parts()
        if moved > 0:
            credit += moved
        else:
            naked += abs(moved)
        self._write_notice(credit, naked, now, since=self._notice_since() or since)

    def _clear_late_trade(self, deals, now):
        """A trade deal, not a cash deal, explains the open jump. P/L stays trading P/L."""
        credit, naked = self._notice_parts()
        since = self._notice_since()
        if since is None or (credit == 0 and naked == 0):
            return False
        seen = set(self._seen_deals())
        for deal in deals or ():
            if not isinstance(deal, dict) or _is_cash(deal):
                continue
            stamp = _stamp(deal.get("event_time") or deal.get("create_time"))
            if stamp is None or stamp < since or stamp > now:
                continue
            ident = _deal_id(deal)
            if ident in seen:
                continue
            amount = _leg(deal, "profit") + _leg(deal, "swap") + _leg(deal, "commission")
            if credit > 0 and abs(amount - credit) <= CASH_TOLERANCE:
                credit = Decimal(0)
            elif naked > 0 and abs(amount + naked) <= CASH_TOLERANCE:
                naked = Decimal(0)
            else:
                continue
            self._remember_deals([ident])
            self._write_notice(credit, naked, now)
            LOG.info("component=exness event=TRANSFER_UNRECONCILED_CLEARED reason=late_trade amount=%s",
                     format(amount, "f"))
            return True
        return False

    def _cash_explains_notice(self, cash):
        credit, naked = self._notice_parts()
        if cash > 0 and credit > 0 and abs(credit - cash) <= CASH_TOLERANCE:
            return True
        return cash < 0 and naked > 0 and credit == 0 and abs(naked - abs(cash)) <= CASH_TOLERANCE

    def _clear_matched_notice(self, cash, now):
        credit, naked = self._notice_parts()
        if cash > 0 and credit > 0 and abs(credit - cash) <= CASH_TOLERANCE:
            credit = Decimal(0)
        elif cash < 0 and naked > 0 and abs(naked - abs(cash)) <= CASH_TOLERANCE:
            naked = Decimal(0)
        else:
            return
        self._write_notice(credit, naked, now)

    def _reconcile_cash(self, cash, now, start, previous_balance, balance, ids):
        ident = transfer_identity(start, previous_balance, balance, cash)
        if ident not in self._seen_transfer_ids():
            self.record_transfer(cash, now, transfer_id=ident)
        self._clear_matched_notice(cash, now)
        self._close_window(balance, now, ids)
        LOG.info("component=exness event=TRANSFER_RECONCILED amount=%s", format(cash, "f"))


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
            limits = brakes.effective_limits(currency) if brakes._pct_brakes else brakes._limits(currency)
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


def publish_runtime_state(store, *, equity, currency, fresh, at, marks, daily_limit, log=True,
                          drawdown_limit=None, block_reason=None):
    """Deja BRAKE_STATE en el log y en la bandera, más el enlace y las marcas. No cambia el freno ni manda órdenes.

    ``drawdown_limit`` and ``block_reason`` are written only when percentage mode passes them.
    Omitting both leaves the stored JSON the same as the fixed brakes.
    """
    if log:
        log_brake_state(store, lambda: (equity, currency), daily_limit=daily_limit)
    try:
        code = currency.strip().upper() if isinstance(currency, str) else ""
        if code not in ACCOUNT_CURRENCIES:
            code = "none"
        stamp = at.isoformat() if hasattr(at, "isoformat") else None
        amount = _money(equity)
        limit = _money(daily_limit)
        payload = {
            "equity": None if amount is None else format(amount, "f"),
            "currency": code, "daily": None if limit is None else format(limit, "f"),
            "halt": _stored(store, HALT_FLAG) == "1", "at": stamp,
        }
        drawdown = _money(drawdown_limit)
        if drawdown is not None:
            payload["drawdown"] = format(drawdown, "f")
        if block_reason:
            payload["block_reason"] = block_reason
        store.set_flag(STATE_FLAG, json.dumps(payload, separators=(",", ":")))
        store.set_flag(LINK_FLAG, "1" if fresh else "0")
        if stamp:
            store.set_flag(LINK_AT_FLAG, stamp)
        store.set_flag(LIVE_FLAG, json.dumps({"at": stamp, "positions": marks}, separators=(",", ":")))
    except Exception:  # noqa: BLE001 - un fallo al guardar no corta el ciclo
        return
