"""Fase G1/G2: read-only chart cache, GET /chart/<SYMBOL>.json and the Posiciones chart. No orders."""
import asyncio
import inspect
import json
import re
import hashlib
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import tempfile
import time
import unittest
from pathlib import Path

from execution.chart_cache import (CLOSED_BARS, ChartCache, aggregate_m5, chart_cache_enabled,
                                   chart_symbols, position_from_desk)
from execution.exness_m5 import BAR, MAX_CANDLE_BARS, floor_m5_utc
from execution.exness_stream import QuoteBook
from ui.auth import issue_remember_token
from ui.liquid.chart_feed import ChartFeedMiddleware, answer


NOW = datetime(2026, 11, 27, 18, 40, tzinfo=timezone.utc)
PASSWORD = "panel-password-1"
ACCOUNT = "99887766"
HOST = "secret.example.test"
KEY = "exnsk-fixture-key-value"
TICKET = "TICKET55"
ROOT = Path(__file__).resolve().parents[1]


def _book(at=NOW):
    book = QuoteBook()
    book.note_tick(Decimal("150.100"), Decimal("150.120"), at, symbol="USDJPY")
    book.note_tick(Decimal("1.08000"), Decimal("1.08020"), at, symbol="EURUSD")
    return book


def _desk():
    return {
        "account_id": ACCOUNT,
        "host": f"https://{HOST}",
        "api_key": KEY,
        "positions": [{
            "position_id": TICKET,
            "instrument": "EURUSD",
            "side": "LONG",
            "open_price": "1.08000",
            "stop_loss_price": "1.00000",
            "take_profit_price": "9.00000",
            "profit": "1.25",
            "comment": f"https://{HOST}/{ACCOUNT}",
        }],
        "orders": [{
            "type": "sltp",
            "position_id": TICKET,
            "stop_loss_price": "1.07000",
            "take_profit_price": "1.11000",
            "account": ACCOUNT,
        }],
    }


def _bars(count, boundary):
    rows = []
    for index in range(count):
        opened = boundary - BAR * (count - index)
        price = Decimal("1.10000") + (Decimal(index) / Decimal("100000"))
        rows.append({"time": opened.isoformat(), "open": format(price, "f"),
                     "high": format(price + Decimal("0.00020"), "f"),
                     "low": format(price - Decimal("0.00010"), "f"),
                     "close": format(price, "f")})
    rows.append({"time": boundary.isoformat(), "open": "1.20000", "high": "1.20020",
                 "low": "1.19980", "close": "1.20010"})
    return {"candles": rows}


class _Client:
    def __init__(self, payload):
        self.account_id = ACCOUNT
        self.paths = []
        self.payload = payload

    def get_json(self, path):
        self.paths.append(path)
        if isinstance(self.payload, Exception):
            raise self.payload
        return self.payload


def _token(now=None):
    return issue_remember_token(PASSWORD, time.time() if now is None else now)


def _headers(token):
    return [("cookie", f"aif_remember={token}")]


class ProtectionTests(unittest.TestCase):
    def test_sl_tp_come_from_the_sltp_order_not_the_client_entry(self):
        found = position_from_desk("EURUSD", _desk())
        self.assertEqual(found["entry"], "1.08000")
        self.assertEqual(found["stop"], "1.07000")
        self.assertEqual(found["target"], "1.11000")
        self.assertEqual(found["side"], "LONG")
        self.assertEqual(found["floating"], "1.25")
        self.assertNotIn("1.00000", json.dumps(found))
        self.assertNotIn("9.00000", json.dumps(found))

    def test_no_position_leaves_the_field_null(self):
        self.assertIsNone(position_from_desk("EURUSD", {"positions": [], "orders": _desk()["orders"]}))
        other = {"positions": [{**_desk()["positions"][0], "instrument": "GBPUSD"}], "orders": []}
        self.assertIsNone(position_from_desk("EURUSD", other))

    def test_desk_profit_reaches_the_chart_payload(self):
        from execution.exness_desk import desk_from_book
        from execution.exness_transport import Position
        held = Position("55", "EURUSD", "LONG", Decimal("0.01"), Decimal("1.08000"), profit=1.25)
        desk = desk_from_book(type("B", (), {"positions": (held,), "balance": None})(), NOW)
        self.assertEqual(desk["positions"][0]["profit"], "1.25")
        flat = Position("56", "USDJPY", "SHORT", Decimal("0.01"), Decimal("150"), profit=0.0)
        zero = desk_from_book(type("B", (), {"positions": (flat,), "balance": None})(), NOW)
        self.assertEqual(zero["positions"][0]["profit"], "0.0")
        cache = ChartCache(interval=0)
        cache.refresh(NOW, client=_Client(_bars(2, floor_m5_utc(NOW))), quotes=_book(), desk=desk)
        self.assertEqual(cache.view("EURUSD")["position"]["floating"], "1.25")
        env = {"AI_FLOOR_DASHBOARD_PASSWORD": PASSWORD, "RENDER": "true"}
        status, raw = answer("GET", "/chart/EURUSD.json", _headers(_token(NOW.timestamp())), env,
                             now=NOW.timestamp(), cache=cache)
        self.assertEqual(status, 200)
        payload = json.loads(raw.decode("ascii"))
        self.assertEqual(payload["position"]["floating"], "1.25")
        self.assertNotEqual(payload["position"]["floating"], None)


