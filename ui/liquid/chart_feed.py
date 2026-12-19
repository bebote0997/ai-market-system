"""``GET /chart/<SYMBOL>.json`` for the Liquid Glass panel.

The browser talks only to this process. The body is the cache the cycle already
published (candles, bid/ask, position, ``last_update``, ``stale``). ``?timeframe=``
selects M1, M5, M15 or H1; a missing or unknown value is M5. M15 and H1 are
built from the stored M5 bars. POST, PUT, PATCH and DELETE answer 405. The
same panel password guards the GET: the ``aif_remember`` cookie issued at
login. The body has no key, account id or host.
"""
import json
import os
import re
import time
from pathlib import Path
from urllib.parse import parse_qs

from execution.chart_cache import (DEFAULT_TIMEFRAME, FLAG, TIMEFRAMES, _empty, aggregate_m5,
                                   chart_symbols, remember_chart_view)
from ui.auth import REMEMBER_COOKIE, password_strong_enough, remember_token_valid, remote_dashboard_enabled



_PATH = re.compile(r"^/chart/([A-Za-z]{6})\.json$")
_ASSET_PATH = re.compile(r"^/liquid-assets/(lightweight-charts|chart|live)\.js$")
_PANEL_PATH = "/panel/snapshot.json"
_ASSET_ROOT = Path(__file__).resolve().parents[1] / "static" / "liquid"
_CANDLE_KEYS = ("time", "open", "high", "low", "close")
_POSITION_KEYS = ("entry", "stop", "target", "side", "floating")


def _is_cookie(key):
    if isinstance(key, (bytes, bytearray)):
        return key.lower() == b"cookie"
    return str(key).lower() == "cookie"


def _cookie(headers, name):
    for key, value in headers or ():
        if not _is_cookie(key):
            continue
        text = value.decode("latin-1", "ignore") if isinstance(value, (bytes, bytearray)) else str(value)
        for part in text.split(";"):
            if "=" not in part:
                continue
            found, token = part.split("=", 1)
            if found.strip() == name:
                return token.strip()
    return ""


def _header_items(headers):
    if headers is None:
        return ()
    if isinstance(headers, dict):
        return tuple(headers.items())
    return tuple(headers)


def authorized(headers, env, now=None):
    """True for the same cases the panel lets in, using the remember cookie when a password is set."""
    env = os.environ if env is None else env
    try:
        password = env.get("AI_FLOOR_DASHBOARD_PASSWORD")
    except Exception:  # noqa: BLE001
        return False
    if not password:
        return not remote_dashboard_enabled(env)
    if not password_strong_enough(password):
        return False
    token = _cookie(_header_items(headers), REMEMBER_COOKIE)
    return remember_token_valid(token, password, time.time() if now is None else now)


def _clean_candle(row):
    if not isinstance(row, dict):
        return None
    cleaned = {}
    for key in _CANDLE_KEYS:
        value = row.get(key)
        if not isinstance(value, str) or not value.strip():
            return None
        cleaned[key] = value.strip()
    return cleaned


def _clean_position(row):
    if not isinstance(row, dict):
        return None
    side = row.get("side") if row.get("side") in ("LONG", "SHORT") else None
    body = {"entry": _text(row.get("entry")), "stop": _text(row.get("stop")),
            "target": _text(row.get("target")), "side": side, "floating": _text(row.get("floating"))}
    return {key: body[key] for key in _POSITION_KEYS}


def _text(value):
    if value is None or isinstance(value, bool):
        return None
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text or any(ch.isspace() for ch in text):
        return None
    return text


def _timeframe_from(query):
    if isinstance(query, (bytes, bytearray)):
        query = query.decode("ascii", "ignore")
    parsed = parse_qs(str(query or ""), keep_blank_values=False)
    raw = (parsed.get("timeframe") or parsed.get("tf") or [""])[0]
    name = str(raw).strip().upper()
    return name if name in TIMEFRAMES else DEFAULT_TIMEFRAME


