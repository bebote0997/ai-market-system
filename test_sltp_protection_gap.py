"""SL/TP replace must never leave a combo position without a stop."""
from datetime import timedelta
from decimal import Decimal
import hashlib
import json
import logging
from pathlib import Path
import subprocess
import unittest

from execution.broker_port import BrokerBalance
from execution.exness_transport import CommandResult, FakeExnessTransport, Position, WorkingOrder
from execution.session_combo import FIX_HOLD, london_key, target_at_two_r
from test_session_combo import Clock, env_armed, fix_bars, lon, ny, range_pair, bar, world


ROOT = Path(__file__).resolve().parent


class SltpLiveTransport(FakeExnessTransport):
    """Live-like book: SL/TP live on ``sltp`` orders. ACK ``broker_ref`` is the operation_id."""

    def __init__(self, *, clock=None, show_new_sltp=False, slip=None, late_sltp=False):
        super().__init__(clock=clock)
        self.show_new_sltp = show_new_sltp
        self.late_sltp = late_sltp
        self.slip = slip
        self._op = 0
        self.naked = []
        self._late_orders = []

    def reveal_late_sltp(self):
        self.orders.extend(self._late_orders)
        self._late_orders = []

    def _operation_id(self):
        self._op += 1
        return f"op-{self._op}"

    def _sltp_for(self, ticket):
        found = [order for order in self.orders
                 if getattr(order, "kind", "") == "sltp" and str(getattr(order, "position_id", "")) == str(ticket)]
        return found[-1] if found else None

    def _mapped_positions(self):
        mapped = []
        for row in self.positions:
            sltp = self._sltp_for(row.ticket)
            stop = None if sltp is None else (sltp.stop if sltp.stop is not None else sltp.price)
            target = None if sltp is None else sltp.target
            mapped.append(Position(row.ticket, row.symbol, row.side, row.volume, row.price,
                                   stop, target, row.comment, row.opened_at, row.profit))
        return mapped

    def read_state(self):
        book = super().read_state()
        positions = tuple(self._mapped_positions())
        for row in positions:
            if row.stop is None:
                self.naked.append(row.ticket)
        sltp_ids = tuple((order.ticket, order.position_id) for order in self.orders
                         if getattr(order, "kind", "") == "sltp" and order.position_id)
        return type(book)(book.balance, positions, book.orders, book.instruments, book.specs, book.quotes,
                          book.currency, orders_present=book.orders_present, sltp_ids=sltp_ids)

    def submit(self, command):
        prior = self._done.get(command.idempotency_key)
        if prior is not None:
            return prior
        self._seq += 1
        ref = str(self._seq)
        if command.kind == "MARKET":
            fill = command.price if self.slip is None else command.price + self.slip
            self.positions.append(Position(ref, command.symbol, command.side, command.volume, fill,
                                           None, None, command.idempotency_key, self._clock()))
            sltp_id = f"sltp-{ref}"
            self.orders.append(WorkingOrder(sltp_id, command.symbol, command.side, command.volume,
                                            command.stop or command.price, command.stop, command.target,
                                            "sltp", ref))
            result = CommandResult("UNKNOWN", command.idempotency_key, self._operation_id(), "accepted")
        elif command.kind == "MODIFY":
            held = next((row for row in self.positions if row.ticket == command.position_ref), None)
            if held is not None and (self.show_new_sltp or self.late_sltp):
                order = WorkingOrder(
                    f"sltp-new-{ref}", held.symbol, held.side, held.volume,
                    command.stop or held.price, command.stop, command.target, "sltp", held.ticket)
                if self.late_sltp:
                    self._late_orders.append(order)
                else:
                    self.orders.append(order)
            result = CommandResult("UNKNOWN", command.idempotency_key, self._operation_id(), "accepted")
        elif command.kind == "CANCEL":
            before = len(self.orders)
            self.orders = [order for order in self.orders if order.ticket != command.position_ref]
            result = (CommandResult("ACCEPTED", command.idempotency_key, command.position_ref, "cancelled")
                      if len(self.orders) != before
                      else CommandResult("REJECTED", command.idempotency_key, None, "order_not_found"))
        else:
            return FakeExnessTransport.submit(self, command)
        self._done[command.idempotency_key] = result
        self.commands.append(command)
        if any(row.stop is None for row in self._mapped_positions()):
            self.naked.append("after-" + command.kind)
        return result


