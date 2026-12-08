"""Fill bookkeeping, overdue combo closes, and deal reconciliation. No account ids."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import json
import logging
import unittest

from execution.combo_history import CEO_FIX_REASON, CEO_FIX_TICKET, infer_broker_exit
from execution.exness_transport import CommandResult, FakeExnessTransport
from execution.exness_transport import Position
from execution.session_combo import FIX_HOLD, SessionCombo, fix_key, london_key
from test_combo_history import FakeHistoryClient, deal
from test_liquid_glass import _view
from test_session_combo import bar, fix_bars, lon, ny, world


def _armed(symbol=None, side=None):
    return {"status": "armed", "client_id": None, "exit_at": None, "exited": False, "symbol": symbol,
            "side": side, "position_id": None, "logged_range": True}


def _closes(fake):
    return [command for command in fake.commands if command.kind == "CLOSE"]


def _markets(fake):
    return [command for command in fake.commands if command.kind == "MARKET"]


class CommitFillTests(unittest.TestCase):
    def test_a_failed_ack_with_the_position_on_the_book_stays_filled_and_exits_at_30m(self):
        """EURUSD is the fallback. Locate raises and the ack is not ACCEPTED, but the fill is on the book."""
        at = lon(2026, 1, 15, 16, 0)
        eur = [bar(lon(2026, 1, 15, 15, 45), "1.08000", "1.08220", "1.07980", "1.08200", "EURUSD"),
               bar(lon(2026, 1, 15, 15, 55), "1.08200", "1.08200", "1.08200", "1.08200", "EURUSD")]
        bars = fix_bars("GBPUSD", "1.25100", at) + eur
        clock, fake, _broker, combo = world(at)
        fake.push_tick(Decimal("1.08190"), Decimal("1.08200"), at, symbol="EURUSD")
        comment = "combo-fix-2026-01-15-EURUSD"

        def send(_day, symbol, side, entry, stop, target, client_id):
            self.assertEqual(client_id, comment)
            fake.positions.append(Position("868", symbol, side, Decimal("0.99"), entry, stop, target,
                                           client_id, at))
            return type("R", (), {"status": "FAILED", "reason": "broker_rejected", "broker_ref": None})(), Decimal("0.99")

        def boom(*_args, **_kwargs):
            raise RuntimeError("locate failed")

        combo._send = send
        combo._locate = boom
        with self.assertLogs("ai_floor.session_combo", level=logging.INFO) as logs:
            combo.tick(at, bars)
        text = "\n".join(logs.output)
        self.assertIn("event=FIX_SIGNAL", text)
        self.assertIn("symbol=EURUSD", text)
        self.assertIn("event=FIX_ENTRY", text)
        self.assertNotIn("status=armed", json.dumps(json.loads(fake.get_flag(fix_key(at.date())))))
        saved = json.loads(fake.get_flag(fix_key(at.date())))
        self.assertEqual(saved["status"], "filled")
        self.assertEqual(saved["position_id"], "868")
        self.assertEqual(saved["symbol"], "EURUSD")
        self.assertEqual(saved["side"], "SHORT")
        self.assertEqual(datetime.fromisoformat(saved["exit_at"]), at + FIX_HOLD)
        clock.at = at + FIX_HOLD
        fake.push_tick(Decimal("1.08100"), Decimal("1.08110"), clock.at, symbol="EURUSD")
        combo._locate = SessionCombo._locate.__get__(combo, SessionCombo)
        with self.assertLogs("ai_floor.session_combo", level=logging.INFO) as logs:
            combo.tick(clock.at, bars)
        self.assertIn("reason=fix_30m", "\n".join(logs.output))
        self.assertEqual([command.position_ref for command in _closes(fake)], ["868"])
        self.assertEqual(fake.positions, [])

    def test_bookkeeping_raise_still_fills_and_the_30m_close_runs(self):
        at = lon(2026, 1, 15, 16, 0)
        bars = fix_bars("GBPUSD", "1.25150", at)
        clock, fake, _broker, combo = world(at)
        fake.push_tick(Decimal("1.25140"), Decimal("1.25150"), at, symbol="GBPUSD")

        def boom(*_args, **_kwargs):
            raise RuntimeError("bookkeeping")

        combo._settle_fill = boom
        with self.assertLogs("ai_floor.session_combo", level=logging.INFO) as logs:
            combo.tick(at, bars)
        text = "\n".join(logs.output)
        self.assertIn("event=FIX_ENTRY", text)
        self.assertIn("reason=settle_failed", text)
        saved = json.loads(fake.get_flag(fix_key(at.date())))
        self.assertEqual(saved["status"], "filled")
        self.assertTrue(saved["position_id"])
        self.assertEqual(datetime.fromisoformat(saved["exit_at"]), at + FIX_HOLD)
        self.assertEqual(len(fake.positions), 1)
        clock.at = at + FIX_HOLD
        fake.push_tick(Decimal("1.25100"), Decimal("1.25110"), clock.at, symbol="GBPUSD")
        with self.assertLogs("ai_floor.session_combo", level=logging.INFO) as logs:
            combo.tick(clock.at, bars)
        self.assertIn("reason=fix_30m", "\n".join(logs.output))
        self.assertEqual(_closes(fake)[-1].position_ref, saved["position_id"])
        self.assertEqual(fake.positions, [])

    def test_commit_false_without_a_fill_logs_the_reason_and_stays_armed(self):
        at = ny(2026, 1, 16, 2, 10)
        _clock, fake, broker, combo = world(at)
        broker._read = lambda *, fresh=False: (_ for _ in ()).throw(RuntimeError("book unread"))
        state = {"status": "pending", "client_id": None, "exit_at": None, "exited": False, "symbol": None,
                 "side": None, "logged_range": True, "position_id": None, "volume": None, "opened_at": None,
                 "stop": None, "target": None}
        with self.assertLogs("ai_floor.session_combo", level=logging.INFO) as logs:
            self.assertFalse(combo._commit(london_key(at.date()), state, at.date(), "USDJPY", "LONG",
                                            Decimal("150.20"), Decimal("149.80"), Decimal("151.00"),
                                            "combo-lon-2026-01-16-LONG", ny(2026, 1, 16, 11, 0), at))
        self.assertIn("event=COMMIT_ABORTED", "\n".join(logs.output))
        self.assertIn("reason=book_unread", "\n".join(logs.output))
        self.assertEqual(state["status"], "armed")
        self.assertIsNone(state["exit_at"])
        self.assertEqual(_markets(fake), [])


class OverdueBookTests(unittest.TestCase):
    def test_fix_overdue_closes_and_a_manual_position_stays(self):
        at = lon(2026, 1, 15, 16, 31)
        opened = at - timedelta(minutes=31)
        clock, fake, broker, combo = world(at)
        alerts = []
        broker._on_alert = lambda kind, detail: alerts.append((kind, detail.get("severity"), detail.get("reason")))
        fake.push_tick(Decimal("1.08100"), Decimal("1.08110"), at, symbol="EURUSD")
        fake.positions = [
            Position("868", "EURUSD", "SHORT", Decimal("0.99"), Decimal("1.08200"),
                     Decimal("1.08500"), Decimal("1.07600"), comment="combo-fix-2026-01-15-EURUSD",
                     opened_at=opened),
            Position("manual", "EURUSD", "LONG", Decimal("0.10"), Decimal("1.10000"),
                     comment="desk-note", opened_at=opened),
        ]
        fake.set_flag(fix_key(opened.date()), json.dumps(_armed()))
        with self.assertLogs("ai_floor.session_combo", level=logging.INFO) as logs:
            combo.tick(at, [])
        self.assertEqual([command.position_ref for command in _closes(fake)], ["868"])
        self.assertEqual(_markets(fake), [])
        self.assertEqual([row.ticket for row in fake.positions], ["manual"])
        self.assertIn(("EXNESS_COMBO_OVERDUE", "HIGH", "fix_30m"), alerts)
        self.assertIn("severity=HIGH", "\n".join(logs.output))
        self.assertEqual(json.loads(fake.get_flag(fix_key(opened.date())))["status"], "done")
        clock.at = at + timedelta(minutes=1)
        fake.push_tick(Decimal("1.08100"), Decimal("1.08110"), clock.at, symbol="EURUSD")
        combo.tick(clock.at, [])
        self.assertEqual([command.position_ref for command in _closes(fake)], ["868"])
        self.assertEqual([row.ticket for row in fake.positions], ["manual"])

    def test_fix_not_yet_due_is_not_closed(self):
        at = lon(2026, 1, 15, 16, 20)
        opened = at - timedelta(minutes=20)
        _clock, fake, _broker, combo = world(at)
        fake.push_tick(Decimal("1.08100"), Decimal("1.08110"), at, symbol="EURUSD")
        fake.positions = [Position("868", "EURUSD", "SHORT", Decimal("0.99"), Decimal("1.08200"),
                                   comment="combo-fix-2026-01-15-EURUSD", opened_at=opened)]
        fake.set_flag(fix_key(opened.date()), json.dumps(_armed()))
        combo.tick(at, [])
        self.assertEqual(_closes(fake), [])
        self.assertEqual(_markets(fake), [])
        self.assertEqual([row.ticket for row in fake.positions], ["868"])

    def test_london_before_1100_stays_and_after_1100_closes(self):
        early = ny(2026, 1, 16, 10, 59)
        opened = ny(2026, 1, 16, 2, 10)
        clock, fake, broker, combo = world(early)
        alerts = []
        broker._on_alert = lambda kind, detail: alerts.append((kind, detail.get("severity"), detail.get("reason")))
        fake.push_tick(Decimal("150.20"), Decimal("150.21"), early)
        held = Position("341", "USDJPY", "LONG", Decimal("0.02"), Decimal("150.20"),
                        comment="combo-lon-2026-01-16-LONG", opened_at=opened)
        other = Position("manual", "GBPUSD", "SHORT", Decimal("0.01"), Decimal("1.25000"),
                         comment="other-desk", opened_at=opened)
        fake.positions = [held, other]
        fake.set_flag(london_key(early.date()), json.dumps(_armed()))
        combo.tick(early, [])
        self.assertEqual(_closes(fake), [])
        self.assertEqual({row.ticket for row in fake.positions}, {"341", "manual"})
        clock.at = ny(2026, 1, 16, 11, 0)
        fake.push_tick(Decimal("150.30"), Decimal("150.31"), clock.at)
        fake.set_flag(london_key(early.date()), json.dumps(_armed()))
        late = SessionCombo(broker, sleep=lambda _seconds: None)
        with self.assertLogs("ai_floor.session_combo", level=logging.INFO) as logs:
            late.tick(clock.at, [])
        self.assertEqual([command.position_ref for command in _closes(fake)], ["341"])
        self.assertEqual([row.ticket for row in fake.positions], ["manual"])
        self.assertIn("reason=london_1100", "\n".join(logs.output))
        self.assertIn(("EXNESS_COMBO_OVERDUE", "HIGH", "london_1100"), alerts)
        self.assertEqual(_markets(fake), [])


class ReconcileTests(unittest.TestCase):
    def _attach(self, fake, deals):
        fake._client = FakeHistoryClient(deals)

    def test_a_missing_position_is_manual_with_the_deal_and_a_second_pass_is_quiet(self):
        at = ny(2026, 1, 16, 12, 0)
        clock, fake, _broker, combo = world(at)
        fake.push_tick(Decimal("1.08100"), Decimal("1.08110"), at, symbol="EURUSD")
        fake.positions = []
        fake.set_flag(fix_key(at.date()), json.dumps({
            "status": "filled", "exited": False, "symbol": "EURUSD", "side": "SHORT",
            "position_id": "700", "client_id": "combo-fix-2026-01-16-EURUSD", "volume": "0.99",
            "opened_at": "2026-01-16T16:00:10+00:00"}))
        self._attach(fake, [
            deal("700", "open", "1.08749", "0", "2026-01-16T16:00:10+00:00",
                 instrument="EURUSD", direction="sell", volume="0.99"),
            deal("700", "close", "1.08651", ("12.25", "USC"), "2026-01-16T16:40:00+00:00",
                 instrument="EURUSD", direction="buy", volume="0.99"),
        ])
        with self.assertLogs("ai_floor.session_combo", level=logging.INFO) as logs:
            combo.tick(at, [])
        self.assertEqual(_closes(fake), [])
        self.assertEqual(_markets(fake), [])
        self.assertEqual(sum(1 for line in logs.output if "event=COMBO_RECONCILED" in line), 1)
        saved = json.loads(fake.get_flag(fix_key(at.date())))
        self.assertEqual(saved["status"], "done")
        self.assertTrue(saved["exited"])
        self.assertEqual(saved["position_id"], "700")
        self.assertEqual(saved["entry"], "1.08749")
        self.assertEqual(saved["exit_price"], "1.08651")
        self.assertEqual(saved["pnl"], "12.25")
        self.assertEqual(saved["exit_reason"], "manual")
        clock.at = at + timedelta(minutes=30)
        fake.push_tick(Decimal("1.08100"), Decimal("1.08110"), clock.at, symbol="EURUSD")
        with self.assertNoLogs("ai_floor.session_combo", level=logging.INFO):
            combo.tick(clock.at, [])
        self.assertEqual(json.loads(fake.get_flag(fix_key(at.date())))["pnl"], "12.25")

    def test_sl_and_tp_come_from_the_deal(self):
        at = ny(2026, 1, 16, 18, 0)
        _clock, fake, broker, combo = world(at)
        fake.push_tick(Decimal("1.25000"), Decimal("1.25010"), at, symbol="GBPUSD")
        sl_open = deal("801", "open", "1.25001", "0", "2026-01-16T16:00:00+00:00",
                       instrument="GBPUSD", direction="buy", volume="0.10")
        sl_close = deal("801", "close", "1.24701", ("1.5", "USC"), "2026-01-16T16:10:00+00:00",
                        instrument="GBPUSD", direction="sell", volume="0.10")
        sl_open["deal"]["comment"] = "combo-fix-2026-01-16-GBPUSD"
        sl_close["deal"]["comment"] = "combo-fix-2026-01-16-GBPUSD"
        sl_close["deal"]["reason"] = "stop_loss"
        self._attach(fake, [sl_open, sl_close])
        fake.set_flag(fix_key(at.date()), json.dumps({
            "status": "armed", "exited": False, "symbol": None, "side": None, "position_id": None,
            "client_id": None}))
        combo.tick(at, [])
        saved = json.loads(fake.get_flag(fix_key(at.date())))
        self.assertEqual(saved["exit_reason"], "sl")
        self.assertEqual(saved["exit_price"], "1.24701")
        self.assertEqual(saved["position_id"], "801")
        self.assertEqual(saved["pnl"], "1.5")
        self.assertEqual(_closes(fake), [])

        tp_open = deal("802", "open", "150.201", "0", "2026-01-16T07:10:00+00:00",
                       instrument="USDJPY", direction="buy", volume="0.02")
        tp_close = deal("802", "close", "150.501", ("3.25", "USC"), "2026-01-16T15:00:00+00:00",
                        instrument="USDJPY", direction="sell", volume="0.02")
        tp_close["deal"]["reason"] = "take_profit"
        _clock, fake, broker, combo = world(at)
        fake.push_tick(Decimal("150.20"), Decimal("150.21"), at)
        fake._client = FakeHistoryClient([tp_open, tp_close])
        fake.set_flag(london_key(at.date()), json.dumps({
            "status": "submitted", "exited": False, "symbol": "USDJPY", "side": "LONG",
            "position_id": "802", "client_id": "combo-lon-2026-01-16-LONG"}))
        combo.tick(at, [])
        london = json.loads(fake.get_flag(london_key(at.date())))
        self.assertEqual(london["exit_reason"], "tp")
        self.assertEqual(london["exit_price"], "150.501")
        self.assertEqual(london["pnl"], "3.25")
        self.assertEqual(london["position_id"], "802")

    def test_time_when_the_close_comment_is_ours(self):
        at = ny(2026, 1, 16, 18, 0)
        _clock, fake, _broker, combo = world(at)
        fake.push_tick(Decimal("1.08"), Decimal("1.0801"), at, symbol="EURUSD")
        opened = deal("803", "open", "1.08000", "0", "2026-01-16T16:00:00+00:00",
                      instrument="EURUSD", direction="sell", volume="0.2")
        closed = deal("803", "close", "1.07900", ("2", "USC"), "2026-01-16T16:30:00+00:00",
                      instrument="EURUSD", direction="buy", volume="0.2")
        closed["deal"]["comment"] = "combo-fix-2026-01-16-EURUSD-exit"
        opened["deal"]["comment"] = "combo-fix-2026-01-16-EURUSD"
        self._attach(fake, [opened, closed])
        fake.set_flag(fix_key(at.date()), json.dumps({
            "status": "filled", "exited": False, "symbol": "EURUSD", "side": "SHORT",
            "position_id": "803", "close_requested": "time"}))
        combo.tick(at, [])
        self.assertEqual(json.loads(fake.get_flag(fix_key(at.date())))["exit_reason"], "time")

    def test_ceo_fix_backfill_records_686858_and_the_dashboard_is_flat(self):
        at = datetime(2026, 12, 8, 21, 0, tzinfo=timezone.utc)
        _clock, fake, _broker, combo = world(at)
        fake.push_tick(Decimal("1.08650"), Decimal("1.08660"), at, symbol="EURUSD")
        fake.positions = []
        fake.set_flag(fix_key(datetime(2026, 12, 8).date()), json.dumps(_armed()))
        opened = deal(CEO_FIX_TICKET, "open", "1.08749", "0", "2026-12-08T16:00:10+00:00",
                      instrument="EURUSD", direction="sell", volume="0.99")
        closed = deal(CEO_FIX_TICKET, "close", "1.08648", ("98.01", "USC"), "2026-12-08T20:04:36+00:00",
                      instrument="EURUSD", direction="buy", volume="0.99")
        self._attach(fake, [opened, closed])
        with self.assertLogs("ai_floor.session_combo", level=logging.INFO) as logs:
            combo.tick(at, [])
        self.assertIn("event=COMBO_RECONCILED", "\n".join(logs.output))
        self.assertIn("position_id=%s" % CEO_FIX_TICKET, "\n".join(logs.output))
        self.assertEqual(_closes(fake), [])
        self.assertEqual(_markets(fake), [])
        saved = json.loads(fake.get_flag(fix_key(datetime(2026, 12, 8).date())))
        self.assertEqual(saved["status"], "done")
        self.assertTrue(saved["exited"])
        self.assertEqual(saved["position_id"], CEO_FIX_TICKET)
        self.assertEqual(saved["symbol"], "EURUSD")
        self.assertEqual(saved["side"], "SHORT")
        self.assertEqual(saved["volume"], "0.99")
        self.assertEqual(saved["entry"], "1.08749")
        self.assertEqual(saved["exit_price"], "1.08648")
        self.assertEqual(saved["pnl"], "98.01")
        self.assertEqual(saved["exit_reason"], CEO_FIX_REASON)
        flags = {fix_key(datetime(2026, 12, 8).date()): fake.get_flag(fix_key(datetime(2026, 12, 8).date()))}
        view = _view(now=at, flags=flags, book={"positions": [], "orders": [], "floating_pnl": "0"})
        self.assertEqual(view["positions"]["state"], "empty")
        self.assertEqual(view["positions"]["rows"], [])
        self.assertEqual(view["active"], "0")
        row = next(item for item in view["history"]["rows"] if item["ticket"] == CEO_FIX_TICKET)
        self.assertEqual(row["reason"], CEO_FIX_REASON)
        self.assertEqual(row["entry"], "1.08749")
        self.assertEqual(row["exit_price"], "1.08648")
        self.assertIn("98.01", row["pnl"])
        self.assertEqual(row["symbol"], "EURUSD")
        # A second pass does not write another close or change the P/L.
        combo.tick(at, [])
        again = json.loads(fake.get_flag(fix_key(datetime(2026, 12, 8).date())))
        self.assertEqual(again["pnl"], "98.01")
        self.assertEqual(again["exit_reason"], CEO_FIX_REASON)
        self.assertEqual(_closes(fake), [])

    def test_realistic_deals_classify_sl_tp_time_and_manual(self):
        """Live deals have an empty reason and no comment. Price versus stop/target decides."""
        eur = {"symbol": "EURUSD", "side": "SHORT", "stop": "1.09049", "target": "1.08149"}
        self.assertEqual(infer_broker_exit({"type": "close", "price": "1.09049"}, eur), "sl")
        self.assertEqual(infer_broker_exit({"type": "close", "price": "1.09129"}, eur), "sl")  # 8 pips
        self.assertEqual(infer_broker_exit({"type": "close", "price": "1.08149"}, eur), "tp")
        self.assertEqual(infer_broker_exit(
            {"type": "close", "price": "1.08700", "comment": "combo-fix-2026-01-16-EURUSD-exit"}, eur), "manual")
        self.assertEqual(infer_broker_exit(
            {"type": "close", "price": "1.08700"}, {**eur, "close_requested": "time"}), "time")
        self.assertEqual(infer_broker_exit({"type": "close", "price": "1.09159"}, eur), "manual")  # 11 pips
        jpy = {"symbol": "USDJPY", "stop": "150.000", "target": "150.600"}
        self.assertEqual(infer_broker_exit({"type": "close", "price": "150.080"}, jpy), "sl")  # 8 pips
        self.assertEqual(infer_broker_exit({"type": "close", "price": "150.110"}, jpy), "manual")

        at = ny(2026, 1, 16, 18, 0)
        _clock, fake, _broker, combo = world(at)
        fake.push_tick(Decimal("1.09000"), Decimal("1.09010"), at, symbol="EURUSD")
        opened = deal("901", "open", "1.08749", "0", "2026-01-16T16:00:10+00:00",
                      instrument="EURUSD", direction="sell", volume="0.99")
        closed = deal("901", "close", "1.09049", ("30", "USC"), "2026-01-16T16:12:00+00:00",
                      instrument="EURUSD", direction="buy", volume="0.99")
        self._attach(fake, [opened, closed])
        fake.set_flag(fix_key(at.date()), json.dumps({
            "status": "filled", "exited": False, "symbol": "EURUSD", "side": "SHORT",
            "position_id": "901", "stop": "1.09049", "target": "1.08149"}))
        combo.tick(at, [])
        self.assertEqual(json.loads(fake.get_flag(fix_key(at.date())))["exit_reason"], "sl")


class OpenTimeFallbackTests(unittest.TestCase):
    def test_missing_broker_open_time_uses_the_flag_or_alerts(self):
        at = lon(2026, 1, 15, 16, 40)
        opened = lon(2026, 1, 15, 16, 0)
        _clock, fake, _broker, combo = world(at)
        fake.push_tick(Decimal("1.08100"), Decimal("1.08110"), at, symbol="EURUSD")
        fake.positions = [Position("868", "EURUSD", "SHORT", Decimal("0.99"), Decimal("1.08200"),
                                   comment="combo-fix-2026-01-15-EURUSD", opened_at=None)]
        fake.set_flag(fix_key(opened.date()), json.dumps({
            "status": "armed", "exited": False, "symbol": "EURUSD", "side": "SHORT",
            "opened_at": opened.isoformat()}))
        combo.tick(at, [])
        self.assertEqual([command.position_ref for command in _closes(fake)], ["868"])

        later = lon(2026, 1, 15, 17, 0)
        clock, fake, broker, combo = world(later)
        fake.push_tick(Decimal("1.08100"), Decimal("1.08110"), later, symbol="EURUSD")
        fake.positions = [Position("869", "EURUSD", "SHORT", Decimal("0.99"), Decimal("1.08200"),
                                   comment="combo-fix-not-a-date", opened_at=None)]
        alerts = []
        broker._on_alert = lambda kind, detail: alerts.append((kind, detail.get("severity"), detail.get("reason")))
        with self.assertLogs("ai_floor.session_combo", level=logging.INFO) as logs:
            combo.tick(later, [])
        self.assertEqual(_closes(fake), [])
        self.assertEqual([row.ticket for row in fake.positions], ["869"])
        self.assertIn("severity=HIGH", "\n".join(logs.output))
        self.assertIn(("EXNESS_COMBO_OVERDUE", "HIGH", "exit_unknown"), alerts)
        combo.tick(later, [])
        self.assertEqual(alerts.count(("EXNESS_COMBO_OVERDUE", "HIGH", "exit_unknown")), 1)
        self.assertEqual(_closes(fake), [])


class DealFetchCooldownTests(unittest.TestCase):
    def test_a_blank_armed_leg_is_not_fetched_every_tick(self):
        at = ny(2026, 1, 16, 18, 0)
        clock, fake, broker, combo = world(at)
        fake.push_tick(Decimal("1.1"), Decimal("1.1001"), at, symbol="EURUSD")
        client = FakeHistoryClient([])
        fake._client = client
        fake.set_flag(fix_key(datetime(2026, 12, 8).date()), json.dumps({
            "status": "done", "exited": True, "position_id": CEO_FIX_TICKET,
            "exit_reason": CEO_FIX_REASON, "entry": "1.08749", "exit_price": "1.08648", "pnl": "98.01"}))
        fake.set_flag(london_key(at.date()), json.dumps({
            "status": "armed", "exited": False, "symbol": None, "side": None,
            "position_id": None, "client_id": None}))
        for step in range(10):
            clock.at = at + timedelta(seconds=step)
            combo.tick(clock.at, [])
        self.assertEqual([path for path in client.paths if "/deals" in path], [])

        fake.positions = [Position("802", "USDJPY", "LONG", Decimal("0.02"), Decimal("150.20"),
                                   comment="combo-lon-2026-01-16-LONG", opened_at=at)]
        fake.set_flag(london_key(at.date()), json.dumps({
            "status": "submitted", "exited": False, "symbol": "USDJPY", "side": "LONG",
            "position_id": "802", "client_id": "combo-lon-2026-01-16-LONG"}))
        fresh = SessionCombo(broker, sleep=lambda _seconds: None)
        clock.at = at + timedelta(minutes=2)
        fresh.tick(clock.at, [])
        first = len([path for path in client.paths if "/deals" in path])
        self.assertEqual(first, 1)
        clock.at = at + timedelta(minutes=2, seconds=30)
        fresh.tick(clock.at, [])
        self.assertEqual(len([path for path in client.paths if "/deals" in path]), 1)
        clock.at = at + timedelta(minutes=3)
        fresh.tick(clock.at, [])
        self.assertEqual(len([path for path in client.paths if "/deals" in path]), 2)


class OverdueAttemptTests(unittest.TestCase):
    def test_three_failures_then_one_critical_and_a_done_leg_is_not_closed(self):
        class RejectClose(FakeExnessTransport):
            def submit(self, command):
                if command.kind == "CLOSE":
                    self.commands.append(command)
                    return CommandResult("REJECTED", command.idempotency_key, None, "rejected")
                return super().submit(command)

        at = lon(2026, 1, 15, 16, 40)
        clock, fake, broker, combo = world(at, transport=RejectClose())
        fake.push_tick(Decimal("1.08100"), Decimal("1.08110"), at, symbol="EURUSD")
        fake.positions = [Position("868", "EURUSD", "SHORT", Decimal("0.99"), Decimal("1.08200"),
                                   comment="combo-fix-2026-01-15-EURUSD", opened_at=at - timedelta(minutes=40))]
        fake.set_flag(fix_key(at.date()), json.dumps({"status": "armed", "exited": False, "symbol": "EURUSD"}))
        alerts = []
        broker._on_alert = lambda kind, detail: alerts.append((kind, detail.get("severity"), detail.get("reason")))

        def closes():
            return [command for command in fake.commands if command.kind == "CLOSE"]

        combo.tick(at, [])
        self.assertEqual(len(closes()), 1)
        clock.at = at + timedelta(seconds=30)
        fake.push_tick(Decimal("1.08100"), Decimal("1.08110"), clock.at, symbol="EURUSD")
        combo.tick(clock.at, [])
        self.assertEqual(len(closes()), 1)
        clock.at = at + timedelta(seconds=60)
        fake.push_tick(Decimal("1.08100"), Decimal("1.08110"), clock.at, symbol="EURUSD")
        combo.tick(clock.at, [])
        self.assertEqual(len(closes()), 2)
        clock.at = at + timedelta(seconds=180)
        fake.push_tick(Decimal("1.08100"), Decimal("1.08110"), clock.at, symbol="EURUSD")
        combo.tick(clock.at, [])
        self.assertEqual(len(closes()), 3)
        self.assertEqual(alerts.count(("EXNESS_COMBO_OVERDUE", "CRITICAL", "close_exhausted")), 1)
        clock.at = at + timedelta(seconds=400)
        fake.push_tick(Decimal("1.08100"), Decimal("1.08110"), clock.at, symbol="EURUSD")
        combo.tick(clock.at, [])
        self.assertEqual(len(closes()), 3)
        clock.at = at + timedelta(seconds=180 + 300)
        fake.push_tick(Decimal("1.08100"), Decimal("1.08110"), clock.at, symbol="EURUSD")
        combo.tick(clock.at, [])
        self.assertEqual(len(closes()), 4)
        self.assertEqual(alerts.count(("EXNESS_COMBO_OVERDUE", "CRITICAL", "close_exhausted")), 1)
        saved = fake.get_flag(fix_key(at.date()))
        healthy_at = at + timedelta(hours=1)
        clock2, fake2, broker2, combo2 = world(healthy_at)
        fake2.push_tick(Decimal("1.08100"), Decimal("1.08110"), healthy_at, symbol="EURUSD")
        fake2.positions = [Position("868", "EURUSD", "SHORT", Decimal("0.99"), Decimal("1.08200"),
                                    comment="combo-fix-2026-01-15-EURUSD",
                                    opened_at=at - timedelta(minutes=40))]
        fake2.set_flag(fix_key(at.date()), saved)
        combo2.tick(healthy_at, [])
        self.assertEqual([command.position_ref for command in _closes(fake2)], ["868"])
        self.assertEqual(fake2.positions, [])

        done_at = lon(2026, 1, 15, 17, 0)
        _clock, fake, broker, combo = world(done_at)
        fake.push_tick(Decimal("1.08100"), Decimal("1.08110"), done_at, symbol="EURUSD")
        fake.positions = [Position("870", "EURUSD", "SHORT", Decimal("0.99"), Decimal("1.08200"),
                                   comment="combo-fix-2026-01-15-EURUSD",
                                   opened_at=done_at - timedelta(hours=1))]
        fake.set_flag(fix_key(done_at.date()), json.dumps({
            "status": "done", "exited": True, "symbol": "EURUSD", "position_id": "870"}))
        alerts = []
        broker._on_alert = lambda kind, detail: alerts.append((kind, detail.get("severity"), detail.get("reason")))
        combo.tick(done_at, [])
        combo.tick(done_at, [])
        self.assertEqual(_closes(fake), [])
        self.assertEqual([row.ticket for row in fake.positions], ["870"])
        self.assertEqual(alerts.count(("EXNESS_COMBO_OVERDUE", "HIGH", "book_mismatch")), 1)


if __name__ == "__main__":
    unittest.main()