def _candle_rows(row, timeframe):
    """Candles for ``timeframe``. M15 and H1 fold the published M5 bars. M1 is its own series."""
    if not isinstance(row, dict):
        return []
    source_tf = row.get("timeframe") if row.get("timeframe") in TIMEFRAMES else DEFAULT_TIMEFRAME
    if timeframe == "M1":
        if source_tf == "M1":
            return row.get("candles") or []
        stored = row.get("m1")
        return stored if isinstance(stored, list) else []
    if timeframe in ("M15", "H1"):
        if source_tf == timeframe:
            return row.get("candles") or []
        return aggregate_m5(row.get("candles") or [], timeframe)
    if source_tf == "M5":
        return row.get("candles") or []
    return row.get("candles") or []


def _clean_view(symbol, row, timeframe=DEFAULT_TIMEFRAME):
    timeframe = timeframe if timeframe in TIMEFRAMES else DEFAULT_TIMEFRAME
    if not isinstance(row, dict):
        return _empty(symbol, timeframe)
    candles = []
    for item in _candle_rows(row, timeframe):
        cleaned = _clean_candle(item)
        if cleaned is not None:
            candles.append(cleaned)
    return {
        "symbol": symbol,
        "timeframe": timeframe,
        "candles": candles,
        "bid": _text(row.get("bid")),
        "ask": _text(row.get("ask")),
        "position": _clean_position(row.get("position")),
        "last_update": _text(row.get("last_update")),
        "stale": row.get("stale") is True or row.get("last_update") in (None, ""),
    }


def _query_value(query, name):
    """Chart and panel share one reader. ASGI passes bytes; the value is lowercased."""
    if isinstance(query, (bytes, bytearray)):
        query = query.decode("ascii", "ignore")
    parsed = parse_qs(str(query or ""), keep_blank_values=False)
    raw = (parsed.get(name) or [""])[0]
    return str(raw).strip().lower()


def _chart_env(env, query):
    """Cuenta 2 chart reads only that account's flag file.

    ``?cuenta=cuenta2`` while the flag is off, or without that file, is None.
    The chart route turns None into 404. Anything else stays on cuenta 1.
    """
    if _query_value(query, "cuenta") != "cuenta2":
        return env
    from execution.account_env import account2_enabled, account2_state_path
    if not account2_enabled(env):
        return None
    path = account2_state_path(env)
    if not path:
        return None
    out = dict(env)
    out["AI_FLOOR_EXNESS_STATE_DB_PATH"] = path
    out.pop("AI_FLOOR_DB_PATH", None)
    return out


def published_view(env, symbol, timeframe=DEFAULT_TIMEFRAME):
    """The cycle's flag, or an explicit stale empty view. Never calls the broker."""
    from ui.exness_present import _flags
    timeframe = timeframe if timeframe in TIMEFRAMES else DEFAULT_TIMEFRAME
    raw = _flags(env).get(FLAG)
    if not isinstance(raw, str) or not raw.startswith("{"):
        return _empty(symbol, timeframe)
    try:
        payload = json.loads(raw)
    except ValueError:
        return _empty(symbol, timeframe)
    symbols = payload.get("symbols") if isinstance(payload, dict) else None
    if not isinstance(symbols, dict):
        return _empty(symbol, timeframe)
    return _clean_view(symbol, symbols.get(symbol), timeframe)


def _body(payload):
    return json.dumps(payload, separators=(",", ":"), ensure_ascii=True).encode("ascii")


def asset_answer(method, path):
    """``(status, body, content_type)`` for the vendored chart scripts, or None."""
    path = str(path or "").split("?", 1)[0]
    found = _ASSET_PATH.match(path)
    if found is None:
        return None
    if str(method or "").upper() != "GET":
        return 405, b"", "text/plain; charset=utf-8"
    target = (_ASSET_ROOT / (found.group(1) + ".js")).resolve()
    if target.parent != _ASSET_ROOT.resolve() or not target.is_file():
        return 404, b"", "text/plain; charset=utf-8"
    return 200, target.read_bytes(), "application/javascript; charset=utf-8"


def _etag(seq):
    return f'"{seq}"'.encode("ascii")