def _role_env(role):
    env = env_armed()
    if role == "cuenta2":
        env = dict(env)
        env["AI_FLOOR_ACCOUNT_ROLE"] = "cuenta2"
    return env


def _live_world(at, role="cuenta1", **transport_kw):
    transport = SltpLiveTransport(clock=Clock(at), **transport_kw)
    clock, fake, broker, combo = world(at, env=_role_env(role), transport=transport)
    fake.balance = BrokerBalance(Decimal("500"), Decimal("500"), Decimal("0"), "USD")
    return clock, fake, broker, combo


def _cancels(fake):
    return [command.position_ref for command in fake.commands if command.kind == "CANCEL"]


def _original_sltp(fake, ticket):
    return f"sltp-{ticket}"


def _main_paper_contracts():
    """Bytes of ``runtime/paper_contracts.py`` on main. CI checkouts often lack ``origin/main``."""
    for ref in ("origin/main", "main", "ae013505"):
        shown = subprocess.run(
            ["git", "show", f"{ref}:runtime/paper_contracts.py"],
            cwd=ROOT, capture_output=True)
        if shown.returncode == 0 and shown.stdout:
            return shown.stdout
    fetched = subprocess.run(
        ["git", "fetch", "--depth=1", "origin", "main"],
        cwd=ROOT, capture_output=True)
    if fetched.returncode == 0:
        for ref in ("origin/main", "FETCH_HEAD"):
            shown = subprocess.run(
                ["git", "show", f"{ref}:runtime/paper_contracts.py"],
                cwd=ROOT, capture_output=True)
            if shown.returncode == 0 and shown.stdout:
                return shown.stdout
    return None


class PaperContractsUnchangedTests(unittest.TestCase):
    def test_paper_contracts_are_byte_identical_to_origin_main(self):
        current = (ROOT / "runtime" / "paper_contracts.py").read_bytes()
        baseline = _main_paper_contracts()
        self.assertIsNotNone(baseline, "main paper_contracts.py is unavailable for the hash compare")
        self.assertEqual(hashlib.sha256(current).hexdigest(), hashlib.sha256(baseline).hexdigest())
        self.assertEqual(current, baseline)


class FixSkipReplaceTests(unittest.TestCase):
    def _assert_fix_keeps_original_when_only_tp_differs(self, role):
        at = lon(2026, 12, 29, 16, 0)
        clock, fake, _broker, combo = _live_world(at, role=role, slip=Decimal("0.00010"))
        fake.push_tick(Decimal("1.25150"), Decimal("1.25160"), at, symbol="GBPUSD")
        combo.tick(at, fix_bars("GBPUSD", "1.25150", at))
        self.assertEqual(len(fake.positions), 1)
        ticket = fake.positions[0].ticket
        original = _original_sltp(fake, ticket)
        self.assertEqual(_cancels(fake), [])
        self.assertTrue(any(order.ticket == original for order in fake.orders))
        book_tp = fake._sltp_for(ticket).target
        two_r = target_at_two_r(fake.positions[0].price, fake._sltp_for(ticket).stop, fake.positions[0].side)
        self.assertNotEqual(book_tp, two_r)
        later = at + timedelta(minutes=1)
        clock.at = later
        fake.push_tick(Decimal("1.25140"), Decimal("1.25155"), later, symbol="GBPUSD")
        combo.tick(later, [])
        self.assertEqual(_cancels(fake), [])
        self.assertTrue(any(order.ticket == original for order in fake.orders))
        self.assertIsNotNone(fake._mapped_positions()[0].stop)
        self.assertEqual(fake.naked, [])

    def test_fix_correct_sl_and_tp_not_two_r_never_cancels_original_cuenta1(self):
        self._assert_fix_keeps_original_when_only_tp_differs("cuenta1")

    def test_fix_correct_sl_and_tp_not_two_r_never_cancels_original_cuenta2(self):
        self._assert_fix_keeps_original_when_only_tp_differs("cuenta2")


