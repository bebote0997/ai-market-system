"""Cuenta 2 loop. Same Exness session as cuenta 1, its own env and state file.

A deploy SIGTERM stops the loop and does not flatten. Flatten runs only after
``mark_operator_stop`` wrote ``cuenta2_operator_stop`` in this account's database,
and ``AI_FLOOR_ACCOUNT_2_FLATTEN_ON_STOP`` is not ``0``.
"""
from datetime import datetime, timezone
import logging
import os
import signal
import time

from execution.account2_run import execute_signal
from execution.account_env import MODE, child_environ, flatten_disabled, signal_path
from execution.combo_signal import load, signal_fresh
from execution.manual_close import (clear_operator_stop, drain_one, flatten_open, mark_operator_stop,
                                    quote_from_broker, should_flatten, stop_requested)


LOG = logging.getLogger("ai_floor.cuenta2")
_SWING_EVAL_LAST = {}
_SWING_ENTERED = frozenset({"ACCEPTED", "UNKNOWN", "sent", "entered"})
_SWING_EXITED = frozenset({"ACCEPTED", "UNKNOWN", "sent", "closed", "exit"})


def poll_seconds(now):
    """5 s inside the London or fix entry window. 30 s the rest of the day, so M5 reads do not run all day."""
    from execution.session_combo import entry_window
    return 5 if entry_window(now) else 30


def run_once(env, session, *, now=None, order_for=None):
    """Drain a close, manage exits, then consume cuenta 1's signal when entries are allowed."""
    now = now or datetime.now(timezone.utc)
    broker = getattr(session, "broker", session)
    try:
        drain_one(env, broker, now=now, price_of=lambda ticket: quote_from_broker(broker, ticket))
    except Exception as exc:  # noqa: BLE001
        LOG.warning("component=cuenta2 event=DRAIN_FAILED error_type=%s", type(exc).__name__)
    refresh = getattr(session, "refresh_chart", None)
    if callable(refresh):
        try:
            refresh(now)
        except Exception as exc:  # noqa: BLE001
            LOG.warning("component=cuenta2 event=CHART_REFRESH_FAILED error_type=%s", type(exc).__name__)
    managed = None
    manage = getattr(session, "manage", None)
    if callable(manage):
        try:
            managed = manage(now)
        except Exception as exc:  # noqa: BLE001
            LOG.warning("component=cuenta2 event=MANAGE_FAILED error_type=%s", type(exc).__name__)
            managed = "failed"
    signal_result = {"status": "exits"}
    if (env.get(MODE) or "full") == "full":
        signal_result = _consume_signal(env, session, broker, now, order_for)
        _maybe_swing(env, broker, now)
    _refresh_link(session, broker)
    return {"signal": signal_result, "managed": managed}


def _link_refresh_at(session, broker):
    """UTC instant of this refresh. Never the ``now`` captured at the start of the cycle.

    ``quotes.fresh`` treats a tick more than 2 s ahead of ``now`` as not fresh. A cycle that
    lasts longer than that leaves live ticks in the future of the start stamp, and writing
    that stamp would set ``exness_link`` to ``0``. The session clock, then the broker clock,
    then the wall clock, is the time of the refresh itself. Tests inject the first two.
    """
    for owner in (session, broker):
        clock = getattr(owner, "_clock", None)
        if not callable(clock):
            continue
        try:
            current = clock()
        except Exception:  # noqa: BLE001 - a broken clock falls through to the next source
            continue
        if isinstance(current, datetime) and current.tzinfo is not None and current.utcoffset() is not None:
            return current.astimezone(timezone.utc)
    return datetime.now(timezone.utc)


