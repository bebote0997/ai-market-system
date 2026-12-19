"""Best-effort Slack alerts for broker-demo router events (``BrokerDemoRouter.on_alert``).

``broker_alert_sink_from_env`` returns None unless ``AI_FLOOR_ALERTS_ENABLED == "1"`` (exact, same rule as
``runtime.alert_dispatch.alerts_enabled``) and at least one channel is configured: ``SLACK_WEBHOOK_URL`` as a Slack
HTTPS webhook and/or (production) Gmail. Each channel is delivered and counted independently: a Gmail-only setup
still emails, and a Slack failure never suppresses the email (nor an email failure the Slack message). The sink turns a
whitelisted event kind into one Spanish line built only from a safe subset of the detail (symbol, side, units, reason,
trade id masked to its last 4 characters, P&L / floor amounts); tokens, account ids, client ids and URLs never reach
the message. At most one identical (kind, reason) message per minute and 20 messages per hour per process; extras are
dropped silently and counted. Delivery uses ``runtime.notifications.send_slack`` with a 5 s timeout from a daemon worker thread fed by a bounded
queue (``QUEUE_MAX``; overflow is dropped and counted), so a slow Slack never delays the router (emergency / loss
flattening); the sink never raises and failures are logged by type only.

DEC-ALERTS-REDESIGN-1: with a ``rich`` builder (production: ``runtime.trade_alert_source.trade_alert``, OANDA demo
data only) the opened / closed trade events (ACCEPTED, CLOSED, CLOSED_AT_BROKER) become a short Floor-style Block Kit
message (coloured side bar, link buttons) and, when Gmail is configured, the dark HTML email; the builder runs in the
worker thread and any failure falls back to the one-line text. MANUAL_CLOSE is then folded into the CLOSED alert.
Trade events are de-duplicated per trade id (two trades closing in the same minute are both reported).
"""
from collections import deque
from decimal import Decimal
import logging
import os
import queue
import re
import threading
import time

from runtime.alert_dispatch import alerts_enabled
from runtime.notifications import _slack_post, send_slack, valid_slack_webhook
from runtime.trade_alert_source import FOLDED_KINDS, RICH_KINDS
from runtime.trade_alerts import trade_email, trade_slack_payload

