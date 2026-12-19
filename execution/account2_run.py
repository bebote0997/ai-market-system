"""Execute one shared signal on cuenta 2. A reject does not touch the other account."""
from datetime import datetime, timezone
from decimal import Decimal

from execution.combo_signal import signal_fresh
from execution.manual_close import record_signal, signal_taken


def execute_signal(env, broker, signal, *, mode="full", order=None, now=None):
    """Send ``signal`` once. ``order`` carries this account's entry, stop and quantity.

    ``mode`` ``exits`` does not send. A duplicate ``signal_id`` does not send again.
    """
    if not isinstance(signal, dict) or not signal.get("signal_id"):
        return {"status": "none"}
    if not signal_fresh(signal, datetime.now(timezone.utc) if now is None else now):
        return {"status": "stale", "signal_id": signal["signal_id"]}
    if mode != "full" or signal.get("action") != "enter":
        record_signal(env, signal["signal_id"])
        return {"status": "skip", "signal_id": signal["signal_id"]}
    if signal.get("side") not in ("LONG", "SHORT"):
        record_signal(env, signal["signal_id"])
        return {"status": "skip", "signal_id": signal["signal_id"]}
    if signal_taken(env, signal["signal_id"]):
        return {"status": "duplicate", "signal_id": signal["signal_id"]}
    if not isinstance(order, dict) or not isinstance(order.get("quantity"), Decimal):
        # Do not consume the id: the next poll can size once a quote exists.
        return {"status": "rejected", "signal_id": signal["signal_id"], "error": "quote_missing"}
    try:
        result = broker.open_market(
            symbol=signal["symbol"], side=signal["side"], quantity=order["quantity"],
            entry=order["entry"], stop=order["stop"],
            client_id=f"sig-{signal['signal_id']}"[-80:], source_run_id="cuenta2",
            target=order.get("target"))
    except Exception as exc:  # noqa: BLE001 - this account only; the other process is not called
        record_signal(env, signal["signal_id"])
        return {"status": "rejected", "signal_id": signal["signal_id"], "error": type(exc).__name__}
    record_signal(env, signal["signal_id"])
    state = getattr(result, "status", None)
    if state == "REJECTED":
        return {"status": "rejected", "signal_id": signal["signal_id"],
                "error": getattr(result, "reason", None) or "rejected"}
    return {"status": "sent", "signal_id": signal["signal_id"]}
