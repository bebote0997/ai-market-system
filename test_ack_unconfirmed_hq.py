"""HQ reproductions: Dec 16 ack_unconfirmed with a live Exness ticket and an empty comment."""
from datetime import timedelta
from decimal import Decimal
import json
import logging
import unittest

from execution.exness_transport import Position
from execution.session_combo import FIX_HOLD, fix_key, london_key
from test_session_combo import bar, lon, ny, world


def _unknown(lots):
    return type("R", (), {"status": "UNKNOWN", "reason": "accepted", "broker_ref": "op-not-a-ticket"})(), Decimal(lots)


def _closes(fake):
    return [command.position_ref for command in fake.commands if command.kind == "CLOSE"]


class AckUnconfirmedHqTests(unittest.TestCase):
    def test_dec16_gbpusd_fix_ack_unconfirmed_adopts_and_closes_at_fix_30m(self):
        """16 Dec Fix: COMMIT_ABORTED ack_unconfirmed, ticket 845182, comment empty, close at fix_30m."""
        signal_at = lon(2026, 12, 16, 16, 0)
        opened = signal_at + timedelta(seconds=15)
        abort_at = signal_at + timedelta(seconds=29)
        bars = [
            bar(lon(2026, 12, 16, 15, 45), "1.27200", "1.27220", "1.26980", "1.27100", "GBPUSD"),
            bar(lon(2026, 12, 16, 15, 55), "1.27100", "1.27100", "1.26980", "1.27000", "GBPUSD"),
        ]
        clock, fake, broker, combo = world(abort_at)
        alerts = []
        broker._on_alert = lambda kind, detail: alerts.append((kind, detail.get("reason"), detail.get("ticket")))
        fake.push_tick(Decimal("1.27406"), Decimal("1.27416"), abort_at, symbol="GBPUSD")
        combo._send = lambda *_args: _unknown("0.97")
        with self.assertLogs("ai_floor.session_combo", level=logging.INFO) as logs:
            combo.tick(abort_at, bars)
        text = "\n".join(logs.output)
        self.assertIn("COMMIT_ABORTED", text)
        self.assertIn("reason=ack_unconfirmed", text)
        self.assertIn("symbol=GBPUSD", text)
        saved = json.loads(fake.get_flag(fix_key(abort_at.date())))
        self.assertEqual(saved["status"], "submitted")
        self.assertIsNone(saved.get("position_id"))
        fake.positions.append(Position(
            "845182", "GBPUSD", "LONG", Decimal("0.97"), Decimal("1.27416"),
            Decimal("1.27108"), Decimal("1.28008"), comment="", opened_at=opened))
        clock.at = abort_at + timedelta(seconds=30)
        fake.push_tick(Decimal("1.27406"), Decimal("1.27416"), clock.at, symbol="GBPUSD")
        fake.push_tick(Decimal("1.27406"), Decimal("1.27416"), clock.at)
        with self.assertLogs("ai_floor.session_combo", level=logging.INFO) as logs:
            combo.tick(clock.at, bars)
        adopted = json.loads(fake.get_flag(fix_key(abort_at.date())))
        self.assertEqual(adopted["status"], "filled")
        self.assertEqual(adopted["position_id"], "845182")
        self.assertIn("event=ACK_ADOPTED", "\n".join(logs.output))
        self.assertIn("reason=ack_unconfirmed", "\n".join(logs.output))
        self.assertIn(("EXNESS_ACK_ADOPTED", "ack_unconfirmed", "845182"), alerts)
        exit_at = abort_at + FIX_HOLD
        clock.at = exit_at
        fake.push_tick(Decimal("1.27390"), Decimal("1.27400"), clock.at, symbol="GBPUSD")
        fake.push_tick(Decimal("1.27390"), Decimal("1.27400"), clock.at)
        with self.assertLogs("ai_floor.session_combo", level=logging.INFO) as logs:
            combo.tick(clock.at, bars)
        self.assertIn("reason=fix_30m", "\n".join(logs.output))
        self.assertEqual(_closes(fake), ["845182"])
        self.assertEqual(fake.positions, [])
        done = json.loads(fake.get_flag(fix_key(abort_at.date())))
        self.assertEqual(done["status"], "done")
        self.assertEqual(done["exit_reason"], "fix_30m")

    def test_dec16_usdjpy_london_ack_unconfirmed_adopts_and_closes_at_london_1100(self):
        """16 Dec London: COMMIT_ABORTED ack_unconfirmed, ticket 837859, comment empty, close at london_1100."""
        day = ny(2026, 12, 16, 2, 12).date()
        entry_at = ny(2026, 12, 16, 2, 12)
        opened = entry_at + timedelta(seconds=15)
        abort_at = entry_at + timedelta(seconds=26)
        from test_session_combo import cover_asian, range_window
        start, end = range_window(day)
        bars = cover_asian(day, [
            bar(start, "161.900", "162.068", "161.900", "161.950"),
            bar(end - timedelta(minutes=5), "161.800", "161.820", "161.679", "161.800"),
        ])
        bars = [item if item.low >= Decimal("161.679") else bar(
            item.open_time, "161.900", "161.920", "161.800", "161.900") for item in bars]
        bars.append(bar(ny(2026, 12, 16, 2, 10), "162.000", "162.080", "161.990", "162.072"))
        clock, fake, broker, combo = world(abort_at)
        alerts = []
        broker._on_alert = lambda kind, detail: alerts.append((kind, detail.get("reason"), detail.get("ticket")))
        fake.push_tick(Decimal("162.070"), Decimal("162.072"), abort_at)
        combo._send = lambda *_args: _unknown("1.23")
        with self.assertLogs("ai_floor.session_combo", level=logging.INFO) as logs:
            combo.tick(abort_at, bars)
        text = "\n".join(logs.output)
        self.assertIn("reason=ack_unconfirmed", text)
        self.assertIn("symbol=USDJPY", text)
        saved = json.loads(fake.get_flag(london_key(day)))
        self.assertEqual(saved["status"], "submitted")
        self.assertIsNone(saved.get("position_id"))
        fake.positions.append(Position(
            "837859", "USDJPY", "LONG", Decimal("1.23"), Decimal("162.072"),
            Decimal("161.679"), Decimal("162.849"), comment="", opened_at=opened))
        clock.at = abort_at + timedelta(seconds=30)
        fake.push_tick(Decimal("162.070"), Decimal("162.072"), clock.at)
        with self.assertLogs("ai_floor.session_combo", level=logging.INFO) as logs:
            combo.tick(clock.at, bars)
        adopted = json.loads(fake.get_flag(london_key(day)))
        self.assertEqual(adopted["status"], "filled")
        self.assertEqual(adopted["position_id"], "837859")
        self.assertIn("event=ACK_ADOPTED", "\n".join(logs.output))
        self.assertIn(("EXNESS_ACK_ADOPTED", "ack_unconfirmed", "837859"), alerts)
        clock.at = ny(2026, 12, 16, 11, 0)
        fake.push_tick(Decimal("162.100"), Decimal("162.102"), clock.at)
        with self.assertLogs("ai_floor.session_combo", level=logging.INFO) as logs:
            combo.tick(clock.at, bars)
        self.assertIn("reason=london_1100", "\n".join(logs.output))
        self.assertEqual(_closes(fake), ["837859"])
        self.assertEqual(fake.positions, [])
        done = json.loads(fake.get_flag(london_key(day)))
        self.assertEqual(done["status"], "done")
        self.assertEqual(done["exit_reason"], "london_1100")

    def test_fix_book_backup_closes_when_the_leg_stays_submitted(self):
        """If adoption never stored the id, the Fix book backup still closes the one matching ticket."""
        at = lon(2026, 12, 16, 16, 0)
        clock, fake, broker, combo = world(at)
        alerts = []
        broker._on_alert = lambda kind, detail: alerts.append(kind)
        fake.push_tick(Decimal("1.27406"), Decimal("1.27416"), at, symbol="GBPUSD")
        fake.set_flag(fix_key(at.date()), json.dumps({
            "status": "submitted", "exited": False, "symbol": "GBPUSD", "side": "LONG",
            "client_id": "combo-fix-2026-12-16-GBPUSD", "volume": "0.10", "position_id": None,
            "opened_at": at.isoformat(), "exit_at": (at + FIX_HOLD).isoformat()}))
        fake.positions = [Position(
            "845182", "GBPUSD", "LONG", Decimal("0.97"), Decimal("1.27416"),
            Decimal("1.27108"), Decimal("1.28008"), comment="", opened_at=at + timedelta(seconds=15))]
        clock.at = at + FIX_HOLD
        fake.push_tick(Decimal("1.27390"), Decimal("1.27400"), clock.at, symbol="GBPUSD")
        fake.push_tick(Decimal("1.27390"), Decimal("1.27400"), clock.at)
        combo.tick(clock.at, [])
        self.assertEqual(_closes(fake), ["845182"])
        self.assertEqual(fake.positions, [])


