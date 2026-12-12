"""Shared panel snapshot, ticket marks, transfer-neutral brakes, sizing flag, nav icons."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import json
from pathlib import Path
import tempfile
import unittest
from zoneinfo import ZoneInfo

from execution.daily_loss_limit import trading_pnl
from execution.exness_brakes import (
    DAY_EQUITY_FLAG, DAY_TRANSFERS_FLAG, START_FLAG, START_TRANSFERS_FLAG, MemoryFlags,
    SqliteFlags, USC_DAILY, USC_DRAWDOWN, ExnessBrakes)
from execution.exness_sizing import InstrumentSpec, capped_lots, floating_pnl, size_lots, spec_from_conditions
from execution.panel_state import (
    FLAG, build_panel_state, enabled, publish_panel_state)
from ui.auth import issue_remember_token
from ui.liquid.chart_feed import panel_answer
from ui.liquid.model import apply_chart_feed, apply_panel_state, build_dashboard
from ui.liquid.page import load
from ui.liquid.render import fragment


ROOT = Path(__file__).resolve().parent
NOW = datetime(2026, 12, 10, 14, 44, 35, tzinfo=timezone.utc)
NY = ZoneInfo("America/New_York")
PASSWORD = "panel-password-1"
JPY = {"volume_min": "0.01", "volume_max": "200", "volume_step": "0.01", "point_digits": 3,
       "contract_size": "1000", "quote_currency": "JPY", "base_currency": "USD"}
EUR = {"volume_min": "0.01", "volume_max": "200", "volume_step": "0.01", "point_digits": 5,
       "contract_size": "1000", "quote_currency": "USD", "base_currency": "EUR"}
BASE = Decimal("30948.81")
ENTRY = Decimal("161.175")
LOTS = Decimal("1.08")
BID = Decimal("161.583")
ASK = Decimal("161.597")


def _spec(price=BID):
    spec, reason = spec_from_conditions(JPY, "USC", price)
    if reason:
        raise AssertionError(reason)
    return spec


def _position(**extra):
    spec = extra.pop("spec", _spec())
    row = {
        "ticket": "723463", "symbol": "USDJPY", "side": "LONG", "lots": LOTS, "entry": ENTRY,
        "sl": None, "tp": None, "profit_book": Decimal("130.50"),
        "contract_size": spec.contract_size, "profit_rate": spec.profit_rate,
        "bid": BID, "ask": ASK, "tick_at": NOW - timedelta(seconds=1),
    }
    row.update(extra)
    return row


def _snap(**kw):
    base = dict(
        at=NOW, seq=18342, balance=Decimal("30975.54"), equity_book=Decimal("31106.04"),
        currency="USC", day_base=BASE, brake_start=BASE, day_transfers=Decimal(0),
        cycle_transfers=Decimal(0), daily_limit=Decimal("600"), drawdown_limit=Decimal("3000"),
        positions=[_position()], book_at=NOW - timedelta(seconds=15), cycle_at=NOW - timedelta(minutes=14),
        connected=True, market_closed=False, halt=False, halt_reason="none")
    base.update(kw)
    return build_panel_state(**base)


class SnapshotTests(unittest.TestCase):
    def test_snapshot_one_timestamp(self):
        first = _snap()
        second = _snap()
        self.assertEqual(first, second)
        self.assertEqual(first["at"], NOW.isoformat())
        self.assertEqual(first["v"], 1)
        self.assertTrue(first["positions"])
        self.assertNotIn("account_id", json.dumps(first))
        self.assertNotIn("http://", json.dumps(first))
        self.assertNotIn("https://", json.dumps(first))

    def test_snapshot_price_and_pnl_same_mark(self):
        spec = _spec()
        snap = _snap()
        row = snap["positions"][0]
        expected = floating_pnl("LONG", ENTRY, BID, LOTS, spec)
        self.assertEqual(row["mark_side"], "bid")
        self.assertEqual(row["mark"], format(BID, "f"))
        self.assertEqual(Decimal(row["floating"]), expected)
        self.assertEqual(expected.quantize(Decimal("0.01")), Decimal("272.70"))
        other = _spec(Decimal("161.585"))
        again = floating_pnl("LONG", ENTRY, Decimal("161.585"), LOTS, other)
        self.assertEqual(again.quantize(Decimal("0.01")), Decimal("274.04"))

    def test_snapshot_matches_by_ticket(self):
        spec = _spec()
        first = _position(ticket="723463", entry=ENTRY, lots=LOTS)
        second = _position(ticket="723464", entry=Decimal("161.000"), lots=Decimal("0.50"),
                           profit_book=Decimal("10"))
        snap = _snap(positions=[first, second])
        rows = {row["ticket"]: row for row in snap["positions"]}
        self.assertEqual(set(rows), {"723463", "723464"})
        a = floating_pnl("LONG", ENTRY, BID, LOTS, spec)
        b = floating_pnl("LONG", Decimal("161.000"), BID, Decimal("0.50"), spec)
        self.assertEqual(Decimal(rows["723463"]["floating"]), a)
        self.assertEqual(Decimal(rows["723464"]["floating"]), b)
        self.assertNotEqual(a, b)
        self.assertEqual(Decimal(snap["floating_total"]), a + b)

    def test_snapshot_short_uses_ask(self):
        spec = _spec()
        snap = _snap(positions=[_position(side="SHORT", ticket="800")])
        row = snap["positions"][0]
        self.assertEqual(row["mark_side"], "ask")
        self.assertEqual(row["mark"], format(ASK, "f"))
        self.assertEqual(Decimal(row["floating"]), floating_pnl("SHORT", ENTRY, ASK, LOTS, spec))

    def test_snapshot_equity_live_formula(self):
        spec = _spec()
        book = Decimal("31106.04")
        profit_book = Decimal("130.50")
        live = floating_pnl("LONG", ENTRY, BID, LOTS, spec)
        snap = _snap(equity_book=book, positions=[_position(profit_book=profit_book)])
        self.assertEqual(snap["account"]["equity_basis"], "book+delta")
        self.assertEqual(Decimal(snap["account"]["equity_live"]), book + (live - profit_book))

    def test_snapshot_equity_check_delta(self):
        balance = Decimal("30975.54")
        profit_book = Decimal("130.50")
        equity = balance + profit_book
        snap = _snap(balance=balance, equity_book=equity, positions=[_position(profit_book=profit_book)])
        self.assertEqual(Decimal(snap["account"]["equity_check_delta"]), Decimal("0"))
        drifted = _snap(balance=balance, equity_book=equity + Decimal("1.25"),
                        positions=[_position(profit_book=profit_book)])
        self.assertEqual(Decimal(drifted["account"]["equity_check_delta"]), Decimal("1.25"))

    def test_snapshot_stale_rules(self):
        young = _snap(positions=[_position(tick_at=NOW - timedelta(seconds=6))])
        self.assertIsNone(young["state"]["stale_reason"])
        old_tick = _snap(positions=[_position(tick_at=NOW - timedelta(seconds=13))])
        self.assertEqual(old_tick["state"]["stale_reason"], "quotes")
        down = _snap(connected=False)
        self.assertEqual(down["state"]["stale_reason"], "quotes")
        book = _snap(book_at=NOW - timedelta(seconds=61), positions=[])
        self.assertEqual(book["state"]["stale_reason"], "book")
        closed = _snap(market_closed=True)
        self.assertEqual(closed["state"]["stale_reason"], "closed")
        self.assertTrue(closed["state"]["market_closed"])

    def test_snapshot_published_overnight_without_cycle(self):
        at = datetime(2026, 12, 10, 22, 0, tzinfo=NY)
        store = MemoryFlags()
        session = _session(store, at)
        self.assertTrue(publish_panel_state(session, at))
        raw = store.get_flag(FLAG)
        self.assertTrue(raw and raw.startswith("{"))
        body = json.loads(raw)
        self.assertEqual(body["seq"], 1)
        self.assertNotIn("run_cycle", Path("execution/panel_state.py").read_text(encoding="utf-8"))
        source = Path("execution/exness_session.py").read_text(encoding="utf-8")
        self.assertIn("self._publish_panel_state(at)", source)

    def test_snapshot_request_budget(self):
        class Client:
            def __init__(self):
                self.gets = 0

            def get_json(self, path):
                self.gets += 1
                raise AssertionError(path)

        client = Client()
        store = MemoryFlags()
        at = NOW
        session = _session(store, at)
        session.broker._transport = type("T", (), {"_client": client})()
        for step in range(120):
            publish_panel_state(session, at + timedelta(seconds=5 * step))
        self.assertEqual(client.gets, 0)
        self.assertGreaterEqual(session._panel_seq, 120)

    def test_flag_off_does_not_publish(self):
        store = MemoryFlags()
        session = _session(store, NOW)
        session._env = {}
        self.assertFalse(enabled(session._env))
        self.assertFalse(publish_panel_state(session, NOW))
        self.assertIsNone(store.get_flag(FLAG))


class FeedAndPageTests(unittest.TestCase):
    def test_apply_chart_feed_rejects_stale_and_keeps_price_with_pnl(self):
        view = _rows()
        view["positions"]["rows"][0]["current"] = "161.37"
        view["positions"]["rows"][0]["floating"] = "+130.51 USC"
        stale = json.dumps({"symbols": {"USDJPY": {
            "stale": True, "last_update": NOW.isoformat(), "bid": BID_TEXT, "ask": "161.597",
            "position": {"ticket": "723463", "side": "LONG", "floating": "272.70", "mark": "161.583"}}}})
        apply_chart_feed(view, stale, now=NOW, strict=True)
        self.assertEqual(view["positions"]["rows"][0]["current"], "161.37")
        self.assertIn("130.51", view["positions"]["rows"][0]["floating"])
        fresh = json.dumps({"symbols": {"USDJPY": {
            "stale": False, "last_update": NOW.isoformat(), "bid": "161.583", "ask": "161.597",
            "position": {"ticket": "723463", "side": "LONG", "floating": "272.70", "mark": "161.583"}}}})
        apply_chart_feed(view, fresh, now=NOW, strict=True)
        self.assertEqual(view["positions"]["rows"][0]["current"], "161.583")
        self.assertIn("272.70", view["positions"]["rows"][0]["floating"])

    def test_apply_chart_feed_matches_ticket_not_symbol(self):
        view = _rows()
        view["positions"]["rows"].append(dict(view["positions"]["rows"][0], ticket="723464", current="161.000"))
        raw = json.dumps({"symbols": {"USDJPY": {
            "stale": False, "last_update": NOW.isoformat(),
            "positions": [
                {"ticket": "723463", "side": "LONG", "floating": "272.70", "mark": "161.583"},
                {"ticket": "723464", "side": "LONG", "floating": "40.00", "mark": "161.200"},
            ]}}})
        apply_chart_feed(view, raw, now=NOW, strict=True)
        by_ticket = {row["ticket"]: row for row in view["positions"]["rows"]}
        self.assertEqual(by_ticket["723463"]["current"], "161.583")
        self.assertIn("272.70", by_ticket["723463"]["floating"])
        self.assertEqual(by_ticket["723464"]["current"], "161.2")
        self.assertIn("40.00", by_ticket["723464"]["floating"])

    def test_endpoint_auth_405_304_nostore(self):
        snap = _snap()
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "state.db"
            SqliteFlags(path).set_flag(FLAG, json.dumps(snap))
            env = {"AI_FLOOR_DASHBOARD_PASSWORD": PASSWORD, "RENDER": "true",
                   "AI_FLOOR_EXNESS_STATE_DB_PATH": str(path)}
            status, _body, _headers = panel_answer("POST", "/panel/snapshot.json", [], env, now=NOW)
            self.assertEqual(status, 405)
            status, body, _headers = panel_answer("GET", "/panel/snapshot.json", [], env, now=NOW)
            self.assertEqual(status, 401)
            headers = [("cookie", f"aif_remember={issue_remember_token(PASSWORD, NOW.timestamp())}")]
            status, body, extra = panel_answer(
                "GET", "/panel/snapshot.json", headers, env, now=NOW.timestamp())
            self.assertEqual(status, 200)
            text = body.decode("ascii")
            for banned in ("account_id", "99887766", "exnsk", "https://", "http://", "password", PASSWORD):
                self.assertNotIn(banned, text, banned)
            self.assertIn('"seq":18342', text)
            status, empty, extra = panel_answer(
                "GET", "/panel/snapshot.json", headers + [("if-none-match", '"18342"')], env,
                now=NOW.timestamp())
            self.assertEqual(status, 304)
            self.assertEqual(empty, b"")
            self.assertIn((b"etag", b'"18342"'), extra)
            source = Path("ui/liquid/chart_feed.py").read_text(encoding="utf-8")
            panel = source.split('path.split("?", 1)[0] == "/panel/snapshot.json"', 1)[1].split("if not path.startswith", 1)[0]
            self.assertIn(b'no-store'.decode(), panel)
            self.assertNotIn("remember_chart_view", inspect_source(panel_answer))
            self.assertNotIn("set_flag", inspect_source(panel_answer))

    def test_first_render_embeds_same_seq(self):
        snap = _snap()
        view = _rows()
        apply_panel_state(view, json.dumps(snap), NOW)
        html = fragment(view)
        self.assertIn('id="aif-snap"', html)
        embedded = json.loads(html.split('id="aif-snap">', 1)[1].split("</script>", 1)[0])
        self.assertEqual(embedded["seq"], snap["seq"])
        self.assertEqual(embedded["positions"][0]["mark"], snap["positions"][0]["mark"])
        self.assertEqual(embedded["positions"][0]["floating"], snap["positions"][0]["floating"])

    def test_page_never_builds_exness_client(self):
        page = (ROOT / "ui/liquid/page.py").read_text(encoding="utf-8")
        self.assertNotIn("ExnessClient", page)
        self.assertNotIn("ExnessClient", (ROOT / "execution/panel_state.py").read_text(encoding="utf-8"))
        calls = {"n": 0}

        def reader(env, now):
            calls["n"] += 1
            raise AssertionError("the panel must not call Exness")

        env = {"AI_FLOOR_BROKER": "exness", "AI_FLOOR_PANEL_STATE": "1",
               "AI_FLOOR_EXNESS_STATE_DB_PATH": "/nonexistent/exness.db"}
        load(env=env, now=NOW, live_reader=reader)
        self.assertEqual(calls["n"], 0)
        off = {"AI_FLOOR_BROKER": "exness", "AI_FLOOR_EXNESS_STATE_DB_PATH": "/nonexistent/exness.db"}

        def counted(env, now):
            calls["n"] += 1
            return None

        load(env=off, now=NOW, live_reader=counted)
        self.assertEqual(calls["n"], 1)

    def test_every_number_is_bound(self):
        view = _rows()
        html = fragment(apply_panel_state(view, json.dumps(_snap()), NOW))
        for key in ("kpi.equity", "kpi.balance", "kpi.today", "head.fresh", "brakes.state_line",
                    "pos.723463.mark", "pos.723463.floating"):
            self.assertIn(f'data-bind="{key}"', html, key)

    def test_single_interval_for_numbers(self):
        live = (ROOT / "ui/static/liquid/live.js").read_text(encoding="utf-8")
        panel = (ROOT / "ui/static/liquid/panel.js").read_text(encoding="utf-8")
        chart = (ROOT / "ui/static/liquid/chart.js").read_text(encoding="utf-8")
        self.assertEqual(live.count("setInterval"), 1)
        self.assertEqual(panel.count("setInterval"), 0)
        self.assertIn("if (window.__aifUnified)", chart)
        self.assertIn("setInterval(tick, POLL_MS)", chart)
        self.assertLess(chart.index("if (window.__aifUnified)"), chart.index("setInterval(tick, POLL_MS)"))

    def test_live_js_stale_badges_15s_60s(self):
        node = __import__("shutil").which("node") or "/exec-daemon/node"
        import subprocess
        script = r"""