def _refresh_link(session, broker):
    """Keep ``exness_link_at`` current from in-memory quotes. No extra GET."""
    at = _link_refresh_at(session, broker)
    refresh = getattr(session, "refresh_link", None)
    if callable(refresh):
        try:
            refresh(at)
        except Exception as exc:  # noqa: BLE001 - the panel must not stop the poll
            LOG.warning("component=cuenta2 event=LINK_REFRESH_FAILED error_type=%s", type(exc).__name__)
        return
    transport = getattr(broker, "_transport", None)
    quotes = getattr(transport, "quotes", None)
    if quotes is None or not hasattr(quotes, "fresh"):
        return
    try:
        from execution.exness_brakes import touch_link
        from execution.exness_broker import _stale_seconds
        limit = _stale_seconds(getattr(broker, "_env", {}) or {})
        fresh = bool(limit) and quotes.fresh(at, limit) is True
        store = getattr(getattr(broker, "_brakes", None), "_store", None)
        if store is None:
            return
        touch_link(store, fresh=fresh, at=at)
    except Exception as exc:  # noqa: BLE001
        LOG.warning("component=cuenta2 event=LINK_REFRESH_FAILED error_type=%s", type(exc).__name__)


def reset_swing_eval_log():
    """Drop the last SWING_EVAL snapshot. Tests use this so cycles stay independent."""
    _SWING_EVAL_LAST.clear()


def _ny_day(now):
    from execution.cadjpy_swing import NY
    if not isinstance(now, datetime) or now.tzinfo is None:
        return "unknown"
    return now.astimezone(NY).date().isoformat()


def _last_bar_label(bars):
    if not bars:
        return "none"
    last = bars[-1]
    stamp = getattr(last, "open_time", None)
    if stamp is None and isinstance(last, dict):
        stamp = last.get("open_time")
    if stamp is None:
        return "none"
    try:
        from execution.cadjpy_swing import NY
        if hasattr(stamp, "astimezone") and getattr(stamp, "tzinfo", None) is not None:
            return stamp.astimezone(NY).date().isoformat()
    except Exception:  # noqa: BLE001
        pass
    if hasattr(stamp, "date"):
        try:
            return stamp.date().isoformat()
        except Exception:  # noqa: BLE001
            return "none"
    text = str(stamp)
    return text[:10] if text else "none"


def _bars_source(broker, bars):
    source = getattr(broker, "_daily_bars_source", None)
    if source in ("cache", "fetch", "none"):
        return source
    return "fetch" if bars else "none"


def _in_swing_window(now):
    from execution.cadjpy_swing import NY, in_rollover
    if not isinstance(now, datetime) or now.tzinfo is None:
        return False
    if in_rollover(now):
        return False
    return now.astimezone(NY).hour >= 18


def _swing_signal_label(bars, closes):
    from execution.cadjpy_swing import swing_signal
    prices = closes
    if bars:
        extracted = []
        for bar in bars:
            close = getattr(bar, "close", None)
            if close is None and isinstance(bar, dict):
                close = bar.get("close")
            if close is None:
                extracted = None
                break
            extracted.append(close)
        if extracted:
            prices = extracted
    try:
        side = swing_signal(prices)
    except Exception:  # noqa: BLE001 - a bad series is logged as no signal
        return "none"
    return side if side in ("LONG", "SHORT") else "none"


def _swing_eval_status(flag, issue, bars, enter_status, exit_status):
    if flag == "off":
        return "off", None
    if issue == "symbol_not_allowed":
        return "error:symbol_not_allowed", "symbol_not_allowed"
    if issue == "parse":
        return "error:parse", "parse"
    if issue == "gap":
        return "no_data", "gap"
    rows = tuple(bars or ())
    if not rows or issue == "empty":
        return "no_data", "empty"
    if exit_status in _SWING_EXITED:
        return "exit", None
    if enter_status in _SWING_ENTERED:
        return "entered", None
    if enter_status == "no_setup":
        return "no_setup", "short_bars" if len(rows) < 100 else None
    if enter_status:
        reason = "short_bars" if enter_status in ("wait", "rollover") and len(rows) < 100 else None
        return str(enter_status), reason
    return "no_data", None


