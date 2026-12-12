"""POST /cuentas/cuenta1/cierres and /cuentas/cuenta2/cierres.

A missing action header is refused before any database is opened. Each route
reads only that account's published book.
"""
import json

from execution.account_env import account2_enabled
from execution.manual_close import cuenta1_manual_close_enabled, enqueue
from ui.liquid.chart_feed import authorized


_ROUTES = {"/cuentas/cuenta1/cierres": "cuenta1", "/cuentas/cuenta2/cierres": "cuenta2"}


def decide(method, path, body, env, headers, *, now=None, query="", source=None):
    """Status and JSON for the close route. ``None`` when the path is not ours.

    ``source`` is optional. The HTTP middleware does not pass it: the tickets
    come from the book the runner already published.
    """
    if not isinstance(path, str) or not path.startswith("/cuentas/"):
        return None
    cuenta = _ROUTES.get(path)
    if cuenta is None:
        return 403, {"error": "cierre_manual_no_permitido"}
    if cuenta == "cuenta2" and not account2_enabled(env):
        return 404, {"error": "cuenta_2_apagada"}
    if cuenta == "cuenta1" and not cuenta1_manual_close_enabled(env):
        if method == "POST" and _header(headers, "x-floor-action") != "cerrar":
            return 403, {"error": "cierre_manual_no_permitido"}
        return 404, {"error": "cuenta_1_cierre_apagado"}
    if method == "GET":
        if not authorized(headers, env, now=now):
            return 401, {"error": "unauthorized"}
        return _status(env, query, cuenta)
    if method != "POST":
        return 405, {"error": "method"}
    if not _header(headers, "x-floor-action") == "cerrar":
        return 403, {"error": "cierre_manual_no_permitido"}
    try:
        payload = json.loads(body.decode("utf-8") if isinstance(body, (bytes, bytearray)) else body or "{}")
    except (ValueError, UnicodeError):
        return 403, {"error": "cierre_manual_no_permitido"}
    if not isinstance(payload, dict) or payload.get("confirm") != "CERRAR":
        return 403, {"error": "cierre_manual_no_permitido"}
    if payload.get("cuenta") not in (None, cuenta):
        return 403, {"error": "cierre_manual_no_permitido"}
    if not authorized(headers, env, now=now):
        return 401, {"error": "unauthorized"}
    result = enqueue(env, ticket=payload.get("ticket"), request_id=payload.get("request_id"), now=now,
                     source=source, cuenta=cuenta)
    if result.get("error") == "format":
        return 400, {"error": "ticket_invalid"}
    if result.get("error") == "missing":
        return 404, {"error": "ticket_not_open"}
    if result.get("error") in ("duplicate", "duplicate_ticket"):
        return 409, {"error": "duplicate"}
    if result.get("error") == "rate":
        return 429, {"error": "rate"}
    if not result.get("ok"):
        return 403, {"error": "cierre_manual_no_permitido"}
    return 202, {"status": "queued", "request_id": result["request_id"]}


def _status(env, query, cuenta):
    from urllib.parse import parse_qs
    from execution.manual_close import list_closes
    if cuenta == "cuenta2" and not account2_enabled(env):
        return 404, {"error": "cuenta_2_apagada"}
    parsed = parse_qs(str(query or ""), keep_blank_values=False)
    request_id = str((parsed.get("request_id") or [""])[0])
    for row in list_closes(env, cuenta):
        if row.get("request_id") == request_id:
            return 200, {"status": row.get("status"), "price": row.get("price"), "pnl": row.get("pnl"),
                         "error": row.get("detail")}
    return 404, {"error": "missing"}


def _header(headers, name):
    for key, value in headers or ():
        text = key.decode("latin-1", "ignore") if isinstance(key, (bytes, bytearray)) else str(key)
        if text.lower() == name:
            raw = value.decode("latin-1", "ignore") if isinstance(value, (bytes, bytearray)) else str(value)
            return raw.strip()
    return ""


class CloseFeedMiddleware:
    """The close route only. Every other path, including the chart, is passed through."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return
        path = scope.get("path") or ""
        if not path.startswith("/cuentas/"):
            await self.app(scope, receive, send)
            return
        chunks = []
        while True:
            message = await receive()
            if message["type"] != "http.request":
                break
            chunks.append(message.get("body") or b"")
            if not message.get("more_body"):
                break
        import os
        query = scope.get("query_string") or b""
        if isinstance(query, (bytes, bytearray)):
            query = query.decode("ascii", "ignore")
        decided = decide(scope.get("method"), path, b"".join(chunks), os.environ, scope.get("headers") or (),
                         query=query)
        status, payload = decided if decided is not None else (403, {"error": "cierre_manual_no_permitido"})
        body = json.dumps(payload).encode("utf-8")
        await send({"type": "http.response.start", "status": status, "headers": [
            (b"content-type", b"application/json; charset=utf-8"),
            (b"cache-control", b"no-store"),
            (b"x-content-type-options", b"nosniff"),
        ]})
        await send({"type": "http.response.body", "body": body})