const { aifAgeLabel } = require("./ui/static/liquid/live.js");
function snap(seconds, extra) {
  const at = "2026-12-10T14:44:35Z";
  const server = new Date(Date.parse(at) + seconds * 1000).toISOString();
  return Object.assign({ at: at, server_now: server, state: {} }, extra || {});
}
const young = aifAgeLabel(snap(3));
const amber = aifAgeLabel(snap(20));
const red = aifAgeLabel(snap(90));
if (young.tone !== "" || young.age !== 3) process.exit(2);
if (amber.tone !== "wait" || amber.badge.indexOf("retrasado") < 0) process.exit(3);
if (red.tone !== "bad" || red.badge.indexOf("DATOS VIEJOS") < 0) process.exit(4);
const closed = aifAgeLabel(snap(3, { state: { market_closed: true } }));
if (closed.badge !== "Mercado cerrado") process.exit(5);
"""
        result = subprocess.run([node, "-e", script], cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr or result.stdout)

    def test_live_js_uses_server_now_for_age(self):
        source = (ROOT / "ui/static/liquid/live.js").read_text(encoding="utf-8")
        age = source.split("function aifAgeLabel", 1)[1].split("\n(function", 1)[0]
        self.assertIn("server_now", age)
        self.assertNotIn("Date.now", age)
        self.assertIn("status === 304", source)
        self.assertIn('visibilityState === "hidden"', source)

    def test_chart_js_reads_snapshot_not_chart_json_for_bid_and_position(self):
        source = (ROOT / "ui/static/liquid/chart.js").read_text(encoding="utf-8")
        self.assertIn("window.__aifSnap", source)
        self.assertIn("quoteFromSnapshot", source)
        self.assertIn("next.bid = quote.bid", source)
        self.assertIn("floating: held.floating", source)


class BrakeAndSizingTests(unittest.TestCase):
    def test_withdrawal_250_and_deposit_5000_do_not_move_brakes_or_pnl(self):
        import os
        from execution.exness_brakes import DETECT_ENV
        self.assertEqual((USC_DAILY, USC_DRAWDOWN), (Decimal("200"), Decimal("1000")))
        os.environ[DETECT_ENV] = "1"
        try:
            self._withdrawal_and_deposit()
        finally:
            os.environ.pop(DETECT_ENV, None)

    def _withdrawal_and_deposit(self):
        for _name in ("account-1", "account-2"):
            brakes = ExnessBrakes.from_env(MemoryFlags(), {})
            self.assertEqual(brakes._limits("USC"), (Decimal("200"), Decimal("1000")))
            self.assertTrue(brakes.evaluate(BASE, "USC", NOW).entry_allowed)
            bare = ExnessBrakes.from_env(MemoryFlags(), {})
            bare.evaluate(BASE, "USC", NOW)
            self.assertEqual(bare.evaluate(BASE - Decimal("250"), "USC", NOW).reason, "daily_loss")
            brakes.record_transfer(Decimal("-250"), NOW)
            after_withdrawal = brakes.evaluate(BASE - Decimal("250"), "USC", NOW)
            self.assertTrue(after_withdrawal.entry_allowed)
            self.assertFalse(after_withdrawal.flatten)
            self.assertIsNone(after_withdrawal.reason)
            self.assertEqual(trading_pnl(BASE - Decimal("250"), BASE, Decimal("-250")), Decimal("0"))
            brakes.record_transfer(Decimal("5000"), NOW)
            equity = BASE - Decimal("250") + Decimal("5000")
            after_deposit = brakes.evaluate(equity, "USC", NOW)
            self.assertTrue(after_deposit.entry_allowed)
            self.assertFalse(after_deposit.flatten)
            self.assertEqual(trading_pnl(equity, BASE, Decimal("4750")), Decimal("0"))
            flags = {
                DAY_EQUITY_FLAG: format(BASE, "f"),
                START_FLAG: format(BASE, "f"),
                DAY_TRANSFERS_FLAG: "4750",
                START_TRANSFERS_FLAG: "4750",
            }
            view = build_dashboard(
                env={"AI_FLOOR_BROKER": "exness", "AI_FLOOR_EXNESS_STATE_DB_PATH": "/nonexistent/exness.db"},
                now=NOW, flags=flags,
                snapshot={"as_of": NOW.isoformat(), "account_state": {
                    "balance": format(equity, "f"), "equity": format(equity, "f"), "currency": "USC"}})
            self.assertIn("0.00", view["kpis"]["today"]["text"])
            self.assertIn("0.00", view["kpis"]["total"]["text"])
            self.assertNotIn("5,000.00", view["kpis"]["today"]["text"])
            self.assertNotIn("4,810", view["kpis"]["today"]["text"])
            self.assertNotIn("250.00", view["kpis"]["today"]["text"])

    def test_unified_sizing_flag_off_is_byte_identical(self):
        spec, reason = spec_from_conditions(EUR, "USC")
        self.assertIsNone(reason)
        before, why = capped_lots(
            Decimal("10000"), Decimal("10000"), Decimal("1.10000"), Decimal("1.09700"), spec,
            usd_cap=Decimal("100"), unified=False)
        self.assertEqual((before, why), (Decimal("0.33"), None))
        self.assertEqual(format(before, "f"), "0.33")
        sized, sized_why = size_lots(Decimal("10000"), Decimal("0.01"), Decimal("1.10000"), Decimal("1.09700"), spec,
                                     unified=False)
        self.assertEqual((sized, sized_why), (Decimal("0.33"), None))
        tight = InstrumentSpec(spec.volume_min, spec.volume_step, spec.point_digits, spec.contract_size,
                               spec.profit_rate, Decimal("0.10"))
        unchanged, _why = capped_lots(
            Decimal("10000"), Decimal("10000"), Decimal("1.10000"), Decimal("1.09700"), tight,
            usd_cap=Decimal("100"), unified=False)
        unified, _why = capped_lots(
            Decimal("10000"), Decimal("10000"), Decimal("1.10000"), Decimal("1.09700"), tight,
            usd_cap=Decimal("100"), unified=True)
        self.assertEqual(unchanged, Decimal("0.33"))
        self.assertEqual(unified, Decimal("0.10"))
        self.assertEqual(format(unchanged, "f"), "0.33")
        self.assertNotEqual(format(unchanged, "f"), format(unified, "f"))


class PolishTests(unittest.TestCase):
    def test_sign_decimals_and_real_minus(self):
        from ui.liquid.model import _signed, format_price
        negative, tone = _signed(Decimal("-139.89"), "USC")
        self.assertEqual(tone, "neg")
        self.assertIn("\u2212", negative)
        self.assertNotIn("-", negative.replace("\u2212", ""))
        self.assertIn("139.89", negative)
        positive, tone = _signed(Decimal("272.70"), "USC")
        self.assertTrue(positive.startswith("+"))
        self.assertIn("272.70", positive)
        zero, tone = _signed(Decimal("0"), "USC")
        self.assertEqual(tone, "flat")
        self.assertIn("0.00", zero)
        self.assertEqual(format_price(Decimal("161.2"), "USDJPY"), "161.200")
        self.assertEqual(format_price(Decimal("161.1754"), "USDJPY"), "161.175")
        self.assertEqual(format_price(Decimal("1.301934"), "EURUSD"), "1.30193")
        self.assertIn("30,948.81", _signed(Decimal("30948.81"), "USC")[0])

    def test_pl_colors_meet_aa_and_bright_green_is_not_text(self):
        css = (ROOT / "ui/static/liquid/glass.css").read_text(encoding="utf-8")
        self.assertIn("--lg-pos:#0b7a43", css)
        self.assertIn("--lg-neg:#b4172e", css)
        self.assertNotIn("--lg-pos:#16A34A", css)
        self.assertIn("#16A34A", css)
        self.assertGreaterEqual(_contrast("0b7a43"), 4.5)
        self.assertGreaterEqual(_contrast("b4172e"), 4.5)

    def test_freshness_chip_states_and_desync_over_one_pip(self):
        from ui.liquid.model import age_chip, prices_desynced
        fresh = age_chip({"at": NOW.isoformat()}, NOW)
        aging = age_chip({"at": (NOW - timedelta(seconds=20)).isoformat()}, NOW)
        stale = age_chip({"at": (NOW - timedelta(seconds=90)).isoformat()}, NOW)
        self.assertEqual(fresh["state"], "fresh")
        self.assertEqual(aging["state"], "aging")
        self.assertEqual(stale["state"], "stale")
        self.assertIn("hace 90 s", stale["text"])
        self.assertTrue(fresh["text"].startswith("Actualizado "))
        self.assertRegex(fresh["text"], r"\d{2}:\d{2}:\d{2} ET · hace \d+ s")
        self.assertFalse(prices_desynced("161.175", "161.185", "USDJPY"))
        self.assertTrue(prices_desynced("161.370", "161.585", "USDJPY"))
        self.assertFalse(prices_desynced("1.10000", "1.10010", "EURUSD"))
        self.assertTrue(prices_desynced("1.10000", "1.10011", "EURUSD"))
        view = _rows()
        old = (NOW - timedelta(seconds=90)).isoformat()
        raw = json.dumps({"v": 1, "seq": 2, "at": old, "state": {"stale": True, "stale_reason": "quotes"},
                          "account": {}, "positions": [],
                          "quotes": {"USDJPY": {"bid": "161.585", "ask": "161.597"}}})
        painted = apply_panel_state(view, raw, NOW)
        self.assertEqual(painted["age_chip"]["state"], "stale")
        self.assertTrue(painted["positions"]["rows"][0]["desync"])
        html = fragment(painted)
        self.assertIn('data-state="stale"', html)
        self.assertIn("desincronizado", html)
        self.assertEqual(html.count('class="age"'), 2)
        self.assertNotRegex(html, r'<article class="(?:card|mini)\b[^>]*>\s*<span class="age"')

    def test_header_date_follows_the_snapshot(self):
        view = _rows()
        view["clock"] = "viernes 27 de noviembre de 2026 · 16:00 ET"
        painted = apply_panel_state(view, json.dumps(_snap()), NOW)
        self.assertIn("diciembre", painted["clock"])
        self.assertNotIn("noviembre", painted["clock"])

    def test_shot_equity_is_balance_plus_floating(self):
        from ui.liquid.preview import shot_view
        view = shot_view()
        balance = Decimal(view["shot_balance"])
        equity = Decimal(view["shot_equity"])
        floating = Decimal(view["shot_floating"])
        today = Decimal(view["shot_today"])
        self.assertEqual(equity, balance + floating)
        self.assertEqual(today, equity - Decimal(view["shot_day_base"]))
        self.assertLess(abs(equity - balance - floating), Decimal("0.02"))
        self.assertIn("diciembre", view["clock"])
        self.assertNotIn("noviembre", view["clock"])
        body = json.loads(view["panel_json"])
        account = body["account"]
        self.assertEqual(Decimal(account["equity_live"]), Decimal(account["balance"]) + Decimal(body["positions"][0]["floating"]))
        html = fragment(view)
        self.assertNotIn("desincronizado", html)
        self.assertIn("Actualizado", html)
        stale = shot_view(stale=True)
        self.assertEqual(
            Decimal(stale["shot_equity"]),
            Decimal(stale["shot_balance"]) + Decimal(stale["shot_floating"]))
        stale_html = fragment(stale)
        self.assertIn("desincronizado", stale_html)
        self.assertIn(">Desactualizado<", stale_html)
        self.assertNotIn(">stale<", stale_html)
        self.assertIn('data-state="stale"', stale_html)
        self.assertIn("diciembre", stale["clock"])
        equity = _usc(view["kpis"]["equity"])
        balance = _usc(view["kpis"]["balance"])
        floating = _usc(view["positions"]["rows"][0])
        self.assertLess(abs(equity - balance - floating), Decimal("0.02"))

    def test_brake_bars_show_percent_and_a_status_chip(self):
        html = fragment(_rows())
        self.assertIn("Freno:", html)
        self.assertIn('class="bar"', html)
        self.assertIn("%", html)
        self.assertNotIn("BRAKE_STATE:", html)

    def test_cycle_stats_warn_when_the_sample_is_under_30(self):
        from ui.liquid.preview import example_view
        view = example_view()
        stats = view["history"]["stats"]
        self.assertEqual(stats["sample_warning"], "muestra pequeña")
        self.assertTrue(stats["expectancy_r"].endswith(" R"))
        self.assertIn("%", stats["win_pct"])
        self.assertNotEqual(stats["profit_factor"], "sin datos")
        html = fragment(view, section="Historial")
        self.assertIn("muestra pequeña", html)
        self.assertIn("Expectativa", html)
        self.assertIn('data-n="', html)

    def test_mobile_buttons_are_at_least_44_px_and_danger_confirms(self):
        css = (ROOT / "ui/static/liquid/glass.css").read_text(encoding="utf-8")
        tail = css.split("@media (max-width:414px)")[-1]
        self.assertIn("min-height:44px", tail)
        script = (ROOT / "ui/static/liquid/panel.js").read_text(encoding="utf-8")
        self.assertIn('data-armed', script)
        self.assertIn("Confirmar cierre", script)
        self.assertNotIn("Cerrar ahora", fragment(_rows()))


class NavIconTests(unittest.TestCase):
    def test_nav_renders_five_inline_svg_icons_and_no_emoji(self):
        html = fragment(_rows())
        side = html.split('<nav aria-label="Secciones">', 1)[1].split("</nav>", 1)[0]
        tabs = html.split('<nav class="tabs"', 1)[1].split("</nav>", 1)[0]
        self.assertEqual(side.count("<svg"), 5)
        self.assertEqual(tabs.count("<svg"), 5)
        self.assertEqual(side.count('stroke="currentColor"'), 5)
        self.assertEqual(side.count('stroke-width="2"'), 5)
        self.assertNotIn("⚙", side + tabs)
        self.assertNotIn("⌂", side + tabs)
        self.assertNotIn("▤", side + tabs)
        emoji = __import__("re").compile("[\U0001F300-\U0001FAFF\u2600-\u27BF\uFE0F]")
        self.assertIsNone(emoji.search(side + tabs))
        self.assertIn("Lucide", (ROOT / "ui/liquid/render.py").read_text(encoding="utf-8"))


def _contrast(hex_color, background="ffffff"):
    def channel(value):
        value = value / 255
        if value <= 0.04045:
            return value / 12.92
        return ((value + 0.055) / 1.055) ** 2.4

    def luminance(text):
        red, green, blue = int(text[0:2], 16), int(text[2:4], 16), int(text[4:6], 16)
        return 0.2126 * channel(red) + 0.7152 * channel(green) + 0.0722 * channel(blue)

    light, dark = luminance(hex_color), luminance(background)
    lighter, darker = max(light, dark), min(light, dark)
    return (lighter + 0.05) / (darker + 0.05)


def inspect_source(fn):
    import inspect
    return inspect.getsource(fn)


class ReviewFixesTests(unittest.TestCase):
    def test_flag_off_chart_feed_matches_main(self):
        """No ticket and a stale mark still rewrite the floating P/L. The cycle price stays."""
        floating = "272.68"
        for name, payload in {
            "fresh-ticket": {"stale": False, "last_update": NOW.isoformat(), "ticket": "723463"},
            "fresh-no-ticket": {"stale": False, "last_update": NOW.isoformat()},
            "stale": {"stale": True, "last_update": NOW.isoformat(), "ticket": "723463"},
            "old": {"stale": False, "last_update": (NOW - timedelta(minutes=14)).isoformat(), "ticket": "723463"},
        }.items():
            view = _rows()
            position = {"side": "LONG", "floating": floating, "mark": "161.583"}
            if "ticket" in payload:
                position["ticket"] = payload.pop("ticket")
            raw = json.dumps({"symbols": {"USDJPY": {**payload, "bid": "161.583", "position": position}}})
            apply_chart_feed(view, raw, now=NOW)
            row = view["positions"]["rows"][0]
            self.assertEqual(row["current"], "161.37", name)
            self.assertIn("272.68", row["floating"], name)
            self.assertIn("272.68", view["positions"]["floating"], name)

    def test_stale_book_does_not_apply_the_equity_delta(self):
        fresh = _snap()
        self.assertEqual(fresh["account"]["equity_basis"], "book+delta")
        stale = _snap(book_at=NOW - timedelta(minutes=14))
        self.assertEqual(stale["state"]["stale_reason"], "book")
        self.assertEqual(stale["account"]["equity_basis"], "book")
        self.assertEqual(stale["account"]["equity_live"], format(Decimal("31106.04"), "f"))
        missing = _snap(book_at=None)
        self.assertIsNone(missing["sources"]["book_at"])
        self.assertEqual(missing["account"]["equity_basis"], "book")

    def test_quotes_include_a_symbol_with_no_position(self):
        snap = _snap(market_quotes=[{
            "symbol": "EURUSD", "bid": Decimal("1.10000"), "ask": Decimal("1.10012"), "tick_at": NOW}])
        self.assertIn("USDJPY", snap["quotes"])
        self.assertEqual(snap["quotes"]["EURUSD"]["bid"], "1.10000")

    def test_quote_fresh_window_is_longer_than_the_poll(self):
        from execution.panel_state import QUOTE_FRESH_SECONDS
        self.assertGreater(QUOTE_FRESH_SECONDS, 5)
        self.assertEqual(QUOTE_FRESH_SECONDS, 12)

    def test_unreadable_transfers_still_flatten(self):
        import os
        from execution.exness_brakes import DETECT_ENV
        os.environ[DETECT_ENV] = "1"
        try:
            brakes = ExnessBrakes.from_env(MemoryFlags(), {})
            brakes.evaluate(BASE, "USC", NOW)
            brakes._store.set_flag(DAY_TRANSFERS_FLAG, "???")
            brakes._store.set_flag(START_TRANSFERS_FLAG, "???")
            lost = brakes.evaluate(BASE - Decimal("250"), "USC", NOW)
            self.assertEqual(lost.reason, "daily_loss")
            self.assertTrue(lost.flatten)
            self.assertFalse(lost.entry_allowed)

            class Boom(MemoryFlags):
                def get_flag(self, key):
                    if key in (DAY_TRANSFERS_FLAG, START_TRANSFERS_FLAG):
                        raise OSError("unreadable")
                    return super().get_flag(key)

            broken = ExnessBrakes.from_env(Boom(), {})
            broken.evaluate(BASE, "USC", NOW)
            lost = broken.evaluate(BASE - Decimal("250"), "USC", NOW)
            self.assertEqual(lost.reason, "daily_loss")
            self.assertTrue(lost.flatten)
        finally:
            os.environ.pop(DETECT_ENV, None)

    def test_transfer_detected_from_balance_minus_closed_deals(self):
        import os
        from execution.exness_brakes import DETECT_ENV, DealSource
        os.environ[DETECT_ENV] = "1"
        try:
            brakes = ExnessBrakes.from_env(MemoryFlags(), {})
            brakes.evaluate(BASE, "USC", NOW)
            start = NOW - timedelta(minutes=5)
            self.assertIsNone(brakes.note_balance(BASE, DealSource([], start, live=True), start))
            deals = [{
                "event_time": (start + timedelta(minutes=1)).isoformat(),
                "profit": "100", "swap": "-1.50", "commission": {"amount": "-0.40"},
            }, {
                "event_time": (start - timedelta(minutes=1)).isoformat(),
                "profit": "999",
            }]
            unexplained = brakes.note_balance(
                BASE + Decimal("598.10"), DealSource(deals, NOW, live=True), NOW)
            self.assertIsNone(unexplained)
            self.assertEqual(brakes._net_transfers(DAY_TRANSFERS_FLAG), Decimal(0))
            cash = ExnessBrakes.from_env(MemoryFlags(), {})
            cash.evaluate(BASE, "USC", NOW)
            cash.note_balance(BASE, DealSource([], start, live=True), start)
            deposit = {"type": "deposit", "profit": "500", "position_id": None,
                       "event_time": (start + timedelta(minutes=1)).isoformat()}
            with self.assertLogs("ai_floor.exness", level="INFO") as logs:
                residual = cash.note_balance(
                    BASE + Decimal("598.10"), DealSource([deposit, deals[0]], NOW, live=True), NOW)
            self.assertEqual(residual, Decimal("500"))
            self.assertTrue(any("TRANSFER_DETECTED" in line for line in logs.output))
            self.assertEqual(cash._net_transfers(DAY_TRANSFERS_FLAG), Decimal("500"))
            again = cash.note_balance(
                BASE + Decimal("598.10"), DealSource([deposit, deals[0]], NOW, live=True), NOW)
            self.assertIsNone(again)
            self.assertEqual(cash._net_transfers(DAY_TRANSFERS_FLAG), Decimal("500"))
            dust = ExnessBrakes.from_env(MemoryFlags(), {})
            dust.evaluate(BASE, "USC", NOW)
            dust.note_balance(BASE, DealSource([], start, live=True), start)
            self.assertIsNone(dust.note_balance(
                BASE + Decimal("0.99"), DealSource([], NOW, live=True), NOW))
            self.assertEqual(dust._net_transfers(DAY_TRANSFERS_FLAG), Decimal(0))
        finally:
            os.environ.pop(DETECT_ENV, None)

    def test_record_transfer_same_id_is_once(self):
        brakes = ExnessBrakes.from_env(MemoryFlags(), {})
        brakes.evaluate(BASE, "USC", NOW)
        self.assertTrue(brakes.record_transfer(Decimal("-250"), NOW, transfer_id="abc"))
        self.assertFalse(brakes.record_transfer(Decimal("-250"), NOW, transfer_id="abc"))
        self.assertEqual(brakes._net_transfers(DAY_TRANSFERS_FLAG), Decimal("-250"))

    def test_empty_snapshot_does_not_read_cuenta_1(self):
        import ui.liquid.snapshot as snapmod
        original = snapmod.latest

        def boom(_env):
            raise AssertionError("cuenta 2 must not read cuenta 1")

        snapmod.latest = boom
        try:
            view = load(env={"AI_FLOOR_BROKER": "exness"}, now=NOW, snapshot={}, live_reader=None)
            flagged = load(env={"AI_FLOOR_BROKER": "exness", "AI_FLOOR_PANEL_STATE": "1"},
                           now=NOW, snapshot={}, live_reader=None)
        finally:
            snapmod.latest = original
        self.assertIn(view["positions"]["state"], ("empty", "sin datos"))
        self.assertIn(flagged["positions"]["state"], ("empty", "sin datos"))

    def test_cuenta2_snapshot_does_not_return_cuenta_1(self):
        snap = _snap()
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "state.db"
            SqliteFlags(path).set_flag(FLAG, json.dumps(snap))
            env = {"AI_FLOOR_DASHBOARD_PASSWORD": PASSWORD, "RENDER": "true",
                   "AI_FLOOR_EXNESS_STATE_DB_PATH": str(path)}
            headers = [("cookie", f"aif_remember={issue_remember_token(PASSWORD, NOW.timestamp())}")]
            status, body, _headers = panel_answer(
                "GET", "/panel/snapshot.json", headers, env, now=NOW.timestamp(), query="cuenta=cuenta2")
        self.assertEqual(status, 404)
        self.assertEqual(json.loads(body)["error"], "cuenta2_sin_estado")

    def test_cuenta2_off_does_not_fall_through_to_cuenta_1(self):
        import sys
        import types
        snap = _snap()
        module = types.ModuleType("execution.account_env")
        module.account2_enabled = lambda env=None: False
        module.account2_state_path = lambda env=None: "/tmp/cuenta2.db"
        sys.modules["execution.account_env"] = module
        try:
            with tempfile.TemporaryDirectory() as folder:
                path = Path(folder) / "state.db"
                SqliteFlags(path).set_flag(FLAG, json.dumps(snap))
                env = {"AI_FLOOR_DASHBOARD_PASSWORD": PASSWORD, "RENDER": "true",
                       "AI_FLOOR_EXNESS_STATE_DB_PATH": str(path), "AI_FLOOR_ACCOUNT_2_ENABLED": "0"}
                headers = [("cookie", f"aif_remember={issue_remember_token(PASSWORD, NOW.timestamp())}")]
                status, body, _headers = panel_answer(
                    "GET", "/panel/snapshot.json", headers, env, now=NOW.timestamp(), query="cuenta=cuenta2")
        finally:
            sys.modules.pop("execution.account_env", None)
        self.assertEqual(status, 404)
        self.assertEqual(json.loads(body)["error"], "cuenta2_sin_estado")

    def test_twenty_second_loop_stays_off_when_the_snapshot_flag_is_on(self):
        from ui.liquid.page import start_numbers_loop
        page = (ROOT / "ui/liquid/accounts_panel.py").read_text(encoding="utf-8")
        self.assertIn("start_numbers_loop", page)
        self.assertNotIn('run_every="20s"', page)
        import os
        called = []

        class St:
            def fragment(self, **kwargs):
                called.append(kwargs.get("run_every"))
                return lambda fn: fn

        os.environ["AI_FLOOR_PANEL_STATE"] = "1"
        try:
            self.assertFalse(start_numbers_loop(St(), lambda: called.append("tick")))
        finally:
            os.environ.pop("AI_FLOOR_PANEL_STATE", None)
        self.assertEqual(called, [])

    def test_chart_matches_position_by_ticket(self):
        node = __import__("shutil").which("node") or "/exec-daemon/node"
        import subprocess
        script = r"""