class CacheTests(unittest.TestCase):
    def test_closed_candles_are_capped_and_the_open_bar_comes_from_the_tick(self):
        boundary = floor_m5_utc(NOW)
        client = _Client(_bars(CLOSED_BARS + 10, boundary))
        cache = ChartCache(interval=0)
        cache.refresh(NOW, client=client, quotes=_book(), desk={"positions": [], "orders": []})
        view = cache.view("EURUSD")
        self.assertIsNone(view["position"])
        self.assertEqual(view["bid"], "1.08000")
        self.assertEqual(view["ask"], "1.08020")
        self.assertFalse(view["stale"])
        self.assertEqual(view["last_update"], NOW.isoformat())
        self.assertEqual(view["candles"][-1]["time"], boundary.isoformat())
        self.assertEqual(view["candles"][-1]["close"], "1.08000")
        stored = cache.view("USDJPY")
        closed = [row for row in stored["candles"] if row["time"] < boundary.isoformat()]
        self.assertEqual(len(closed), CLOSED_BARS)
        self.assertEqual(closed[0]["time"], (boundary - BAR * CLOSED_BARS).isoformat())
        self.assertTrue(all(row["close"] != "1.20010" for row in stored["candles"]))
        self.assertEqual(len(client.paths), 1)
        from urllib.parse import parse_qs
        query = parse_qs(client.paths[0].split("?", 1)[1])
        self.assertEqual(query["timeframe"], ["M5"])
        self.assertEqual(query["price_type"], ["bid"])
        self.assertEqual(query["instrument"], ["USDJPY"])
        self.assertEqual(query["to"], [boundary.strftime("%Y-%m-%dT%H:%M:%SZ")])
        self.assertEqual(query["from"], [(boundary - BAR * MAX_CANDLE_BARS).strftime("%Y-%m-%dT%H:%M:%SZ")])

    def test_a_dropped_feed_freezes_last_update_and_marks_stale(self):
        book = _book()
        cache = ChartCache()
        cache.refresh(NOW, client=None, quotes=book, desk=_desk())
        fresh = cache.view("EURUSD")
        self.assertFalse(fresh["stale"])
        book.mark_disconnected()
        later = NOW + timedelta(seconds=90)
        client = _Client(_bars(2, floor_m5_utc(later)))
        cache.refresh(later, client=client, quotes=book, desk=_desk())
        stale = cache.view("EURUSD")
        self.assertTrue(stale["stale"])
        self.assertEqual(stale["last_update"], fresh["last_update"])
        self.assertEqual(stale["bid"], fresh["bid"])
        self.assertTrue(client.paths)  # closed M5 bars are still read; the quote socket is not required
        self.assertEqual(stale["position"]["stop"], "1.07000")


    def test_a_cold_start_with_no_quotes_still_loads_closed_candles_and_a_read_time(self):
        """Live Saturday shape: fresh process, quote socket down, no prior flag.

        The cache must still GET the last closed M5 bars (Friday) and stamp last_update
        so the panel does not show an empty chart and «última lectura --:--».
        """
        from execution.exness_stream import QuoteBook
        boundary = floor_m5_utc(NOW)
        client = _Client(_bars(CLOSED_BARS, boundary))
        cache = ChartCache()
        cache.refresh(NOW, client=client, quotes=QuoteBook(), desk={"positions": [], "orders": []})
        view = cache.view("USDJPY")
        self.assertTrue(client.paths)
        self.assertGreaterEqual(len(view["candles"]), 2)
        self.assertTrue(all(row["time"] < boundary.isoformat() for row in view["candles"]))
        self.assertEqual(view["last_update"], NOW.isoformat())
        self.assertTrue(view["stale"])
        self.assertIsNone(view["bid"])
        self.assertIsNone(view["position"])
        # The next due refreshes walk the combo pairs. The first series stays in the flag.
        later = NOW + timedelta(seconds=30)
        cache.refresh(later, client=client, quotes=QuoteBook(), desk={"positions": [], "orders": []})
        pound = cache.view("GBPUSD")
        self.assertGreaterEqual(len(pound["candles"]), 2)
        self.assertEqual(pound["last_update"], later.isoformat())
        self.assertTrue(pound["stale"])
        third = later + timedelta(seconds=30)
        cache.refresh(third, client=client, quotes=QuoteBook(), desk={"positions": [], "orders": []})
        euro = cache.view("EURUSD")
        self.assertGreaterEqual(len(euro["candles"]), 2)
        self.assertEqual(euro["last_update"], third.isoformat())
        self.assertTrue(euro["stale"])
        published = {}
        cache.publish(type("S", (), {"set_flag": lambda self, key, value: published.update({key: value})})())
        payload = json.loads(published["chart_feed"])
        self.assertEqual(tuple(payload["symbols"]), chart_symbols())
        self.assertTrue(payload["symbols"]["USDJPY"]["candles"])
        self.assertTrue(payload["symbols"]["USDJPY"]["last_update"])
        self.assertTrue(payload["symbols"]["USDJPY"]["stale"])
        self.assertIn("m1", payload["symbols"]["GBPUSD"])

    def test_sunday_afternoon_still_reads_friday_m5(self):
        """12.5 h ending Sunday 14:30 ET is only the weekend gap. 75 h still reaches Friday."""
        from urllib.parse import parse_qs
        from zoneinfo import ZoneInfo
        from execution.exness_stream import QuoteBook
        at = datetime(2026, 11, 29, 14, 30, tzinfo=ZoneInfo("America/New_York"))
        end = floor_m5_utc(at)
        friday = datetime(2026, 11, 27, 21, 55, tzinfo=timezone.utc)
        price = Decimal("150.100")
        client = _Client({"candles": [{
            "time": friday.isoformat(), "open": format(price, "f"),
            "high": format(price + Decimal("0.020"), "f"),
            "low": format(price - Decimal("0.010"), "f"), "close": format(price, "f"),
        }]})
        cache = ChartCache(interval=0)
        cache.refresh(at, client=client, quotes=QuoteBook(), desk={"positions": [], "orders": []})
        self.assertEqual(len(client.paths), 1)
        query = parse_qs(client.paths[0].split("?", 1)[1])
        self.assertEqual(query["timeframe"], ["M5"])
        start = datetime.strptime(query["from"][0], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
        stop = datetime.strptime(query["to"][0], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
        self.assertGreaterEqual(stop - start, timedelta(hours=75))
        self.assertEqual(start, end - BAR * MAX_CANDLE_BARS)
        self.assertLessEqual(start, friday)
        view = cache.view("USDJPY", "M5")
        self.assertGreater(len(view["candles"]), 0)
        self.assertEqual(view["candles"][-1]["time"], friday.isoformat())
        self.assertTrue(view["stale"])

    def test_unset_flag_is_on_and_zero_does_not_call_the_broker(self):
        self.assertTrue(chart_cache_enabled({}))
        self.assertTrue(chart_cache_enabled({"AI_FLOOR_CHART_CACHE": ""}))
        self.assertFalse(chart_cache_enabled({"AI_FLOOR_CHART_CACHE": "0"}))
        from execution.exness_session import ExnessSession
        client = _Client({"candles": []})
        session = ExnessSession.__new__(ExnessSession)
        session._env = {"AI_FLOOR_CHART_CACHE": "0"}
        session.broker = type("B", (), {})()
        session.broker._transport = type("T", (), {"_client": client, "quotes": _book()})()
        session.broker._brakes = None
        self.assertIsNone(session.refresh_chart(NOW))
        self.assertEqual(client.paths, [])
        session._env = {}
        session.refresh_chart(NOW)
        self.assertEqual(len(client.paths), 1)
        self.assertNotIn("refresh_chart", inspect.getsource(ExnessSession.manage))
        self.assertNotIn("chart_cache", inspect.getsource(ExnessSession._manage))


class EndpointTests(unittest.TestCase):
    def setUp(self):
        self.now = time.time()
        self.env = {"AI_FLOOR_DASHBOARD_PASSWORD": PASSWORD, "RENDER": "true"}
        self.cache = ChartCache(interval=0)
        self.cache.refresh(NOW, client=_Client(_bars(3, floor_m5_utc(NOW))), quotes=_book(), desk=_desk())

    def _get(self, symbol="EURUSD", headers=None, env=None, cache=None):
        status, body = answer("GET", f"/chart/{symbol}.json", headers if headers is not None else _headers(_token(self.now)),
                              self.env if env is None else env, now=self.now, cache=self.cache if cache is None else cache)
        return status, json.loads(body.decode("ascii"))

    def test_other_methods_are_405_without_a_password(self):
        for method in ("POST", "PUT", "PATCH", "DELETE"):
            with self.subTest(method=method):
                status, body = answer(method, "/chart/EURUSD.json", [], self.env, now=self.now)
                self.assertEqual(status, 405)
                self.assertEqual(json.loads(body.decode("ascii"))["error"], "method_not_allowed")
                self.assertNotIn(PASSWORD, body.decode("ascii"))

    def test_get_requires_the_panel_password(self):
        status, body = answer("GET", "/chart/EURUSD.json", [], self.env, now=self.now, cache=self.cache)
        self.assertEqual(status, 401)
        self.assertNotIn(PASSWORD, body.decode("ascii"))
        status, payload = self._get(headers=[("cookie", "aif_remember=v1.1.nope.dead")])
        self.assertEqual(status, 401)
        self.assertNotIn("bid", payload)
        remote = {"RENDER": "true"}
        status, _body = answer("GET", "/chart/EURUSD.json", [], remote, now=self.now, cache=self.cache)
        self.assertEqual(status, 401)
        status, payload = self._get()
        self.assertEqual(status, 200)
        self.assertEqual(payload["symbol"], "EURUSD")
        self.assertEqual(payload["position"]["stop"], "1.07000")
        self.assertEqual(payload["position"]["target"], "1.11000")
        raw = f"aif_remember={_token(self.now)}".encode("ascii")
        status, body = answer("GET", "/chart/EURUSD.json", [(b"cookie", raw)], self.env, now=self.now, cache=self.cache)
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body.decode("ascii"))["position"]["side"], "LONG")

    def test_no_position_still_returns_candles_and_price(self):
        cache = ChartCache(interval=0)
        cache.refresh(NOW, client=_Client(_bars(4, floor_m5_utc(NOW))), quotes=_book(),
                      desk={"positions": [], "orders": []})
        status, payload = self._get(cache=cache)
        self.assertEqual(status, 200)
        self.assertIsNone(payload["position"])
        self.assertTrue(payload["candles"])
        self.assertEqual(payload["bid"], "1.08000")
        self.assertFalse(payload["stale"])

    def test_the_body_has_no_secrets(self):
        status, body = answer("GET", "/chart/EURUSD.json", _headers(_token(self.now)), self.env, now=self.now,
                              cache=self.cache)
        self.assertEqual(status, 200)
        text = body.decode("ascii")
        for secret in (ACCOUNT, HOST, KEY, PASSWORD, TICKET, "1.00000", "9.00000", "https://", "position_id"):
            self.assertNotIn(secret, text, secret)
        payload = json.loads(text)
        self.assertEqual(set(payload), {"symbol", "timeframe", "candles", "bid", "ask", "position", "last_update", "stale"})
        self.assertEqual(payload["timeframe"], "M5")
        self.assertEqual(set(payload["position"]), {"entry", "stop", "target", "side", "floating"})

    def test_unknown_symbol_is_404_and_the_published_flag_is_what_the_browser_reads(self):
        status, _body = self._get("XAUUSD")
        self.assertEqual(status, 404)
        status, payload = self._get("GBPUSD")
        self.assertEqual(status, 200)
        self.assertEqual(payload["symbol"], "GBPUSD")
        self.assertEqual(payload["timeframe"], "M5")
        from execution.exness_brakes import SqliteFlags
        with tempfile.TemporaryDirectory() as tmp:
            path = str(Path(tmp) / "exness_state.db")
            self.cache.publish(SqliteFlags(path))
            env = {**self.env, "AI_FLOOR_EXNESS_STATE_DB_PATH": path}
            status, raw = answer("GET", "/chart/USDJPY.json", _headers(_token(self.now)), env, now=self.now)
            self.assertEqual(status, 200)
            payload = json.loads(raw.decode("ascii"))
            self.assertEqual(payload["bid"], "150.100")
            self.assertIsNone(payload["position"])
            for secret in (ACCOUNT, HOST, KEY, TICKET):
                self.assertNotIn(secret, raw.decode("ascii"))

    def test_the_middleware_answers_405_and_does_not_call_the_dashboard(self):
        called = []

        async def app(scope, receive, send):
            called.append(scope.get("path"))
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await send({"type": "http.response.body", "body": b"dashboard"})

        async def once(method, path):
            sent = []

            async def receive():
                return {"type": "http.request", "body": b"", "more_body": False}

            async def send(message):
                sent.append(message)

            await ChartFeedMiddleware(app)({"type": "http", "method": method, "path": path, "headers": []}, receive, send)
            return sent

        sent = asyncio.run(once("DELETE", "/chart/EURUSD.json"))
        self.assertEqual(sent[0]["status"], 405)
        self.assertEqual(called, [])
        sent = asyncio.run(once("GET", "/positions"))
        self.assertEqual(called, ["/positions"])
        self.assertEqual(sent[1]["body"], b"dashboard")


