"""Live history reconciliation. Independent of the backfill cache."""
from datetime import datetime, timezone
from decimal import Decimal
import unittest
from pathlib import Path

from execution.combo_history import DEAL_PAGE_CAP
from execution.exness_brakes import ExnessBrakes, MemoryFlags
from execution.exness_broker import ExnessBroker
from execution.exness_session import ExnessSession
from execution.exness_transport import FakeExnessTransport
from execution.live_history import (
    LIVE_DEALS_FLAG, ORIGIN, confirmed_transfers, group_deals, refresh_live_history,
    reset_live_history_cache,
)
from test_combo_history import FakeBroker, FakeHistoryClient
from ui.liquid.model import build_dashboard
from ui.liquid.render import fragment


NOW = datetime(2026, 12, 10, 21, 0, tzinfo=timezone.utc)
# 11:39:32 ET on 10 Dec 2026 is 16:39:32 UTC (EST, UTC−5).
ENTRY_AT = "2026-12-10T09:10:00-05:00"
EXIT_AT = "2026-12-10T11:39:32-05:00"
START = Decimal("10000")
CLOSED = Decimal("123.84")
FLOATING = Decimal("10")
TRANSFER = Decimal("50")
BALANCE = START + CLOSED + TRANSFER
EQUITY = BALANCE + FLOATING
ON = {"AI_FLOOR_BROKER": "exness", "AI_FLOOR_LIVE_HISTORY": "1"}
LAUNCH = "2026-12-01T00:00:00+00:00"


def _arm(broker):
    broker._env = ON
    return broker


def _api_deal(deal_id, kind, when, ticket=None, **fields):
    node = {"id": deal_id, "type": kind, "create_time": when}
    if ticket is not None:
        node["position_id"] = ticket
    node.update(fields)
    return {"deal": node, "event_time": when}


def gbp_deals():
    """Dec 10 GBPUSD buy 0.96, position 730507, plus a confirmed transfer and a cash-like row."""
    return [
        _api_deal("1435103", "open", ENTRY_AT, "730507", instrument="GBPUSD", direction="buy",
                  volume="0.96", price="1.2933", profit={"amount": "0", "currency": "USC"}),
        _api_deal("1437013", "close", EXIT_AT, "730507", instrument="GBPUSD", direction="sell",
                  volume="0.96", price="1.29459", profit={"amount": "123.84", "currency": "USC"}),
        _api_deal("1500001", "balance", "2026-12-10T08:00:00-05:00",
                  profit={"amount": "50", "currency": "USC"}),
    ]


def _snapshot():
    return {
        "account_state": {"balance": format(BALANCE, "f"), "equity": format(EQUITY, "f"), "currency": "USC"},
        "positions": [],
        "orders": [],
    }


def _flags(store, extra=None):
    flags = {
        "exness_closed_deals": "[]",
        "exness_brake_start": format(START, "f"),
        "exness_launch_start": LAUNCH,
    }
    published = store.get_flag("exness_live_deals")
    if published:
        flags["exness_live_deals"] = published
    if extra:
        flags.update(extra)
    return flags


