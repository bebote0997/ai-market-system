"""Exness Trader API adapter. The Floor decides; this class checks, sizes and hands one command to a transport.

Read-only unless ``AI_FLOOR_EXNESS_REAL_EXECUTION`` is exactly ``1`` and ``AI_FLOOR_EXNESS_REAL_CONFIRM`` is exactly
``EXNESS_REAL_AUTHORIZED``. ``REAL_EXECUTION_ENABLED`` stays False and does not arm this adapter.

A stale tick or a dropped WebSocket refuses new orders. The same idempotency key is never submitted twice.
"""
from datetime import datetime, time as datetime_time, timedelta, timezone
from zoneinfo import ZoneInfo
from decimal import ROUND_HALF_UP, Decimal
import logging
import time

from execution.broker_port import (ACCEPTED, REJECTED, UNKNOWN, BrokerGuardError, BrokerHealth, BrokerPosition,
                                   BrokerUnavailable, CloseResult, ModifyResult, OrderPlan, SubmitResult,
                                   approval_problem)
from execution.dxtrade_broker import real_execution_enabled
from execution.exness_brakes import ExnessBrakes, log_brake_state
from execution.exness_client import safe_detail
from execution.exness_sizing import RISK_FRACTION_CAP, account_risk_cap, capped_lots, on_step, size_lots, spread_cost
from execution.exness_transport import Command
from execution.friday_close import OPEN, friday_window, minutes_from_env
from execution.trade_duration import entries_blocked


LOG = logging.getLogger("ai_floor.exness")
BROKER_ENV = "AI_FLOOR_BROKER"
REAL_FLAG = "AI_FLOOR_EXNESS_REAL_EXECUTION"
REAL_CONFIRM_ENV = "AI_FLOOR_EXNESS_REAL_CONFIRM"
REAL_CONFIRM = "EXNESS_REAL_AUTHORIZED"
COMMISSION_ENV = "AI_FLOOR_EXNESS_COMMISSION_PER_LOT_SIDE"
STALE_ENV = "AI_FLOOR_EXNESS_QUOTE_STALE_SECONDS"
DEFAULT_STALE = 5
_NY = ZoneInfo("America/New_York")
# Daily rollover. Inclusive. Only an empty book skips the stale-quote alert.
_ROLLOVER_START = datetime_time(16, 58)
_ROLLOVER_END = datetime_time(17, 15)
CANDLE_BACKOFF_SECONDS = (0.1, 0.2, 0.4)  # at least the 100 ms Exness gap; not a retry of HTTP 429
ALLOWED = ("EURUSD", "GBPUSD", "USDJPY")


def _allowed_for(env):
    from execution.account2_controls import allowed_symbols
    return allowed_symbols(env)


def _session_bar(rows, opened, symbol):
    """One D1 bar from the M5 rows of a 17:00 NY session. None when the session is empty."""
    if not rows:
        return None
    from execution.session_combo import M5Bar
    high = max(row.high for row in rows)
    low = min(row.low for row in rows)
    return M5Bar(opened, rows[0].open, high, low, rows[-1].close, symbol)
_SECRET_ENV = ("EXN_PRIVATE_KEY", "EXN_API_KEY", "OANDA_PRACTICE_TOKEN", "OANDA_LIVE_TOKEN")


class _Redact(logging.Filter):
    def __init__(self, env):
        super().__init__()
        self._secrets = [env.get(key) for key in _SECRET_ENV if isinstance(env.get(key), str) and len(env.get(key)) >= 8]

    def filter(self, record):
        message = record.getMessage()
        cleaned = message
        for secret in self._secrets:
            cleaned = cleaned.replace(secret, "***")
        if cleaned != message:
            record.msg = cleaned
            record.args = ()
        return True


def _install_redaction(env):
    redact = _Redact(env)
    if redact not in LOG.filters:
        LOG.addFilter(redact)


def real_execution_armed(env):
    return env.get(REAL_FLAG) == "1" and env.get(REAL_CONFIRM_ENV) == REAL_CONFIRM


def broker_selected(env):
    return str(env.get(BROKER_ENV) or "oanda").strip().lower() == "exness"


def _stale_seconds(env):
    raw = str(env.get(STALE_ENV) or "").strip()
    if not raw:
        return DEFAULT_STALE
    if not raw.isdigit() or not 1 <= int(raw) <= 120:
        return None
    return int(raw)


def _commission(env):
    raw = env.get(COMMISSION_ENV)
    if raw is None or str(raw).strip() == "":
        return Decimal(0)
    try:
        value = Decimal(str(raw).strip())
    except (ArithmeticError, ValueError):
        return None
    return value if value.is_finite() and value >= 0 else None


def _fraction(value):
    if isinstance(value, bool) or not isinstance(value, Decimal) or not value.is_finite() or not 0 < value <= RISK_FRACTION_CAP:
        return None
    return value


def _sltp_ids(book, position_ref):
    """Order ids of sltp rows linked to this position. Unlinked working orders are left alone."""
    ref = str(position_ref)
    found = []
    for order_id, linked in getattr(book, "sltp_ids", ()) or ():
        if str(linked) == ref and str(order_id) not in found:
            found.append(str(order_id))
    for order in getattr(book, "orders", ()) or ():
        if str(getattr(order, "kind", "")).lower() != "sltp":
            continue
        linked = getattr(order, "position_id", None)
        if linked is not None and str(linked) == ref and str(order.ticket) not in found:
            found.append(str(order.ticket))
    return found


def _round(value, digits):
    return value.quantize(Decimal(1).scaleb(-digits), rounding=ROUND_HALF_UP)


def _exposure(book):
    """Positions and working orders. The quote is allowed to move between the two reads."""
    positions, orders, _quote = book.token()
    return positions, orders