class OrderPathTests(unittest.TestCase):
    def test_new_code_does_not_import_anything_that_sends_an_order(self):
        from execution.exness_session import ExnessSession
        from runtime.service import OperationalRuntime
        text = "\n".join([
            (ROOT / "execution" / "chart_cache.py").read_text(encoding="utf-8"),
            (ROOT / "ui" / "liquid" / "chart_feed.py").read_text(encoding="utf-8"),
            (ROOT / "ui" / "static" / "liquid" / "chart.js").read_text(encoding="utf-8"),
            inspect.getsource(ExnessSession.refresh_chart),
            inspect.getsource(OperationalRuntime.refresh_chart_cache),
        ])
        render = (ROOT / "ui" / "liquid" / "render.py").read_text(encoding="utf-8")
        for banned in ("close_market", "mutate", "submit_plan", "open_market"):
            self.assertNotIn(banned, render, banned)
        for banned in ("close_market", "mutate", "submit_plan", "open_market", "get_json("):
            if banned == "get_json(":
                feed = (ROOT / "ui" / "liquid" / "chart_feed.py").read_text(encoding="utf-8")
                self.assertNotIn(banned, feed)
                continue
            self.assertNotIn(banned, text, banned)
        poll = inspect.getsource(OperationalRuntime.process_operator_requests)
        self.assertLess(poll.index("self.pace_exness(at)"), poll.index("self.refresh_chart_cache(at)"))
        from execution.session_combo import FIX_SYMBOLS, LONDON_SYMBOL
        from unittest.mock import patch
        self.assertEqual(chart_symbols(), (LONDON_SYMBOL, *FIX_SYMBOLS))
        self.assertEqual(chart_symbols(), ("USDJPY", "GBPUSD", "EURUSD"))
        with patch("execution.session_combo.LONDON_SYMBOL", "ZZZUSD"), \
                patch("execution.session_combo.FIX_SYMBOLS", ("AAAUSD", "BBBUSD")):
            self.assertEqual(chart_symbols(), ("ZZZUSD", "AAAUSD", "BBBUSD"))
            self.assertNotIn("USDJPY", chart_symbols())