const { aifPositionForSymbol } = require("./ui/static/liquid/chart.js");
const rows = [
  { ticket: "1", symbol: "USDJPY", mark: "161.100" },
  { ticket: "2", symbol: "USDJPY", mark: "161.900" },
  { ticket: "3", symbol: "EURUSD", mark: "1.10000" }
];
const hit = aifPositionForSymbol(rows, "USDJPY", "2");
if (!hit || hit.mark !== "161.900") process.exit(2);
if (aifPositionForSymbol(rows, "USDJPY", "") !== null) process.exit(3);
const only = aifPositionForSymbol(rows, "EURUSD", "");
if (!only || only.ticket !== "3") process.exit(4);
"""
        result = subprocess.run([node, "-e", script], cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr or result.stdout)

    def test_live_rows_tone_and_304_clock(self):
        node = __import__("shutil").which("node") or "/exec-daemon/node"
        import subprocess
        source = (ROOT / "ui/static/liquid/live.js").read_text(encoding="utf-8")
        handler = source.split("status === 304", 1)[1].split("penalty = 0", 1)[0]
        self.assertIn("Date.now", handler)
        self.assertIn("aifAgedSnapshot", handler)
        self.assertIn("?cuenta=", source)
        self.assertIn("aifBlankRow", source)
        self.assertIn("writeTone(selector, show[key])", source)
        script = r"""