class ExnessBroker:
    provider = "exness"

    def __init__(self, transport, *, env, brakes, clock=None, on_alert=None, sleep=None):
        if transport is None or brakes is None or _stale_seconds(env) is None:
            raise BrokerGuardError("exness transport, brakes or quote window is invalid")
        self._transport = transport
        self._env = env
        self._brakes = brakes
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._sleep = sleep or time.sleep
        self._on_alert = on_alert
        self._stale_alerted = False
        self._cache_reads = False
        self._read_cache = None
        self._daily_bars_cache = None
        self._daily_bars_source = "none"
        self._daily_bars_issue = None
        _install_redaction(env)
        try:
            from execution.account_log import install_account_filter, set_account_context
            set_account_context(env)
            install_account_filter()
        except Exception:  # noqa: BLE001 - logging must not block the broker
            pass

    def __repr__(self):
        return f"ExnessBroker(provider='exness', armed={real_execution_armed(self._env)!r})"

    @property
    def flag_store(self):
        """Durable flags shared with the brakes. The session combo keeps its day state here."""
        return self._brakes._store

    def _now(self):
        now = self._clock()
        if not isinstance(now, datetime) or now.tzinfo is None:
            raise BrokerGuardError("clock must return an aware datetime")
        return now.astimezone(timezone.utc)

    def _alert(self, kind, detail):
        detail = detail or {}
        level = detail.get("severity")
        if level in ("HIGH", "CRITICAL"):
            LOG.warning("component=exness event=%s severity=%s reason=%s", kind, level, detail.get("reason"))
        else:
            LOG.warning("component=exness event=%s reason=%s", kind, detail.get("reason"))
        if self._on_alert is None:
            return
        try:
            self._on_alert(kind, dict(detail or {}))
        except Exception as exc:  # noqa: BLE001
            LOG.warning("component=exness event=ALERT_FAILED error_type=%s", type(exc).__name__)

    def cache_account_reads(self, enabled):
        """Reuse one account snapshot for the checks inside a single ``manage``.

        ``open_market`` still reads twice. That second read is what keeps the lot inside the cap
        when the quote moves. The cache is off outside ``ExnessSession.manage``.
        """
        self._cache_reads = bool(enabled)
        if not enabled:
            self._read_cache = None

    def _read(self, *, fresh=False):
        if not fresh and self._read_cache is not None:
            return self._read_cache
        try:
            book = self._transport.read_state()
        except Exception as exc:  # noqa: BLE001
            raise BrokerUnavailable(f"{type(exc).__name__}:{safe_detail(exc)}") from None
        if self._cache_reads and not fresh:
            self._read_cache = book
        return book

    def note_link(self, book=None):
        book = self._read() if book is None else book
        fresh = book.quotes.fresh(self._now(), _stale_seconds(self._env))
        if fresh:
            self._stale_alerted = False
            return True
        if self._rollover_quiet(book):
            return False
        if not self._stale_alerted:
            self._stale_alerted = True
            self._alert("EXNESS_DISCONNECTED", {"reason": "quote_stale"})
        return False

    def _rollover_quiet(self, book):
        """4:58–5:15 PM ET, and only when the book has no position and no pending order.

        America/New_York keeps the window on the same clock through DST. Any open position or
        order still alerts.
        """
        now = self._now()
        local = now.astimezone(_NY).time().replace(microsecond=0)
        if local < _ROLLOVER_START or local > _ROLLOVER_END:
            return False
        positions = getattr(book, "positions", None)
        orders = getattr(book, "orders", None)
        if positions is None or orders is None:
            return False
        return len(tuple(positions)) == 0 and len(tuple(orders)) == 0

    def _refuse(self, client_id, reason, result_type=SubmitResult):
        LOG.warning("component=exness event=ORDER_REFUSED reason=%s", reason)
        return result_type(REJECTED, client_id if isinstance(client_id, str) else "", reason=reason)

    def _readonly(self, client_id, result_type=SubmitResult):
        if real_execution_enabled() is not False or not real_execution_armed(self._env):
            if not real_execution_armed(self._env):
                return self._refuse(client_id, "read_only", result_type)
        return None

    def health(self):
        try:
            book = self._read()
            fresh = self.note_link(book)
        except BrokerUnavailable as exc:
            return BrokerHealth("broker_demo", "***", False, connected=False, last_error=type(exc).__name__)
        mode = "real" if real_execution_armed(self._env) else "broker_demo"
        return BrokerHealth(mode, "***", fresh, connected=fresh, last_error=None if fresh else "quote_stale")

    def get_balance(self):
        book = self._read()
        if book.balance is None:
            raise BrokerUnavailable("NO_DATA")
        return book.balance

    def get_positions(self):
        return [BrokerPosition(p.ticket, p.symbol, p.side, p.volume, p.price, p.stop, p.target) for p in self._read().positions]

    def open_trades(self):
        return list(self._read().positions)

    def pending_orders(self):
        return list(self._read().orders)

    def get_quote(self, symbol="EURUSD"):
        book = self._read()
        slot = book.quotes.quote(symbol)
        if symbol not in book.instruments or slot is None or slot.bid is None:
            raise BrokerUnavailable("NO_DATA")
        return self.note_link(book), slot.bid, slot.ask

    def candles(self, symbol="EURUSD", timeframe="5M", start=None, end=None):
        """M5 bid bars from ``GET /v1/market-data/accounts/{id}/candles``.

        Query keys are ``instrument``, ``timeframe=M5``, ``price_type=bid``, ``from`` inclusive and ``to``
        exclusive. A candle is ``{time, open, high, low, close, volume}``. ``time`` is ISO. Prices may be
        numbers. An unknown payload is a gap and is not turned into a bar. No order is sent.
        """
        from execution.exness_m5 import (candle_request_path, candle_spans, floor_m5_utc, parse_candle_payload)
        if timeframe not in ("5M", "M5", "D1", "1D") or symbol not in self._allowed():
            return ()
        now = self._now()
        if end is None:
            end = floor_m5_utc(now) + timedelta(minutes=5)
        if start is None:
            end_utc = end.astimezone(timezone.utc)
            start = end_utc - timedelta(hours=24)
        if start >= end:
            return ()
        client = getattr(self._transport, "_client", None)
        getter = getattr(self._transport, "candle_payload", None)
        if client is None and getter is None:
            return ()

        def collect():
            found = []
            for span_start, span_end in candle_spans(start, end):
                if client is not None:
                    path = candle_request_path(client.account_id, symbol, span_start, span_end)
                    try:
                        payload = client.get_json(path)
                    except Exception as exc:  # noqa: BLE001 - the message can contain the host
                        LOG.warning("component=exness_m5 event=M5_GAP symbol=%s reason=candles_unavailable error_type=%s "
                                    "detail=%s", symbol, type(exc).__name__, safe_detail(exc))
                        continue
                else:
                    payload = getter(symbol, span_start, span_end)
                    if payload is None:
                        continue
                parsed, reason = parse_candle_payload(payload, symbol)
                if reason:
                    LOG.info("component=exness_m5 event=M5_GAP symbol=%s reason=%s", symbol, reason)
                    continue
                found.extend(parsed)
            found.sort(key=lambda bar: bar.open_time)
            return found

        bars = collect()
        from execution.session_combo import entry_window
        if bars or not entry_window(self._now()):
            return tuple(bars)
        for pause in CANDLE_BACKOFF_SECONDS:
            self._sleep(pause)
            LOG.info("component=exness_m5 event=M5_RETRY symbol=%s wait_seconds=%s", symbol, pause)
            bars = collect()
            if bars:
                break
        return tuple(bars)

    def trade_id_for_client(self, client_id):
        book = self._read()
        for position in book.positions:
            if position.comment == client_id:
                return position.ticket
        return None

    def preview_size(self, symbol, entry, stop, risk_fraction):
        book = self._read()
        if symbol not in self._allowed() or symbol not in book.instruments or symbol not in book.specs:
            return Decimal(0), "symbol_unresolved", None
        fraction = _fraction(risk_fraction)
        if fraction is None or book.balance is None:
            return Decimal(0), "sizing_invalid", book.specs.get(symbol)
        lots, reason = size_lots(book.balance.balance, fraction, entry, stop, book.specs[symbol],
                                 equity=book.balance.equity, currency=book.balance.currency, env=self._env)
        return lots, reason, book.specs[symbol]

    def _allowed(self):
        return _allowed_for(self._env)

    def daily_closes(self, symbol="CADJPY", count=160):
        """Closed D1 bid closes, oldest first. Empty when the read fails. No order is sent."""
        closes = []
        for bar in self.daily_bars(symbol, count):
            closes.append(getattr(bar, "close", bar))
        return tuple(closes)

    def daily_bars(self, symbol="CADJPY", count=160):
        """Closed D1 OHLC, oldest first. Empty when the read fails. No order is sent.

        Live bars are built from M5 and aligned to 17:00 America/New_York. A fake
        transport may supply ``daily_bars`` directly.
        """
        self._daily_bars_source = "none"
        self._daily_bars_issue = None
        if symbol not in self._allowed():
            self._daily_bars_issue = "symbol_not_allowed"
            return ()
        getter = getattr(self._transport, "daily_bars", None)
        client = getattr(self._transport, "_client", None)
        if client is None:
            self._daily_bars_source = "fetch"
            if callable(getter):
                bars = tuple(getter(symbol) or ())
                if not bars:
                    self._daily_bars_issue = "empty"
                return bars
            closes = getattr(self._transport, "daily_closes", None)
            if callable(closes):
                bars = tuple(closes(symbol) or ())
                if not bars:
                    self._daily_bars_issue = "empty"
                return bars
            self._daily_bars_source = "none"
            self._daily_bars_issue = "empty"
            return ()
        # Closed 17:00 NY sessions do not change until the next 17:00. Rebuilding 160 D1
        # bars from M5 is ~53 candle GETs; doing that every poll saturates the 2/s candle
        # window and stretches the cuenta 2 cycle.
        stamp = self._closed_d1_session(self._now())
        cached = self._daily_bars_cache
        if (cached is not None and cached[0] == symbol and cached[1] == count and cached[2] == stamp
                and cached[3]):
            self._daily_bars_source = "cache"
            return cached[3]
        self._daily_bars_source = "fetch"
        bars = self._ny_daily_bars(client, symbol, count)
        if bars:
            self._daily_bars_cache = (symbol, count, stamp, bars)
        elif self._daily_bars_issue is None:
            self._daily_bars_issue = "empty"
        return bars

    def _closed_d1_session(self, now):
        """Open of the current 17:00 NY session. Cache key for closed D1 bars."""
        local = now.astimezone(_NY)
        opened = local.replace(hour=17, minute=0, second=0, microsecond=0)
        if local < opened:
            opened -= timedelta(days=1)
        return opened

    def _ny_daily_bars(self, client, symbol, count):
        """Aggregate M5 into closed 17:00–17:00 NY sessions."""
        from execution.cadjpy_swing import NY
        from execution.exness_m5 import candle_request_path, candle_spans, parse_candle_payload
        end = self._now().astimezone(timezone.utc)
        start = end - timedelta(days=count + 5)
        found = []
        for span_start, span_end in candle_spans(start, end):
            path = candle_request_path(client.account_id, symbol, span_start, span_end, "M5")
            try:
                payload = client.get_json(path)
            except Exception as exc:  # noqa: BLE001
                self._daily_bars_issue = "gap"
                LOG.warning("component=exness event=D1_GAP symbol=%s error_type=%s detail=%s",
                            symbol, type(exc).__name__, safe_detail(exc))
                return ()
            parsed, reason = parse_candle_payload(payload, symbol)
            if reason:
                self._daily_bars_issue = "parse"
                return ()
            found.extend(parsed)
        found.sort(key=lambda bar: bar.open_time)
        sessions = []
        current = None
        bucket = []
        for bar in found:
            local = bar.open_time.astimezone(NY)
            session = local.replace(hour=17, minute=0, second=0, microsecond=0)
            if local < session:
                session = session - timedelta(days=1)
            if current is None:
                current = session
            if session != current:
                built = _session_bar(bucket, current, symbol)
                if built is not None:
                    sessions.append(built)
                bucket = []
                current = session
            bucket.append(bar)
        if current is not None and self._now().astimezone(NY) >= current + timedelta(days=1):
            built = _session_bar(bucket, current, symbol)
            if built is not None:
                sessions.append(built)
        return tuple(sessions[-count:])

    def evaluate_brakes(self, now=None):
        now = self._now() if now is None else now
        book = self._read()
        balance = book.balance
        return self._evaluate_saved(None if balance is None else balance.equity,
                                    None if balance is None else balance.currency, now,
                                    None if balance is None else balance.balance)

    def _evaluate_saved(self, equity, currency, now, balance_amount):
        """Same three-argument evaluate unless the daily-base flag is exactly ``1``.

        The deals GET runs only then, and only when this trading day has no stored base.
        """
        from execution.exness_brakes import DAILY_BASE_ENV, day_base_missing, flag_is_on
        if not flag_is_on(self._env, DAILY_BASE_ENV):
            return self._brakes.evaluate(equity, currency, now)
        if not day_base_missing(self._brakes._store, now):
            return self._brakes.evaluate(equity, currency, now, env=self._env)
        flows = self._flows_since_rollover(now)
        closed = transfers = None
        transfer_deals = ()
        if flows is not None:
            closed, transfers, transfer_deals = flows
        return self._brakes.evaluate(equity, currency, now, env=self._env, balance=balance_amount,
                                     closed_pnl=closed, transfers=transfers, transfer_deals=transfer_deals)

    def _flows_since_rollover(self, now):
        """Closed net and confirmed transfers since 17:00 ET. None when the read is incomplete.

        A failed or 8-page truncated read backs off for 60s. That partial page set is not a base.
        """
        from execution.combo_history import fetch_deals, history_client
        from execution.daily_loss_limit import day_key
        from execution.exness_brakes import summarize_day_flows
        hold = getattr(self, "_deal_backoff_until", None)
        if isinstance(hold, datetime) and hold.tzinfo is not None and now < hold:
            return None
        try:
            since = datetime.fromisoformat(day_key(now.astimezone(timezone.utc)))
        except (TypeError, ValueError, OverflowError):
            return None
        if since.tzinfo is None or since.utcoffset() is None or now < since:
            return None
        client = history_client(self)
        if client is None:
            return None
        try:
            rows = fetch_deals(client, since, now + timedelta(seconds=1), keep_cash=True, strict=True)
        except Exception as exc:  # noqa: BLE001 - the host stays out of the log; the base is not invented
            LOG.warning("component=exness event=DAILY_BASE_DEALS_FAILED error_type=%s", type(exc).__name__)
            self._deal_backoff_until = now + timedelta(seconds=60)
            return None
        if rows is None:
            self._deal_backoff_until = now + timedelta(seconds=60)
            return None
        self._deal_backoff_until = None
        return summarize_day_flows(rows, since)

    def _entry_blocked(self, plan, book, now):
        if plan.symbol not in ALLOWED or plan.symbol not in book.instruments:
            return "symbol_not_supported" if plan.symbol not in ALLOWED else "symbol_unresolved"
        if not book.quotes.fresh(self._now(), _stale_seconds(self._env), plan.symbol):
            self.note_link(book)
            return "quote_stale"
        try:
            again = self._read(fresh=True)
        except BrokerUnavailable:
            return "reread_failed"
        if again.token() != book.token():
            return "reread_changed"
        owned = [p.ticket for p in again.positions if p.comment == plan.client_id]
        if owned:
            return ("already_submitted", owned[0])
        if again.positions or again.orders:
            return "position_already_open"
        if entries_blocked(now):
            return "friday_close_window"
        minutes = minutes_from_env(self._env)
        if minutes is not None and friday_window(now, minutes) != OPEN:
            return "friday_close_window"
        blocked = self._brakes.entry_block_reason()
        if blocked:
            return blocked
        brake = self._evaluate_saved(again.balance.equity if again.balance else None,
                                     again.balance.currency if again.balance else None, now,
                                     again.balance.balance if again.balance else None)
        if not brake.entry_allowed:
            if brake.flatten:
                self._alert("EXNESS_BRAKE_HALT", {"reason": brake.reason})
            return brake.reason or "brake_halt"
        return None

    def submit_plan(self, plan, approval, *, risk_fraction=RISK_FRACTION_CAP):
        return self._submit(plan, approval, "MARKET", None, risk_fraction)

    def submit_limit(self, plan, approval, *, price, risk_fraction=RISK_FRACTION_CAP):
        if not isinstance(price, Decimal) or not price.is_finite() or price <= 0:
            return self._refuse(getattr(plan, "client_id", ""), "limit_price_invalid")
        return self._submit(plan, approval, "LIMIT", price, risk_fraction)

    def _submit(self, plan, approval, kind, limit_price, risk_fraction):
        if not isinstance(plan, OrderPlan):
            return SubmitResult(REJECTED, "", reason="plan_invalid")
        if approval_problem(plan, approval):
            return self._refuse(plan.client_id, approval_problem(plan, approval))
        refused = self._readonly(plan.client_id)
        if refused is not None:
            return refused
        fraction = _fraction(risk_fraction if isinstance(risk_fraction, Decimal) else None)
        if fraction is None:
            return self._refuse(plan.client_id, "risk_fraction_invalid")
        try:
            now = self._now()
            book = self._read()
        except BrokerUnavailable as exc:
            return SubmitResult(UNKNOWN, plan.client_id, reason=f"read_failed:{exc}")
        reason = self._entry_blocked(plan, book, now)
        if isinstance(reason, tuple):
            return SubmitResult(ACCEPTED, plan.client_id, broker_ref=reason[1], reason="already_submitted")
        if reason:
            return self._refuse(plan.client_id, reason)
        slot = book.quotes.quote(plan.symbol)
        spec = book.specs.get(plan.symbol)
        if spec is None or book.balance is None or slot is None or slot.bid is None:
            return self._refuse(plan.client_id, "sizing_invalid")
        lots, why = size_lots(book.balance.balance, fraction, plan.planned_entry, plan.stop, spec,
                              equity=book.balance.equity, currency=book.balance.currency, env=self._env)
        if why or plan.quantity > lots or not on_step(plan.quantity, spec):
            return self._refuse(plan.client_id, why or ("above_risk" if plan.quantity > lots else "volume_step"))
        try:
            entry, stop, target = (_round(plan.planned_entry, spec.point_digits), _round(plan.stop, spec.point_digits),
                                   _round(plan.target, spec.point_digits))
        except (ArithmeticError, ValueError):
            return self._refuse(plan.client_id, "price_rounding_breaks_geometry")
        if not (stop < entry < target if plan.side == "LONG" else target < entry < stop):
            return self._refuse(plan.client_id, "price_rounding_breaks_geometry")
        price = entry
        if kind == "LIMIT":
            price = _round(limit_price, spec.point_digits)
            if price != entry or (plan.side == "LONG" and not price < slot.ask) or (
                    plan.side == "SHORT" and not price > slot.bid):
                return self._refuse(plan.client_id, "limit_price_invalid")
        else:
            price = slot.ask if plan.side == "LONG" else slot.bid
        spread = spread_cost(slot.bid, slot.ask, plan.quantity, spec)
        commission = _commission(self._env)
        if spread is None or commission is None:
            return self._refuse(plan.client_id, "cost_unknown")
        cost = spread + commission * plan.quantity * 2
        LOG.info("component=exness event=PRETRADE_COST symbol=%s lots=%s spread_cost=%s commission=%s expected_cost=%s",
                 plan.symbol, format(plan.quantity, "f"), format(spread, "f"), format(commission, "f"), format(cost, "f"))
        command = Command(plan.client_id, kind, plan.symbol, plan.side, plan.quantity, price, stop, target)
        return self._send(command, plan.client_id, SubmitResult)

    def open_market(self, *, symbol, side, quantity, entry, stop, client_id, source_run_id, risk_fraction=RISK_FRACTION_CAP,
                    target=None):
        """Market order from the session-combo strategy. ``target`` None means that order has no take-profit.

        The pending-order JSON type is still undocumented, so stop entries are not sent as broker stops.
        """
        del source_run_id
        if not isinstance(client_id, str) or not client_id or side not in ("LONG", "SHORT"):
            return self._refuse(client_id if isinstance(client_id, str) else "", "plan_invalid")
        refused = self._readonly(client_id)
        if refused is not None:
            return refused
        fraction = _fraction(risk_fraction if isinstance(risk_fraction, Decimal) else None)
        if fraction is None or not isinstance(quantity, Decimal) or not isinstance(entry, Decimal) or not isinstance(stop, Decimal):
            return self._refuse(client_id, "sizing_invalid")
        try:
            now = self._now()
            book = self._read(fresh=True)
        except BrokerUnavailable as exc:
            return SubmitResult(UNKNOWN, client_id, reason=f"read_failed:{exc}")
        if symbol not in self._allowed() or symbol not in book.instruments:
            return self._refuse(client_id, "symbol_not_supported" if symbol not in self._allowed() else "symbol_unresolved")
        # The quote age is measured when it is checked. ``now`` was taken before the REST read, and a tick
        # that arrived during that read is newer than ``now``: it used to count as stale (negative age).
        if not book.quotes.fresh(self._now(), _stale_seconds(self._env), symbol):
            self.note_link(book)
            return self._refuse(client_id, "quote_stale")
        try:
            again = self._read(fresh=True)
        except BrokerUnavailable:
            return self._refuse(client_id, "reread_failed")
        if _exposure(again) != _exposure(book):
            return self._refuse(client_id, "reread_changed")
        if not again.quotes.fresh(self._now(), _stale_seconds(self._env), symbol):
            self.note_link(again)
            return self._refuse(client_id, "quote_stale")
        owned = [row.ticket for row in again.positions if row.comment == client_id]
        if owned:
            return SubmitResult(ACCEPTED, client_id, broker_ref=owned[0], reason="already_submitted")
        if again.positions or again.orders:
            from execution.account2_controls import portfolio_enabled, strategy_of
            if not portfolio_enabled(self._env):
                return self._refuse(client_id, "position_already_open")
            wanted = strategy_of(client_id, symbol)
            if any(strategy_of(getattr(row, "comment", ""), getattr(row, "symbol", None)) == wanted
                   for row in again.positions):
                return self._refuse(client_id, "position_already_open")
        if entries_blocked(now):
            return self._refuse(client_id, "friday_close_window")
        minutes = minutes_from_env(self._env)
        if minutes is not None and friday_window(now, minutes) != OPEN:
            return self._refuse(client_id, "friday_close_window")
        blocked = self._brakes.refuse_new_entry()
        if blocked:
            return SubmitResult(REJECTED, client_id, reason=blocked)
        brake = self._evaluate_saved(again.balance.equity if again.balance else None,
                                     again.balance.currency if again.balance else None, now,
                                     again.balance.balance if again.balance else None)
        if not brake.entry_allowed:
            if brake.flatten:
                self._alert("EXNESS_BRAKE_HALT", {"reason": brake.reason})
            return self._refuse(client_id, brake.reason or "brake_halt")
        slot = again.quotes.quote(symbol)
        spec = again.specs.get(symbol)
        price = None if slot is None else (slot.ask if side == "LONG" else slot.bid)
        cap = None if again.balance is None else account_risk_cap(again.balance.currency, self._env)
        if spec is None or again.balance is None or price is None or cap is None:
            return self._refuse(client_id, "sizing_invalid" if cap is not None else "currency_unsupported")
        allowed, why = capped_lots(again.balance.equity, again.balance.balance, price, stop, spec, fraction, cap,
                                   currency=again.balance.currency, env=self._env)
        if why:
            return self._refuse(client_id, why)
        if not on_step(quantity, spec):
            return self._refuse(client_id, "volume_step")
        if quantity > allowed:
            quantity = allowed
        try:
            stop_r = _round(stop, spec.point_digits)
            price_r = _round(price, spec.point_digits)
            target_r = None if target is None else _round(target, spec.point_digits)
        except (ArithmeticError, ValueError):
            return self._refuse(client_id, "price_rounding_breaks_geometry")
        if side == "LONG" and not stop_r < price_r:
            return self._refuse(client_id, "price_rounding_breaks_geometry")
        if side == "SHORT" and not stop_r > price_r:
            return self._refuse(client_id, "price_rounding_breaks_geometry")
        if target_r is not None and not (stop_r < price_r < target_r if side == "LONG" else target_r < price_r < stop_r):
            return self._refuse(client_id, "price_rounding_breaks_geometry")
        spread = spread_cost(slot.bid, slot.ask, quantity, spec)
        commission = _commission(self._env)
        if spread is None or commission is None:
            return self._refuse(client_id, "cost_unknown")
        LOG.info("component=exness event=PRETRADE_COST symbol=%s lots=%s spread_cost=%s commission=%s expected_cost=%s",
                 symbol, format(quantity, "f"), format(spread, "f"), format(commission, "f"),
                 format(spread + commission * quantity * 2, "f"))
        return self._send(Command(client_id, "MARKET", symbol, side, quantity, price, stop_r, target_r), client_id,
                          SubmitResult)

    def _send(self, command, client_id, result_type):
        self._read_cache = None
        try:
            result = self._transport.submit(command)
        except Exception as exc:  # noqa: BLE001
            LOG.warning("component=exness event=SUBMIT_UNKNOWN error_type=%s", type(exc).__name__)
            return result_type(UNKNOWN, client_id, reason=type(exc).__name__)
        status = ACCEPTED if result.status == ACCEPTED else REJECTED if result.status == REJECTED else UNKNOWN
        return result_type(status, client_id, broker_ref=result.broker_ref, reason=result.reason)

    def cancel_order(self, order_id, *, client_id):
        refused = self._readonly(client_id, CloseResult)
        if refused is not None:
            return refused
        if not self.note_link():
            return CloseResult(REJECTED, client_id, reason="quote_stale")
        return self._send(Command(f"cancel-{client_id}", "CANCEL", "", position_ref=str(order_id)), client_id, CloseResult)

    def close_market(self, position_ref, *, reason, client_id):
        del reason
        refused = self._readonly(client_id, CloseResult)
        if refused is not None:
            return refused
        if not self.note_link():
            return CloseResult(REJECTED, client_id, reason="quote_stale")
        return self._send(Command(f"close-{position_ref}-{client_id}", "CLOSE", "", position_ref=str(position_ref)),
                          client_id, CloseResult)

    def close_units(self, position_ref, units, *, client_id):
        """Partial close. The live DELETE accepts ``volume`` as a query parameter."""
        refused = self._readonly(client_id, CloseResult)
        if refused is not None:
            return refused
        if not isinstance(units, Decimal) or not units.is_finite() or units <= 0:
            return CloseResult(REJECTED, client_id, reason="volume_invalid")
        try:
            book = self._read()
        except BrokerUnavailable as exc:
            return CloseResult(UNKNOWN, client_id, reason=f"read_failed:{exc}")
        match = next((row for row in book.positions if row.ticket == str(position_ref)), None)
        if match is None:
            return CloseResult(REJECTED, client_id, reason="position_not_found")
        if units > match.volume:
            return CloseResult(REJECTED, client_id, reason="volume_invalid")
        if not self.note_link():
            return CloseResult(REJECTED, client_id, reason="quote_stale")
        return self._send(Command(f"close-{position_ref}-{client_id}", "CLOSE", "", volume=units,
                                 position_ref=str(position_ref)), client_id, CloseResult)

    def modify_stop(self, position_ref, new_stop, *, client_id):
        return self.replace_protection(position_ref, new_stop, None, client_id=client_id)

    def replace_protection(self, position_ref, stop, target, *, client_id):
        """Place an ``sltp`` order. The stop has to sit on the losing side of the fill, rounded to ``point_digits``."""
        refused = self._readonly(client_id, ModifyResult)
        if refused is not None:
            return refused
        if not isinstance(stop, Decimal) or not stop.is_finite() or stop <= 0:
            return ModifyResult(REJECTED, client_id, reason="stop_invalid")
        if target is not None and (not isinstance(target, Decimal) or not target.is_finite() or target <= 0):
            return ModifyResult(REJECTED, client_id, reason="target_invalid")
        try:
            book = self._read()
        except BrokerUnavailable as exc:
            return ModifyResult(REJECTED, client_id, reason=f"read_failed:{exc}")
        match = next((row for row in book.positions if row.ticket == str(position_ref)), None)
        if match is None:
            return ModifyResult(REJECTED, client_id, reason="position_not_found")
        spec = book.specs.get(match.symbol)
        if spec is None:
            return ModifyResult(REJECTED, client_id, reason="spec_missing")
        try:
            stop_r = _round(stop, spec.point_digits)
            target_r = None if target is None else _round(target, spec.point_digits)
        except (ArithmeticError, ValueError):
            return ModifyResult(REJECTED, client_id, reason="price_rounding")
        # Known limit: a breakeven stop sits on the fill. ``stop_r < price`` (LONG) and
        # ``stop_r > price`` (SHORT) reject that stop. This rule is unchanged on purpose.
        if match.side == "LONG" and not stop_r < match.price:
            return ModifyResult(REJECTED, client_id, reason="stop_side")
        if match.side == "SHORT" and not stop_r > match.price:
            return ModifyResult(REJECTED, client_id, reason="stop_side")
        if target_r is not None and match.side == "LONG" and not target_r > match.price:
            return ModifyResult(REJECTED, client_id, reason="target_side")
        if target_r is not None and match.side == "SHORT" and not target_r < match.price:
            return ModifyResult(REJECTED, client_id, reason="target_side")
        if not self.note_link():
            return ModifyResult(REJECTED, client_id, reason="quote_stale")
        previous = _sltp_ids(book, position_ref)
        sent = self._send_sltp(position_ref, stop_r, target_r, client_id)
        if getattr(sent, "status", None) == "REJECTED":
            self._alert("EXNESS_SLTP_REJECTED", {"reason": "sltp_rejected", "severity": "HIGH",
                                                 "symbol": match.symbol})
            return sent
        self._drop_previous_sltp(position_ref, client_id, previous)
        # ACK is not a fill. Retry in this step only when a complete orders snapshot shows no sltp.
        if self._confirmed_missing_sltp(position_ref):
            retry_id = f"{client_id}-same"
            try:
                again = self._read(fresh=True)
            except BrokerUnavailable:
                return sent
            previous_again = _sltp_ids(again, position_ref)
            retried = self._send_sltp(position_ref, stop_r, target_r, retry_id)
            if getattr(retried, "status", None) == "REJECTED":
                self._alert("EXNESS_SLTP_REJECTED", {"reason": "sltp_rejected", "severity": "HIGH",
                                                     "symbol": match.symbol})
                return sent
            self._drop_previous_sltp(position_ref, retry_id, previous_again)
            return retried
        return sent

    def _send_sltp(self, position_ref, stop_r, target_r, client_id):
        return self._send(Command(f"modify-{position_ref}-{client_id}", "MODIFY", "", stop=stop_r, target=target_r,
                                 position_ref=str(position_ref)), client_id, ModifyResult)

    def _orders_book(self):
        """Fresh book only when the snapshot carries a real orders list. Missing orders is not 'no sltp'."""
        try:
            book = self._read(fresh=True)
        except BrokerUnavailable:
            return None
        if getattr(book, "orders_present", True) is False:
            return None
        if not isinstance(getattr(book, "orders", None), (list, tuple)):
            return None
        return book

    def _confirmed_missing_sltp(self, position_ref):
        """True only when orders are present and no sltp is linked to ``position_ref``.

        A snapshot without ``orders`` is not proof the stop is gone. A Fake position that already
        carries a stop is also not retried: the live book maps that stop from the sltp order.
        """
        book = self._orders_book()
        if book is None:
            return False
        if _sltp_ids(book, position_ref):
            return False
        match = next((row for row in book.positions if row.ticket == str(position_ref)), None)
        stop = getattr(match, "stop", None) if match is not None else None
        return not (isinstance(stop, Decimal) and stop.is_finite() and stop > 0)

    def _pending_key(self, position_ref):
        return f"sltp_prev_{position_ref}"

    def _remember_pending_sltp(self, position_ref, previous):
        ids = [str(order_id) for order_id in previous if order_id]
        if not ids:
            return
        try:
            self.flag_store.set_flag(self._pending_key(position_ref), ",".join(ids))
        except Exception:  # noqa: BLE001 - a missed flag still leaves the live book as the source of truth
            pass

    def _pending_sltp(self, position_ref):
        try:
            raw = self.flag_store.get_flag(self._pending_key(position_ref))
        except Exception:  # noqa: BLE001
            return []
        if not raw:
            return []
        return [item for item in str(raw).split(",") if item]

    def _clear_pending_sltp(self, position_ref):
        try:
            self.flag_store.set_flag(self._pending_key(position_ref), "")
        except Exception:  # noqa: BLE001
            pass

    def reconcile_sltp(self, position_ref, *, client_id="sltp-reconcile"):
        """Cancel leftover sltp ids once a new order id is visible. Never cancels the last remaining stop."""
        book = self._orders_book()
        if book is None:
            return
        current = _sltp_ids(book, position_ref)
        pending = self._pending_sltp(position_ref)
        pending_set = set(pending)
        new_ids = [order_id for order_id in current if order_id not in pending_set]
        if pending and new_ids:
            self._cancel_sltp_ids(position_ref, client_id, [order_id for order_id in pending if order_id in current])
            book = self._orders_book()
            if book is None:
                return
            current = _sltp_ids(book, position_ref)
            new_ids = [order_id for order_id in current if order_id not in pending_set]
        if len(current) > 1:
            keep = new_ids[0] if new_ids else current[0]
            self._cancel_sltp_ids(position_ref, client_id, [order_id for order_id in current if order_id != keep])
            book = self._orders_book()
            current = [] if book is None else _sltp_ids(book, position_ref)
        if pending and not any(order_id in current for order_id in pending):
            self._clear_pending_sltp(position_ref)

    def _cancel_sltp_ids(self, position_ref, client_id, order_ids):
        for order_id in order_ids:
            self._send(Command(f"cancel-sltp-{order_id}-{client_id}", "CANCEL", "", position_ref=str(order_id)),
                       client_id, ModifyResult)

    def _drop_previous_sltp(self, position_ref, client_id, previous):
        """Cancel previous sltp orders only when a fresh read shows a new, different sltp order id.

        The Exness ACK ``broker_ref`` is the operation_id, not the new order id, so it is never used as keep.
        If no new sltp is visible, the previous orders stay and the pending ids are kept for a later manage.
        """
        book = self._orders_book()
        if book is None:
            self._remember_pending_sltp(position_ref, previous)
            return
        current = _sltp_ids(book, position_ref)
        previous_set = {str(order_id) for order_id in previous}
        new_ids = [order_id for order_id in current if order_id not in previous_set]
        if not new_ids:
            self._remember_pending_sltp(position_ref, previous)
            return
        keep = new_ids[0]
        doomed = [order_id for order_id in current if order_id != keep]
        self._cancel_sltp_ids(position_ref, client_id, doomed)
        self.reconcile_sltp(position_ref, client_id=client_id)

    def connectivity_report(self):
        book = self._read()
        spec = book.specs.get("EURUSD")
        return {"connected": book.quotes.fresh(self._now(), _stale_seconds(self._env)),
                "armed": real_execution_armed(self._env),
                "currency": None if book.balance is None else book.balance.currency,
                "balance": None if book.balance is None else format(book.balance.balance, "f"),
                "equity": None if book.balance is None else format(book.balance.equity, "f"),
                "instruments": list(book.instruments),
                "contract_size": None if spec is None else format(spec.contract_size, "f"),
                "volume_min": None if spec is None else format(spec.volume_min, "f"),
                "volume_step": None if spec is None else format(spec.volume_step, "f"),
                "profit_rate": None if spec is None else format(spec.profit_rate, "f"),
                "bid": None if book.quotes.bid is None else format(book.quotes.bid, "f"),
                "ask": None if book.quotes.ask is None else format(book.quotes.ask, "f"),
                "halted": self._brakes.halted()}