# Streamlit 1.65 HtmlWithJs (`st.html(..., unsafe_allow_javascript=True)`):
# SANITIZE_HTML_BASE_OPTIONS = {USE_PROFILES: {html: true}, FORCE_BODY: true}
# plus ADD_TAGS: script, style and ADD_ATTR: src, type, async, defer, nonce,
# crossorigin, referrerpolicy, integrity. The html profile drops SVG/MathML.
# Canvas stays because it is an HTML element. The live panel uses this path
# (`ui/liquid/page.py` `_draw`).
_HTML_PROFILE_DROP = (
    "svg", "math", "polyline", "polygon", "path", "defs", "linearGradient",
    "clipPath", "g", "line", "rect", "circle", "ellipse", "use", "symbol",
)


def live_html_sanitize(html):
    """Drop SVG/MathML the way Streamlit 1.65's html profile does, keep script/canvas."""
    import re
    out = html
    for tag in _HTML_PROFILE_DROP:
        out = re.sub(rf"<{tag}\b[^>]*>.*?</{tag}>", "", out, flags=re.I | re.S)
        out = re.sub(rf"<{tag}\b[^>]*/?>", "", out, flags=re.I)
    return out


class PositionsChartTests(unittest.TestCase):
    def test_posiciones_includes_the_read_only_chart_and_survives_the_live_sanitizer(self):
        from ui.liquid.render import SECTIONS, fragment
        from test_liquid_glass import _view

        view = _view()
        html = fragment(view, section="Posiciones")
        self.assertEqual(SECTIONS, ("Inicio", "Posiciones", "Historial", "Riesgo", "Sistema"))
        self.assertIn('class="live-chart"', html)
        self.assertIn('data-symbol="USDJPY"', html)
        self.assertIn("Sin posición · 0.00 USC", html)
        self.assertIn("Powered by", html)
        self.assertIn("https://www.tradingview.com", html)
        from ui.liquid.render import asset_src
        self.assertIn(f'src="{asset_src("lightweight-charts.js")}"', html)
        self.assertIn(f'src="{asset_src("chart.js")}"', html)
        self.assertIn('data-chart-symbol="EURUSD"', html)
        self.assertIn('data-chart-symbol="GBPUSD"', html)
        self.assertIn('data-timeframe="M5"', html)
        self.assertIn('data-chart-tf="M5" aria-current="page"', html)
        for frame in ("M1", "M5", "M15", "H1"):
            self.assertIn(f'data-chart-tf="{frame}"', html)
        self.assertNotIn("data-panel=\"Gráfica\"", html)
        self.assertEqual(html.count("<section data-panel="), 5)
        for banned in ("close_market", "operate", "cantidad", "quantity", "type=\"number\"", "method=\"post\""):
            self.assertNotIn(banned, html.lower() if banned != "type=\"number\"" else html)

        planted = html.replace(
            'class="live-chart"',
            'class="live-chart"><svg class="would-vanish"><polyline points="0,0 1,1"/></svg><canvas class="chart-canvas"',
            1,
        )
        cleaned = live_html_sanitize(planted)
        self.assertIn(f'src="{asset_src("lightweight-charts.js")}"', cleaned)
        self.assertIn(f'src="{asset_src("chart.js")}"', cleaned)
        self.assertIn('class="live-chart"', cleaned)
        self.assertIn("<script", cleaned)
        self.assertIn('class="chart-canvas"', cleaned)
        self.assertNotIn("<svg", cleaned.lower())
        self.assertNotIn("polyline", cleaned.lower())
        self.assertNotIn('class="would-vanish"', cleaned)

    def test_chart_script_polls_the_get_endpoint_and_draws_readonly_lines(self):
        source = (ROOT / "ui" / "static" / "liquid" / "chart.js").read_text(encoding="utf-8")
        self.assertIn("5000", source)
        self.assertIn("/chart/", source)
        self.assertIn("?timeframe=", source)
        self.assertIn("data-chart-tf", source)
        self.assertNotIn('next !== "USDJPY"', source)
        self.assertIn("credentials: \"same-origin\"", source)
        self.assertIn("createPriceLine", source)
        self.assertIn("axisPressedMouseMove: false", source)
        self.assertIn("Sin posición · 0.00 USC", source)
        self.assertIn("sin datos", source)
        self.assertIn("mercado cerrado · última vela", source)
        self.assertIn("method: \"GET\"", source)
        self.assertIn("series.setData(next)", source)
        self.assertIn("autoSize: false", source)
        self.assertIn("chart.resize", source)
        self.assertIn("el.clientWidth", source)
        self.assertIn("lastBars[0].time", source)
        self.assertIn("window.__aifChartRefit", source)
        self.assertNotIn("slice(-130)", source)
        self.assertNotIn("series.update", source)
        for banned in ("close_market", "mutate", "submit_plan", "open_market", "method: \"POST\"", "fetch("):
            if banned == "fetch(":
                self.assertIn('fetch("/chart/"', source)
                self.assertEqual(source.count("fetch("), 1)
                continue
            self.assertNotIn(banned, source, banned)

    def test_vendored_library_is_lightweight_charts_5_3_0(self):
        lib = (ROOT / "ui" / "static" / "liquid" / "lightweight-charts.js").read_text(encoding="utf-8")
        self.assertIn("TradingView Lightweight Charts", lib)
        self.assertIn("v5.3.0", lib)
        self.assertIn("window.LightweightCharts=", lib.replace(" ", ""))
        self.assertTrue((ROOT / "ui" / "static" / "liquid" / "LIGHTWEIGHT_CHARTS_LICENSE").is_file())
        self.assertIn("Apache License", (ROOT / "ui" / "static" / "liquid" / "LIGHTWEIGHT_CHARTS_LICENSE").read_text(encoding="utf-8"))