const { aifTone, aifSyncPlan, aifAgedSnapshot, aifAgeLabel } = require("./ui/static/liquid/live.js");
if (aifTone("+1.00 USC") !== "pos") process.exit(2);
if (aifTone("\u22121.00 USC") !== "neg") process.exit(3);
if (aifTone("0.00 USC") !== "flat") process.exit(4);
const plan = aifSyncPlan(["1", "2"], ["2", "3"]);
if (plan.remove.join() !== "1" || plan.add.join() !== "3") process.exit(5);
const at = "2026-12-10T14:44:35Z";
const snap = { at: at, server_now: at, state: {} };
const aged = aifAgedSnapshot(snap, Date.parse(at) + 20000, Date.parse(at));
if (aifAgeLabel(aged).age !== 20) process.exit(6);
"""
        result = subprocess.run([node, "-e", script], cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr or result.stdout)

    def test_mobile_blank_row_is_an_article_in_the_browser(self):
        import shutil
        import subprocess
        chrome = None
        for name in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser"):
            chrome = shutil.which(name)
            if chrome:
                break
        if chrome is None:
            for path in ("/usr/bin/google-chrome", "/usr/local/bin/google-chrome",
                         "/usr/bin/chromium", "/usr/bin/chromium-browser"):
                if Path(path).is_file():
                    chrome = path
                    break
        if not chrome:
            self.skipTest("headless Chrome is not on this runner")
        page = Path("/tmp/mini-row.html")
        live = (ROOT / "ui/static/liquid/live.js").resolve().as_uri()
        page.write_text(
            "<!DOCTYPE html><html><body>"
            "<div data-live-slot=\"book\"><div class=\"row-cards\" id=\"cards\"></div></div>"
            "<script>window.__aifNoPoll=true;</script>"
            f"<script src=\"{live}\"></script><script>"
            "var snap={positions:[{ticket:'723463',symbol:'USDJPY',side:'LONG',lots:'1.08',"
            "entry:'161.175',sl:'160.800',tp:'162.300'}],"
            "display:{positions:{'723463':{mark:'161.583',floating:'+272.70 USC'}}}};"
            "document.getElementById('cards').appendChild("
            "aifBlankRow('723463', snap, document.getElementById('cards')));"
            "</script></body></html>",
            encoding="utf-8")
        import os
        import select
        import signal
        import time
        proc = subprocess.Popen(
            [chrome, "--headless=new", "--disable-gpu", "--no-sandbox", "--disable-dev-shm-usage",
             "--virtual-time-budget=2000", "--dump-dom", page.resolve().as_uri()],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True)
        buf = b""
        err = b""
        deadline = time.monotonic() + 40
        while time.monotonic() < deadline and b'class="mini"' not in buf:
            ready, _, _ = select.select([proc.stdout, proc.stderr], [], [], 0.5)
            for stream in ready:
                chunk = stream.read1(65536)
                if not chunk:
                    continue
                if stream is proc.stdout:
                    buf += chunk
                else:
                    err += chunk
            if proc.poll() is not None:
                break
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        proc.wait(timeout=5)
        proc.stdout.close()
        proc.stderr.close()
        dom = buf.decode("utf-8", "replace")
        self.assertIn('class="mini"', dom, err.decode("utf-8", "replace")[-400:])
        self.assertIn('data-ticket="723463"', dom)
        self.assertNotIn("<tr", dom.split("<article", 1)[0])

    def test_detection_stays_off_without_its_own_flag(self):
        store = MemoryFlags()
        session = _session(store, NOW)
        session._env = {}
        session._chart_book.balance = type("Money", (), {
            "balance": Decimal("30948.81"), "equity": Decimal("30948.81"), "currency": "USC"})()
        brakes = session.broker._brakes
        brakes.evaluate(BASE, "USC", NOW)
        publish_panel_state(session, NOW)
        self.assertIsNone(store.get_flag(FLAG))
        session._chart_book.balance.balance = BASE + Decimal("250")
        publish_panel_state(session, NOW + timedelta(minutes=5))
        from execution.exness_brakes import BALANCE_MARK_FLAG
        self.assertIsNone(store.get_flag(DAY_TRANSFERS_FLAG))
        self.assertIsNone(store.get_flag(BALANCE_MARK_FLAG))
        self.assertIsNone(store.get_flag(FLAG))


def _session(store, at):
    quotes = type("Q", (), {"connected": True, "quote": lambda self, symbol: None})()
    book = type("B", (), {"positions": (), "balance": None, "quotes": quotes, "specs": {}})()
    brakes = ExnessBrakes(store)
    broker = type("Broker", (), {"_brakes": brakes, "_transport": None})()
    session = type("S", (), {})()
    session._env = {"AI_FLOOR_PANEL_STATE": "1"}
    session._panel_seq = 0
    session._chart_book = book
    session._desk_refresh_at = at
    session._cycle_at = None
    session.broker = broker
    return session


def _rows():
    return build_dashboard(
        env={"AI_FLOOR_BROKER": "exness", "AI_FLOOR_EXNESS_STATE_DB_PATH": "/nonexistent/exness.db"},
        now=NOW,
        flags={DAY_EQUITY_FLAG: "30948.81", START_FLAG: "30948.81"},
        snapshot={
            "as_of": NOW.isoformat(),
            "account_state": {"balance": "31106.04", "equity": "31106.04", "currency": "USC"},
            "positions": [{
                "position_id": "723463", "instrument": "USDJPY", "side": "LONG", "volume": "1.08",
                "open_price": "161.175", "current_price": "161.37", "profit": "130.51",
            }],
            "orders": [],
        })


BID_TEXT = "161.583"


def _usc(item):
    text = item.get("main") or item.get("floating") or ""
    text = str(text).split(" · ")[0].replace(",", "").replace(" USC", "")
    text = text.replace("+", "").replace("\u2212", "-").replace("−", "-")
    return Decimal(text)


if __name__ == "__main__":
    unittest.main()
