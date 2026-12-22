"""Signed REST calls. The HTTP function is injected so tests never open a socket.

Discovery is cached. Mutating calls reuse one idempotency key and are not sent twice.
HTTP 429 is not retried (the troubleshooting page says REQUEST_RATE_LIMIT is not retried automatically).
The limits JSON shape is not published on the pages we could read, so the Floor also keeps a minimum gap
between calls (``AI_FLOOR_EXNESS_MIN_INTERVAL_MS``, default 100). A call inside that gap waits.
It is not rejected, and the wait is not a retry of HTTP 429. TODO: parse
``GET /v1/configuration/accounts/{account_id}/limits`` once its field names are confirmed.
"""
from collections import deque
from datetime import datetime, timezone
import json
import logging
import re
from threading import Lock
import time
from urllib.parse import urlsplit

# Auth is a signed header (EXN-API-KEY + EXN-TIMESTAMP + HMAC), not a bearer token and not a refresh token.
# There is nothing to expire in this process. A single HTTP 401 AUTH_INVALID_API_KEY (seen once on
# 2026-11-19 ~17:02 ET, gone by 17:10 without a key change) is retried once after the cached access point
# is dropped. A GET 401 AUTH_INVALID_SIGNATURE is retried once the same way. POST and DELETE are not
# retried for a signature failure. Nothing here rotates the key.

from execution.exness_sign import headers


MIN_INTERVAL_ENV = "AI_FLOOR_EXNESS_MIN_INTERVAL_MS"
DEFAULT_MIN_INTERVAL_MS = 100
# Per-operation REST limits read from GET /v1/configuration/accounts/{account_id}/limits on 2026-11-15
# (every window is 1 s). The 100 ms gap alone allows 10 calls a second, so three candle GETs in one manage
# hit the 2/s candle limit: the third one (EURUSD) got HTTP 429 REQUEST_RATE_LIMIT and the 1 s block that
# follows failed the account read. A call waits until its operation has room; it is never retried.
OPERATION_WINDOW_MS = 1050  # 1 s window plus a margin for clock jitter between the Floor and the server
# The 2/s operations (candles, snapshot, instruments, limits) get 150 ms of margin for a server clock offset.
TWO_PER_SECOND_WINDOW_MS = 1150
MAX_WAIT_STEP_MS = TWO_PER_SECOND_WINDOW_MS  # one sleep never exceeds one window; the slot is re-checked after it
# A GET may wait out a short local block after HTTP 429. The blocked request was never sent, so this is
# not a retry of REQUEST_RATE_LIMIT. Orders stay fail-closed and do not wait.
GET_BLOCK_WAIT_MS = 2000
_OPERATION_LIMITS = (
    (re.compile(r"^/v1/market-data/accounts/[0-9]+/candles(?:\?|$)"), "candles", 2),
    (re.compile(r"^/v1/trading/accounts/[0-9]+/snapshot(?:\?|$)"), "snapshot", 2),
    (re.compile(r"^/v1/configuration/accounts/[0-9]+/instruments(?:\?|$)"), "instruments", 2),
    (re.compile(r"^/v1/configuration/accounts/[0-9]+/instruments/[^/?]+/conditions(?:\?|$)"), "conditions", 4),
    (re.compile(r"^/v1/configuration/accounts/[0-9]+/account(?:\?|$)"), "account", 4),
    (re.compile(r"^/v1/configuration/accounts/[0-9]+/limits(?:\?|$)"), "limits", 2),
)


def operation_limit(method, path):
    """``(name, calls_per_window)`` for a rate-limited GET, else None."""
    if str(method).upper() != "GET" or not isinstance(path, str):
        return None
    for pattern, name, limit in _OPERATION_LIMITS:
        if pattern.match(path):
            return name, limit
    return None


def _position_close(method, path):
    """A full position DELETE. ``?volume=`` is a partial close and must not be resent."""
    if str(method).upper() != "DELETE" or not isinstance(path, str) or "/positions/" not in path:
        return False
    return "?volume=" not in path