LOG = logging.getLogger("ai_floor.broker.alerts")
TIMEOUT_SECONDS = 5
DEDUP_SECONDS = 60
HOURLY_CAP = 20
QUEUE_MAX = 20
PREFIX = "[OANDA demo]"
MESSAGES = {
    "ACCEPTED": "Orden enviada",
    "REJECTED": "Orden rechazada",
    "UNKNOWN": "Orden en estado desconocido (bloquea entradas hasta reconciliar)",
    "CLOSED": "Operación cerrada",
    "CLOSE_UNKNOWN": "Cierre en estado desconocido",
    "CLOSE_FAILED": "Fallo al cerrar operación",
    "CLOSED_AT_BROKER": "Operación cerrada en el broker (SL/TP)",
    "BREAKEVEN": "Stop movido a breakeven",
    "DRIFT": "Desajuste broker/estado local: entradas bloqueadas",
    "UNRESOLVED_ACTION": "Acción sin resolver: entradas bloqueadas",
    "DAILY_LOSS_HALT": "Límite de pérdida diaria alcanzado: entradas detenidas",
    "DAILY_LOSS_RESUMED": "Nuevo día: límite de pérdida diaria reanudado",
    "DRAWDOWN_HALT": "Drawdown máximo alcanzado: trading detenido",
    "FLATTEN_DAILY_LOSS": "Cierre de posiciones por pérdida diaria",
    "FLATTEN_DRAWDOWN": "Cierre de posiciones por drawdown",
    "EMERGENCY_BUTTON": "Botón de emergencia: cerrando operaciones",
    "FLATTEN_REQUEST_DONE": "Emergencia: todas las operaciones cerradas",
    "DRIFT_CLEARED": "Desajuste resuelto: entradas desbloqueadas",
    "DRIFT_CLEAR_REFUSED": "Desbloqueo de desajuste rechazado",
    "FRIDAY_FLATTEN_FAILED": "Cierre previo al viernes incompleto",
    "MANUAL_CLOSE": "Cierre manual del owner (botón «Cerrar operación»)",
    "MANUAL_CLOSE_FAILED": "Cierre manual rechazado por el broker (la operación sigue abierta)",
    "FILL_ANCHOR_REFUSED": "Entrada rechazada: el precio se alejó demasiado del plan (no se abrió operación)",
    "FILL_OUT_OF_POLICY": "Operación abierta con SL/TP fuera de la política (SL 25 pips, TP 50 pips): revisar",
    "LIMIT_PENDING": "Orden límite pendiente (retroceso fijo de 12,5 pips, válida 24 h)",
    "LIMIT_EXPIRED": "Orden límite cancelada: no se ejecutó a tiempo",
    "LIMIT_CANCELLED": "Orden límite cancelada",
    "PARTIAL_CLOSE": "Cierre parcial",
    "TRAIL": "Stop de seguimiento movido (a 1R)",
    "EXNESS_DISCONNECTED": "Exness sin precio reciente: no se abren operaciones",
    "EXNESS_BRAKE_HALT": "Freno de la cuenta Exness: entradas detenidas",
    "EXNESS_SLTP_REJECTED": "Protección nueva rechazada: se conserva la orden anterior",
    "EXNESS_PROTECTION_CLOSE_FAILED": "No se pudo cerrar la posición sin stop: se reintenta",
    "DISK_FULL": "Disco lleno al recuperar el estado",
    "EXNESS_LONDON_BOOK": "Salida de Londres sin un único ticket en el libro: no se cierra",
    "EXNESS_FIX_BOOK": "Salida del Fix sin un único ticket en el libro: no se cierra",
    "EXNESS_ACK_ADOPTED": "Posición abierta tras un ack sin confirmar: queda ligada a la pata",
    "EXNESS_ORPHAN_POSITION": "Posición huérfana en el libro de Exness",
    "EXNESS_PROTECTION_UNKNOWN": "El replace de SL/TP quedó UNKNOWN: se relee el libro",
    "EXNESS_EXIT_FAILED": "La salida no cerró la posición: se reintenta",
    "EXNESS_COMBO_OVERDUE": "Posición del combo vencida",
}
# One Spanish line per reason. The kind stays EXNESS_COMBO_OVERDUE so the sink does not drop it.
_COMBO_OVERDUE_TEXT = {
    "fix_30m": "El Fix superó los 30 min y sigue abierto: se cierra",
    "london_1100": "Londres pasó de las 11:00 ET y sigue abierto: se cierra",
    "close_exhausted": "CRITICAL: el cierre del combo falló tres veces y se sigue reintentando",
    "exit_unknown": "No se pudo calcular la hora de salida del combo",
    "book_mismatch": "La pata figura cerrada y el broker aún tiene la posición",
}
_SAFE = re.compile(r"[^A-Za-z0-9_:.\-]")
_LONG_DIGITS = re.compile(r"\d{5,}")
_URL = re.compile(r"\w+://\S*")
_CENT = Decimal("0.01")


def _word(value, limit=48):
    """Short code-like token (reasons, sides, symbols); anything URL-like or carrying long digit runs is masked."""
    if value is None or isinstance(value, (dict, list, tuple, set)):
        return None
    text = _SAFE.sub("", str(value))
    if "http" in text.lower() or "hooks" in text.lower():
        return "redacted"
    return _LONG_DIGITS.sub("#", text)[:limit] or None


def _amount(value):
    try:
        out = Decimal(str(value))
    except (ArithmeticError, ValueError, TypeError):
        return None
    return str(out.quantize(_CENT)) if out.is_finite() else None


def mask_id(value):
    text = _SAFE.sub("", str(value or ""))
    return f"…{text[-4:]}" if text else None


def _reason(detail):
    reasons = detail.get("reasons")
    if isinstance(reasons, (list, tuple)):
        return ",".join(filter(None, (_word(r, 32) for r in reasons[:4]))) or None
    return _word(detail.get("reason"))


def _count(value):
    return len(value) if isinstance(value, (list, tuple, dict, set)) else None