class AssetTests(unittest.TestCase):
    def test_get_serves_the_vendored_scripts_and_other_methods_are_405(self):
        from ui.liquid.chart_feed import asset_answer

        status, body, typ = asset_answer("GET", "/liquid-assets/lightweight-charts.js")
        self.assertEqual(status, 200)
        self.assertIn("javascript", typ)
        self.assertIn(b"5.3.0", body)
        status, body, typ = asset_answer("GET", "/liquid-assets/chart.js")
        self.assertEqual(status, 200)
        self.assertIn(b"createPriceLine", body)
        self.assertEqual(asset_answer("POST", "/liquid-assets/chart.js")[0], 405)
        self.assertEqual(asset_answer("GET", "/liquid-assets/../chart_feed.py"), None)
        self.assertEqual(asset_answer("GET", "/liquid-assets/secret.js"), None)

    def test_middleware_serves_assets_without_the_cookie(self):
        called = []

        async def app(scope, receive, send):
            called.append(scope.get("path"))
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await send({"type": "http.response.body", "body": b"dashboard"})

        async def once(method, path):
            sent = []

            async def receive():
                return {"type": "http.request", "body": b"", "more_body": False}

            async def send(message):
                sent.append(message)

            await ChartFeedMiddleware(app)({"type": "http", "method": method, "path": path, "headers": []}, receive, send)
            return sent

        sent = asyncio.run(once("GET", "/liquid-assets/chart.js"))
        self.assertEqual(sent[0]["status"], 200)
        self.assertIn(b"createPriceLine", sent[1]["body"])
        self.assertEqual(called, [])
        sent = asyncio.run(once("PUT", "/liquid-assets/lightweight-charts.js"))
        self.assertEqual(sent[0]["status"], 405)
        self.assertEqual(called, [])
        sent = asyncio.run(once("GET", "/positions"))
        self.assertEqual(called, ["/positions"])



    def test_asset_get_accepts_a_version_query_and_ignores_its_value(self):
        from ui.liquid.chart_feed import asset_answer
        from ui.liquid.render import asset_src

        src = asset_src("chart.js")
        self.assertTrue(src.startswith("/liquid-assets/chart.js?v="))
        status, body, typ = asset_answer("GET", src)
        self.assertEqual(status, 200)
        self.assertIn("javascript", typ)
        self.assertIn(b"createPriceLine", body)
        plain = asset_answer("GET", "/liquid-assets/chart.js")
        self.assertEqual(plain[0], 200)
        self.assertEqual(plain[1], body)

    def test_cached_chart_scripts_are_addressed_with_a_content_hash(self):
        """A long-lived cache on /liquid-assets/*.js must not be paired with a bare URL.

        Live G3 after 93d5526 served the new chart.js, but the panel still pointed
        at /liquid-assets/chart.js with Cache-Control: public, max-age=86400, so a
        reload of the page kept the previous day's script (old rótulo and UTC axis).
        """
        from ui.liquid.chart_feed import ChartFeedMiddleware
        from ui.liquid.render import SECTIONS, asset_src, fragment
        from test_liquid_glass import _view

        html = fragment(_view(), section="Posiciones")
        chart = asset_src("chart.js")
        lib = asset_src("lightweight-charts.js")
        self.assertRegex(chart, r"^/liquid-assets/chart\.js\?v=[a-f0-9]{12}$")
        self.assertRegex(lib, r"^/liquid-assets/lightweight-charts\.js\?v=[a-f0-9]{12}$")
        digest = hashlib.sha256((ROOT / "ui" / "static" / "liquid" / "chart.js").read_bytes()).hexdigest()[:12]
        self.assertEqual(chart, f"/liquid-assets/chart.js?v={digest}")
        self.assertIn(f'src="{chart}"', html)
        self.assertIn(f'src="{lib}"', html)
        self.assertIsNone(re.search(r'src="/liquid-assets/chart\.js(?:["\s>]|$)', html))
        self.assertIsNone(re.search(r'src="/liquid-assets/lightweight-charts\.js(?:["\s>]|$)', html))
        cleaned = live_html_sanitize(html)
        self.assertIn(f'src="{chart}"', cleaned)
        self.assertIn(f'src="{lib}"', cleaned)

        sent = []

        async def app(scope, receive, send):
            raise AssertionError("dashboard must not handle chart assets")

        async def once():
            async def receive():
                return {"type": "http.request", "body": b"", "more_body": False}

            async def send(message):
                sent.append(message)

            await ChartFeedMiddleware(app)(
                {"type": "http", "method": "GET", "path": "/liquid-assets/chart.js", "headers": []},
                receive,
                send,
            )

        asyncio.run(once())
        headers = {k.decode("ascii"): v.decode("ascii") for k, v in sent[0]["headers"]}
        self.assertEqual(sent[0]["status"], 200)
        self.assertEqual(headers["cache-control"], "public, max-age=86400")
        self.assertGreaterEqual(SECTIONS.count("Posiciones"), 1)