def _close_target(path):
    """``(account, ticket)`` from ``/v1/trading/accounts/{account}/positions/{ticket}``."""
    if not isinstance(path, str) or "/accounts/" not in path or "/positions/" not in path:
        return None, None
    account = path.split("/accounts/", 1)[1].split("/", 1)[0]
    ticket = path.split("/positions/", 1)[1].split("?", 1)[0].strip("/")
    return (account or None), (ticket or None)


def _close_outcome(result):
    """``unknown`` for an ack or a transport failure. Anything else the server answered is ``rejected``."""
    if not isinstance(result, dict):
        return "unknown"
    status = result.get("status")
    if result.get("uncertain") or status in (None, 0) or status in (200, 202) or (isinstance(status, int) and status >= 500):
        return "unknown"
    return "rejected"


def operation_name(path):
    """Short endpoint name for logs (``candles``, ``snapshot``...). Never the path, host or account."""
    found = operation_limit("GET", path)
    if found is not None:
        return found[0]
    if isinstance(path, str) and path.startswith("/v1/trading/access-point"):
        return "access_point"
    return "other"


_CODE = re.compile(r"^[A-Za-z0-9_]{1,40}$")


def _error_code(payload):
    """``3015:REQUEST_RATE_LIMIT`` from an Exness error body; ``none`` for anything unexpected."""
    payload = payload if isinstance(payload, dict) else {}
    code, message = payload.get("code"), payload.get("error_message")
    code = str(code) if isinstance(code, int) and not isinstance(code, bool) else "none"
    message = message if isinstance(message, str) and _CODE.match(message) else "none"
    return f"{code}:{message}"


_SAFE_DETAIL = re.compile(r"^[A-Za-z_]{1,40}(?::[A-Za-z0-9_]{1,40}){0,7}$")
_CLASS_NAME = re.compile(r"^[A-Za-z_]{1,40}$")
# ``URLError(ConnectionResetError)`` and the same shape for a timeout. No host and no free text.
_NETWORK_TEXT = re.compile(r"^(URLError|TimeoutError|ConnectionError)(\([A-Za-z_]{1,40}\))?$")
_READ_AUTH = frozenset({"AUTH_INVALID_API_KEY", "AUTH_INVALID_SIGNATURE"})


def network_detail(exc):
    """Class names only. ``URLError(ConnectionResetError)``. A string reason is dropped."""
    from urllib.error import URLError
    if isinstance(exc, URLError):
        reason = getattr(exc, "reason", None)
        inner = type(reason).__name__ if isinstance(reason, BaseException) else ""
        if _CLASS_NAME.match(inner):
            return f"URLError({inner})"
        return "URLError"
    if isinstance(exc, TimeoutError):
        return "TimeoutError"
    if isinstance(exc, ConnectionError) and _CLASS_NAME.match(type(exc).__name__):
        return type(exc).__name__
    return None


def safe_detail(exc):
    """The message of a Floor-built read error (``read_failed:429:3015:REQUEST_RATE_LIMIT:candles``), else ``none``.

    Only colon-separated words and numbers pass, so a host, a URL, a key or free text is never logged.
    A network failure is the exception class, and the cause class when there is one.
    """
    detail = network_detail(exc)
    if detail:
        return detail
    try:
        text = str(exc)
    except Exception:  # noqa: BLE001
        return "none"
    if len(text) <= 80 and _NETWORK_TEXT.match(text):
        return text
    return text if len(text) <= 200 and _SAFE_DETAIL.match(text) else "none"


def _interval_ms(env):
    raw = str(env.get(MIN_INTERVAL_ENV) or "").strip()
    if not raw:
        return DEFAULT_MIN_INTERVAL_MS
    if not raw.isdigit() or not 1 <= int(raw) <= 60_000:
        return None
    return int(raw)


def normalize_gateway(raw):
    """Bare hostnames from Key Management become https URLs. http and userinfo stay invalid."""
    text = raw.strip().rstrip("/") if isinstance(raw, str) else ""
    if text and "://" not in text:
        text = "https://" + text
    return text


def _host_ok(url):
    parts = urlsplit(url if isinstance(url, str) else "")
    return parts.scheme == "https" and bool(parts.hostname) and not parts.username and not parts.password and not parts.query and not parts.fragment


LOG = logging.getLogger("ai_floor.exness")


def _read_auth_code(payload):
    message = payload.get("error_message") if isinstance(payload, dict) else None
    return message if message in _READ_AUTH else None