def build_message(kind, detail):
    """One Spanish line for a whitelisted kind (None otherwise). ``detail`` may be a dict or a free-text string."""
    label = MESSAGES.get(kind)
    if label is None:
        return None
    if kind == "EXNESS_COMBO_OVERDUE" and isinstance(detail, dict):
        specific = _COMBO_OVERDUE_TEXT.get(str(detail.get("reason") or ""))
        if specific:
            label = specific
    prefix = "[Exness]" if str(kind).startswith("EXNESS_") else PREFIX
    parts = [f"{prefix} {label}"]
    if isinstance(detail, str):
        text = _LONG_DIGITS.sub("#", _URL.sub("", detail)).strip()[:160]
        return " · ".join(parts + ([text] if text else []))
    detail = detail if isinstance(detail, dict) else {}
    order = " ".join(filter(None, (_word(detail.get("symbol"), 12), _word(detail.get("side"), 8))))
    units = _word(detail.get("units"), 12)
    if units:
        order = f"{order} {units} u".strip()
    if order:
        parts.append(order)
    if detail.get("trade_id"):
        parts.append(f"trade {mask_id(detail['trade_id'])}")
    for key, name in (("pnl", "P&L"), ("floor", "suelo")):
        amount = None if detail.get(key) is None else _amount(detail[key])
        if amount is not None:
            parts.append(f"{name} {amount}")
    for key, name in (("trades", "operaciones"), ("client_ids", "operaciones"), ("results", "operaciones")):
        count = _count(detail.get(key))
        if count:
            parts.append(f"{name}: {count}")
            break
    if isinstance(detail.get("open_trades"), int):
        parts.append(f"abiertas: {detail['open_trades']}")
    window = _word(detail.get("window"), 16)
    if window:
        parts.append(f"ventana: {window}")
    reason = _reason(detail)
    if reason:
        parts.append(f"motivo: {reason}")
    cuenta = _word(detail.get("cuenta"), 16)
    if cuenta:
        parts.append(cuenta)
    for key, name in (("limit_price", "límite"), ("price", "precio"), ("stop", "stop")):
        shown = _price(detail.get(key))
        if shown:
            parts.append(f"{name} {shown}")
    return " · ".join(parts)


def _price(value):
    """A FX price for an alert (not an account id, not a token)."""
    try:
        out = Decimal(str(value))
    except (ArithmeticError, ValueError, TypeError):
        return None
    if not out.is_finite() or out <= 0 or out >= 100000:
        return None
    return format(out.quantize(Decimal("0.00001")), "f")


class BrokerAlertSink:
    """Callable ``(kind, detail)``; rate limited, never raises."""

    def __init__(self, webhook_url, *, transport=None, clock=None, timeout=TIMEOUT_SECONDS, background=False,
                 rich=None, email=None):
        self._webhook_url = webhook_url
        self._rich = rich  # callable(kind, detail) -> runtime.trade_alerts.TradeAlert | None
        self._email = email  # GmailEmailChannel-like (``configured`` + ``send_rendered``) or None
        self._queue = queue.Queue(maxsize=QUEUE_MAX) if background else None
        self._worker = None
        self._worker_lock = threading.Lock()
        self._transport = transport or _slack_post
        self._clock = clock or time.monotonic
        self._timeout = min(float(timeout), TIMEOUT_SECONDS)
        self._last = {}
        self._sent = deque()
        self.sent = 0  # Slack outcomes
        self.dropped = 0
        self.failed = 0
        self.email_sent = 0  # email outcomes, tracked separately
        self.email_failed = 0

    def __repr__(self):
        return (f"BrokerAlertSink(sent={self.sent}, dropped={self.dropped}, failed={self.failed}, "
                f"email_sent={self.email_sent}, email_failed={self.email_failed})")

    __str__ = __repr__

    def _allowed(self, key, now):
        last = self._last.get(key)
        if last is not None and now - last < DEDUP_SECONDS:
            return False
        while self._sent and now - self._sent[0] >= 3600:
            self._sent.popleft()
        if len(self._sent) >= HOURLY_CAP:
            return False
        self._last[key] = now
        self._sent.append(now)
        return True

    def __call__(self, kind, detail=None):
        try:
            text = build_message(kind, detail)
            if text is None or (self._rich is not None and kind in FOLDED_KINDS):
                return
            key = (kind, _reason(detail) if isinstance(detail, dict) else None,
                   detail.get("trade_id") if kind in RICH_KINDS and isinstance(detail, dict) else None)
            if not self._allowed(key, self._clock()):
                self.dropped += 1
                return
            item = (kind, dict(detail) if isinstance(detail, dict) else detail, text)
            if self._queue is None:
                self._deliver(item)
                return
            self._ensure_worker()
            try:
                self._queue.put_nowait(item)
            except queue.Full:
                self.dropped += 1
        except Exception as exc:  # noqa: BLE001 - alerting never breaks routing
            self.failed += 1
            LOG.warning("component=broker_alerts event=SEND_FAILED error_type=%s", type(exc).__name__)

    def _payload(self, kind, detail, text):
        """(slack payload, TradeAlert or None): the Floor-style message when the rich builder has the data."""
        if self._rich is not None and kind in RICH_KINDS:
            try:
                alert = self._rich(kind, detail)
                if alert is not None:
                    return trade_slack_payload(alert), alert
            except Exception as exc:  # noqa: BLE001 - plain line fallback
                LOG.warning("component=broker_alerts event=RICH_FAILED error_type=%s", type(exc).__name__)
        return {"text": text}, None

    def _deliver(self, item):
        """Slack and email independently, each once (best effort): one channel's failure never skips the other."""
        kind, detail, text = item
        payload, alert = self._payload(kind, detail, text)
        if self._webhook_url:
            try:
                send_slack(self._transport, self._webhook_url, payload, self._timeout)
                self.sent += 1
            except Exception as exc:  # noqa: BLE001 - alerting never breaks routing
                self.failed += 1
                LOG.warning("component=broker_alerts event=SEND_FAILED error_type=%s", type(exc).__name__)
        if alert is not None and self._email is not None and self._email.configured:
            try:
                self._email.send_rendered(*trade_email(alert), event_id=f"{kind}:{detail.get('trade_id')}")
                self.email_sent += 1
            except Exception as exc:  # noqa: BLE001
                self.email_failed += 1
                LOG.warning("component=broker_alerts event=EMAIL_FAILED error_type=%s",
                            getattr(exc, "code", None) or type(exc).__name__)

    def _ensure_worker(self):
        with self._worker_lock:
            if self._worker is not None and self._worker.is_alive():
                return
            self._worker = threading.Thread(target=self._run, name="broker-alerts", daemon=True)
            self._worker.start()

    def _run(self):
        while True:
            try:
                item = self._queue.get()
                try:
                    self._deliver(item)
                finally:
                    self._queue.task_done()
            except Exception:  # noqa: BLE001 - the worker never dies noisily
                continue

    def flush(self, timeout=10.0):
        """Wait until queued messages were delivered (tests / shutdown); True when drained."""
        if self._queue is None:
            return True
        deadline = time.monotonic() + timeout
        while self._queue.unfinished_tasks and time.monotonic() < deadline:
            time.sleep(0.01)
        return not self._queue.unfinished_tasks