def _startup_account(transport):
    """``(balance, equity, currency)`` from the startup read. A live client uses the same two GETs, not a third."""
    client = getattr(transport, "_client", None)
    if client is not None:
        account_id = client.account_id
        account = client.get_json(f"/v1/configuration/accounts/{account_id}/account")
        snapshot = client.get_json(f"/v1/trading/accounts/{account_id}/snapshot")
        from execution.exness_transport import _account_currency, _dec
        raw = snapshot.get("account_state") if isinstance(snapshot, dict) else None
        state = raw if isinstance(raw, dict) else {}
        code = _account_currency(account if isinstance(account, dict) else {}, state)
        return _dec(state.get("balance")), _dec(state.get("equity")), code
    book = transport.read_state()
    money = getattr(book, "balance", None)
    if money is None:
        return None
    code = money.currency.strip().upper() if isinstance(money.currency, str) else ""
    return money.balance, money.equity, code


def _remember_startup_account(store, reading, at):
    """Keep the account the startup log already read. No broker call."""
    from execution.exness_brakes import LAST_BALANCE_FLAG, LAST_CURRENCY_FLAG, LAST_EQUITY_FLAG, LAST_READ_FLAG
    if store is None or not isinstance(reading, tuple) or len(reading) != 3:
        return
    balance, equity, currency = reading
    code = currency.strip().upper() if isinstance(currency, str) else ""
    if equity is None or code not in ("USC", "USD") or not hasattr(at, "isoformat"):
        return
    store.set_flag(LAST_EQUITY_FLAG, format(equity, "f"))
    store.set_flag(LAST_CURRENCY_FLAG, code)
    store.set_flag(LAST_READ_FLAG, at.isoformat())
    if balance is not None:
        store.set_flag(LAST_BALANCE_FLAG, format(balance, "f"))