class ReplaceKeepsPreviousSltpTests(unittest.TestCase):
    def _seed(self, role, symbol="GBPUSD", ticket="845182"):
        at = lon(2026, 12, 29, 16, 1)
        clock, fake, broker, combo = _live_world(at, role=role, show_new_sltp=False)
        bid, ask = (Decimal("1.27406"), Decimal("1.27416")) if symbol == "GBPUSD" else (
            Decimal("150.200"), Decimal("150.202"))
        fake.push_tick(bid, ask, at, symbol=symbol)
        stop = Decimal("1.27108") if symbol == "GBPUSD" else Decimal("149.80")
        target = Decimal("1.28008") if symbol == "GBPUSD" else Decimal("151.00")
        price = Decimal("1.27416") if symbol == "GBPUSD" else Decimal("150.20")
        fake.positions.append(Position(ticket, symbol, "LONG", Decimal("0.01"), price,
                                       comment=f"combo-fix-2026-12-29-{symbol}" if symbol != "USDJPY"
                                       else "combo-lon-2026-12-29-LONG", opened_at=at))
        fake.orders.append(WorkingOrder(f"sltp-{ticket}", symbol, "LONG", Decimal("0.01"),
                                        stop, stop, target, "sltp", ticket))
        return clock, fake, broker, combo, ticket, stop, target

    def test_unknown_ack_with_operation_id_never_cancels_the_only_sltp(self):
        for role in ("cuenta1", "cuenta2"):
            with self.subTest(role=role):
                _clock, fake, broker, _combo, ticket, stop, target = self._seed(role)
                result = broker.replace_protection(ticket, stop, target, client_id=f"sltp-{ticket}-1")
                self.assertEqual(result.status, "UNKNOWN")
                self.assertTrue(str(result.broker_ref).startswith("op-"))
                self.assertEqual(_cancels(fake), [])
                self.assertEqual([order.ticket for order in fake.orders if order.kind == "sltp"],
                                 [f"sltp-{ticket}"])
                self.assertIsNotNone(fake._mapped_positions()[0].stop)

    def test_replace_without_a_visible_new_sltp_keeps_the_previous_order(self):
        for role, symbol in (("cuenta1", "GBPUSD"), ("cuenta2", "USDJPY")):
            with self.subTest(role=role, symbol=symbol):
                _clock, fake, broker, _combo, ticket, stop, target = self._seed(role, symbol=symbol)
                broker.replace_protection(ticket, stop, Decimal("1.27900") if symbol == "GBPUSD" else Decimal("150.90"),
                                          client_id=f"sltp-{ticket}-2")
                self.assertEqual(_cancels(fake), [])
                self.assertTrue(any(order.ticket == f"sltp-{ticket}" for order in fake.orders))
                self.assertEqual(fake.naked, [])