def _match_etag(header, seq):
    if header is None:
        return False
    text = header.decode("latin-1", "ignore") if isinstance(header, (bytes, bytearray)) else str(header)
    wanted = str(seq)
    for part in text.split(","):
        token = part.strip().strip('"').strip("W/").strip().strip('"')
        if token == wanted:
            return True
    return False


def _header_value(headers, name):
    target = name.lower()
    for key, value in _header_items(headers):
        label = key.decode("latin-1", "ignore") if isinstance(key, (bytes, bytearray)) else str(key)
        if label.lower() == target:
            return value
    return None


def _panel_env(env, query):
    """``?cuenta=cuenta2`` reads that account's flag file. Anything else stays on cuenta 1.

    Without the cuenta 2 module, the query does not fall through to cuenta 1's database.
    """
    if _query_value(query, "cuenta") != "cuenta2":
        return env
    try:
        from execution.account_env import account2_enabled, account2_state_path
    except ImportError:
        return None
    if not account2_enabled(env):
        return None
    path = account2_state_path(env)
    if not path:
        return None
    out = dict(env)
    out["AI_FLOOR_EXNESS_STATE_DB_PATH"] = path
    out.pop("AI_FLOOR_DB_PATH", None)
    return out


def panel_answer(method, path, headers, env, *, now=None, query=""):
    """``(status, body, extra_headers)`` for ``GET /panel/snapshot.json``, or None for other paths.

    Same password as the chart. GET only. ``If-None-Match`` returns 304. The body is not stored
    and does not write a flag. No account id, host, or key. ``?cuenta=cuenta2`` selects that book.
    """
    raw_path = str(path or "")
    if "?" in raw_path and not query:
        raw_path, query = raw_path.split("?", 1)
    raw_path = raw_path.split("?", 1)[0]
    if raw_path != _PANEL_PATH:
        return None
    if str(method or "").upper() != "GET":
        return 405, _body({"error": "method_not_allowed"}), [(b"allow", b"GET")]
    if not authorized(headers, env, now):
        return 401, _body({"error": "unauthorized"}), []
    chosen = _panel_env(env, query)
    if chosen is None:
        return 404, _body({"error": "cuenta2_sin_estado"}), []
    env = chosen
    from execution.panel_state import FLAG, empty_state
    from ui.exness_present import _flags
    from ui.liquid.model import panel_payload
    from datetime import datetime, timezone
    if isinstance(now, datetime):
        stamp = now if now.tzinfo is not None else now.replace(tzinfo=timezone.utc)
    elif isinstance(now, (int, float)) and not isinstance(now, bool):
        stamp = datetime.fromtimestamp(now, timezone.utc)
    else:
        stamp = datetime.now(timezone.utc)
    raw = _flags(env).get(FLAG)
    snap = None
    if isinstance(raw, str) and raw.startswith("{"):
        try:
            parsed = json.loads(raw)
        except ValueError:
            parsed = None
        if isinstance(parsed, dict) and parsed.get("v") == 1:
            snap = parsed
    if snap is None:
        snap = empty_state(stamp, 0)
    seq = snap.get("seq") if isinstance(snap.get("seq"), int) else 0
    if _match_etag(_header_value(headers, "if-none-match"), seq):
        return 304, b"", [(b"etag", _etag(seq))]
    body = panel_payload(snap, stamp, env=env)
    return 200, _body(body), [(b"etag", _etag(seq))]


def answer(method, path, headers, env, *, now=None, cache=None, query=""):
    """``(status, body_bytes)`` for ``/chart/...``, or None when the path is not the chart."""
    raw = str(path or "")
    if "?" in raw and not query:
        raw, query = raw.split("?", 1)
    path = raw.split("?", 1)[0]
    if not path.startswith("/chart/"):
        return None
    if str(method or "").upper() != "GET":
        return 405, _body({"error": "method_not_allowed"})
    if not authorized(headers, env, now):
        return 401, _body({"error": "unauthorized"})
    found = _PATH.match(path)
    symbol = found.group(1).upper() if found is not None else ""
    if symbol not in chart_symbols():
        return 404, _body({"error": "not_found"})
    timeframe = _timeframe_from(query)
    env = _chart_env(env, query)
    if env is None:
        return 404, _body({"error": "cuenta2_sin_estado", "candles": []})
    if cache is not None and hasattr(cache, "note"):
        from execution.chart_cache import _as_time
        cache.note(symbol, timeframe, _as_time(now))
    from execution.panel_polish import polish_enabled
    # The middleware serves the chart with no in-process cache. chart_view is the
    # only hint _fresh_want has. Polish throttles the write; it does not drop it.
    if polish_enabled(env):
        remember_chart_view(env, symbol, timeframe, now, min_gap=30)
    else:
        remember_chart_view(env, symbol, timeframe, now)
    view = cache.view(symbol, timeframe) if cache is not None else published_view(env, symbol, timeframe)
    return 200, _body(_clean_view(symbol, view, timeframe))