class TimeframeTests(unittest.TestCase):
    """M15 and H1 are folded from M5. M1 is one extra GET, and only for the pair on screen."""

    def test_higher_timeframes_keep_real_ohlc_and_drop_a_gap(self):
        start = datetime(2026, 11, 25, 11, 0, tzinfo=timezone.utc)
        rows = []
        for index in range(12):
            opened = start + BAR * index
            price = Decimal("1.20000") + (Decimal(index) / Decimal("10000"))
            rows.append({"time": opened.isoformat(), "open": format(price, "f"),
                         "high": format(price + Decimal("0.00030"), "f"),
                         "low": format(price - Decimal("0.00020"), "f"),
                         "close": format(price + Decimal("0.00010"), "f")})
        m15 = aggregate_m5(rows, "M15")
        self.assertEqual(len(m15), 4)
        self.assertEqual(m15[0]["time"], start.isoformat())
        self.assertEqual(m15[0]["open"], rows[0]["open"])
        self.assertEqual(m15[0]["close"], rows[2]["close"])
        self.assertEqual(m15[0]["high"], rows[2]["high"])
        self.assertEqual(m15[0]["low"], rows[0]["low"])
        hour = aggregate_m5(rows, "H1")
        self.assertEqual(len(hour), 1)
        self.assertEqual(hour[0]["open"], rows[0]["open"])
        self.assertEqual(hour[0]["close"], rows[-1]["close"])
        partial = [row for row in rows if not row["time"].startswith("2026-11-25T11:20")]
        broken = aggregate_m5(partial, "M15")
        self.assertEqual([row["time"][11:16] for row in broken], ["11:00", "11:30", "11:45"])
        tail = aggregate_m5(rows[:11], "M15")
        self.assertEqual(len(tail), 4)
        self.assertEqual(tail[-1]["close"], rows[10]["close"])

    def test_the_endpoint_folds_m15_and_h1_without_another_get(self):
        boundary = datetime(2026, 11, 25, 12, 0, tzinfo=timezone.utc)
        client = _Client(_bars(12, boundary))
        cache = ChartCache(interval=0)
        from execution.exness_stream import QuoteBook
        cache.refresh(boundary, client=client, quotes=QuoteBook(), desk={"positions": [], "orders": []})
        self.assertEqual(len(client.paths), 1)
        self.assertIn("timeframe=M5", client.paths[0])
        headers = _headers(_token(boundary.timestamp()))
        env = {"AI_FLOOR_DASHBOARD_PASSWORD": PASSWORD, "RENDER": "true"}
        status, raw = answer("GET", "/chart/USDJPY.json?timeframe=M15", headers, env,
                             now=boundary.timestamp(), cache=cache)
        self.assertEqual(status, 200)
        payload = json.loads(raw.decode("ascii"))
        self.assertEqual(payload["timeframe"], "M15")
        self.assertEqual(len(payload["candles"]), 4)
        self.assertEqual(len(client.paths), 1)
        _status, raw = answer("GET", "/chart/USDJPY.json", headers, env, now=boundary.timestamp(),
                              cache=cache, query="timeframe=H1")
        body = json.loads(raw.decode("ascii"))
        self.assertEqual(body["timeframe"], "H1")
        self.assertEqual(len(body["candles"]), 1)
        _status, raw = answer("GET", "/chart/USDJPY.json", headers, env, now=boundary.timestamp(),
                              cache=cache, query="timeframe=NOPE")
        body = json.loads(raw.decode("ascii"))
        self.assertEqual(body["timeframe"], "M5")
        self.assertEqual(len(body["candles"]), 12)
        from execution.exness_brakes import SqliteFlags
        with tempfile.TemporaryDirectory() as tmp:
            path = str(Path(tmp) / "exness_state.db")
            cache.publish(SqliteFlags(path))
            stored = {**env, "AI_FLOOR_EXNESS_STATE_DB_PATH": path}
            _status, raw = answer("GET", "/chart/USDJPY.json?timeframe=M15", headers, stored,
                                  now=boundary.timestamp())
            flagged = json.loads(raw.decode("ascii"))
            self.assertEqual(flagged["timeframe"], "M15")
            self.assertEqual(len(flagged["candles"]), 4)
            self.assertNotIn("m1", flagged)
            _status, raw = answer("GET", "/chart/USDJPY.json?timeframe=M1", headers, stored,
                                  now=boundary.timestamp())
            self.assertEqual(json.loads(raw.decode("ascii"))["candles"], [])

    def test_a_visible_m1_is_one_request_and_does_not_fill_m5(self):
        from urllib.parse import parse_qs
        from execution.exness_stream import QuoteBook
        at = datetime(2026, 11, 25, 18, 0, tzinfo=timezone.utc)
        client = _Client(_bars(4, floor_m5_utc(at)))
        cache = ChartCache(interval=0)
        cache.note("GBPUSD", "M1", at)
        cache.refresh(at, client=client, quotes=QuoteBook(), desk={"positions": [], "orders": []})
        self.assertEqual(len(client.paths), 1)
        query = parse_qs(client.paths[0].split("?", 1)[1])
        self.assertEqual(query["timeframe"], ["M1"])
        self.assertEqual(query["instrument"], ["GBPUSD"])
        self.assertEqual(query["price_type"], ["bid"])
        m1 = cache.view("GBPUSD", "M1")
        m5 = cache.view("GBPUSD", "M5")
        self.assertGreaterEqual(len(m1["candles"]), 2)
        self.assertEqual(m5["candles"], [])

    def test_m15_on_screen_refreshes_that_pairs_m5_only(self):
        from urllib.parse import parse_qs
        at = datetime(2026, 11, 25, 18, 0, tzinfo=timezone.utc)
        client = _Client(_bars(6, floor_m5_utc(at)))
        cache = ChartCache(interval=0)
        cache.note("EURUSD", "M15", at)
        cache.refresh(at, client=client, quotes=_book(at), desk={"positions": [], "orders": []})
        self.assertEqual(len(client.paths), 1)
        query = parse_qs(client.paths[0].split("?", 1)[1])
        self.assertEqual(query["instrument"], ["EURUSD"])
        self.assertEqual(query["timeframe"], ["M5"])
        folded = cache.view("EURUSD", "M15")
        self.assertGreaterEqual(len(folded["candles"]), 1)
        for row in folded["candles"]:
            self.assertIn(datetime.fromisoformat(row["time"]).minute, (0, 15, 30, 45))

    def test_an_open_chart_does_not_starve_the_other_pairs(self):
        """A 5 s poll keeps one pair fresh. The other pairs still get the spare GETs."""
        from urllib.parse import parse_qs
        at = datetime(2026, 11, 25, 18, 0, tzinfo=timezone.utc)
        client = _Client(_bars(4, floor_m5_utc(at)))
        cache = ChartCache(interval=0)
        seen = []
        for step in range(4):
            when = at + timedelta(seconds=step)
            cache.note("USDJPY", "M5", when)
            client.paths.clear()
            cache.refresh(when, client=client, quotes=_book(at), desk={"positions": [], "orders": []})
            self.assertEqual(len(client.paths), 1)
            query = parse_qs(client.paths[0].split("?", 1)[1])
            seen.append((query["instrument"][0], query["timeframe"][0]))
        self.assertEqual(seen[0], ("USDJPY", "M5"))
        self.assertIn(("GBPUSD", "M5"), seen)
        self.assertIn(("EURUSD", "M5"), seen)
        self.assertEqual(sum(1 for item in seen if item == ("USDJPY", "M5")), 2)

    def test_a_stale_view_falls_back_to_the_m5_rotation(self):
        from urllib.parse import parse_qs
        from execution.exness_stream import QuoteBook
        at = datetime(2026, 11, 25, 18, 0, tzinfo=timezone.utc)
        client = _Client(_bars(2, floor_m5_utc(at)))
        cache = ChartCache(interval=0)
        cache.note("EURUSD", "M1", at - timedelta(seconds=120))
        cache.refresh(at, client=client, quotes=QuoteBook(), desk={"positions": [], "orders": []})
        query = parse_qs(client.paths[0].split("?", 1)[1])
        self.assertEqual(query["instrument"], ["USDJPY"])
        self.assertEqual(query["timeframe"], ["M5"])

    def test_the_panel_view_is_what_the_cycle_fetches(self):
        import os
        from unittest.mock import patch
        from urllib.parse import parse_qs
        from execution.exness_brakes import SqliteFlags
        from execution.exness_stream import QuoteBook
        at = datetime(2026, 11, 25, 18, 0, tzinfo=timezone.utc)
        headers = _headers(_token(at.timestamp()))
        env_base = {"AI_FLOOR_DASHBOARD_PASSWORD": PASSWORD, "RENDER": "true"}
        with tempfile.TemporaryDirectory() as tmp:
            path = str(Path(tmp) / "exness_state.db")
            SqliteFlags(path)
            env = {**env_base, "AI_FLOOR_EXNESS_STATE_DB_PATH": path}
            status, _raw = answer("GET", "/chart/GBPUSD.json?timeframe=M1", headers, env, now=at.timestamp())
            self.assertEqual(status, 200)
            saved = json.loads(SqliteFlags(path).get_flag("chart_view"))
            self.assertEqual(saved["symbol"], "GBPUSD")
            self.assertEqual(saved["timeframe"], "M1")
            client = _Client(_bars(3, floor_m5_utc(at)))
            cache = ChartCache(interval=0)
            with patch.dict(os.environ, {"AI_FLOOR_EXNESS_STATE_DB_PATH": path}):
                cache.refresh(at, client=client, quotes=QuoteBook(), desk={"positions": [], "orders": []})
            query = parse_qs(client.paths[0].split("?", 1)[1])
            self.assertEqual(query["instrument"], ["GBPUSD"])
            self.assertEqual(query["timeframe"], ["M1"])
            self.assertEqual(len(client.paths), 1)

    def test_london_and_the_fix_keep_the_candle_budget(self):
        from zoneinfo import ZoneInfo
        from execution.exness_stream import QuoteBook
        ny, lon = ZoneInfo("America/New_York"), ZoneInfo("Europe/London")
        client = _Client({"candles": []})
        cache = ChartCache(interval=0)
        desk = {"positions": [], "orders": []}
        for at in (datetime(2026, 11, 25, 2, 0, tzinfo=ny),
                   datetime(2026, 11, 25, 4, 59, tzinfo=ny),
                   datetime(2026, 11, 25, 16, 0, tzinfo=lon),
                   datetime(2026, 11, 25, 16, 4, tzinfo=lon)):
            cache.note("USDJPY", "M1", at)
            cache.refresh(at, client=client, quotes=QuoteBook(), desk=desk)
        self.assertEqual(client.paths, [])
        cache.refresh(datetime(2026, 11, 25, 5, 0, tzinfo=ny), client=client, quotes=QuoteBook(), desk=desk)
        self.assertEqual(len(client.paths), 1)
        other = ChartCache(interval=0)
        other.refresh(datetime(2026, 11, 25, 16, 5, tzinfo=lon), client=client, quotes=QuoteBook(), desk=desk)
        self.assertEqual(len(client.paths), 2)
        weekend = ChartCache(interval=0)
        weekend.refresh(datetime(2026, 11, 29, 15, 0, tzinfo=ny), client=client, quotes=QuoteBook(), desk=desk)
        self.assertEqual(len(client.paths), 3)

    def test_a_full_candle_window_sends_nothing(self):
        from execution.exness_stream import QuoteBook

        class Busy(_Client):
            def __init__(self):
                super().__init__({"candles": []})
                self._recent = {"candles": [0, 10]}

            def _mono_ms(self):
                return 100

        client = Busy()
        cache = ChartCache(interval=0)
        at = datetime(2026, 11, 25, 17, 0, tzinfo=timezone.utc)
        cache.note("GBPUSD", "M1", at)
        cache.refresh(at, client=client, quotes=QuoteBook(), desk={"positions": [], "orders": []})
        self.assertEqual(client.paths, [])

    def test_an_open_gbpusd_is_the_default_pair(self):
        from ui.liquid.render import _chart_default_symbol
        chosen = _chart_default_symbol({"positions": {"state": "rows", "rows": [{"symbol": "GBPUSD"}]}})
        self.assertEqual(chosen, "GBPUSD")
        self.assertEqual(_chart_default_symbol({"positions": {"state": "empty"}}), "USDJPY")

    def test_middleware_passes_the_timeframe_query(self):
        import os
        from unittest.mock import patch
        token = _token()
        sent = []

        async def app(scope, receive, send):
            raise AssertionError("dashboard")

        async def once():
            async def receive():
                return {"type": "http.request", "body": b"", "more_body": False}

            async def send(message):
                sent.append(message)

            await ChartFeedMiddleware(app)({
                "type": "http", "method": "GET", "path": "/chart/GBPUSD.json",
                "query_string": b"timeframe=H1",
                "headers": [(b"cookie", f"aif_remember={token}".encode("ascii"))],
            }, receive, send)

        with patch.dict(os.environ, {"AI_FLOOR_DASHBOARD_PASSWORD": PASSWORD, "RENDER": "true"}):
            asyncio.run(once())
        self.assertEqual(sent[0]["status"], 200)
        payload = json.loads(sent[1]["body"].decode("ascii"))
        self.assertEqual(payload["symbol"], "GBPUSD")
        self.assertEqual(payload["timeframe"], "H1")
        self.assertIn("query_string", inspect.getsource(ChartFeedMiddleware.__call__))


