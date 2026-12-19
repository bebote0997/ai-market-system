"""C-1 and C-4: the Exness book, not the comment or the combo flag, owns the open ticket."""
from datetime import timedelta
from decimal import Decimal
import json
import logging
from pathlib import Path
import tempfile
import unittest

from execution.exness_transport import Position
from execution.manual_close import drain_one, open_tickets
from execution.session_combo import FIX_HOLD, fix_key
from test_session_combo import bar, lon, world


def _unknown(lots="0.96"):
    return type("R", (), {"status": "UNKNOWN", "reason": "accepted", "broker_ref": "op-not-a-ticket"})(), Decimal(lots)


def _closes(fake):
    return [command.position_ref for command in fake.commands if command.kind == "CLOSE"]


def _on(broker, close=False):
    broker._env["AI_FLOOR_ORPHAN_RECONCILE"] = "1"
    if close:
        broker._env["AI_FLOOR_ORPHAN_AUTOCLOSE"] = "1"


class _Row:
    def __init__(self, ticket, symbol="GBPUSD", side="LONG"):
        self.ticket = ticket
        self.symbol = symbol
        self.side = side


class _Book:
    def __init__(self, positions):
        self.positions = list(positions)
        self.closed = []

    def open_trades(self):
        return list(self.positions)

    def close_market(self, ticket, reason=None, client_id=None):
        self.closed.append(str(ticket))
        self.positions = [row for row in self.positions if str(row.ticket) != str(ticket)]
        return type("R", (), {"status": "ACCEPTED", "reason": None})()


