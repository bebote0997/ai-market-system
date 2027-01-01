"""Floor session in front of ``ExnessBroker``. Built only when ``AI_FLOOR_BROKER`` is exactly ``exness``.

Reuses the Friday entry ban, optional Friday pre-flatten, the one-position rule, a re-read inside the adapter,
and the dollar brakes. The OANDA pullback manager is not reimplemented here.
"""
from datetime import datetime, timezone
from decimal import Decimal
import logging
from zoneinfo import ZoneInfo

from execution.broker_port import APPROVED
from execution.exness_broker import broker_from_env
from execution.exness_client import safe_detail
from execution.friday_close import OPEN, friday_window, minutes_from_env
from execution.exness_m5 import BAR, FEED_SYMBOLS, M5Feed, floor_m5_utc, m5_feed_enabled
from execution.session_combo import SessionCombo, combo_enabled, range_window
from execution.trade_duration import entries_blocked


LOG = logging.getLogger("ai_floor.exness")
PLAN_READY = "PLAN_READY"
_BACKFILL_GAP_S = 900
NY = ZoneInfo("America/New_York")


def _dec(value):
    if isinstance(value, bool) or value is None:
        return None
    try:
        out = value if isinstance(value, Decimal) else Decimal(str(value))
    except (ArithmeticError, ValueError):
        return None
    return out if out.is_finite() and out > 0 else None