class ChartFeedMiddleware:
    """Serves the chart path and leaves every other request to the dashboard."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return
        path = scope.get("path") or ""
        method = scope.get("method")
        asset = asset_answer(method, path)
        if asset is not None:
            status, body, content_type = asset
            await send({"type": "http.response.start", "status": status, "headers": [
                (b"content-type", content_type.encode("ascii")),
                (b"cache-control", b"public, max-age=86400" if status == 200 else b"no-store"),
                (b"allow", b"GET"),
                (b"x-content-type-options", b"nosniff"),
            ]})
            await send({"type": "http.response.body", "body": body})
            return
        if path.split("?", 1)[0] == "/panel/snapshot.json":
            status, body, extra = panel_answer(
                method, path, scope.get("headers") or (), os.environ,
                query=scope.get("query_string") or b"")
            headers = [
                (b"content-type", b"application/json; charset=utf-8"),
                (b"cache-control", b"no-store"),
                (b"x-content-type-options", b"nosniff"),
            ]
            headers.extend(extra)
            await send({"type": "http.response.start", "status": status, "headers": headers})
            await send({"type": "http.response.body", "body": body})
            return
        if path.startswith("/chart/") and path.endswith(".sse"):
            from execution.live_chart import LiveChartFeed, live_chart_enabled, sse_lines
            if not live_chart_enabled(os.environ):
                await send({"type": "http.response.start", "status": 404, "headers": [
                    (b"content-type", b"application/json; charset=utf-8"),
                    (b"cache-control", b"no-store"),
                ]})
                await send({"type": "http.response.body", "body": b'{"error":"not_found"}'})
                return
            if str(method or "").upper() != "GET":
                await send({"type": "http.response.start", "status": 405, "headers": [
                    (b"content-type", b"application/json; charset=utf-8")]})
                await send({"type": "http.response.body", "body": b'{"error":"method_not_allowed"}'})
                return
            if not authorized(scope.get("headers") or (), os.environ, None):
                await send({"type": "http.response.start", "status": 401, "headers": [
                    (b"content-type", b"application/json; charset=utf-8")]})
                await send({"type": "http.response.body", "body": b'{"error":"unauthorized"}'})
                return
            symbol = path[len("/chart/"):-len(".sse")].upper()
            try:
                text = sse_lines(LiveChartFeed(), symbol)
            except Exception:  # noqa: BLE001 - a chart error never reaches the order path
                text = "event: error\ndata: {\"stale\":true}\n\n"
            await send({"type": "http.response.start", "status": 200, "headers": [
                (b"content-type", b"text/event-stream; charset=utf-8"),
                (b"cache-control", b"no-store"),
                (b"x-content-type-options", b"nosniff"),
            ]})
            await send({"type": "http.response.body", "body": text.encode("utf-8")})
            return
        if not path.startswith("/chart/"):
            await self.app(scope, receive, send)
            return
        query = scope.get("query_string") or b""
        status, body = answer(method, path, scope.get("headers") or (), os.environ, query=query)
        if status is None:
            await self.app(scope, receive, send)
            return
        await send({"type": "http.response.start", "status": status, "headers": [
            (b"content-type", b"application/json; charset=utf-8"),
            (b"cache-control", b"no-store"),
            (b"allow", b"GET"),
            (b"x-content-type-options", b"nosniff"),
        ]})
        await send({"type": "http.response.body", "body": body})
