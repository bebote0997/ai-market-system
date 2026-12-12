"""C-1 and C-4: the Exness book, not the comment or the combo flag, owns the open ticket."""
from datetime import timedelta
from decimal import Decimal
import json
import logging
from pathlib import Path
import tempfile
import unittest

from execution.exness_transport import Position
from execution.live_book import live_open_positions
from execution.manual_close import drain_one, open_tickets
from execution.session_combo import FIX_HOLD, fix_key
from test_session_combo import bar, lon, world
from ui.liquid.close_feed import decide


def _unknown(lots="0.96"):
    return type("R", (), {"status": "UNKNOWN", "reason": "accepted", "broker_ref": "op-not-a-ticket"})(), Decimal(lots)


def _closes(fake):
    return [command.position_ref for command in fake.commands if command.kind == "CLOSE"]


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
        clock, fake, _broker, combo = world(at)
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
        clock, fake, _broker, combo = world(at)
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

        clock, fake, broker, combo = world(at)
        alerts = []
        broker._on_alert = lambda kind, detail: alerts.append(
            (kind, detail.get("severity"), detail.get("reason"), detail.get("ticket")))
        fake.push_tick(Decimal("1.24790"), Decimal("1.24800"), at, symbol="GBPUSD")
        fake.set_flag(fix_key(at.date()), json.dumps({
            "status": "submitted", "exited": False, "symbol": "GBPUSD", "side": "LONG",
            "client_id": "combo-fix-2026-12-10-GBPUSD", "volume": "0.96", "position_id": None,
            "opened_at": at.isoformat(), "exit_at": (at + FIX_HOLD).isoformat()}))
        fake.positions = [
            Position("730599", "GBPUSD", "LONG", Decimal("0.10"), Decimal("1.24800"),
                     comment="", opened_at=at),
            Position("730600", "GBPUSD", "LONG", Decimal("0.10"), Decimal("1.24800"),
                     comment="desk-note", opened_at=at),
        ]
        with self.assertLogs("ai_floor.session_combo", level=logging.INFO) as logs:
            combo.tick(at, [])
        self.assertEqual(_closes(fake), ["730599"])
        self.assertEqual([row.ticket for row in fake.positions], ["730600"])
        self.assertIn(("EXNESS_ORPHAN_POSITION", "HIGH", "unlinked", "730599"), alerts)
        self.assertIn("event=EXNESS_ORPHAN_POSITION", "\n".join(logs.output))
        self.assertEqual(json.loads(fake.get_flag(fix_key(at.date())))["status"], "submitted")
        combo.tick(at, [])
        self.assertEqual(alerts.count(("EXNESS_ORPHAN_POSITION", "HIGH", "unlinked", "730599")), 1)
        self.assertEqual(_closes(fake), ["730599"])
        self.assertEqual([row.ticket for row in fake.positions], ["730600"])

    def test_enter_shared_adopts_and_closes_ack_unconfirmed_orphan(self):
        """Cuenta 2 uses enter_shared. A later done flag does not hide the live ticket."""
        at = lon(2026, 12, 10, 16, 2)
        opened = at - timedelta(seconds=12)
        clock, fake, _broker, combo = world(at)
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

    def test_open_tickets_lists_exness_book_without_combo_flag_and_closes_only_that_ticket(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "cuenta2.db"
            env = {
                "AI_FLOOR_ACCOUNT_ROLE": "cuenta2",
                "AI_FLOOR_ACCOUNT_2_ENABLED": "1",
                "AI_FLOOR_EXNESS_STATE_DB_PATH": str(path),
                "AI_FLOOR_DASHBOARD_PASSWORD": "fixture-password-ok",
            }
            book = _Book([_Row("730507", "GBPUSD", "LONG"), _Row("730508", "EURUSD", "SHORT")])
            self.assertEqual(live_open_positions(book), book.positions)
            self.assertEqual(open_tickets(env), set())
            self.assertEqual(open_tickets(env, book), {"730507", "730508"})
            import time
            from ui.auth import REMEMBER_COOKIE, issue_remember_token
            token = issue_remember_token("fixture-password-ok", int(time.time()))
            headers = [(b"cookie", f"{REMEMBER_COOKIE}={token}".encode()), (b"x-floor-action", b"cerrar")]
            body = json.dumps({"confirm": "CERRAR", "ticket": "730507", "request_id": "a" * 32}).encode()
            status, payload = decide("POST", "/cuentas/cuenta2/cierres", body, env, headers, source=book)
            self.assertEqual((status, payload["status"]), (202, "queued"))
            other = json.dumps({"confirm": "CERRAR", "ticket": "730509", "request_id": "b" * 32}).encode()
            missing, detail = decide("POST", "/cuentas/cuenta2/cierres", other, env, headers, source=book)
            self.assertEqual((missing, detail["error"]), (404, "ticket_not_open"))
            closed = drain_one(env, book)
            self.assertEqual(closed["status"], "closed")
            self.assertEqual(book.closed, ["730507"])
            self.assertEqual([row.ticket for row in book.open_trades()], ["730508"])
            self.assertEqual(open_tickets(env, book), {"730508"})


def datetime_from(value):
    from datetime import datetime
    return datetime.fromisoformat(value)


if __name__ == "__main__":
    unittest.main()