class LiveFloatingTests(unittest.TestCase):
    """A tick already in memory moves the floating P/L. No new snapshot read."""

    def _spec(self):
        from execution.exness_sizing import InstrumentSpec
        return InstrumentSpec(Decimal("0.01"), Decimal("0.01"), 5, Decimal("1000"), Decimal("100"))

    def _held(self, symbol, side, entry="1.08000", ticket="55"):
        from execution.exness_transport import Position
        return Position(ticket, symbol, side, Decimal("0.01"), Decimal(entry))

    def _book(self, quotes, *rows):
        return type("B", (), {"positions": rows, "specs": {row.symbol: self._spec() for row in rows},
                              "quotes": quotes})()

    def _desk(self, symbol, side, profit):
        return {"positions": [{
            "position_id": "55", "instrument": symbol, "side": side, "volume": "0.01",
            "open_price": "1.08000", "profit": profit,
        }], "orders": []}

    def _expected(self, side, entry, mark):
        from execution.exness_sizing import floating_pnl
        return format(floating_pnl(side, Decimal(entry), Decimal(mark), Decimal("0.01"), self._spec()), "f")

    def test_a_tick_changes_the_chart_floating_without_a_new_read(self):
        from execution.exness_stream import QuoteBook
        quotes = QuoteBook()
        long_row = self._held("EURUSD", "LONG")
        book = self._book(quotes, long_row)
        desk = self._desk("EURUSD", "LONG", "9.99")
        cache = ChartCache()
        quotes.note_tick(Decimal("1.08100"), Decimal("1.08120"), NOW, symbol="EURUSD")
        cache.refresh(NOW, client=None, quotes=quotes, desk=desk, book=book)
        first = self._expected("LONG", "1.08000", "1.08100")
        self.assertEqual(cache.view("EURUSD")["position"]["floating"], first)
        self.assertNotEqual(first, "9.99")
        quotes.note_tick(Decimal("1.08200"), Decimal("1.08220"), NOW + timedelta(seconds=5), symbol="EURUSD")
        cache.refresh(NOW + timedelta(seconds=5), client=None, quotes=quotes, desk=desk, book=book)
        second = self._expected("LONG", "1.08000", "1.08200")
        self.assertNotEqual(second, first)
        self.assertGreater(Decimal(second), 0)
        env = {"AI_FLOOR_DASHBOARD_PASSWORD": PASSWORD, "RENDER": "true"}
        status, raw = answer("GET", "/chart/EURUSD.json", _headers(_token(NOW.timestamp())), env,
                             now=NOW.timestamp(), cache=cache)
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(raw.decode("ascii"))["position"]["floating"], second)

    def test_no_position_has_no_floating_and_a_stale_quote_keeps_the_desk(self):
        from execution.exness_stream import QuoteBook
        quotes = QuoteBook()
        quotes.note_tick(Decimal("1.08100"), Decimal("1.08120"), NOW, symbol="EURUSD")
        cache = ChartCache()
        cache.refresh(NOW, client=None, quotes=quotes, desk={"positions": [], "orders": []}, book=self._book(quotes))
        self.assertIsNone(cache.view("EURUSD")["position"])
        held = self._held("EURUSD", "LONG")
        desk = self._desk("EURUSD", "LONG", "9.99")
        book = self._book(quotes, held)
        quotes.mark_disconnected()
        cache.refresh(NOW + timedelta(seconds=5), client=None, quotes=quotes, desk=desk, book=book)
        self.assertEqual(cache.view("EURUSD")["position"]["floating"], "9.99")
        empty = QuoteBook()
        cache.refresh(NOW + timedelta(seconds=10), client=None, quotes=empty, desk=desk, book=self._book(empty, held))
        self.assertEqual(cache.view("EURUSD")["position"]["floating"], "9.99")

    def test_long_and_short_signs_follow_floating_pnl(self):
        from execution.exness_stream import QuoteBook
        quotes = QuoteBook()
        long_row = self._held("EURUSD", "LONG")
        short_row = self._held("GBPUSD", "SHORT", ticket="56")
        book = self._book(quotes, long_row, short_row)
        desk = {"positions": [
            {"position_id": "55", "instrument": "EURUSD", "side": "LONG", "volume": "0.01",
             "open_price": "1.08000", "profit": "0"},
            {"position_id": "56", "instrument": "GBPUSD", "side": "SHORT", "volume": "0.01",
             "open_price": "1.08000", "profit": "0"},
        ], "orders": []}
        quotes.note_tick(Decimal("1.08100"), Decimal("1.08120"), NOW, symbol="EURUSD")
        quotes.note_tick(Decimal("1.07900"), Decimal("1.07920"), NOW, symbol="GBPUSD")
        cache = ChartCache()
        cache.refresh(NOW, client=None, quotes=quotes, desk=desk, book=book)
        long_pnl = Decimal(cache.view("EURUSD")["position"]["floating"])
        short_pnl = Decimal(cache.view("GBPUSD")["position"]["floating"])
        self.assertGreater(long_pnl, 0)
        self.assertEqual(cache.view("EURUSD")["position"]["floating"], self._expected("LONG", "1.08000", "1.08100"))
        self.assertGreater(short_pnl, 0)
        self.assertEqual(cache.view("GBPUSD")["position"]["floating"], self._expected("SHORT", "1.08000", "1.07920"))
        quotes.note_tick(Decimal("1.07900"), Decimal("1.07920"), NOW, symbol="EURUSD")
        quotes.note_tick(Decimal("1.08100"), Decimal("1.08120"), NOW, symbol="GBPUSD")
        cache.refresh(NOW + timedelta(seconds=5), client=None, quotes=quotes, desk=desk, book=book)
        self.assertLess(Decimal(cache.view("EURUSD")["position"]["floating"]), 0)
        self.assertLess(Decimal(cache.view("GBPUSD")["position"]["floating"]), 0)