def notify_high(kind, detail=None, sink=None):
    """Log a HIGH alert and hand it to the broker sink when one is configured. Never raises."""
    detail = dict(detail or {})
    detail.setdefault("severity", "HIGH")
    detail.setdefault("reason", kind)
    LOG.error("component=broker_alerts event=%s severity=HIGH reason=%s", kind, detail.get("reason"))
    target = sink
    if target is None:
        try:
            target = broker_alert_sink_from_env()
        except Exception:  # noqa: BLE001 - alerting never blocks startup
            target = None
    if target is None:
        return
    try:
        target(kind, detail)
    except Exception as exc:  # noqa: BLE001
        LOG.warning("component=broker_alerts event=SEND_FAILED error_type=%s", type(exc).__name__)


def broker_alert_sink_from_env(env=None, transport=None, clock=None, rich=None):
    """BrokerAlertSink when alerts are ON and Slack (valid webhook) and/or Gmail is configured; else None.

    Production (no injected transport): Floor-style trade alerts from OANDA demo data to Slack when the webhook is
    set and by email when Gmail is configured, independently. Injected transports (tests) keep the plain one-line
    Slack messages unless ``rich`` is given, and never email."""
    env = os.environ if env is None else env
    if not alerts_enabled(env):
        return None
    url = env.get("SLACK_WEBHOOK_URL") or None
    if url and not valid_slack_webhook(url):
        LOG.warning("component=broker_alerts event=SLACK_DISABLED reason=invalid_webhook_url")
        url = None
    email = None
    if transport is None and rich is None:
        from runtime.alert_channels import GmailEmailChannel
        from runtime.trade_alert_source import trade_alert
        snapshot = dict(env)
        rich = lambda kind, detail: trade_alert(kind, detail, snapshot)  # noqa: E731
        email = GmailEmailChannel(environ=snapshot)
        email = email if email.configured else None
    if url is None and email is None:
        return None
    return BrokerAlertSink(url, transport=transport, clock=clock, background=transport is None, rich=rich,
                           email=email)


__all__ = ["MESSAGES", "BrokerAlertSink", "broker_alert_sink_from_env", "build_message", "mask_id",
           "notify_high"]