def _emit_swing_eval(now, *, flag, bars, last_bar, source, evaluated, signal, status, reason=None):
    """INFO SWING_EVAL. Identical consecutive cycles stay silent. Logging never raises."""
    try:
        day = _ny_day(now)
        snapshot = (day, flag, status, signal, evaluated, reason, source, len(tuple(bars or ())), last_bar)
        if _SWING_EVAL_LAST.get("cuenta2") == snapshot:
            return
        _SWING_EVAL_LAST["cuenta2"] = snapshot
        extra = "" if not reason else " reason=%s" % reason
        LOG.info(
            "component=cuenta2 event=SWING_EVAL account=cuenta2 symbol=CADJPY flag=%s bars=%s "
            "last_bar=%s source=%s evaluated=%s signal=%s status=%s%s",
            flag, len(tuple(bars or ())), last_bar, source,
            "true" if evaluated else "false", signal, status, extra)
    except Exception:  # noqa: BLE001 - a log miss must not change the swing
        return


def _maybe_swing(env, broker, now):
    """CADJPY swing. Flag off returns before any quote or order."""
    from execution.account2_controls import swing_enabled
    flag_on = swing_enabled(env)
    flag = "on" if flag_on else "off"
    if not flag_on:
        _emit_swing_eval(now, flag=flag, bars=(), last_bar="none", source="none",
                         evaluated=False, signal="none", status="off")
        return {"status": "off"}
    from execution.cadjpy_swing import maybe_enter, maybe_exit, sync_swing_ticket
    sync_swing_ticket(broker)
    bars = ()
    reader = getattr(broker, "daily_bars", None) or getattr(broker, "daily_closes", None)
    if callable(reader):
        try:
            bars = reader("CADJPY") or ()
        except Exception as exc:  # noqa: BLE001
            LOG.warning("component=cuenta2 event=SWING_BARS_FAILED error_type=%s", type(exc).__name__)
            _emit_swing_eval(now, flag=flag, bars=(), last_bar="none",
                             source=_bars_source(broker, ()), evaluated=_in_swing_window(now),
                             signal="none", status="error:%s" % type(exc).__name__)
            return {"status": "no_data"}
    source = _bars_source(broker, bars)
    issue = getattr(broker, "_daily_bars_issue", None)
    last_bar = _last_bar_label(bars)
    evaluated = _in_swing_window(now)
    closes = tuple(getattr(bar, "close", bar) for bar in bars)
    signal = _swing_signal_label(bars, closes) if evaluated and bars else "none"
    exit_result = None
    try:
        exit_result = maybe_exit(env, broker, bars, now)
    except Exception as exc:  # noqa: BLE001
        LOG.warning("component=cuenta2 event=SWING_EXIT_FAILED error_type=%s", type(exc).__name__)
        _emit_swing_eval(now, flag=flag, bars=bars, last_bar=last_bar, source=source,
                         evaluated=evaluated, signal=signal, status="error:%s" % type(exc).__name__)
    equity = None
    try:
        book = broker._read()
        equity = None if book.balance is None else book.balance.equity
    except Exception:  # noqa: BLE001
        equity = None
    day = now.date().isoformat() if hasattr(now, "date") else "unknown"
    try:
        result = maybe_enter(env, broker, closes, day, equity=equity, now=now, bars=bars)
    except Exception as exc:  # noqa: BLE001
        LOG.warning("component=cuenta2 event=SWING_FAILED error_type=%s", type(exc).__name__)
        _emit_swing_eval(now, flag=flag, bars=bars, last_bar=last_bar, source=source,
                         evaluated=evaluated, signal=signal, status="error:%s" % type(exc).__name__)
        return {"status": "failed"}
    enter_status = None if not isinstance(result, dict) else result.get("status")
    exit_status = None if not isinstance(exit_result, dict) else exit_result.get("status")
    status, reason = _swing_eval_status(flag, issue, bars, enter_status, exit_status)
    if enter_status in _SWING_ENTERED and result.get("side") in ("LONG", "SHORT"):
        signal = result.get("side")
    _emit_swing_eval(now, flag=flag, bars=bars, last_bar=last_bar, source=source,
                     evaluated=evaluated, signal=signal, status=status, reason=reason)
    return result