class SessionRepriceTests(unittest.TestCase):
    """The poll calls ``refresh_chart`` outside ``manage``, where the broker's read cache is already None."""

    def test_floating_keeps_moving_between_cycles(self):
        from execution.exness_session import ExnessSession
        from execution.exness_sizing import InstrumentSpec, floating_pnl
        from execution.exness_transport import Position
        quotes = QuoteBook()
        spec = InstrumentSpec(Decimal("0.01"), Decimal("0.01"), 5, Decimal("1000"), Decimal("100"))
        held = Position("55", "EURUSD", "LONG", Decimal("0.01"), Decimal("1.08000"), profit=9.99)
        book = type("B", (), {"positions": (held,), "specs": {"EURUSD": spec}, "quotes": quotes,
                              "balance": None})()
        broker = type("Broker", (), {})()
        broker._read_cache = book
        broker._transport = type("T", (), {"_client": None, "quotes": quotes})()
        broker._brakes = None
        session = ExnessSession.__new__(ExnessSession)
        session._env = {}
        session.broker = broker

        def expected(mark):
            return format(floating_pnl("LONG", Decimal("1.08000"), Decimal(mark), Decimal("0.01"), spec), "f")

        quotes.note_tick(Decimal("1.08100"), Decimal("1.08120"), NOW, symbol="EURUSD")
        session._remember_desk(NOW)  # the end of ``manage``
        broker._read_cache = None  # ``cache_account_reads(False)`` right after
        cache = session.refresh_chart(NOW)
        first = cache.view("EURUSD")["position"]["floating"]
        self.assertEqual(first, expected("1.08100"))
        quotes.note_tick(Decimal("1.08200"), Decimal("1.08220"), NOW + timedelta(seconds=5), symbol="EURUSD")
        cache = session.refresh_chart(NOW + timedelta(seconds=5))
        second = cache.view("EURUSD")["position"]["floating"]
        self.assertEqual(second, expected("1.08200"))
        self.assertNotEqual(second, first)


if __name__ == "__main__":
    unittest.main()
