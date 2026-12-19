"""Isolated live-chart feed. Off unless ``AI_FLOOR_LIVE_CHART`` is exactly ``1``.

Trading keys open and close. Read-only keys feed price, positions and P/L.
A chart or read-key error never raises into order execution, brakes, or the combo.
"""
from execution.exness_stream import QuoteBook


FLAG = "AI_FLOOR_LIVE_CHART"
READ_KEY = "EXN_READ_API_KEY"
READ_SECRET = "EXN_READ_PRIVATE_KEY"
SHARED_READ_KEY = "EXN_SHARED_READ_API_KEY"
SHARED_READ_SECRET = "EXN_SHARED_READ_PRIVATE_KEY"


def live_chart_enabled(env):
    try:
        return env.get(FLAG) == "1"
    except Exception:  # noqa: BLE001
        return False


def read_credentials(env, *, account="1"):
    """Names only are logged by callers. Missing read keys fall back to the trading key names.

    Returns ``(api_key_name, private_key_name, mode)``. Values are not returned.
    """
    env = env or {}
    suffix = "_2" if str(account) == "2" else ""
    read_key = READ_KEY + suffix
    read_secret = READ_SECRET + suffix
    if env.get(read_key) and env.get(read_secret):
        return read_key, read_secret, "account_read"
    if env.get(SHARED_READ_KEY) and env.get(SHARED_READ_SECRET):
        return SHARED_READ_KEY, SHARED_READ_SECRET, "shared_read"
    trade_key = "EXN_API_KEY" + suffix
    trade_secret = "EXN_PRIVATE_KEY" + suffix
    if env.get(trade_key) and env.get(trade_secret):
        return trade_key, trade_secret, "trading_fallback"
    return None, None, "unset"


class LiveChartFeed:
    """Price snapshot from the quote book the session already fills. No REST poll."""

    def __init__(self, quotes=None):
        self.quotes = quotes if quotes is not None else QuoteBook()
        self.error = None

    def snapshot(self, symbol):
        try:
            slot = self.quotes.quote(symbol)
        except Exception as exc:  # noqa: BLE001 - chart errors stay inside the feed
            self.error = type(exc).__name__
            return {"symbol": symbol, "bid": None, "ask": None, "stale": True, "error": self.error}
        if slot is None or slot.bid is None or slot.ask is None:
            return {"symbol": symbol, "bid": None, "ask": None, "stale": True, "error": self.error}
        return {"symbol": symbol, "bid": format(slot.bid, "f"), "ask": format(slot.ask, "f"),
                "stale": False, "error": None}


def sse_lines(feed, symbol):
    """One SSE event. A failure becomes an error event and does not raise."""
    try:
        body = feed.snapshot(symbol)
    except Exception as exc:  # noqa: BLE001
        body = {"symbol": symbol, "error": type(exc).__name__, "stale": True}
    import json
    payload = json.dumps(body, separators=(",", ":"))
    return f"event: price\ndata: {payload}\n\n"