class OrphanBookTests(unittest.TestCase):
    def test_ack_unconfirmed_orphan_is_adopted_and_closed_at_30m(self):
        """10 Dec: POST 200 is UNKNOWN, ticket 730507 is on the book 12s earlier, and the comment is empty."""
        at = lon(2026, 12, 10, 16, 2)
        opened = at - timedelta(seconds=12)
        bars = [
            bar(at.replace(hour=15, minute=45), "1.25200", "1.25220", "1.24780", "1.25000", "GBPUSD"),
            bar(at.replace(hour=15, minute=55), "1.25000", "1.25000", "1.24780", "1.24800", "GBPUSD"),
        ]
        clock, fake, broker, combo = world(at)
        _on(broker)
        fake.push_tick(Decimal("1.24790"), Decimal("1.24800"), at, symbol="GBPUSD")

        def send(_day, symbol, side, entry, stop, target, _client_id):
            self.assertEqual((symbol, side), ("GBPUSD", "LONG"))
            fake.positions.append(Position(
                "730507", symbol, side, Decimal("0.96"), entry, stop, target, comment="", opened_at=opened))
            return _unknown()

        combo._send = send
        with self.assertLogs("ai_floor.session_combo", level=logging.INFO) as logs:
            combo.tick(at, bars)
        self.assertNotIn("SIZE_SKIP", "\n".join(logs.output))
        saved = json.loads(fake.get_flag(fix_key(at.date())))
        self.assertEqual(saved["status"], "filled")
        self.assertEqual(saved["position_id"], "730507")
        self.assertFalse(saved["exited"])
        exit_at = datetime_from(saved["exit_at"])
        clock.at = exit_at - timedelta(seconds=1)
        fake.push_tick(Decimal("1.24780"), Decimal("1.24790"), clock.at, symbol="GBPUSD")
        fake.push_tick(Decimal("1.24780"), Decimal("1.24790"), clock.at)
        combo.tick(clock.at, bars)
        self.assertEqual(_closes(fake), [])
        self.assertEqual([row.ticket for row in fake.positions], ["730507"])
        clock.at = exit_at
        fake.push_tick(Decimal("1.24770"), Decimal("1.24780"), clock.at, symbol="GBPUSD")
        fake.push_tick(Decimal("1.24770"), Decimal("1.24780"), clock.at)
        with self.assertLogs("ai_floor.session_combo", level=logging.INFO) as logs:
            combo.tick(clock.at, bars)
        self.assertIn("reason=fix_30m", "\n".join(logs.output))
        self.assertEqual(_closes(fake), ["730507"])
        self.assertEqual(fake.positions, [])
        done = json.loads(fake.get_flag(fix_key(at.date())))
        self.assertEqual(done["status"], "done")
        self.assertEqual(done["position_id"], "730507")

    def test_orphan_without_comment_is_adopted_when_safe_and_closed_when_unmatchable(self):
        at = lon(2026, 12, 10, 16, 2)
        clock, fake, broker, combo = world(at)
        _on(broker)
        fake.push_tick(Decimal("1.24790"), Decimal("1.24800"), at, symbol="GBPUSD")
        fake.set_flag(fix_key(at.date()), json.dumps({
            "status": "cancelled", "exited": False, "symbol": "GBPUSD", "side": "LONG",
            "client_id": "combo-fix-2026-12-10-GBPUSD", "volume": "0.96", "position_id": None,
            "opened_at": at.isoformat(), "stop": "1.24500", "target": "1.25400"}))
        fake.positions = [Position(
            "730507", "GBPUSD", "LONG", Decimal("0.96"), Decimal("1.24800"),
            Decimal("1.24500"), Decimal("1.25400"), comment="", opened_at=at)]
        combo.tick(at, [])
        saved = json.loads(fake.get_flag(fix_key(at.date())))
        self.assertEqual(saved["status"], "filled")
        self.assertEqual(saved["position_id"], "730507")
        self.assertFalse(saved["exited"])
        exit_at = datetime_from(saved["exit_at"])
        self.assertEqual(exit_at, at + FIX_HOLD)
        clock.at = exit_at
        fake.push_tick(Decimal("1.24770"), Decimal("1.24780"), clock.at, symbol="GBPUSD")
        fake.push_tick(Decimal("1.24770"), Decimal("1.24780"), clock.at)
        combo.tick(clock.at, [])
        self.assertEqual(_closes(fake), ["730507"])
        self.assertEqual(fake.positions, [])

    def test_enter_shared_adopts_and_closes_ack_unconfirmed_orphan(self):
        """Cuenta 2 uses enter_shared. A later done flag does not hide the live ticket."""
        at = lon(2026, 12, 10, 16, 2)
        opened = at - timedelta(seconds=12)
        clock, fake, broker, combo = world(at)
        _on(broker)
        fake.push_tick(Decimal("1.24790"), Decimal("1.24800"), at, symbol="GBPUSD")
        combo._send = lambda *_args: _unknown()
        signal = {"action": "enter", "kind": "fix", "symbol": "GBPUSD", "side": "LONG",
                  "signal_id": "fix-2026-12-10"}
        with self.assertLogs("ai_floor.session_combo", level=logging.INFO) as logs:
            result = combo.enter_shared(signal, at)
        self.assertEqual(result["status"], "rejected")
        self.assertIn("reason=ack_unconfirmed", "\n".join(logs.output))
        saved = json.loads(fake.get_flag(fix_key(at.date())))
        self.assertEqual(saved["status"], "submitted")
        saved["status"] = "done"
        saved["exited"] = True
        fake.set_flag(fix_key(at.date()), json.dumps(saved))
        combo._phase.clear()
        fake.positions.append(Position(
            "730507", "GBPUSD", "LONG", Decimal("0.96"), Decimal("1.24800"),
            Decimal("1.24500"), Decimal("1.25400"), comment="", opened_at=opened))
        combo.tick(at, [])
        adopted = json.loads(fake.get_flag(fix_key(at.date())))
        self.assertEqual(adopted["status"], "filled")
        self.assertEqual(adopted["position_id"], "730507")
        self.assertFalse(adopted["exited"])
        clock.at = datetime_from(adopted["exit_at"])
        fake.push_tick(Decimal("1.24770"), Decimal("1.24780"), clock.at, symbol="GBPUSD")
        fake.push_tick(Decimal("1.24770"), Decimal("1.24780"), clock.at)
        combo.tick(clock.at, [])
        self.assertEqual(_closes(fake), ["730507"])
        self.assertEqual(fake.positions, [])
        self.assertEqual(json.loads(fake.get_flag(fix_key(at.date())))["status"], "done")

    def test_manual_010_lot_is_not_closed(self):
        """A 0.10 lot manual GBPUSD 30s after the 0.96 leg is not the fill."""
        at = lon(2026, 12, 10, 16, 2)
        later = at + timedelta(seconds=30)
        clock, fake, broker, combo = world(at)
        _on(broker, close=True)
        alerts = []
        broker._on_alert = lambda kind, detail: alerts.append(kind)
        fake.push_tick(Decimal("1.24790"), Decimal("1.24800"), later, symbol="GBPUSD")
        fake.push_tick(Decimal("1.24790"), Decimal("1.24800"), later)
        fake.set_flag(fix_key(at.date()), json.dumps({
            "status": "submitted", "exited": False, "symbol": "GBPUSD", "side": "LONG",
            "client_id": "combo-fix-2026-12-10-GBPUSD", "volume": "0.96", "position_id": None,
            "opened_at": at.isoformat(), "exit_at": (at + FIX_HOLD).isoformat()}))
        manual = Position("730599", "GBPUSD", "LONG", Decimal("0.10"), Decimal("1.24800"),
                          comment="", opened_at=later)
        desk = Position("730600", "GBPUSD", "LONG", Decimal("0.10"), Decimal("1.24800"),
                        comment="desk-note", opened_at=later)
        fake.positions = [manual, desk]
        clock.at = later
        combo.tick(clock.at, [])
        self.assertEqual(_closes(fake), [])
        self.assertEqual([row.ticket for row in fake.positions], ["730599", "730600"])
        self.assertEqual(manual.volume, Decimal("0.10"))
        self.assertNotIn("EXNESS_ORPHAN_POSITION", alerts)
        self.assertEqual(json.loads(fake.get_flag(fix_key(at.date())))["status"], "submitted")

    def test_ambiguous_twins_alert_and_close_nothing(self):
        at = lon(2026, 12, 10, 16, 2)
        _clock, fake, broker, combo = world(at)
        _on(broker, close=True)
        alerts = []
        broker._on_alert = lambda kind, detail: alerts.append(
            (kind, detail.get("severity"), detail.get("reason")))
        fake.push_tick(Decimal("1.24790"), Decimal("1.24800"), at, symbol="GBPUSD")
        fake.set_flag(fix_key(at.date()), json.dumps({
            "status": "submitted", "exited": False, "symbol": "GBPUSD", "side": "LONG",
            "client_id": "combo-fix-2026-12-10-GBPUSD", "volume": "0.96", "position_id": None,
            "opened_at": at.isoformat(), "exit_at": (at + FIX_HOLD).isoformat()}))
        fake.positions = [
            Position("730507", "GBPUSD", "LONG", Decimal("0.96"), Decimal("1.24800"),
                     comment="", opened_at=at),
            Position("730508", "GBPUSD", "LONG", Decimal("0.96"), Decimal("1.24800"),
                     comment="", opened_at=at),
        ]
        with self.assertLogs("ai_floor.session_combo", level=logging.INFO) as logs:
            combo.tick(at, [])
        self.assertEqual(_closes(fake), [])
        self.assertEqual([row.ticket for row in fake.positions], ["730507", "730508"])
        self.assertIn(("EXNESS_ORPHAN_POSITION", "HIGH", "ambiguous"), alerts)
        self.assertIn("event=EXNESS_ORPHAN_POSITION", "\n".join(logs.output))
        self.assertEqual(json.loads(fake.get_flag(fix_key(at.date())))["status"], "submitted")
        combo.tick(at, [])
        self.assertEqual(alerts.count(("EXNESS_ORPHAN_POSITION", "HIGH", "ambiguous")), 1)
        self.assertEqual(_closes(fake), [])

    def test_orphan_flags_off_do_not_auto_close(self):
        at = lon(2026, 12, 10, 16, 2)
        _clock, fake, broker, combo = world(at)
        self.assertNotIn("AI_FLOOR_ORPHAN_AUTOCLOSE", broker._env)
        self.assertNotIn("AI_FLOOR_ORPHAN_RECONCILE", broker._env)
        fake.push_tick(Decimal("1.24790"), Decimal("1.24800"), at, symbol="GBPUSD")
        fake.set_flag(fix_key(at.date()), json.dumps({
            "status": "submitted", "exited": False, "symbol": "GBPUSD", "side": "LONG",
            "volume": "0.96", "position_id": "111", "opened_at": at.isoformat(),
            "exit_at": (at + FIX_HOLD).isoformat()}))
        fake.positions = [
            Position("111", "GBPUSD", "LONG", Decimal("0.96"), Decimal("1.24800"),
                     comment="combo-fix-2026-12-10-GBPUSD", opened_at=at),
            Position("222", "GBPUSD", "LONG", Decimal("0.96"), Decimal("1.24800"),
                     comment="", opened_at=at),
            Position("730599", "GBPUSD", "LONG", Decimal("0.10"), Decimal("1.24800"),
                     comment="", opened_at=at),
        ]
        combo.tick(at, [])
        self.assertEqual(_closes(fake), [])
        self.assertEqual({row.ticket for row in fake.positions}, {"111", "222", "730599"})

    def test_close_unlinked_stops_after_three_attempts(self):
        from execution.exness_transport import CommandResult, FakeExnessTransport
        at = lon(2026, 12, 10, 16, 2)

        class RejectClose(FakeExnessTransport):
            def submit(self, command):
                if command.kind == "CLOSE":
                    self.commands.append(command)
                    return CommandResult("REJECTED", command.idempotency_key, None, "rejected")
                return super().submit(command)

        clock, fake, broker, combo = world(at, transport=RejectClose())
        _on(broker, close=True)
        alerts = []
        broker._on_alert = lambda kind, detail: alerts.append(detail.get("reason"))
        fake.push_tick(Decimal("1.24790"), Decimal("1.24800"), at, symbol="GBPUSD")
        fake.set_flag(fix_key(at.date()), json.dumps({
            "status": "submitted", "exited": False, "symbol": "GBPUSD", "side": "LONG",
            "volume": "0.96", "position_id": "111", "opened_at": at.isoformat(),
            "exit_at": (at + FIX_HOLD).isoformat()}))
        fake.positions = [
            Position("111", "GBPUSD", "LONG", Decimal("0.96"), Decimal("1.24800"),
                     comment="combo-fix-2026-12-10-GBPUSD", opened_at=at),
            Position("222", "GBPUSD", "LONG", Decimal("0.96"), Decimal("1.24800"),
                     comment="", opened_at=at),
        ]
        for _step in range(4):
            combo.tick(at, [])
        self.assertEqual(_closes(fake), ["222", "222", "222"])
        self.assertIn("close_exhausted", alerts)
        self.assertEqual({row.ticket for row in fake.positions}, {"111", "222"})

    def test_truncated_combo_comment_is_adopted_when_the_book_matches(self):
        at = lon(2026, 12, 10, 16, 2)
        _clock, fake, broker, combo = world(at)
        _on(broker)
        fake.push_tick(Decimal("1.24790"), Decimal("1.24800"), at, symbol="GBPUSD")
        fake.set_flag(fix_key(at.date()), json.dumps({
            "status": "submitted", "exited": False, "symbol": "GBPUSD", "side": "LONG",
            "client_id": "combo-fix-2026-12-10-GBPUSD", "volume": "0.96", "position_id": None,
            "opened_at": at.isoformat(), "exit_at": (at + FIX_HOLD).isoformat(),
            "stop": "1.24500", "target": "1.25400"}))
        fake.positions = [Position(
            "730507", "GBPUSD", "LONG", Decimal("0.96"), Decimal("1.24800"),
            Decimal("1.24500"), Decimal("1.25400"), comment="combo-fi", opened_at=at)]
        combo.tick(at, [])
        saved = json.loads(fake.get_flag(fix_key(at.date())))
        self.assertEqual(saved["status"], "filled")
        self.assertEqual(saved["position_id"], "730507")
        self.assertEqual(_closes(fake), [])

    def test_middleware_accepts_published_book_without_source(self):
        """The ASGI route reads the published tickets. No ``source=`` is passed."""
        import asyncio
        import os
        import time
        from unittest.mock import patch
        from execution.exness_brakes import SqliteFlags
        from execution.live_book import publish_open_tickets
        from ui.auth import REMEMBER_COOKIE, issue_remember_token
        from ui.liquid.close_feed import CloseFeedMiddleware

        with tempfile.TemporaryDirectory() as folder:
            cuenta1 = Path(folder) / "cuenta1.db"
            cuenta2 = Path(folder) / "cuenta2.db"
            store1 = SqliteFlags(cuenta1)
            store2 = SqliteFlags(cuenta2)
            self.assertTrue(publish_open_tickets(store1, [_Row("730507")]))
            self.assertFalse(publish_open_tickets(store1, [_Row("730507")]))
            self.assertTrue(publish_open_tickets(store2, [_Row("730508"), _Row("730510")]))
            env = {
                "AI_FLOOR_ACCOUNT_2_ENABLED": "1",
                "AI_FLOOR_CUENTA1_MANUAL_CLOSE": "1",
                "AI_FLOOR_EXNESS_STATE_DB_PATH": str(cuenta1),
                "AI_FLOOR_EXNESS_STATE_DB_PATH_2": str(cuenta2),
                "AI_FLOOR_DASHBOARD_PASSWORD": "fixture-password-ok",
            }
            token = issue_remember_token("fixture-password-ok", int(time.time()))
            headers = [(b"cookie", f"{REMEMBER_COOKIE}={token}".encode()), (b"x-floor-action", b"cerrar")]

            def post(path, ticket, request_id):
                body = json.dumps({"confirm": "CERRAR", "ticket": ticket, "request_id": request_id}).encode()

                async def receive():
                    return {"type": "http.request", "body": body, "more_body": False}

                sent = []

                async def send(message):
                    sent.append(message)

                async def app(_scope, _receive, _send):
                    raise AssertionError("the close route must not fall through")

                scope = {"type": "http", "method": "POST", "path": path, "headers": headers,
                         "query_string": b""}
                with patch.dict(os.environ, env, clear=False):
                    asyncio.run(CloseFeedMiddleware(app)(scope, receive, send))
                raw = sent[-1]["body"]
                return sent[0]["status"], json.loads(raw.decode("utf-8"))

            status, payload = post("/cuentas/cuenta2/cierres", "730508", "a" * 32)
            self.assertEqual((status, payload["status"]), (202, "queued"))
            missing, detail = post("/cuentas/cuenta2/cierres", "730509", "b" * 32)
            self.assertEqual((missing, detail["error"]), (404, "ticket_not_open"))
            one, one_body = post("/cuentas/cuenta1/cierres", "730507", "c" * 32)
            self.assertEqual((one, one_body["status"]), (202, "queued"))
            crossed, crossed_body = post("/cuentas/cuenta1/cierres", "730508", "d" * 32)
            self.assertEqual((crossed, crossed_body["error"]), (404, "ticket_not_open"))
            book = _Book([_Row("730508"), _Row("730510")])
            closed = drain_one(env, book, cuenta="cuenta2")
            self.assertEqual(closed["status"], "closed")
            self.assertEqual(book.closed, ["730508"])
            self.assertEqual([row.ticket for row in book.open_trades()], ["730510"])
            self.assertTrue(publish_open_tickets(store2, book.open_trades()))
            self.assertFalse(publish_open_tickets(store2, book.open_trades()))
            self.assertEqual(open_tickets(env, cuenta="cuenta2"), {"730510"})
            self.assertEqual(open_tickets(env, cuenta="cuenta1"), {"730507"})


    def test_account1_os_environ_activates_orphan_reconcile(self):
        import os
        from unittest.mock import patch
        from execution.session_combo import orphan_autoclose_enabled, orphan_reconcile_enabled
        at = lon(2026, 12, 10, 16, 2)
        _clock, fake, broker, combo = world(at)
        fake.push_tick(Decimal("1.24790"), Decimal("1.24800"), at, symbol="GBPUSD")
        fake.set_flag(fix_key(at.date()), json.dumps({
            "status": "cancelled", "exited": False, "symbol": "GBPUSD", "side": "LONG",
            "client_id": "combo-fix-2026-12-10-GBPUSD", "volume": "0.96", "position_id": None,
            "opened_at": at.isoformat(), "stop": "1.24500", "target": "1.25400"}))
        fake.positions = [Position(
            "730507", "GBPUSD", "LONG", Decimal("0.96"), Decimal("1.24800"),
            Decimal("1.24500"), Decimal("1.25400"), comment="", opened_at=at)]
        with patch.dict(os.environ, {"AI_FLOOR_ORPHAN_RECONCILE": "0", "AI_FLOOR_ORPHAN_AUTOCLOSE": "0"}, clear=False):
            broker._env = os.environ
            self.assertFalse(orphan_reconcile_enabled(broker._env))
            combo.tick(at, [])
        self.assertEqual(json.loads(fake.get_flag(fix_key(at.date())))["status"], "cancelled")
        with patch.dict(os.environ, {"AI_FLOOR_ORPHAN_RECONCILE": "1", "AI_FLOOR_ORPHAN_AUTOCLOSE": "0"}, clear=False):
            broker._env = os.environ
            self.assertNotIsInstance(broker._env, dict)
            self.assertTrue(orphan_reconcile_enabled(broker._env))
            self.assertFalse(orphan_autoclose_enabled(broker._env))
            combo.tick(at, [])
        saved = json.loads(fake.get_flag(fix_key(at.date())))
        self.assertEqual(saved["status"], "filled")
        self.assertEqual(saved["position_id"], "730507")

    def test_autoclose_without_reconcile_skips_a_filled_leg(self):
        at = lon(2026, 12, 10, 16, 2)
        later = at + timedelta(seconds=30)
        clock, fake, broker, combo = world(at)
        broker._env["AI_FLOOR_ORPHAN_AUTOCLOSE"] = "1"
        self.assertNotEqual(broker._env.get("AI_FLOOR_ORPHAN_RECONCILE"), "1")
        fake.push_tick(Decimal("1.24790"), Decimal("1.24800"), later, symbol="GBPUSD")
        fake.push_tick(Decimal("1.24790"), Decimal("1.24800"), later)
        fake.set_flag(fix_key(at.date()), json.dumps({
            "status": "filled", "exited": False, "symbol": "GBPUSD", "side": "LONG",
            "volume": "0.96", "position_id": "111", "opened_at": at.isoformat(),
            "exit_at": (at + FIX_HOLD).isoformat()}))
        manual = Position("222", "GBPUSD", "LONG", Decimal("0.96"), Decimal("1.24800"),
                          comment="", opened_at=later)
        fake.positions = [
            Position("111", "GBPUSD", "LONG", Decimal("0.96"), Decimal("1.24800"),
                     comment="combo-fix-2026-12-10-GBPUSD", opened_at=at),
            manual,
        ]
        clock.at = later
        combo.tick(clock.at, [])
        self.assertEqual(_closes(fake), [])
        self.assertEqual(manual.volume, Decimal("0.96"))
        self.assertEqual({row.ticket for row in fake.positions}, {"111", "222"})

    def test_account1_cycle_closes_only_the_posted_ticket_and_off_does_nothing(self):
        import asyncio
        import os
        import time
        from types import SimpleNamespace
        from unittest.mock import patch
        from execution.exness_brakes import SqliteFlags
        from execution.live_book import publish_open_tickets
        from runtime.config import RuntimeConfig
        from runtime.service import OperationalRuntime
        from ui.auth import REMEMBER_COOKIE, issue_remember_token
        from ui.liquid.close_feed import CloseFeedMiddleware, decide
        at = lon(2026, 12, 10, 12, 0)
        with tempfile.TemporaryDirectory() as folder:
            state = Path(folder) / "cuenta1.db"
            other = Path(folder) / "cuenta2.db"
            store = SqliteFlags(state)
            SqliteFlags(other)
            publish_open_tickets(store, [_Row("730507"), _Row("730510")])
            base = {
                "AI_FLOOR_ACCOUNT_2_ENABLED": "1",
                "AI_FLOOR_EXNESS_STATE_DB_PATH": str(state),
                "AI_FLOOR_EXNESS_STATE_DB_PATH_2": str(other),
                "AI_FLOOR_DASHBOARD_PASSWORD": "fixture-password-ok",
                "AI_FLOOR_BROKER": "oanda",
                "AI_FLOOR_CUENTA1_MANUAL_CLOSE": "0",
            }
            token = issue_remember_token("fixture-password-ok", int(time.time()))
            headers = [(b"cookie", f"{REMEMBER_COOKIE}={token}".encode()), (b"x-floor-action", b"cerrar")]
            body = json.dumps({"confirm": "CERRAR", "ticket": "730507", "request_id": "e" * 32}).encode()
            with patch.dict(os.environ, base, clear=False):
                status, payload = decide("POST", "/cuentas/cuenta1/cierres", body, os.environ, headers)
            self.assertEqual((status, payload["error"]), (404, "cuenta_1_cierre_apagado"))
            book = _Book([_Row("730507"), _Row("730510")])

            class Session:
                def __init__(self):
                    self.broker = book

                def manage(self, when, bars=None):
                    return {}

            config = RuntimeConfig(db_path=Path(folder) / "trading.db", enabled_symbols=("EURUSD",),
                                   scheduler_enabled=True)
            runtime = OperationalRuntime(config, clock=lambda: at, broker_router=None,
                                         market_provider=SimpleNamespace())
            self.addCleanup(runtime.close)
            runtime.exness_session = Session()
            with patch.dict(os.environ, base, clear=False):
                runtime.manage_trade_duration(at)
            self.assertEqual(book.closed, [])
            on = dict(base)
            on["AI_FLOOR_CUENTA1_MANUAL_CLOSE"] = "1"
            with patch.dict(os.environ, on, clear=False):
                sent = []

                async def receive():
                    return {"type": "http.request", "body": body, "more_body": False}

                async def send(message):
                    sent.append(message)

                async def app(_scope, _receive, _send):
                    raise AssertionError("close route fell through")

                scope = {"type": "http", "method": "POST", "path": "/cuentas/cuenta1/cierres",
                         "headers": headers, "query_string": b""}
                asyncio.run(CloseFeedMiddleware(app)(scope, receive, send))
                self.assertEqual(sent[0]["status"], 202)
                unknown = json.dumps({"confirm": "CERRAR", "ticket": "730599", "request_id": "f" * 32}).encode()

                async def receive_unknown():
                    return {"type": "http.request", "body": unknown, "more_body": False}

                sent.clear()
                asyncio.run(CloseFeedMiddleware(app)(scope, receive_unknown, send))
                self.assertEqual(json.loads(sent[-1]["body"].decode("utf-8"))["error"], "ticket_not_open")
                runtime.manage_trade_duration(at)
            self.assertEqual(book.closed, ["730507"])
            self.assertEqual([row.ticket for row in book.open_trades()], ["730510"])

    def test_manage_publishes_tickets_once_per_change(self):
        from test_exness_m5 import armed, session
        at = lon(2026, 12, 10, 12, 0)
        clock, fake, live = session(at, armed(**{"AI_FLOOR_EXNESS_M5_FEED": "0"}))
        fake.push_tick(Decimal("1.24790"), Decimal("1.24800"), at, symbol="GBPUSD")
        fake.positions = [Position("730507", "GBPUSD", "LONG", Decimal("0.96"), Decimal("1.24800"), comment="")]
        live.manage(at)
        self.assertEqual(json.loads(fake.get_flag("exness_open_tickets")), ["730507"])
        writes = []
        original = fake.set_flag

        def counted(key, value):
            if key == "exness_open_tickets":
                writes.append(value)
            return original(key, value)

        fake.set_flag = counted
        clock.at = at + timedelta(seconds=31)
        fake.push_tick(Decimal("1.24790"), Decimal("1.24800"), clock.at, symbol="GBPUSD")
        live.manage(clock.at)
        self.assertEqual(writes, [])

    def test_thursday_noon_tick_and_poll_close_only_the_queued_ticket(self):
        """Thursday 12:00 ET is in the New York session and outside both entry windows."""
        import os
        from datetime import datetime
        from types import SimpleNamespace
        from unittest.mock import patch
        from zoneinfo import ZoneInfo
        from execution.exness_brakes import SqliteFlags
        from execution.live_book import publish_open_tickets
        from execution.manual_close import enqueue
        from execution.session_combo import entry_window
        from runtime.config import RuntimeConfig
        from runtime.scheduler import Scheduler, session_names
        from runtime.service import OperationalRuntime
        at = datetime(2026, 12, 10, 12, 0, tzinfo=ZoneInfo("America/New_York"))
        self.assertIn("NEW_YORK", session_names(at))
        self.assertFalse(entry_window(at))
        with tempfile.TemporaryDirectory() as folder:
            state = Path(folder) / "cuenta1.db"
            store = SqliteFlags(state)
            publish_open_tickets(store, [_Row("730507"), _Row("730510")])
            base = {
                "AI_FLOOR_EXNESS_STATE_DB_PATH": str(state),
                "AI_FLOOR_BROKER": "oanda",
                "AI_FLOOR_CUENTA1_MANUAL_CLOSE": "0",
            }
            queued = enqueue(base, ticket="730507", request_id="a" * 32, now=at, cuenta="cuenta1")
            self.assertEqual(queued["status"], "queued")
            book = _Book([_Row("730507"), _Row("730510")])

            class Session:
                def __init__(self):
                    self.broker = book

                def manage(self, when, bars=None):
                    raise AssertionError("noon must not manage the combo")

            config = RuntimeConfig(db_path=Path(folder) / "trading.db", enabled_symbols=("EURUSD",),
                                   scheduler_enabled=True)
            runtime = OperationalRuntime(config, clock=lambda: at, broker_router=None,
                                         market_provider=SimpleNamespace())
            runtime.exness_session = Session()
            runtime.run_cycle = lambda symbol, slot: "DUPLICATE"
            try:
                with patch.dict(os.environ, base, clear=False):
                    Scheduler(runtime, lambda: at).tick()
                    runtime.process_operator_requests(at)
                    self.assertIsNone(runtime.pace_exness(at))
                self.assertEqual(book.closed, [])
                on = dict(base)
                on["AI_FLOOR_CUENTA1_MANUAL_CLOSE"] = "1"
                with patch.dict(os.environ, on, clear=False):
                    self.assertIsNone(runtime.pace_exness(at))
                    self.assertEqual(book.closed, [])
                    runtime.process_operator_requests(at)
                    self.assertEqual(book.closed, ["730507"])
                    self.assertEqual([row.ticket for row in book.open_trades()], ["730510"])
                    again = enqueue(on, ticket="730510", request_id="b" * 32, now=at, cuenta="cuenta1")
                    self.assertEqual(again["status"], "queued")
                    Scheduler(runtime, lambda: at).tick()
                self.assertEqual(book.closed, ["730507", "730510"])
            finally:
                runtime.close()

    def test_cuenta1_button_renders_only_when_flag_is_on_and_posts_its_route(self):
        import asyncio
        import os
        import time
        from datetime import datetime, timezone
        from unittest.mock import patch
        from ui.auth import REMEMBER_COOKIE, issue_remember_token
        from ui.liquid.accounts_panel import render_enabled
        from ui.liquid.close_feed import CloseFeedMiddleware
        from ui.liquid.page import load, render
        when = datetime(2026, 12, 10, 17, 0, tzinfo=timezone.utc)
        snap = {
            "account_state": {"balance": "31000", "equity": "31000", "currency": "USC"},
            "positions": [{
                "position_id": "730507", "instrument": "USDJPY", "side": "SHORT",
                "volume": "0.10", "open_price": "157.200",
            }],
            "orders": [],
        }
        with tempfile.TemporaryDirectory() as folder:
            state = Path(folder) / "cuenta1.db"
            other = Path(folder) / "cuenta2.db"
            state.write_bytes(b"")
            other.write_bytes(b"")
            base = {
                "AI_FLOOR_ACCOUNT_2_ENABLED": "1",
                "AI_FLOOR_EXNESS_STATE_DB_PATH": str(state),
                "AI_FLOOR_EXNESS_STATE_DB_PATH_2": str(other),
                "AI_FLOOR_DASHBOARD_PASSWORD": "fixture-password-ok",
                "AI_FLOOR_BROKER": "exness",
            }
            view = load(env=base, now=when, snapshot=snap, live_reader=None)
            self.assertEqual(view["positions"]["rows"][0]["ticket"], "730507")

            class App:
                def __init__(self):
                    self.session_state = {}
                    self.query_params = {"cuenta": "cuenta1", "tab": "Posiciones"}
                    self.drawn = []

                def markdown(self, body, **kwargs):
                    self.drawn.append(body)

                def html(self, body, **kwargs):
                    self.drawn.append(body)

                def fragment(self, **kwargs):
                    def wrap(fn):
                        def inner():
                            fn()
                        return inner
                    return wrap

            def paint(env):
                app = App()
                with patch.dict(os.environ, env, clear=False), patch("ui.liquid.page.load", return_value=view):
                    render_enabled(app, "Posiciones")
                return "".join(app.drawn)

            off = paint(base)
            explicit = paint({**base, "AI_FLOOR_CUENTA1_MANUAL_CLOSE": "0"})
            button = '<button type="button" class="close-now"'
            self.assertEqual(off, explicit)
            self.assertNotIn(button, off)
            self.assertNotIn("Cerrar ahora", off)
            shown = paint({**base, "AI_FLOOR_CUENTA1_MANUAL_CLOSE": "1"})
            self.assertIn(button, shown)
            self.assertIn(">Cerrar ahora<", shown)
            self.assertIn('data-ticket="730507"', shown)
            solo = App()
            solo.query_params = {"tab": "Posiciones"}
            hidden = {key: value for key, value in base.items() if key != "AI_FLOOR_ACCOUNT_2_ENABLED"}
            hidden["AI_FLOOR_ACCOUNT_2_ENABLED"] = "0"
            with patch.dict(os.environ, hidden, clear=False), patch("ui.liquid.page.load", return_value=view):
                render(solo, "Posiciones")
            quiet = "".join(solo.drawn)
            self.assertNotIn('<button type="button" class="close-now"', quiet)
            solo.drawn.clear()
            hidden["AI_FLOOR_CUENTA1_MANUAL_CLOSE"] = "1"
            with patch.dict(os.environ, hidden, clear=False), patch("ui.liquid.page.load", return_value=view):
                render(solo, "Posiciones")
            self.assertIn('<button type="button" class="close-now"', "".join(solo.drawn))
            script = Path("ui/static/liquid/panel.js").read_text(encoding="utf-8")
            self.assertIn('var path = "/cuentas/" + cuenta + "/cierres"', script)
            from execution.exness_brakes import SqliteFlags
            from execution.live_book import publish_open_tickets
            publish_open_tickets(SqliteFlags(state), [_Row("730507")])
            token = issue_remember_token("fixture-password-ok", int(time.time()))
            headers = [(b"cookie", f"{REMEMBER_COOKIE}={token}".encode()), (b"x-floor-action", b"cerrar")]
            body = json.dumps({"confirm": "CERRAR", "ticket": "730507", "request_id": "c" * 32}).encode()
            sent = []

            async def receive():
                return {"type": "http.request", "body": body, "more_body": False}

            async def send(message):
                sent.append(message)

            async def app(_scope, _receive, _send):
                raise AssertionError("close route fell through")

            scope = {"type": "http", "method": "POST", "path": "/cuentas/cuenta1/cierres",
                     "headers": headers, "query_string": b""}
            with patch.dict(os.environ, {**base, "AI_FLOOR_CUENTA1_MANUAL_CLOSE": "1"}, clear=False):
                asyncio.run(CloseFeedMiddleware(app)(scope, receive, send))
            self.assertEqual(sent[0]["status"], 202)
            self.assertEqual(scope["path"], "/cuentas/cuenta1/cierres")


def datetime_from(value):
    from datetime import datetime
    return datetime.fromisoformat(value)


if __name__ == "__main__":
    unittest.main()