def broker_from_env(env, *, transport=None, clock=None, on_alert=None):
    if transport is None:
        from execution.exness_client import ExnessClient
        from execution.exness_transport import RestExnessTransport
        from execution.exness_live import signer_from_env, urllib_caller
        client = ExnessClient(env, caller=urllib_caller, sign=signer_from_env(env), clock=clock)
        transport = RestExnessTransport(client)
    from execution.exness_brakes import flag_store_from_env
    brakes = ExnessBrakes.from_env(flag_store_from_env(env), env)
    if brakes is None:
        raise BrokerGuardError("exness brake configuration is invalid")
    broker = ExnessBroker(transport, env=env, brakes=brakes, clock=clock, on_alert=on_alert)
    try:
        reading = _startup_account(transport)
    except Exception:  # noqa: BLE001 - the brake log still runs and records that the read failed
        reading = None
    equity = None if reading is None else reading[1]
    currency = None if reading is None else reading[2]
    log_brake_state(brakes._store, lambda: (equity, currency))
    when = clock() if clock is not None else broker._now()
    try:
        _remember_startup_account(brakes._store, reading, when)
    except Exception as exc:  # noqa: BLE001 - a flag write must not stop the session from starting
        LOG.warning("component=exness event=DESK_REMEMBER_FAILED error_type=%s", type(exc).__name__)
    return broker