def _consume_signal(env, session, broker, now, order_for):
    """Send cuenta 1's published signal once, sized on this account. This process does not price another one."""
    try:
        signal = load(signal_path(env))
    except Exception as exc:  # noqa: BLE001
        LOG.warning("component=cuenta2 event=SIGNAL_READ_FAILED error_type=%s", type(exc).__name__)
        return {"status": "unread"}
    if not isinstance(signal, dict):
        return {"status": "none"}
    if not signal_fresh(signal, now):
        LOG.info("component=cuenta2 event=SIGNAL_STALE")
        return execute_signal(env, broker, signal, mode="full", order=None, now=now)
    if callable(order_for):
        try:
            order = order_for(signal)
        except Exception:  # noqa: BLE001
            order = None
        return execute_signal(env, broker, signal, mode="full", order=order, now=now)
    combo = getattr(session, "_combo", None)
    enter = getattr(combo, "enter_shared", None)
    if not callable(enter):
        return {"status": "rejected", "signal_id": signal.get("signal_id"), "error": "no_combo"}
    try:
        return enter(signal, now)
    except Exception as exc:  # noqa: BLE001
        LOG.warning("component=cuenta2 event=SIGNAL_FAILED error_type=%s", type(exc).__name__)
        return {"status": "rejected", "signal_id": signal.get("signal_id"), "error": type(exc).__name__}


def step(env, broker, *, now=None, order_for=None):
    """Compatibility pass used by tests that send one sized order from a fresh signal."""
    now = now or datetime.now(timezone.utc)
    try:
        drain_one(env, broker, now=now, price_of=lambda ticket: quote_from_broker(broker, ticket))
    except Exception as exc:  # noqa: BLE001
        LOG.warning("component=cuenta2 event=DRAIN_FAILED error_type=%s", type(exc).__name__)
    mode = env.get(MODE) or "full"
    if mode != "full":
        return {"signal": "exits"}
    try:
        signal = load(signal_path(env))
    except Exception as exc:  # noqa: BLE001
        LOG.warning("component=cuenta2 event=SIGNAL_READ_FAILED error_type=%s", type(exc).__name__)
        return {"signal": "unread"}
    order = None
    if callable(order_for) and isinstance(signal, dict):
        try:
            order = order_for(signal)
        except Exception:  # noqa: BLE001
            order = None
    try:
        return execute_signal(env, broker, signal, mode=mode, order=order, now=now)
    except Exception as exc:  # noqa: BLE001
        LOG.warning("component=cuenta2 event=SIGNAL_FAILED error_type=%s", type(exc).__name__)
        return {"signal": "failed"}


def stop_and_flatten(env, broker, *, now=None, alert=None):
    """Flatten only when the operator mark is set. A deploy stop calls this and does nothing."""
    if not should_flatten(env):
        return []
    try:
        return flatten_open(env, broker, now=now, alert=alert)
    except Exception as exc:  # noqa: BLE001
        LOG.warning("component=cuenta2 event=FLATTEN_FAILED error_type=%s", type(exc).__name__)
        return []


def prepare_boot(env, broker=None):
    """A process start never flattens. The stop marker, if a human left it, stays."""
    del broker
    clear_operator_stop(env)
    return []


def on_deploy_stop(env, broker, *, now=None, alert=None):
    """SIGTERM from a restart. Never flattens, even if the operator mark is set."""
    del env, broker, now, alert
    LOG.info("component=cuenta2 event=DEPLOY_STOP")
    return []


