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
from execution.account_env import MODE, child_environ, signal_path
from execution.combo_signal import load, signal_fresh
from execution.manual_close import drain_one, flatten_open, quote_from_broker, should_flatten


LOG = logging.getLogger("ai_floor.cuenta2")


def run_once(env, session, *, now=None, order_for=None):
    """Drain one close, drop a stale shared signal, then run this account's session."""
    now = now or datetime.now(timezone.utc)
    broker = getattr(session, "broker", session)
    try:
        drain_one(env, broker, now=now, price_of=lambda ticket: quote_from_broker(broker, ticket))
    except Exception as exc:  # noqa: BLE001
        LOG.warning("component=cuenta2 event=DRAIN_FAILED error_type=%s", type(exc).__name__)
    mode = env.get(MODE) or "full"
    if mode == "full":
        _discard_stale(env, broker, now, order_for)
    manage = getattr(session, "manage", None)
    if not callable(manage):
        return {"signal": "no_session"}
    try:
        return manage(now)
    except Exception as exc:  # noqa: BLE001
        LOG.warning("component=cuenta2 event=MANAGE_FAILED error_type=%s", type(exc).__name__)
        return {"signal": "failed"}


def _discard_stale(env, broker, now, order_for):
    """Log a stale shared signal. The session places entries from its own bars."""
    del broker, order_for
    try:
        signal = load(signal_path(env))
    except Exception as exc:  # noqa: BLE001
        LOG.warning("component=cuenta2 event=SIGNAL_READ_FAILED error_type=%s", type(exc).__name__)
        return None
    if not isinstance(signal, dict) or signal_fresh(signal, now):
        return None
    LOG.info("component=cuenta2 event=SIGNAL_STALE")
    return {"status": "stale", "signal_id": signal.get("signal_id")}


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


def on_deploy_stop(env, broker, *, now=None):
    """SIGTERM from a restart. Does not flatten."""
    LOG.info("component=cuenta2 event=DEPLOY_STOP")
    return stop_and_flatten(env, broker, now=now)


def open_session(env):
    """This account's session, brakes and alert sink. None when the client cannot be built."""
    try:
        from execution.exness_session import session_from_env
        from runtime.service import attach_broker_alerts
        session = session_from_env(env)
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


def main():
    logging.basicConfig(level=logging.INFO, stream=__import__("sys").stdout, force=True)
    env = os.environ
    if env.get("AI_FLOOR_ACCOUNT_ROLE") != "cuenta2":
        raise RuntimeError("cuenta2 runner")
    stop = False

    def _stop(signum, _frame):
        nonlocal stop
        stop = True
        LOG.info("component=cuenta2 event=STOP signal=%s", signum)

    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)
    session = open_session(env)
    while not stop:
        if should_flatten(env):
            if session is not None:
                stop_and_flatten(env, session.broker)
            break
        if session is not None:
            run_once(env, session)
        time.sleep(5)
    if session is not None:
        on_deploy_stop(env, session.broker)


def prepared_env(base):
    return child_environ(base)


if __name__ == "__main__":
    main()