def _auth_invalid(status, payload):
    """API-key 401. Orders may retry this once. A signature 401 on POST or DELETE is not this."""
    return status == 401 and _read_auth_code(payload) == "AUTH_INVALID_API_KEY"


def _read_auth_invalid(status, payload):
    """GET 401 for a bad key or a bad signature. Retried once. Not used for orders."""
    return status == 401 and _read_auth_code(payload) is not None


def _local_reason(payload):
    """Why the Floor did not send: ``local_block`` after a server 429, ``local_stall`` when the clock stood still."""
    message = payload.get("error_message") if isinstance(payload, dict) else None
    return "local_block" if message == "REQUEST_RATE_LIMIT" else "local_stall"


class ExnessClient:
    def __init__(self, env, *, caller, sign, clock=None, now_ms=None, sleep=None, monotonic_ms=None):
        self._env = env
        self._caller = caller
        self._sign = sign
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        # Wall-clock milliseconds go into the signature (EXN-TIMESTAMP) only.
        self._now_ms = now_ms or (lambda: int(self._clock().timestamp() * 1000))
        # The rate limiter measures gaps on a monotonic clock, so a wall-clock step cannot open or close a window.
        # A test that injects ``now_ms`` and no monotonic clock drives both from the same fake time.
        if monotonic_ms is not None:
            self._mono_ms = monotonic_ms
        elif now_ms is not None:
            self._mono_ms = now_ms
        else:
            self._mono_ms = lambda: int(time.monotonic() * 1000)
        self._sleep = sleep or time.sleep
        self._interval = _interval_ms(env)
        self.access_point = None
        self._last_ms = None
        self._blocked_until_ms = None
        self._sent = {}
        self._recent = {}
        self._lock = Lock()
        # Server Date minus local clock, in milliseconds. AUTH_INVALID_SIGNATURE includes a
        # timestamp outside the server window, so later signatures follow the last Date header.
        self._clock_offset_ms = 0
        self._last_sign_ms = None
        key = env.get("EXN_API_KEY")
        account = env.get("EXN_ACCOUNT_ID")
        gateway = normalize_gateway(env.get("EXN_DISCOVERY_BASE_URL"))
        if not isinstance(key, str) or not key.strip() or not isinstance(account, str) or not account.strip().isdigit():
            raise ValueError("EXN_API_KEY and numeric EXN_ACCOUNT_ID are required")
        if not _host_ok(gateway):
            raise ValueError("EXN_DISCOVERY_BASE_URL must be an https URL without userinfo")
        if self._interval is None:
            raise ValueError("AI_FLOOR_EXNESS_MIN_INTERVAL_MS is invalid")
        self.api_key = key.strip()
        self.account_id = account.strip()
        self.gateway = gateway

    def _request(self, base, method, path, body=None, idempotency_key=""):
        wait_block = str(method).upper() == "GET"
        state = self._acquire_slot(operation_limit(method, path), wait_block=wait_block)
        if state == "blocked":
            return 429, {"error_message": "REQUEST_RATE_LIMIT"}, {}, False
        if state != "ready":
            return 429, {"error_message": "floor_min_interval"}, {}, False
        raw = b"" if body is None else json.dumps(body, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        # Sign immediately before the send. A timestamp taken before a rate-limit wait can fall
        # outside the server window and come back AUTH_INVALID_SIGNATURE.
        signed = headers(self.api_key, idempotency_key, self._sign_ms(), method, path, raw, self._sign)
        if body is not None:
            signed["Content-Type"] = "application/json"
        operation = operation_limit(method, path)
        try:
            status, payload, response_headers = self._caller(method, base + path, signed, raw)
        finally:
            self._mark_done(operation)
        self._note_server_date(response_headers)
        if status == 429:
            retry = response_headers.get("Retry-After") if isinstance(response_headers, dict) else None
            wait = int(retry) if isinstance(retry, str) and retry.isdigit() else 1
            with self._lock:
                self._blocked_until_ms = self._mono_ms() + wait * 1000
        return status, payload if isinstance(payload, dict) else {}, response_headers or {}, True

    def signed_headers(self, method, path):
        """Headers for a signed GET that is not sent through the HTTP caller.

        The ticks WebSocket handshake is one of these. The path is the exact path the socket opens.
        """
        if method.upper() != "GET":
            raise ValueError("signed_headers is only for GET")
        if self._acquire_slot(wait_block=True) != "ready":
            raise RuntimeError("rate_limited")
        # Fresh timestamp after the slot wait. The WebSocket connect uses these headers at once.
        return headers(self.api_key, "", self._sign_ms(), "GET", path, b"", self._sign)

    def _sign_ms(self):
        """Unix milliseconds for EXN-TIMESTAMP: server-aligned and strictly increasing."""
        local = int(self._now_ms()) + int(self._clock_offset_ms)
        with self._lock:
            # Same millisecond, or a sub-second jitter: stay strictly increasing.
            # A wall-clock step of a second or more is signed as the new wall time.
            if (self._last_sign_ms is not None and local <= self._last_sign_ms
                    and self._last_sign_ms - local < 1000):
                local = self._last_sign_ms + 1
            self._last_sign_ms = local
        return local

    def _note_server_date(self, response_headers):
        """Learn the server clock from an HTTP Date header. A missing Date leaves the offset."""
        if not isinstance(response_headers, dict):
            return
        raw = None
        for key, value in response_headers.items():
            if str(key).lower() == "date":
                raw = value
                break
        if not isinstance(raw, str) or not raw.strip():
            return
        try:
            from email.utils import parsedate_to_datetime
            server = parsedate_to_datetime(raw)
        except (TypeError, ValueError, IndexError, OverflowError):
            return
        if server.tzinfo is None:
            server = server.replace(tzinfo=timezone.utc)
        server_ms = int(server.timestamp() * 1000)
        local_ms = int(self._now_ms())
        offset = server_ms - local_ms
        # A cached or stale Date must not move every later signature. ±30 s covers
        # ordinary skew; anything larger is ignored and the previous offset stays.
        if abs(offset) > 30_000:
            return
        self._clock_offset_ms = offset

    def _mark_done(self, operation):
        """Move this call's window stamp from the send time to the response time.

        The server counts a call when the request reaches it, which can be hundreds of milliseconds after the
        send (each call opens a new TLS connection). The response time is never earlier than that arrival, so
        a window measured from it cannot let two calls land inside one server second. Live evidence after
        deploying the send-time window: EURUSD candles still got HTTP 429 at 23:42:45Z, 23:45:58Z, 23:46:30Z.
        """
        if operation is None:
            return
        name, _limit = operation
        with self._lock:
            recent = self._recent.get(name)
            if recent:
                recent[-1] = max(recent[-1], self._mono_ms())

    def _slot_wait_locked(self, operation):
        """``("blocked"|"ready"|"wait", wait_ms)``. Called with the lock held; never sleeps."""
        now = self._mono_ms()
        if self._blocked_until_ms is not None and now < self._blocked_until_ms:
            return "blocked", self._blocked_until_ms - now
        elapsed = None if self._last_ms is None else now - self._last_ms
        wait = 0 if elapsed is None or elapsed >= self._interval else self._interval - elapsed
        recent = None
        if operation is not None:
            name, limit = operation
            recent = self._recent.setdefault(name, deque(maxlen=limit))
            if len(recent) >= limit:
                window = TWO_PER_SECOND_WINDOW_MS if limit <= 2 else OPERATION_WINDOW_MS
                wait = max(wait, window - (now - recent[0]))
        if wait <= 0:
            self._last_ms = now
            if recent is not None:
                recent.append(now)
            return "ready", 0
        return "wait", min(wait, MAX_WAIT_STEP_MS)

    def _acquire_slot(self, operation=None, *, wait_block=False):
        """``"ready"`` once the local gap and the operation window allow a call.

        The wait is computed under the lock and slept outside it, then the slot is checked again, so the tick
        handshake is never stuck behind a sleeping candle call. A server 429 still does not retry that
        request. A GET may wait out a short local block (``wait_block``) and then send a new read.
        An order that meets the block stays REJECTED.
        """
        while True:
            with self._lock:
                state, wait = self._slot_wait_locked(operation)
                before = self._mono_ms()
            if state == "blocked":
                if not wait_block or wait <= 0 or wait > GET_BLOCK_WAIT_MS:
                    return "blocked"
                self._sleep(min(wait, MAX_WAIT_STEP_MS) / 1000)
                if self._mono_ms() <= before:
                    return "stalled"
                continue
            if state != "wait":
                return state
            self._sleep(wait / 1000)
            if self._mono_ms() <= before:
                return "stalled"

    def _drop_access_point(self, code="AUTH_INVALID_API_KEY"):
        """One line, no host and no key. The next call discovers again."""
        if code not in _READ_AUTH:
            code = "AUTH_INVALID_API_KEY"
        LOG.warning("component=exness event=AUTH_RETRY code=%s", code)
        self.access_point = None

    def discover(self):
        if self.access_point:
            return self.access_point
        return self._discover(True)

    def _discover(self, retry):
        path = f"/v1/trading/access-point?account_id={self.account_id}"
        status, payload, _headers, sent = self._request(self.gateway, "GET", path, None, "")
        if not sent:
            raise RuntimeError(f"rate_limited:{_local_reason(payload)}:access_point")
        point = payload.get("access_point") if status == 200 else None
        if not _host_ok(point):
            if retry and _read_auth_invalid(status, payload):
                self._drop_access_point(_read_auth_code(payload))
                return self._discover(False)
            raise RuntimeError(f"access_point_unavailable:{status}:{_error_code(payload)}")
        self.access_point = point.rstrip("/")
        return self.access_point

    def get_json(self, path):
        return self._get(path, True)

    def _get(self, path, retry):
        base = self.discover()
        status, payload, _headers, sent = self._request(base, "GET", path, None, "")
        if not sent:
            raise RuntimeError(f"rate_limited:{_local_reason(payload)}:{operation_name(path)}")
        if status != 200:
            if retry and _read_auth_invalid(status, payload):
                self._drop_access_point(_read_auth_code(payload))
                return self._get(path, False)
            raise RuntimeError(f"read_failed:{status}:{_error_code(payload)}:{operation_name(path)}")
        return payload

    def mutate(self, method, path, body, idempotency_key):
        if not isinstance(idempotency_key, str) or not idempotency_key:
            raise ValueError("mutating requests require a non-empty idempotency key")
        prior = self._sent.get(idempotency_key)
        if prior is not None:
            if _position_close(method, path) and _close_outcome(prior) == "unknown":
                still = self._position_still_open(path)
                if still is True:
                    self._sent.pop(idempotency_key, None)
                else:
                    return prior
            else:
                return prior
        return self._mutate(method, path, body, idempotency_key, True)

    def _position_still_open(self, path):
        """True when the close's ticket is still in the snapshot. False when it is gone. None if the read fails."""
        account, ticket = _close_target(path)
        if not account or not ticket:
            return None
        try:
            snapshot = self.get_json(f"/v1/trading/accounts/{account}/snapshot")
        except Exception:  # noqa: BLE001 - an unreadable book must not send a second close
            return None
        rows = snapshot.get("positions") if isinstance(snapshot, dict) else None
        if not isinstance(rows, list):
            return None
        for item in rows:
            if not isinstance(item, dict):
                continue
            pid = item.get("position_id") if item.get("position_id") is not None else item.get("id")
            if str(pid) != ticket:
                continue
            state = item.get("state")
            if isinstance(state, str) and state.strip().lower() == "closed":
                return False
            return True
        return False

    def _mutate(self, method, path, body, idempotency_key, retry):
        base = self.discover()
        try:
            status, payload, _headers, sent = self._request(base, method, path, body, idempotency_key)
        except Exception:
            # The request may have reached the server. Remember the key so a retry reuses it.
            result = {"status": 0, "payload": {}, "uncertain": True}
            self._sent[idempotency_key] = result
            return result
        if not sent:
            return {"status": status, "payload": payload, "uncertain": False}
        if retry and _auth_invalid(status, payload):
            self._drop_access_point()
            return self._mutate(method, path, body, idempotency_key, False)
        result = {"status": status, "payload": payload, "uncertain": status >= 500 or status == 0}
        if not (_position_close(method, path) and _close_outcome(result) == "rejected"):
            self._sent[idempotency_key] = result
        return result