class ReplayAndLondonTests(unittest.TestCase):
    def _replay_fix(self, role):
        at = lon(2026, 12, 29, 16, 0)
        clock, fake, broker, combo = _live_world(at, role=role, slip=Decimal("0.00010"), show_new_sltp=False)
        fake.push_tick(Decimal("1.25150"), Decimal("1.25160"), at, symbol="GBPUSD")
        combo.tick(at, fix_bars("GBPUSD", "1.25150", at))
        self.assertEqual(fake.naked, [])
        ticket = fake.positions[0].ticket
        sltp = fake._sltp_for(ticket)
        two_r = target_at_two_r(fake.positions[0].price, sltp.stop, fake.positions[0].side)
        # 29 Dec: retarget recomputed TP, then replace ran with ACK UNKNOWN and operation_id.
        result = broker.replace_protection(ticket, sltp.stop, two_r, client_id=f"sltp-{ticket}-retarget")
        self.assertEqual(result.status, "UNKNOWN")
        self.assertTrue(str(result.broker_ref).startswith("op-"))
        self.assertEqual(_cancels(fake), [])
        self.assertTrue(any(order.ticket == sltp.ticket for order in fake.orders))
        later = at + timedelta(minutes=1)
        clock.at = later
        fake.push_tick(Decimal("1.25140"), Decimal("1.25155"), later, symbol="GBPUSD")
        combo.tick(later, [])
        self.assertEqual(fake.naked, [])
        self.assertIsNotNone(fake._mapped_positions()[0].stop)
        close_at = at + FIX_HOLD
        clock.at = close_at
        fake.push_tick(Decimal("1.25100"), Decimal("1.25110"), close_at, symbol="GBPUSD")
        combo.tick(close_at, [])
        self.assertEqual(fake.naked, [])
        self.assertEqual(fake.positions, [])

    def test_29_dec_fix_replay_never_without_stop_cuenta1(self):
        self._replay_fix("cuenta1")

    def test_29_dec_fix_replay_never_without_stop_cuenta2(self):
        self._replay_fix("cuenta2")

    def _london(self, role):
        at = ny(2026, 12, 29, 2, 10)
        clock, fake, broker, combo = _live_world(at, role=role, show_new_sltp=False)
        fake.push_tick(Decimal("150.19"), Decimal("150.20"), at)
        bars = range_pair(at.date()) + [bar(at, "150.18", "150.25", "150.12", "150.22")]
        combo.tick(at, bars)
        self.assertEqual(len(fake.positions), 1)
        ticket = fake.positions[0].ticket
        original = _original_sltp(fake, ticket)
        stop = fake._sltp_for(ticket).stop
        target = fake._sltp_for(ticket).target
        result = broker.replace_protection(ticket, stop, target, client_id=f"sltp-{ticket}-lon")
        self.assertEqual(result.status, "UNKNOWN")
        self.assertTrue(str(result.broker_ref).startswith("op-"))
        self.assertEqual(_cancels(fake), [])
        self.assertTrue(any(order.ticket == original for order in fake.orders))
        self.assertEqual(fake.naked, [])
        later = at + timedelta(minutes=30)
        clock.at = later
        fake.push_tick(Decimal("150.19"), Decimal("150.20"), later)
        combo.tick(later, [])
        self.assertEqual(fake.naked, [])
        self.assertIsNotNone(fake._mapped_positions()[0].stop)

    def test_london_usdjpy_replace_keeps_stop_cuenta1(self):
        self._london("cuenta1")

    def test_london_usdjpy_replace_keeps_stop_cuenta2(self):
        self._london("cuenta2")


class SameStepReplaceTests(unittest.TestCase):
    def test_same_step_replace_when_the_post_replace_read_has_no_stop(self):
        for role in ("cuenta1", "cuenta2"):
            with self.subTest(role=role):
                at = lon(2026, 12, 29, 16, 1)
                clock, fake, broker, _combo = _live_world(at, role=role, show_new_sltp=False)
                fake.push_tick(Decimal("1.27406"), Decimal("1.27416"), at, symbol="GBPUSD")
                ticket = "9001"
                fake.positions.append(Position(ticket, "GBPUSD", "LONG", Decimal("0.01"), Decimal("1.27416"),
                                               comment="combo-fix-2026-12-29-GBPUSD", opened_at=at))
                seen = {"n": 0}
                original = fake.submit

                def submit(command):
                    if command.kind == "MODIFY":
                        seen["n"] += 1
                        if seen["n"] >= 2:
                            fake.show_new_sltp = True
                    return original(command)

                fake.submit = submit
                result = broker.replace_protection(ticket, Decimal("1.27108"), Decimal("1.28024"),
                                                   client_id=f"sltp-{ticket}-1")
                self.assertNotEqual(result.status, "REJECTED")
                self.assertGreaterEqual(seen["n"], 2)
                self.assertIsNotNone(fake._mapped_positions()[0].stop)
                self.assertEqual(len([order for order in fake.orders if order.kind == "sltp"]), 1)
                self.assertEqual(_cancels(fake), [])


def _sltp_count(fake):
    return len([order for order in fake.orders if getattr(order, "kind", "") == "sltp"])