class LiveHistoryTests(unittest.TestCase):
    def setUp(self):
        reset_live_history_cache()

    def tearDown(self):
        reset_live_history_cache()

    def test_manual_close_appears_in_history_and_month_pnl(self):
        client = FakeHistoryClient(gbp_deals())
        client.account_id = "10001"
        broker = _arm(FakeBroker(client=client, clock=lambda: NOW))
        broker.flag_store.set_flag("exness_closed_deals", "[]")
        # Backfill is not called. pending == 0 would have stopped it; this read does not.
        with self.assertLogs("ai_floor.session_combo", level="INFO") as logs:
            result = refresh_live_history(broker, now=NOW, force=True)
        text = "\n".join(logs.output)
        self.assertTrue(result["fetched"])
        self.assertNotIn("10001", text)
        self.assertTrue(any(path.split("?", 1)[0].endswith("/deals") for path in client.paths))
        self.assertEqual(broker.flag_store.get_flag("exness_closed_deals"), "[]")
        self.assertIsNotNone(broker.flag_store.get_flag("exness_live_deals"))
        view = build_dashboard(env=ON, now=NOW, flags=_flags(broker.flag_store), snapshot=_snapshot())
        rows = [row for row in view["history"]["rows"] if row["ticket"] == "730507"]
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(row["origin"], ORIGIN)
        self.assertEqual(row["reason"], ORIGIN)
        self.assertEqual(row["symbol"], "GBPUSD")
        self.assertEqual(row["side"], "Compra")
        self.assertEqual(row["lots"], "0.96")
        self.assertEqual(row["entry"], "1.2933")
        self.assertEqual(row["exit_price"], "1.29459")
        self.assertIn("+123.84 USC", row["pnl"])
        day = next(item for item in view["journal"]["rows"] if "730507" in item["tickets"])
        self.assertEqual(day["date"], "2026-12-10")
        self.assertEqual(day["origin"], ORIGIN)
        self.assertIn("+123.84 USC", day["pnl"])
        month = next(item for item in view["months"]["rows"] if item["month"] == "2026-12")
        self.assertEqual(month["origin"], ORIGIN)
        self.assertIn("+123.84 USC", month["pnl"])
        self.assertEqual(month["tickets"].count("730507"), 1)
        check = view["reconcile"]
        closed, floating, transfers, delta = (Decimal(check["closed_pnl"]), Decimal(check["floating"]),
                                               Decimal(check["transfers"]), Decimal(check["delta"]))
        self.assertEqual(closed + floating + transfers, delta)
        self.assertEqual((closed, floating, transfers, delta, check["ok"]),
                         (CLOSED, FLOATING, TRANSFER, EQUITY - START, True))
        html = fragment(view, section="Historial")
        self.assertIn(ORIGIN, html)
        self.assertIn("GBPUSD", html)
        self.assertIn("+123.84 USC", html)
        self.assertIn("<h2>Diario</h2>", html)
        self.assertIn("<h2>P/L mensual</h2>", html)
        # Already recorded on a combo flag: the live row is not added again.
        import json
        recorded = json.dumps({
            "status": "done", "exited": True, "symbol": "GBPUSD", "side": "LONG",
            "position_id": "730507", "volume": "0.96", "entry": "1.2933", "exit_price": "1.29459",
            "pnl": "123.84", "exit_reason": "fix_30m", "opened_at": "2026-12-10T14:10:00+00:00",
            "exit_at": "2026-12-10T16:39:32+00:00",
        })
        again = build_dashboard(env=ON, now=NOW,
                                 flags=_flags(broker.flag_store, {"combo_fix_2026-12-10": recorded}),
                                 snapshot=_snapshot())
        tickets = [item["ticket"] for item in again["history"]["rows"]]
        self.assertEqual(tickets.count("730507"), 1)
        self.assertEqual(again["months"]["rows"][0]["tickets"].count("730507"), 1)
        self.assertIn("+123.84 USC", again["months"]["rows"][0]["pnl"])
        self.assertNotIn("247.68", again["months"]["rows"][0]["pnl"])
        again_check = again["reconcile"]
        self.assertEqual(Decimal(again_check["closed_pnl"]) + Decimal(again_check["floating"])
                         + Decimal(again_check["transfers"]), Decimal(again_check["delta"]))

    def test_api_failure_leaves_the_panel_up(self):
        client = FakeHistoryClient(error=RuntimeError("cache_unread"))
        client.account_id = "10001"
        broker = _arm(FakeBroker(client=client, clock=lambda: NOW))
        with self.assertLogs("ai_floor.session_combo", level="WARNING") as logs:
            result = refresh_live_history(broker, now=NOW, force=True)
        self.assertFalse(result["fetched"])
        self.assertIsNone(result["deals"])
        self.assertEqual(result["error"], "RuntimeError")
        text = "\n".join(logs.output)
        self.assertIn("event=LIVE_HISTORY status=failed", text)
        self.assertIn("error_type=RuntimeError", text)
        self.assertNotIn("10001", text)
        self.assertIsNone(broker.flag_store.get_flag("exness_live_deals"))
        view = build_dashboard(env={"AI_FLOOR_BROKER": "exness"}, now=NOW,
                                flags={"exness_closed_deals": "[]", "exness_brake_start": "10000"},
                                snapshot=_snapshot())
        self.assertNotIn("730507", [row["ticket"] for row in view["history"]["rows"]])
        self.assertIsNone(view["reconcile"]["ok"])
        fake = FakeExnessTransport(clock=lambda: NOW)
        fake._client = client
        env = dict(ON)
        session_broker = ExnessBroker(fake, env=env, brakes=ExnessBrakes.from_env(fake, env), clock=lambda: NOW)
        session = ExnessSession(session_broker, env=env, clock=lambda: NOW)
        session._history_backfill_done = True
        reset_live_history_cache()
        session._reconcile_live_history()
        self.assertIsInstance(session.manage(NOW), dict)

    def test_live_read_runs_when_backfill_is_skipped(self):
        client = FakeHistoryClient(gbp_deals())
        client.account_id = "10001"
        fake = FakeExnessTransport(clock=lambda: NOW)
        fake._client = client
        env = dict(ON)
        broker = ExnessBroker(fake, env=env, brakes=ExnessBrakes.from_env(fake, env), clock=lambda: NOW)
        session = ExnessSession(broker, env=env, clock=lambda: NOW)
        self.assertIsNone(session._combo)
        self.assertTrue(any(path.split("?", 1)[0].endswith("/deals") for path in client.paths))
        self.assertIsNone(fake.get_flag("exness_closed_deals"))
        client.paths.clear()
        session._history_backfill_done = True
        reset_live_history_cache()
        session._reconcile_live_history()
        self.assertTrue(any(path.split("?", 1)[0].endswith("/deals") for path in client.paths))

    def test_deals_without_position_id_do_not_break_grouping(self):
        deals = [
            {"type": "close", "price": "1.10000", "profit": {"amount": "3"}},
            {"type": "open", "position_id": None, "instrument": "EURUSD"},
            {"type": "balance", "profit": {"amount": "50", "currency": "USC"}},
            {"position_id": "", "type": "transfer", "profit": {"amount": "0"}},
            None,
            "not-a-deal",
        ]
        grouped, cash, other = group_deals(deals)
        self.assertEqual(grouped, {})
        self.assertEqual(len(cash), 2)
        self.assertGreaterEqual(len(other), 2)
        self.assertEqual(confirmed_transfers(deals), TRANSFER)
        client = FakeHistoryClient(deals[:2] + [None, "not-a-deal"] + gbp_deals())
        client.account_id = "10001"
        broker = _arm(FakeBroker(client=client, clock=lambda: NOW))
        result = refresh_live_history(broker, now=NOW, force=True)
        self.assertTrue(result["fetched"])
        view = build_dashboard(env=ON, now=NOW, flags=_flags(broker.flag_store),
                                snapshot=_snapshot(), live_deals=result["deals"])
        self.assertEqual([row["ticket"] for row in view["history"]["rows"]].count("730507"), 1)
        self.assertTrue(view["reconcile"]["ok"])

    def test_a_second_refresh_inside_the_ttl_does_not_get_again(self):
        client = FakeHistoryClient(gbp_deals())
        client.account_id = "10001"
        broker = _arm(FakeBroker(client=client, clock=lambda: NOW))
        first = refresh_live_history(broker, now=NOW, mono=10, force=True)
        second = refresh_live_history(broker, now=NOW, mono=20)
        self.assertTrue(first["fetched"])
        self.assertTrue(second["cached"])
        self.assertEqual(len(client.paths), 1)

    def test_malformed_payload_keeps_the_last_good_snapshot(self):
        class Pages:
            def __init__(self):
                self.account_id = "10001"
                self.paths = []
                self.payload = {"items": gbp_deals(), "has_more": False}
                self._deals_history_limits = (365, 365)

            def get_json(self, path):
                self.paths.append(path)
                return self.payload

        client = Pages()
        broker = _arm(FakeBroker(client=client, clock=lambda: NOW))
        self.assertTrue(refresh_live_history(broker, now=NOW, force=True)["complete"])
        good = broker.flag_store.get_flag(LIVE_DEALS_FLAG)
        self.assertIn("730507", good)
        for bad in ({}, {"items": "x"}, None, {"items": {"no": "list"}}):
            client.payload = bad
            with self.assertLogs("ai_floor.session_combo", level="WARNING") as logs:
                result = refresh_live_history(broker, now=NOW, force=True)
            text = "\n".join(logs.output)
            self.assertFalse(result["complete"])
            self.assertFalse(result["wrote"])
            self.assertEqual(broker.flag_store.get_flag(LIVE_DEALS_FLAG), good)
            self.assertIn("reason=malformed", text)
            self.assertNotIn("10001", text)

    def test_flag_off_is_idle_and_identical_refreshes_write_once(self):
        client = FakeHistoryClient(gbp_deals())
        client.account_id = "10001"
        quiet = FakeBroker(client=client, clock=lambda: NOW)
        refresh_live_history(quiet, now=NOW, force=True)
        self.assertEqual(client.paths, [])
        self.assertIsNone(quiet.flag_store.get_flag(LIVE_DEALS_FLAG))
        armed = _arm(FakeBroker(client=client, clock=lambda: NOW))
        refresh_live_history(armed, now=NOW, force=True)
        raw = armed.flag_store.get_flag(LIVE_DEALS_FLAG)
        off = {"AI_FLOOR_BROKER": "exness"}
        base = {"exness_closed_deals": "[]", "exness_brake_start": format(START, "f")}
        plain = build_dashboard(env=off, now=NOW, flags=dict(base), snapshot=_snapshot())
        dirty = build_dashboard(env=off, now=NOW, flags={**base, LIVE_DEALS_FLAG: raw}, snapshot=_snapshot())
        self.assertEqual(fragment(plain, section="Historial"), fragment(dirty, section="Historial"))
        self.assertNotIn("<h2>Diario</h2>", fragment(plain, section="Historial"))
        self.assertNotIn("<h2>P/L mensual</h2>", fragment(plain, section="Historial"))
        self.assertNotIn("730507", [row["ticket"] for row in dirty["history"]["rows"]])
        fake = FakeExnessTransport(clock=lambda: NOW)
        fake._client = client
        env = {"AI_FLOOR_BROKER": "exness"}
        session_broker = ExnessBroker(fake, env=env, brakes=ExnessBrakes.from_env(fake, env), clock=lambda: NOW)
        before = len(client.paths)
        ExnessSession(session_broker, env=env, clock=lambda: NOW)
        self.assertEqual(len(client.paths), before)
        self.assertIsNone(fake.get_flag(LIVE_DEALS_FLAG))

        class CountStore(MemoryFlags):
            def __init__(self):
                super().__init__()
                self.live_writes = 0

            def set_flag(self, key, value):
                if key == LIVE_DEALS_FLAG:
                    self.live_writes += 1
                super().set_flag(key, value)

        store = CountStore()
        writer = _arm(FakeBroker(store=store, client=client, clock=lambda: NOW))
        client.paths.clear()
        for _ in range(3):
            refresh_live_history(writer, now=NOW, force=True)
        self.assertEqual(store.live_writes, 1)
        self.assertEqual(len(client.paths), 3)

    def test_an_open_ticket_with_a_partial_close_is_not_a_closed_trade(self):
        partial = [
            _api_deal("1", "open", ENTRY_AT, "900001", instrument="EURUSD", direction="buy",
                      volume="1.00", price="1.10000", profit={"amount": "0", "currency": "USC"}),
            _api_deal("2", "close", EXIT_AT, "900001", instrument="EURUSD", direction="sell",
                      volume="0.40", price="1.10100", profit={"amount": "40", "currency": "USC"}),
        ]
        client = FakeHistoryClient(partial + gbp_deals())
        client.account_id = "10001"
        broker = _arm(FakeBroker(client=client, clock=lambda: NOW))
        refresh_live_history(broker, now=NOW, force=True)
        snap = _snapshot()
        snap["positions"] = [{
            "position_id": "900001", "instrument": "EURUSD", "side": "LONG",
            "volume": "0.60", "open_price": "1.10000", "profit": "10",
        }]
        view = build_dashboard(env=ON, now=NOW, flags=_flags(broker.flag_store), snapshot=snap)
        tickets = [row["ticket"] for row in view["history"]["rows"]]
        self.assertNotIn("900001", tickets)
        self.assertIn("730507", tickets)
        self.assertNotIn("900001", [ticket for day in view["journal"]["rows"] for ticket in day["tickets"]])
        self.assertNotIn("900001", [ticket for month in view["months"]["rows"] for ticket in month["tickets"]])

    def test_balance_check_ignores_prior_trades_counts_fees_and_tolerates_cents(self):
        prior = _api_deal("9", "close", "2026-11-01T15:00:00+00:00", "111", instrument="EURUSD",
                          direction="sell", volume="0.10", price="1.10000",
                          profit={"amount": "500", "currency": "USC"})
        client = FakeHistoryClient([prior] + gbp_deals())
        client.account_id = "10001"
        broker = _arm(FakeBroker(client=client, clock=lambda: NOW))
        refresh_live_history(broker, now=NOW, force=True)
        view = build_dashboard(env=ON, now=NOW, flags=_flags(broker.flag_store), snapshot=_snapshot())
        self.assertTrue(view["reconcile"]["ok"])
        self.assertNotIn("no cuadra", fragment(view, section="Historial"))

        fees = Decimal("-1.20")
        charged = {
            "account_state": {
                "balance": format(BALANCE + fees, "f"),
                "equity": format(EQUITY + fees, "f"),
                "currency": "USC",
            },
            "positions": [], "orders": [],
        }
        extra = [
            _api_deal("7", "commission", "2026-12-10T18:00:00+00:00",
                      profit={"amount": "-1.00", "currency": "USC"}),
            _api_deal("8", "swap", "2026-12-10T18:00:00+00:00",
                      profit={"amount": "-0.20", "currency": "USC"}),
        ]
        fee_broker = _arm(FakeBroker(client=FakeHistoryClient(gbp_deals() + extra), clock=lambda: NOW))
        fee_broker._transport._client.account_id = "10001"
        refresh_live_history(fee_broker, now=NOW, force=True)
        fee_view = build_dashboard(env=ON, now=NOW, flags=_flags(fee_broker.flag_store), snapshot=charged)
        self.assertEqual(Decimal(fee_view["reconcile"]["fees"]), fees)
        self.assertTrue(fee_view["reconcile"]["ok"])

        soft_flags = _flags(fee_broker.flag_store)
        soft_flags["exness_brake_start"] = format(START + Decimal("0.05"), "f")
        soft_view = build_dashboard(env=ON, now=NOW, flags=soft_flags, snapshot=charged)
        self.assertTrue(soft_view["reconcile"]["ok"])
        hard_flags = _flags(fee_broker.flag_store)
        hard_flags["exness_brake_start"] = format(START + Decimal("0.06"), "f")
        hard_view = build_dashboard(env=ON, now=NOW, flags=hard_flags, snapshot=charged)
        self.assertFalse(hard_view["reconcile"]["ok"])
        self.assertIn("no cuadra", fragment(hard_view, section="Historial"))

        missing = _flags(fee_broker.flag_store)
        missing.pop("exness_launch_start")
        blind = build_dashboard(env=ON, now=NOW, flags=missing, snapshot=charged)
        self.assertIsNone(blind["reconcile"]["ok"])
        self.assertEqual(blind["reconcile"]["status"], "sin verificar")
        page = fragment(blind, section="Historial")
        self.assertNotIn("no cuadra", page)
        self.assertIn("sin verificar", page)

    def test_page_cap_does_not_replace_a_complete_snapshot(self):
        class Pages:
            def __init__(self, pages):
                self.account_id = "10001"
                self.paths = []
                self.pages = list(pages)
                self._deals_history_limits = (365, 365)

            def get_json(self, path):
                self.paths.append(path)
                return self.pages.pop(0)

        client = Pages([{"items": gbp_deals(), "has_more": False}])
        broker = _arm(FakeBroker(client=client, clock=lambda: NOW))
        self.assertTrue(refresh_live_history(broker, now=NOW, force=True)["complete"])
        good = broker.flag_store.get_flag(LIVE_DEALS_FLAG)
        client.pages = [
            {"items": [{"type": "balance", "profit": {"amount": "1"},
                        "create_time": "2026-12-10T18:00:00+00:00"}],
             "has_more": True, "next_cursor": "c%d" % index}
            for index in range(DEAL_PAGE_CAP)
        ]
        client.paths.clear()
        with self.assertLogs("ai_floor.session_combo", level="WARNING") as logs:
            result = refresh_live_history(broker, now=NOW, force=True)
        text = "\n".join(logs.output)
        self.assertFalse(result["complete"])
        self.assertFalse(result["wrote"])
        self.assertEqual(len(client.paths), DEAL_PAGE_CAP)
        self.assertEqual(broker.flag_store.get_flag(LIVE_DEALS_FLAG), good)
        self.assertIn("reason=truncated", text)
        self.assertNotIn("10001", text)

    def test_no_ticket_is_hardcoded(self):
        root = Path(__file__).resolve().parent
        for name in ("execution/live_history.py", "execution/exness_session.py", "ui/liquid/model.py"):
            text = (root / name).read_text(encoding="utf-8")
            self.assertNotIn("730507", text)
            self.assertNotIn("1435103", text)
            self.assertNotIn("1437013", text)


if __name__ == "__main__":
    unittest.main()