def _still_open(broker):
    try:
        return any(getattr(item, "ticket", None) for item in broker.open_trades())
    except Exception:  # noqa: BLE001
        return True


def open_session(env, *, transport=None, clock=None):
    """This account's session, brakes and alert sink. None when the client cannot be built."""
    try:
        from execution.exness_session import session_from_env
        from runtime.service import attach_broker_alerts
        session = session_from_env(env, transport=transport, clock=clock)
    except Exception as exc:  # noqa: BLE001
        LOG.warning("component=cuenta2 event=CUENTA2_NO_ARRANCA error_type=%s", type(exc).__name__)
        return None
    try:
        attach_broker_alerts(session, env)
        sink = getattr(session, "on_alert", None)
        if callable(sink):
            session.on_alert = _tagged(sink)
    except Exception as exc:  # noqa: BLE001
        LOG.warning("component=cuenta2 event=ALERTS_UNAVAILABLE error_type=%s", type(exc).__name__)
    return session


def _tagged(sink):
    def alert(kind, detail):
        body = dict(detail or {})
        body["cuenta"] = "cuenta2"
        return sink(kind, body)
    return alert


def main(environ=None, *, transport=None, clock=None, sleep=None, cycles=None):
    """Cuenta 2 loop. ``exits`` keeps cycling without new entries. A stop file flattens and ends the loop."""
    logging.basicConfig(level=logging.INFO, stream=__import__("sys").stdout, force=True)
    env = os.environ if environ is None else environ
    try:
        from execution.account_log import install_account_filter, set_account_context
        set_account_context(env)
        install_account_filter()
    except Exception:  # noqa: BLE001 - logging must not block the loop
        pass
    if env.get("AI_FLOOR_ACCOUNT_ROLE") != "cuenta2":
        raise RuntimeError("cuenta2 runner")
    try:  # Opt-in Account 2 launch reset. Unset token: no-op. Never touches Account 1.
        from execution.launch_reset import apply_launch_reset
        apply_launch_reset(env)
    except Exception:  # noqa: BLE001 - the reset must not take the account down
        logging.getLogger("ai_floor.launch_reset").warning(
            "component=launch_reset event=RESET_ABORTED reason=startup_error")
    stop = False

    def _stop(signum, _frame):
        nonlocal stop
        stop = True
        LOG.info("component=cuenta2 event=STOP signal=%s", signum)

    try:
        signal.signal(signal.SIGTERM, _stop)
        signal.signal(signal.SIGINT, _stop)
    except ValueError:
        pass
    session = open_session(env, transport=transport, clock=clock)
    prepare_boot(env)
    # A marker with flatten still armed means stay down (no second flatten).
    # Flatten disabled keeps the loop, but only for exits.
    if stop_requested(env) and not flatten_disabled(env):
        if session is not None:
            on_deploy_stop(env, session.broker, alert=getattr(session, "on_alert", None))
        return session
    if stop_requested(env):
        env[MODE] = "exits"
    sleeper = time.sleep if sleep is None else sleep

    def now():
        if clock is None:
            return datetime.now(timezone.utc)
        current = clock()
        return current if isinstance(current, datetime) else datetime.now(timezone.utc)

    done = 0
    while not stop:
        if stop_requested(env) and session is not None and not flatten_disabled(env):
            mark_operator_stop(env)
            alert = getattr(session, "on_alert", None)
            closed = stop_and_flatten(env, session.broker, alert=alert, now=now())
            if closed or not _still_open(session.broker):
                clear_operator_stop(env)
                break
        elif session is not None:
            if stop_requested(env):
                env[MODE] = "exits"
            run_once(env, session, now=now())
        done += 1
        if stop or (cycles is not None and done >= cycles):
            break
        sleeper(poll_seconds(now()))
    if session is not None:
        on_deploy_stop(env, session.broker, alert=getattr(session, "on_alert", None))
    return session


def prepared_env(base):
    return child_environ(base)


if __name__ == "__main__":
    main()
