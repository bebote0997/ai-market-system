"""Live history reconciliation. Independent of the backfill cache."""
from datetime import datetime, timezone
from decimal import Decimal
import unittest
from pathlib import Path

from execution.exness_brakes import ExnessBrakes
from execution.exness_broker import ExnessBroker
from execution.exness_session import ExnessSession
from execution.exness_transport import FakeExnessTransport
from execution.live_history import (
    ORIGIN, confirmed_transfers, group_deals, refresh_live_history, reset_live_history_cache,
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
        broker = FakeBroker(client=client, clock=lambda: NOW)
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
        view = build_dashboard(env={"AI_FLOOR_BROKER": "exness"}, now=NOW, flags=_flags(broker.flag_store),
                                snapshot=_snapshot())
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
        again = build_dashboard(env={"AI_FLOOR_BROKER": "exness"}, now=NOW,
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
        broker = FakeBroker(client=client, clock=lambda: NOW)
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
        env = {"AI_FLOOR_BROKER": "exness"}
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
        env = {"AI_FLOOR_BROKER": "exness"}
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
        broker = FakeBroker(client=client, clock=lambda: NOW)
        result = refresh_live_history(broker, now=NOW, force=True)
        self.assertTrue(result["fetched"])
        view = build_dashboard(env={"AI_FLOOR_BROKER": "exness"}, now=NOW, flags=_flags(broker.flag_store),
                                snapshot=_snapshot(), live_deals=result["deals"])
        self.assertEqual([row["ticket"] for row in view["history"]["rows"]].count("730507"), 1)
        self.assertTrue(view["reconcile"]["ok"])

    def test_a_second_refresh_inside_the_ttl_does_not_get_again(self):
        client = FakeHistoryClient(gbp_deals())
        client.account_id = "10001"
        broker = FakeBroker(client=client, clock=lambda: NOW)
        first = refresh_live_history(broker, now=NOW, mono=10, force=True)
        second = refresh_live_history(broker, now=NOW, mono=20)
        self.assertTrue(first["fetched"])
        self.assertTrue(second["cached"])
        self.assertEqual(len(client.paths), 1)

    def test_no_ticket_is_hardcoded(self):
        root = Path(__file__).resolve().parent
        for name in ("execution/live_history.py", "execution/exness_session.py", "ui/liquid/model.py"):
            text = (root / name).read_text(encoding="utf-8")
            self.assertNotIn("730507", text)
            self.assertNotIn("1435103", text)
            self.assertNotIn("1437013", text)


if __name__ == "__main__":
    unittest.main()