class ProtectionUnknownTests(unittest.TestCase):
    def test_protection_replace_unknown_verifies_the_book_and_does_not_close(self):
        from execution.exness_transport import CommandResult, FakeExnessTransport
        sent = ny(2026, 12, 17, 11, 0)
        clock, fake, broker, combo = world(sent, transport=FakeExnessTransport())
        fake.positions.append(Position(
            "845182", "GBPUSD", "LONG", Decimal("0.97"), Decimal("1.27416"),
            comment="combo-fix-2026-12-17-GBPUSD", opened_at=sent))
        fake.set_flag(fix_key(sent.date()), json.dumps({
            "status": "filled", "client_id": "combo-fix-2026-12-17-GBPUSD",
            "exit_at": (sent + FIX_HOLD).isoformat(), "exited": False,
            "symbol": "GBPUSD", "side": "LONG", "position_id": "845182",
            "stop": "1.27108", "target": "1.28008", "opened_at": sent.isoformat(),
            "sltp_sent": "845182", "protection_after": sent.isoformat(),
            "protection_retry_done": False}))
        fake.set_flag("sltp_sent_845182", "1")
        fake.push_tick(Decimal("1.27406"), Decimal("1.27416"), sent, symbol="GBPUSD")
        fake.push_tick(Decimal("1.27406"), Decimal("1.27416"), sent)

        original = broker.replace_protection

        def unknown_then_book(ticket, stop, target, *, client_id):
            held = fake.positions[0]
            fake.positions[0] = Position(
                held.ticket, held.symbol, held.side, held.volume, held.price,
                stop, target, held.comment, held.opened_at)
            return CommandResult("UNKNOWN", client_id, ticket, "accepted")

        broker.replace_protection = unknown_then_book
        later = sent + timedelta(minutes=1)
        clock.at = later
        fake.push_tick(Decimal("1.27406"), Decimal("1.27416"), later, symbol="GBPUSD")
        fake.push_tick(Decimal("1.27406"), Decimal("1.27416"), later)
        with self.assertLogs("ai_floor.session_combo", level=logging.INFO) as logs:
            combo.tick(later, [])
        text = "\n".join(logs.output)
        self.assertIn("PROTECTION_REPLACE", text)
        self.assertIn("status=UNKNOWN", text)
        self.assertIn("PROTECTION_VERIFIED", text)
        self.assertEqual([c.kind for c in fake.commands if c.kind == "CLOSE"], [])
        self.assertEqual(fake.positions[0].stop, Decimal("1.27108"))
        broker.replace_protection = original

    def test_protection_replace_unknown_alerts_when_the_book_still_has_no_stop(self):
        from execution.exness_transport import CommandResult, FakeExnessTransport
        sent = ny(2026, 12, 17, 11, 0)
        clock, fake, broker, combo = world(sent, transport=FakeExnessTransport())
        alerts = []
        broker._on_alert = lambda kind, detail: alerts.append((kind, detail.get("reason")))
        fake.positions.append(Position(
            "845182", "GBPUSD", "LONG", Decimal("0.97"), Decimal("1.27416"),
            comment="combo-fix-2026-12-17-GBPUSD", opened_at=sent))
        fake.set_flag(fix_key(sent.date()), json.dumps({
            "status": "filled", "client_id": "combo-fix-2026-12-17-GBPUSD",
            "exit_at": (sent + FIX_HOLD).isoformat(), "exited": False,
            "symbol": "GBPUSD", "side": "LONG", "position_id": "845182",
            "stop": "1.27108", "target": "1.28008", "opened_at": sent.isoformat(),
            "sltp_sent": "845182", "protection_after": sent.isoformat(),
            "protection_retry_done": False}))
        fake.set_flag("sltp_sent_845182", "1")

        def stay_unknown(ticket, stop, target, *, client_id):
            return CommandResult("UNKNOWN", client_id, ticket, "accepted")

        broker.replace_protection = stay_unknown
        later = sent + timedelta(minutes=1)
        clock.at = later
        fake.push_tick(Decimal("1.27406"), Decimal("1.27416"), later, symbol="GBPUSD")
        fake.push_tick(Decimal("1.27406"), Decimal("1.27416"), later)
        with self.assertLogs("ai_floor.session_combo", level=logging.INFO) as logs:
            combo.tick(later, [])
        self.assertIn("status=UNKNOWN", "\n".join(logs.output))
        self.assertIn(("EXNESS_PROTECTION_UNKNOWN", "replace_unknown"), alerts)
        self.assertEqual([c.kind for c in fake.commands if c.kind == "CLOSE"], [])
        self.assertEqual(len(fake.positions), 1)


if __name__ == "__main__":
    unittest.main()
