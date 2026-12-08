"""Cuenta 2 loop. It does not import the paper runner.

On SIGTERM or SIGINT the open book is flattened first, unless
``AI_FLOOR_ACCOUNT_2_FLATTEN_ON_STOP`` is exactly ``0``.
"""
from datetime import datetime, timezone
import logging
import os
import signal
import time

from execution.account_env import MODE, child_environ, flatten_on_stop, signal_path
from execution.account2_run import execute_signal
from execution.combo_signal import load
from execution.manual_close import drain_one, flatten_open


LOG = logging.getLogger("ai_floor.cuenta2")


def step(env, broker, *, now=None, order_for=None):
    """One pass: a manual close, then the shared signal when the mode is full. Never raises."""
    now = now or datetime.now(timezone.utc)
    try:
        drain_one(env, broker, now=now)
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
        return execute_signal(env, broker, signal, mode=mode, order=order)
    except Exception as exc:  # noqa: BLE001
        LOG.warning("component=cuenta2 event=SIGNAL_FAILED error_type=%s", type(exc).__name__)
        return {"signal": "failed"}


def stop_and_flatten(env, broker, *, now=None):
    """Flatten when that is still the default, then the caller exits."""
    if not flatten_on_stop(env):
        return []
    try:
        return flatten_open(env, broker, now=now)
    except Exception as exc:  # noqa: BLE001
        LOG.warning("component=cuenta2 event=FLATTEN_FAILED error_type=%s", type(exc).__name__)
        return []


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
    broker = _broker(env)
    while not stop:
        if broker is not None:
            step(env, broker)
        time.sleep(5)
    if broker is not None:
        stop_and_flatten(env, broker)


def _broker(env):
    """Build the session broker from the scrubbed env. None when the client cannot be built."""
    try:
        from execution.exness_broker import broker_from_env
        return broker_from_env(env)
    except Exception as exc:  # noqa: BLE001 - cuenta 1 is another process
        LOG.warning("component=cuenta2 event=CUENTA2_NO_ARRANCA error_type=%s", type(exc).__name__)
        return None


def prepared_env(base):
    """The env ``main`` runs under. Tests use ``child_environ`` directly."""
    return child_environ(base)


if __name__ == "__main__":
    main()