class LateSltpCleanupTests(unittest.TestCase):
    def _assert_never_naked_after_stop(self, fake):
        self.assertEqual(fake.naked, [])

    def _late_replace(self, role, kind):
        if kind == "fix":
            at = lon(2026, 12, 29, 16, 0)
            clock, fake, broker, combo = _live_world(at, role=role, late_sltp=True, slip=Decimal("0.00010"))
            fake.push_tick(Decimal("1.25150"), Decimal("1.25160"), at, symbol="GBPUSD")
            combo.tick(at, fix_bars("GBPUSD", "1.25150", at))
            held = fake._mapped_positions()[0]
            key_stop = fake._sltp_for(held.ticket).stop
            new_target = target_at_two_r(held.price, key_stop, held.side)
        else:
            at = ny(2026, 12, 29, 2, 10)
            clock, fake, broker, combo = _live_world(at, role=role, late_sltp=True)
            fake.push_tick(Decimal("150.19"), Decimal("150.20"), at)
            combo.tick(at, range_pair(at.date()) + [bar(at, "150.18", "150.25", "150.12", "150.22")])
            key_stop = fake._sltp_for(fake.positions[0].ticket).stop
            new_target = Decimal("150.90")
        self.assertEqual(len(fake.positions), 1)
        ticket = fake.positions[0].ticket
        original = _original_sltp(fake, ticket)
        self._assert_never_naked_after_stop(fake)
        broker.replace_protection(ticket, key_stop, new_target, client_id=f"sltp-{ticket}-late")
        self.assertEqual(_sltp_count(fake), 1)
        self.assertTrue(any(order.ticket == original for order in fake.orders))
        self._assert_never_naked_after_stop(fake)
        fake.reveal_late_sltp()
        self.assertEqual(_sltp_count(fake), 2)
        later = at + timedelta(minutes=1)
        clock.at = later
        if kind == "fix":
            fake.push_tick(Decimal("1.25140"), Decimal("1.25155"), later, symbol="GBPUSD")
        else:
            fake.push_tick(Decimal("150.19"), Decimal("150.20"), later)
        combo.tick(later, [])
        self.assertEqual(_sltp_count(fake), 1)
        self.assertFalse(any(order.ticket == original for order in fake.orders))
        self._assert_never_naked_after_stop(fake)
        self.assertIsNotNone(fake._mapped_positions()[0].stop)

    def _late_retry(self, role, kind):
        if kind == "fix":
            at = lon(2026, 12, 29, 16, 1)
            clock, fake, broker, combo = _live_world(at, role=role, late_sltp=True)
            fake.push_tick(Decimal("1.27406"), Decimal("1.27416"), at, symbol="GBPUSD")
            ticket, symbol, side, price, stop, target, comment = (
                "845182", "GBPUSD", "LONG", Decimal("1.27416"), Decimal("1.27108"),
                Decimal("1.28024"), "combo-fix-2026-12-29-GBPUSD")
            state_key = "combo_fix_2026-12-29"
            state = {
                "status": "filled", "client_id": comment, "exit_at": (at + FIX_HOLD).isoformat(),
                "exited": False, "symbol": symbol, "side": side, "position_id": ticket,
                "stop": format(stop, "f"), "target": format(target, "f"), "opened_at": at.isoformat(),
                "volume": "0.01"}
        else:
            at = ny(2026, 12, 29, 2, 10)
            clock, fake, broker, combo = _live_world(at, role=role, late_sltp=True)
            fake.push_tick(Decimal("150.200"), Decimal("150.202"), at)
            ticket, symbol, side, price, stop, target, comment = (
                "4", "USDJPY", "LONG", Decimal("150.20"), Decimal("149.80"),
                Decimal("151.00"), "combo-lon-2026-12-29-LONG")
            state_key = london_key(at.date())
            state = {
                "status": "filled", "client_id": comment,
                "exit_at": ny(2026, 12, 29, 11, 0).isoformat(), "exited": False,
                "symbol": symbol, "side": side, "position_id": ticket, "stop": format(stop, "f"),
                "target": format(target, "f"), "opened_at": at.isoformat(), "volume": "0.01"}
        fake.positions.append(Position(ticket, symbol, side, Decimal("0.01"), price,
                                       comment=comment, opened_at=at))
        fake.set_flag(state_key, json.dumps(state))
        broker.replace_protection(ticket, stop, target, client_id=f"sltp-{ticket}-retry")
        fake.reveal_late_sltp()
        later = at + timedelta(minutes=1)
        clock.at = later
        if kind == "fix":
            fake.push_tick(Decimal("1.27406"), Decimal("1.27416"), later, symbol="GBPUSD")
        else:
            fake.push_tick(Decimal("150.200"), Decimal("150.202"), later)
        combo.tick(later, [])
        self.assertEqual(_sltp_count(fake), 1)
        self.assertIsNotNone(fake._mapped_positions()[0].stop)

    def test_late_replace_fix_cuenta1_ends_with_one_sltp(self):
        self._late_replace("cuenta1", "fix")

    def test_late_replace_fix_cuenta2_ends_with_one_sltp(self):
        self._late_replace("cuenta2", "fix")

    def test_late_replace_london_cuenta1_ends_with_one_sltp(self):
        self._late_replace("cuenta1", "london")

    def test_late_replace_london_cuenta2_ends_with_one_sltp(self):
        self._late_replace("cuenta2", "london")

    def test_late_retry_fix_cuenta1_ends_with_one_sltp(self):
        self._late_retry("cuenta1", "fix")

    def test_late_retry_fix_cuenta2_ends_with_one_sltp(self):
        self._late_retry("cuenta2", "fix")

    def test_late_retry_london_cuenta1_ends_with_one_sltp(self):
        self._late_retry("cuenta1", "london")

    def test_late_retry_london_cuenta2_ends_with_one_sltp(self):
        self._late_retry("cuenta2", "london")

    def test_missing_orders_snapshot_does_not_retry_the_replace(self):
        at = ny(2026, 12, 29, 2, 10)
        _clock, fake, broker, _combo = _live_world(at, role="cuenta1", show_new_sltp=False)
        fake.push_tick(Decimal("150.200"), Decimal("150.202"), at)
        fake.positions.append(Position("4", "USDJPY", "LONG", Decimal("0.01"), Decimal("150.20"),
                                       comment="combo-lon-2026-12-29-LONG", opened_at=at))
        fake.orders_present = False
        broker.replace_protection("4", Decimal("149.80"), Decimal("151.00"), client_id="sltp-4-absent")
        self.assertEqual(len([command for command in fake.commands if command.kind == "MODIFY"]), 1)