class ExnessSession:
    def __init__(self, broker, *, env, clock=None):
        self.broker = broker
        self._env = env
        try:
            from execution.account_log import install_account_filter, set_account_context
            set_account_context(env)
            install_account_filter()
        except Exception:  # noqa: BLE001 - logging must not block the session
            pass
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self.on_alert = None
        self._combo = SessionCombo(broker) if combo_enabled(env) else None
        if self._combo is not None:
            self._combo.refresh_desk = self.refresh_account_desk
        self._desk_refresh_at = None
        self._feed = M5Feed(broker._transport.quotes) if m5_feed_enabled(env) else None
        self._quote_feed = None
        self._runner = None
        self.last_manage_at = None
        logging.getLogger("ai_floor.session_combo").info(
            "component=session_combo event=%s", "SESSION_COMBO_ON" if self._combo is not None else "SESSION_COMBO_OFF")
        logging.getLogger("ai_floor.exness_m5").info(
            "component=exness_m5 event=%s", "M5_FEED_ON" if self._feed is not None else "M5_FEED_OFF")
        self._history_backfill_done = False
        self._backfill_at = None
        self._brake_logged = None
        self._backfill_history()
        self._reconcile_live_history()
        self._open_live_quotes()

    @property
    def on_alert(self):
        return self._on_alert

    @on_alert.setter
    def on_alert(self, value):
        self._on_alert = value
        self.broker._on_alert = value

    def __repr__(self):
        return f"ExnessSession(broker={self.broker!r})"

    def _alert(self, kind, detail):
        if self.on_alert is None:
            return
        try:
            self.on_alert(kind, dict(detail or {}))
        except Exception as exc:  # noqa: BLE001
            LOG.warning("component=exness event=ALERT_FAILED error_type=%s", type(exc).__name__)

    def _open_live_quotes(self):
        """Open the ticks socket in this process when the live Exness transport is in use.

        A fake transport does not open a socket. The M5 feed flag is not required: quotes have to stay
        fresh for any entry or close. The flag still decides whether ``_feed`` is the session feed.
        """
        from execution.exness_m5 import LiveTickRunner, TickStream, connect_ticks
        from execution.exness_stream import ws_url
        from execution.exness_transport import RestExnessTransport
        transport = self.broker._transport
        if not isinstance(transport, RestExnessTransport):
            return
        feed = self._feed if self._feed is not None else M5Feed(transport.quotes)
        if self._feed is None:
            self._quote_feed = feed
        client = transport._client
        stream = TickStream(feed)

        def handshake():
            point = client.discover()
            path = stream.handshake_path(client.account_id)
            return ws_url(point, path), path

        def connect(url, path):
            # Sign immediately before the socket opens. A timestamp taken before connect can
            # age out of the server window and come back AUTH_INVALID_SIGNATURE.
            headers = path if isinstance(path, dict) else client.signed_headers("GET", path)
            return connect_ticks(url, headers)

        self._runner = LiveTickRunner(stream, connect, handshake, clock=self._clock)
        self._runner.start()

    def _history(self, at):
        start = range_window(at.astimezone(NY).date())[0]
        end = floor_m5_utc(at) + BAR
        bars = []
        for symbol in FEED_SYMBOLS:
            try:
                bars.extend(self.broker.candles(symbol, "M5", start, end) or ())
            except Exception as exc:  # noqa: BLE001 - the next manage retries; the message can contain the host
                LOG.warning("component=exness_m5 event=M5_GAP symbol=%s reason=candles_unavailable error_type=%s "
                            "detail=%s", symbol, type(exc).__name__, safe_detail(exc))
        return tuple(bars)

    def _bars(self, at):
        feed = self._feed if self._feed is not None else self._quote_feed
        if feed is not None:
            feed.close_elapsed(at)
        if self._combo is not None:
            history = self._history(at)
            if feed is not None:
                feed.insert_bars(history)
            elif history:
                return history
        if feed is not None:
            return feed.bars()
        return None

    def manage(self, at, bars=None):
        self.last_manage_at = at
        cache = getattr(self.broker, "cache_account_reads", None)
        if cache is not None:
            cache(True)
        try:
            return self._manage(at, bars)
        finally:
            try:
                self._publish_open_book()
            except Exception as exc:  # noqa: BLE001 - the panel copy must not stop the cycle
                LOG.warning("component=exness event=OPEN_BOOK_FAILED error_type=%s", type(exc).__name__)
            try:
                self._remember_desk(at)
            except Exception as exc:  # noqa: BLE001 - the account cache must turn off even if the copy fails
                LOG.warning("component=exness event=DESK_REMEMBER_FAILED error_type=%s detail=%s",
                            type(exc).__name__, safe_detail(exc))
            try:
                self._publish_state(at)
            except Exception as exc:  # noqa: BLE001 - el estado del panel no puede cortar el ciclo
                LOG.warning("component=exness event=BRAKE_STATE_FAILED error_type=%s", type(exc).__name__)
            if cache is not None:
                cache(False)

    def _publish_open_book(self):
        """Copy open ticket ids into this account's flag store. Skip when unchanged.

        Uses the book ``manage`` already read. Account 1 and account 2 each
        write their own file. The HTTP close route reads that file.
        """
        from execution.live_book import live_open_positions, publish_open_tickets
        store = getattr(self.broker, "flag_store", None)
        cached = getattr(self.broker, "_read_cache", None)
        if cached is not None:
            rows = list(getattr(cached, "positions", ()) or ())
        else:
            rows = live_open_positions(self.broker)
        if rows is None:
            return
        publish_open_tickets(store, rows)

    def refresh_link(self, at):
        """Rewrite the Exness link from quotes already in memory. No broker GET.

        Cuenta 1 does the same after each 30 s tick. Cuenta 2 has no cloud tick, so the
        poll calls this even when ``manage`` could not publish state. ``at`` is the clock
        at the moment of the refresh, not the stamp captured when the cycle started.
        """
        broker = self.broker
        transport = getattr(broker, "_transport", None)
        quotes = getattr(transport, "quotes", None)
        if quotes is None or not hasattr(quotes, "fresh"):
            return None
        from execution.exness_brakes import touch_link
        from execution.exness_broker import _stale_seconds
        limit = _stale_seconds(getattr(broker, "_env", {}) or {})
        try:
            fresh = bool(limit) and quotes.fresh(at, limit) is True
        except Exception:  # noqa: BLE001
            return None
        store = getattr(getattr(broker, "_brakes", None), "_store", None)
        if store is None:
            return None
        touch_link(store, fresh=fresh, at=at)
        return fresh

    def refresh_chart(self, at):
        """One closed-candle GET, at most every 30 s, on the cycle's client. No order is sent.

        M15 and H1 are folded from the M5 bars. M1 is its own GET, and only while the
        panel is showing M1. London ``[02:00, 05:00)`` ET and the first five minutes of
        the 16:00 fix are left to the combo. ``AI_FLOOR_CHART_CACHE=0`` skips the read.
        Unset leaves it on and does not change ``manage``.
        """
        from execution.chart_cache import ChartCache, chart_cache_enabled
        if not chart_cache_enabled(self._env):
            self._publish_panel_state(at)
            return None
        cache = getattr(self, "_chart_cache", None)
        if cache is None:
            cache = self._chart_cache = ChartCache()
        transport = getattr(self.broker, "_transport", None)
        client = getattr(transport, "_client", None)
        quotes = getattr(transport, "quotes", None)
        try:
            # Outside the entry window ``manage`` can sit for ~15 min. One book read, at most
            # every 30 s, keeps the chart's account snapshot on the same pace as the poll.
            self.refresh_account_desk(at)
            # ``manage`` turns the broker's read cache off when it ends, so outside it
            # ``_read_cache`` is always None. The book ``manage`` last read is kept for the
            # re-pricing between cycles. No broker call beyond the 30 s desk read above.
            cache.refresh(at, client=client, quotes=quotes, desk=getattr(self, "desk", None),
                          book=getattr(self, "_chart_book", None))
        except Exception as exc:  # noqa: BLE001 - a chart read must not stop the poll
            LOG.warning("component=exness event=CHART_CACHE_FAILED error_type=%s detail=%s",
                        type(exc).__name__, safe_detail(exc))
            self._publish_panel_state(at)
            return None
        store = getattr(getattr(self.broker, "_brakes", None), "_store", None)
        if store is not None and hasattr(store, "set_flag"):
            try:
                cache.publish(store)
            except Exception as exc:  # noqa: BLE001
                LOG.warning("component=exness event=CHART_PUBLISH_FAILED error_type=%s detail=%s",
                            type(exc).__name__, safe_detail(exc))
        self._publish_panel_state(at)
        return cache

    def _publish_panel_state(self, at):
        """One snapshot for the panel, about as often as this poll. No extra broker call.

        Runs on the same clock as the chart poll, including the hours with no cycle.
        ``AI_FLOOR_PANEL_STATE`` unset does not write.
        """
        try:
            from execution.panel_state import publish_panel_state
            publish_panel_state(self, at)
        except Exception as exc:  # noqa: BLE001 - the snapshot must not stop the poll
            LOG.warning("component=exness event=PANEL_STATE_FAILED error_type=%s", type(exc).__name__)

    def refresh_account_desk(self, at):
        """One fresh book for the chart and the panel, at most every 30 seconds.

        Called from the combo reconciliation and from the chart poll. ``_read`` goes through the
        Exness client, which still waits out the 2/s window. No order is sent. A clock step
        backwards is not a new read.
        """
        if not isinstance(at, datetime) or at.tzinfo is None or at.utcoffset() is None:
            return False
        last = getattr(self, "_desk_refresh_at", None)
        if isinstance(last, datetime) and last.tzinfo is not None and last.utcoffset() is not None:
            gap = (at - last).total_seconds()
            if 0 <= gap < 30:
                return False
        # A manage that already read the book must not take a second snapshot.
        cached = getattr(self.broker, "_read_cache", None)
        if cached is not None:
            self._desk_refresh_at = at
            self._apply_desk(cached, at)
            return True
        try:
            book = self.broker._read(fresh=True)
        except Exception as exc:  # noqa: BLE001 - the chart keeps the previous desk
            LOG.warning("component=exness event=DESK_REFRESH_FAILED error_type=%s detail=%s",
                        type(exc).__name__, safe_detail(exc))
            return False
        self._desk_refresh_at = at
        self._apply_desk(book, at)
        return True

    def _remember_desk(self, at):
        """Keep the book ``note_link`` already cached. Reading the cache is not a new broker call."""
        book = getattr(self.broker, "_read_cache", None)
        if book is None:
            return
        self._apply_desk(book, at)

    def _apply_desk(self, book, at):
        from execution.exness_desk import desk_from_book
        desk = desk_from_book(book, at)
        if desk is None:
            return
        self._stamp_marks(desk, book)
        self.desk = desk
        self._chart_book = book
        self._publish_overnight_book(desk, at)

    def _publish_overnight_book(self, desk, at):
        """Copy the book already read into the panel flag. No new GET. Off unless the flag is exactly ``1``."""
        from runtime.overnight_book import DESK_FLAG, enabled, in_window
        if not enabled(self._env) or not in_window(at):
            return
        store = getattr(getattr(self.broker, "_brakes", None), "_store", None)
        if store is None or not hasattr(store, "set_flag") or not isinstance(desk, dict):
            return
        account = desk.get("account_state") if isinstance(desk.get("account_state"), dict) else {}
        positions = desk.get("positions") if isinstance(desk.get("positions"), list) else []
        orders = desk.get("orders") if isinstance(desk.get("orders"), list) else []
        body = {
            "at": at.astimezone(timezone.utc).isoformat() if hasattr(at, "astimezone") else None,
            "balance": account.get("balance"),
            "equity": account.get("equity"),
            "currency": account.get("currency"),
            "positions": positions,
            "orders": orders,
        }
        if not body["at"]:
            return
        try:
            import json
            store.set_flag(DESK_FLAG, json.dumps(body, separators=(",", ":"), ensure_ascii=True))
        except Exception as exc:  # noqa: BLE001 - the panel keeps the previous snapshot
            LOG.warning("component=exness event=OVERNIGHT_BOOK_FAILED error_type=%s", type(exc).__name__)

    def _publish_state(self, at):
        """BRAKE_STATE, enlace y marcas, a partir del libro que este ciclo ya leyó. Sin otra llamada al broker."""
        book = getattr(self.broker, "_read_cache", None)
        brakes = getattr(self.broker, "_brakes", None)
        store = getattr(brakes, "_store", None)
        if book is None or store is None:
            return
        from execution.exness_brakes import publish_runtime_state
        from execution.exness_broker import _stale_seconds
        money = getattr(book, "balance", None)
        equity = None if money is None else money.equity
        currency = None if money is None else money.currency
        limit = _stale_seconds(self._env)
        fresh = bool(limit) and book.quotes.fresh(at, limit)
        logged = self._brake_logged
        do_log = logged is None or (at - logged).total_seconds() >= 30
        marks = self._mark_rows(book)
        if getattr(brakes, "_pct_brakes", False):
            limits = brakes.effective_limits(currency)
            block = None if limits is not None else "start_base_unconfirmed"
            daily = None if limits is None else limits[0]
            drawdown = None if limits is None else limits[1]
            publish_runtime_state(store, equity=equity, currency=currency, fresh=fresh, at=at,
                                  marks=marks, daily_limit=daily, drawdown_limit=drawdown,
                                  block_reason=block, log=do_log)
        else:
            limits = brakes._limits(currency)
            daily = None if limits is None else limits[0]
            publish_runtime_state(store, equity=equity, currency=currency, fresh=fresh, at=at,
                                  marks=marks, daily_limit=daily, log=do_log)
        if do_log:
            self._brake_logged = at

    def _stamp_marks(self, desk, book):
        by_id = {row["position_id"]: row for row in self._mark_rows(book)}
        for item in desk.get("positions") or []:
            found = by_id.get(item.get("position_id"))
            if not found:
                continue
            if found.get("current") is not None:
                item["current_price"] = found["current"]
            if found.get("profit") is not None:
                item["profit"] = found["profit"]

    def _mark_rows(self, book):
        from execution.exness_sizing import floating_pnl
        rows = []
        for item in getattr(book, "positions", ()) or ():
            slot = book.quotes.quote(getattr(item, "symbol", None))
            bid = None if slot is None else slot.bid
            ask = None if slot is None else slot.ask
            mark = bid if getattr(item, "side", None) == "LONG" else ask
            if mark is None:
                mark = bid if bid is not None else ask
            profit = floating_pnl(getattr(item, "side", None), getattr(item, "price", None), mark,
                                  getattr(item, "volume", None), book.specs.get(getattr(item, "symbol", None)))
            rows.append({"position_id": item.ticket,
                         "current": None if mark is None else format(mark, "f"),
                         "profit": None if profit is None else format(profit, "f")})
        return rows

    def _refresh_cycle_deals(self, at):
        """Live closed-deal cache for cycle P/L. Off unless the flag is exactly ``1``.

        This does not clear ``_history_backfill_done``. A new close after that latch
        still reaches the panel. At most one GET per 60 seconds.
        """
        from execution.exness_brakes import flag_is_on
        if not flag_is_on(self._env, "AI_FLOOR_CYCLE_PNL_FROM_DEALS"):
            return
        if not isinstance(at, datetime) or at.tzinfo is None or at.utcoffset() is None:
            return
        last = getattr(self, "_cycle_deals_at", None)
        if isinstance(last, datetime) and last.tzinfo is not None and 0 <= (at - last).total_seconds() < 60:
            return
        self._cycle_deals_at = at
        try:
            from execution.combo_history import refresh_cycle_deals
            refresh_cycle_deals(self.broker, at)
        except Exception as exc:  # noqa: BLE001 - the panel keeps the previous cache
            LOG.warning("component=session_combo event=CYCLE_DEALS_FAILED error_type=%s", type(exc).__name__)

    def _backfill_history(self):
        """GET-only fill of missing historial fields. A failure does not stop the session.

        With the polish flag, a second pass inside 15 minutes does not call the broker.
        The flag off keeps a pass on every manage until nothing is pending.
        """
        if self._combo is None or self._history_backfill_done:
            return
        from execution.panel_polish import polish_enabled
        if polish_enabled(self._env):
            now = None
            try:
                now = self._clock()
            except Exception:  # noqa: BLE001 - a broken clock does not add a GET
                now = None
            last = self._backfill_at
            if (isinstance(now, datetime) and isinstance(last, datetime)
                    and now.tzinfo is not None and last.tzinfo is not None):
                try:
                    gap = (now - last).total_seconds()
                except (TypeError, OverflowError):
                    gap = None
                if gap is not None and 0 <= gap < _BACKFILL_GAP_S:
                    return
            if isinstance(now, datetime) and now.tzinfo is not None:
                self._backfill_at = now
        try:
            from execution.combo_history import backfill_combo_history
            result = backfill_combo_history(self.broker, now=self._clock())
            if result.get("pending") == 0:
                self._history_backfill_done = True
        except Exception as exc:  # noqa: BLE001
            account = "cuenta2" if self._is_cuenta2() else "cuenta1"
            LOG.warning("component=session_combo event=HISTORY_BACKFILL status=failed error_type=%s "
                        "account=%s",
                        type(exc).__name__, account)

    def _reconcile_live_history(self):
        """Direct deals GET when ``AI_FLOOR_LIVE_HISTORY`` is exactly ``1``.

        Off: no GET and no write. On: runs even when the backfill has stopped.
        """
        try:
            from execution.live_history import live_history_enabled, refresh_live_history
            if not live_history_enabled(self._env):
                return
            refresh_live_history(self.broker, now=self._clock())
        except Exception as exc:  # noqa: BLE001 - a history miss must not stop the session
            LOG.warning("component=session_combo event=LIVE_HISTORY status=failed error_type=%s",
                        type(exc).__name__)

    def _manage(self, at, bars):
        try:
            self._backfill_history()
            self._reconcile_live_history()
            self._refresh_cycle_deals(at)
            if bars is None:
                # Cuenta 2 does not pull its own M5 history. Entries come from the shared signal.
                bars = () if self._is_cuenta2() else self._bars(at)
            fresh = self.broker.note_link()
            brake = self.broker.evaluate_brakes(at)
            if brake.flatten:
                self._alert("EXNESS_BRAKE_HALT", {"reason": brake.reason})
            minutes = minutes_from_env(self._env)
            friday = entries_blocked(at) or (minutes is not None and friday_window(at, minutes) != OPEN)
            if not brake.flatten and not friday:
                self._run_combo(at, bars)
                return {}
            if not fresh:
                self._run_combo(at, bars)
                return {"_": "quote_stale"}
            results = {}
            from execution.account2_controls import SWING_TICKET_FLAG, is_swing_position, swing_enabled
            keep_swing = swing_enabled(self._env)
            tickets = ()
            if keep_swing:
                try:
                    stored = self.broker.flag_store.get_flag(SWING_TICKET_FLAG)
                except Exception:  # noqa: BLE001
                    stored = None
                if stored:
                    tickets = (str(stored),)
            for position in self.broker.open_trades():
                if keep_swing and is_swing_position(position, self._env, tickets):
                    continue
                closed = self.broker.close_market(position.ticket, reason=brake.reason or "friday_close",
                                                   client_id=f"flatten-{position.ticket}")
                results[position.ticket] = closed.status
            self._run_combo(at, bars)
            return results
        except Exception as exc:  # noqa: BLE001
            name = type(exc).__name__
            detail = safe_detail(exc)
            if name in ("BrokerUnavailable", "TimeoutError") or "Timeout" in name:
                LOG.warning("component=exness event=MANAGE_DEGRADED error_type=%s detail=%s", name, detail)
                return {"_": "degraded", "error": name}
            LOG.warning("component=exness event=MANAGE_FAILED error_type=%s detail=%s", name, detail)
            return {"_": name}

    def _is_cuenta2(self):
        return str((self._env or {}).get("AI_FLOOR_ACCOUNT_ROLE") or "") == "cuenta2"

    def _run_combo(self, at, bars):
        if self._combo is None:
            return
        bars = () if self._is_cuenta2() else (bars or ())
        # Only cuenta 1 publishes. Cuenta 2 must not price its own entry.
        if not self._is_cuenta2():
            self._publish_shared_signal(at, bars)
        try:
            self._combo.tick(at, bars)
        except Exception as exc:  # noqa: BLE001 - the next tick retries; paper is unchanged
            LOG.warning("component=session_combo event=TICK_FAILED error_type=%s", type(exc).__name__)

    def _publish_shared_signal(self, at, bars):
        """Write the one entry decision only while cuenta 2 is enabled. Off returns before any file."""
        from execution.account_env import account2_enabled, signal_path
        if not account2_enabled(self._env):
            return None
        try:
            from execution.combo_signal import publish_live
            return publish_live(self._env, at, bars, signal_path(self._env))
        except Exception as exc:  # noqa: BLE001 - a missed publish must not change this account's tick
            LOG.warning("component=exness event=SIGNAL_PUBLISH_FAILED error_type=%s", type(exc).__name__)
            return None

    def _candidate(self, context, status):
        if status != PLAN_READY or not isinstance(context, dict):
            return ("IGNORED", None)
        symbol, run_id = context.get("symbol"), context.get("run_id")
        if not isinstance(run_id, str) or not run_id:
            return ("NOT_ROUTED", "run_id_missing")
        if symbol != "EURUSD":
            return ("NOT_ROUTED", "symbol_not_supported")
        if context.get("eligible") is not True:
            return ("NOT_ROUTED", "not_eligible")
        deterministic, ai = context.get("deterministic"), context.get("ai")
        decision = getattr(deterministic, "risk_decision", None)
        if (getattr(deterministic, "final_status", None) != PLAN_READY or getattr(ai, "final_status", None) != PLAN_READY
                or getattr(decision, "status", None) != APPROVED
                or getattr(getattr(ai, "risk_decision", None), "status", None) != APPROVED):
            return ("NOT_ROUTED", "risk_not_approved")
        entry, stop, target = (_dec(getattr(decision, "entry", None)), _dec(getattr(decision, "stop", None)),
                               _dec(getattr(decision, "target", None)))
        side = getattr(decision, "side", None)
        if entry is None or stop is None or target is None or side not in ("LONG", "SHORT"):
            return ("NOT_ROUTED", "plan_decision_mismatch")
        if not (stop < entry < target if side == "LONG" else target < entry < stop):
            return ("NOT_ROUTED", "invalid_plan_geometry")
        return decision, entry, stop, target, side, symbol, run_id

    def on_cycle(self, context, status, at, h1_bars=None, m15_bars=None, h1_closes=None):
        del h1_bars, m15_bars, h1_closes
        try:
            self.manage(at)
            candidate = self._candidate(context, status)
            if len(candidate) == 2:
                return candidate
            # Engine plans, including EMA-only practice, never become Exness orders.
            # The session combo places its own orders from manage() via open_market.
            del candidate
            LOG.info("component=exness event=ORDER_REFUSED reason=session_combo_only")
            return ("NOT_ROUTED", "session_combo_only")
        except Exception as exc:  # noqa: BLE001
            LOG.warning("component=exness event=CYCLE_FAILED error_type=%s", type(exc).__name__)
            return ("NOT_ROUTED", type(exc).__name__)

    def process_operator_requests(self, at):
        return self.manage(at)

    def consume_provider_transition(self, store, config, env, at):
        return None

    def sync_transition_fence(self, store):
        return None

    def drawdown_basis(self):
        return {"source": "EXNESS", "error": "exness_basis_not_oanda"}


def session_from_env(env, *, transport=None, clock=None):
    return ExnessSession(broker_from_env(env, transport=transport, clock=clock), env=env, clock=clock)