class ProtectionLogFormatTests(unittest.TestCase):
    def test_protection_logs_carry_ticket_account_stop_and_split_ack_from_verified(self):
        sent = ny(2026, 12, 29, 2, 10)
        clock, fake, _broker, combo = world(sent, env=_role_env("cuenta2"))
        fake.positions.append(Position("4", "USDJPY", "LONG", Decimal("0.01"), Decimal("150.20"),
                                       comment="combo-lon-2026-12-29-LONG", opened_at=sent))
        fake.set_flag(london_key(sent.date()), json.dumps({
            "status": "filled", "client_id": "combo-lon-2026-12-29-LONG",
            "exit_at": ny(2026, 12, 29, 11, 0).isoformat(), "exited": False,
            "symbol": "USDJPY", "side": "LONG", "position_id": "4", "stop": "149.80", "target": "151.00",
            "opened_at": sent.isoformat(), "sltp_sent": "4",
            "protection_after": sent.isoformat(), "protection_retry_done": False}))
        fake.set_flag("sltp_sent_4", "1")
        later = sent + timedelta(minutes=30)
        clock.at = later
        fake.push_tick(Decimal("150.200"), Decimal("150.202"), later)
        with self.assertLogs("ai_floor.session_combo", level=logging.INFO) as logs:
            combo.tick(later, [])
        text = "\n".join(logs.output)
        self.assertIn("PROTECTION_MISSING", text)
        self.assertIn("PROTECTION_REPLACE", text)
        self.assertIn("ticket=4", text)
        self.assertIn("account=cuenta2", text)
        self.assertIn("stop=149.80", text)
        self.assertIn("ack=", text)
        self.assertIn("verified=", text)
        self.assertNotIn("PROTECTION_VERIFIED", text)


if __name__ == "__main__":
    unittest.main()
