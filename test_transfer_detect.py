"""Transfer detection stays off unless AI_FLOOR_TRANSFER_DETECT=1, and a loss is a loss."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import os
import unittest

from execution.combo_history import fetch_transfer_deals
from execution.exness_brakes import (
    BALANCE_MARK_FLAG, DETECT_ENV, DAY_TRANSFERS_FLAG, DealSource, ExnessBrakes, MemoryFlags)


T0 = datetime(2026, 12, 10, 15, 0, tzinfo=timezone.utc)
BASE = Decimal("31000")


def _on():
    os.environ[DETECT_ENV] = "1"


def _off():
    os.environ.pop(DETECT_ENV, None)


def _brakes():
    brakes = ExnessBrakes.from_env(MemoryFlags(), {})
    brakes.evaluate(BASE, "USC", T0)
    return brakes


def _deal(when, profit, typ="close", swap=None, commission=None, position_id="1"):
    row = {"type": typ, "profit": str(profit), "event_time": when.astimezone(timezone.utc).isoformat()}
    if position_id is not None:
        row["position_id"] = position_id
    if swap is not None:
        row["swap"] = str(swap)
    if commission is not None:
        row["commission"] = str(commission)
    return row


def _src(deals, when):
    return DealSource(deals, when, live=True, complete=True)


class TransferDetectTests(unittest.TestCase):
    def setUp(self):
        _on()

    def tearDown(self):
        _off()

    def test_flag_off_matches_main_and_writes_nothing(self):
        _off()
        brakes = _brakes()
        self.assertIsNone(brakes.note_balance(BASE, _src([], T0), T0))
        self.assertIsNone(brakes._store.get_flag(BALANCE_MARK_FLAG))
        lost = brakes.evaluate(Decimal("30300"), "USC", T0 + timedelta(seconds=6))
        self.assertTrue((BASE - Decimal("30300")) >= Decimal("200"))
        self.assertFalse(lost.entry_allowed)
        self.assertTrue(lost.flatten)
        self.assertEqual(lost.reason, "daily_loss")
        self.assertIsNone(brakes._store.get_flag(DAY_TRANSFERS_FLAG))
        self.assertIsNone(brakes._store.get_flag(BALANCE_MARK_FLAG))

    def test_real_loss_without_a_deal_is_not_a_withdrawal(self):
        brakes = _brakes()
        self.assertIsNone(brakes.note_balance(BASE, _src([], T0), T0))
        found = brakes.note_balance(Decimal("30946.91"), _src([], T0), T0 + timedelta(seconds=5))
        self.assertIsNone(found)
        self.assertEqual(brakes._net_transfers(DAY_TRANSFERS_FLAG), Decimal(0))
        small = brakes.evaluate(Decimal("30946.91"), "USC", T0 + timedelta(seconds=6))
        self.assertTrue(small.entry_allowed)
        self.assertFalse(small.flatten)
        brakes = _brakes()
        brakes.note_balance(BASE, _src([], T0), T0)
        found = brakes.note_balance(Decimal("30300"), _src([], T0), T0 + timedelta(seconds=5))
        self.assertIsNone(found)
        halted = brakes.evaluate(Decimal("30300"), "USC", T0 + timedelta(seconds=6))
        self.assertFalse(halted.entry_allowed)
        self.assertTrue(halted.flatten)
        self.assertEqual(halted.reason, "daily_loss")

    def test_visible_close_is_not_a_transfer(self):
        brakes = _brakes()
        brakes.note_balance(BASE, _src([], T0), T0)
        deal = _deal(T0 + timedelta(seconds=3), "-53.09")
        found = brakes.note_balance(Decimal("30946.91"), _src([deal], T0 + timedelta(seconds=5)),
                                    T0 + timedelta(seconds=5))
        self.assertIsNone(found)
        self.assertEqual(brakes._net_transfers(DAY_TRANSFERS_FLAG), Decimal(0))

    def test_deal_on_the_window_edge_is_included(self):
        brakes = _brakes()
        brakes.note_balance(BASE, _src([], T0), T0)
        found = brakes.note_balance(
            Decimal("30946.91"), _src([_deal(T0, "-53.09")], T0 + timedelta(seconds=5)),
            T0 + timedelta(seconds=5))
        self.assertIsNone(found)
        self.assertEqual(brakes._net_transfers(DAY_TRANSFERS_FLAG), Decimal(0))

    def test_book_lag_does_not_invent_a_deposit(self):
        brakes = _brakes()
        brakes.note_balance(BASE, _src([], T0), T0)
        mark = brakes._store.get_flag(BALANCE_MARK_FLAG)
        deal = _deal(T0 + timedelta(seconds=5), "-53.09")
        found = brakes.note_balance(BASE, _src([deal], T0 + timedelta(seconds=5)), T0 + timedelta(seconds=5))
        self.assertIsNone(found)
        self.assertEqual(brakes._store.get_flag(BALANCE_MARK_FLAG), mark)
        found = brakes.note_balance(
            Decimal("30946.91"), _src([deal], T0 + timedelta(seconds=10)), T0 + timedelta(seconds=10))
        self.assertIsNone(found)
        self.assertEqual(brakes._net_transfers(DAY_TRANSFERS_FLAG), Decimal(0))

    def test_missing_or_wrong_sign_swap_stays_under_the_threshold(self):
        brakes = _brakes()
        brakes.note_balance(BASE, _src([], T0), T0)
        found = brakes.note_balance(
            Decimal("30944.91"), _src([_deal(T0 + timedelta(seconds=3), "-53.09")], T0 + timedelta(seconds=5)),
            T0 + timedelta(seconds=5))
        self.assertIsNone(found)
        brakes = _brakes()
        brakes.note_balance(BASE, _src([], T0), T0)
        found = brakes.note_balance(
            Decimal("30944.91"),
            _src([_deal(T0 + timedelta(seconds=3), "-53.09", swap="2.00")], T0 + timedelta(seconds=5)),
            T0 + timedelta(seconds=5))
        self.assertIsNone(found)
        self.assertEqual(brakes._net_transfers(DAY_TRANSFERS_FLAG), Decimal(0))

    def test_open_commission_under_50_is_ignored(self):
        brakes = _brakes()
        brakes.note_balance(BASE, _src([], T0), T0)
        deal = _deal(T0 + timedelta(seconds=3), "0", typ="open", commission="-0.50")
        found = brakes.note_balance(Decimal("30999.50"), _src([deal], T0 + timedelta(seconds=5)),
                                    T0 + timedelta(seconds=5))
        self.assertIsNone(found)

    def test_withdrawal_needs_a_cash_deal_or_two_stable_readings(self):
        brakes = _brakes()
        brakes.note_balance(BASE, _src([], T0), T0)
        found = brakes.note_balance(Decimal("30750"), _src([], T0 + timedelta(seconds=5)),
                                    T0 + timedelta(seconds=5))
        self.assertIsNone(found)
        fired = brakes.evaluate(Decimal("30750"), "USC", T0 + timedelta(seconds=6))
        self.assertTrue(fired.flatten)
        cash = _deal(T0 + timedelta(seconds=3), "-250", typ="withdrawal", position_id=None)
        brakes = _brakes()
        brakes.note_balance(BASE, _src([], T0), T0)
        found = brakes.note_balance(Decimal("30750"), _src([cash], T0 + timedelta(seconds=5)),
                                    T0 + timedelta(seconds=5))
        self.assertEqual(found, Decimal("-250"))
        calm = brakes.evaluate(Decimal("30750"), "USC", T0 + timedelta(seconds=6))
        self.assertTrue(calm.entry_allowed)
        self.assertFalse(calm.flatten)

    def test_same_loss_twice_sixty_five_seconds_apart_still_trips_the_brake(self):
        brakes = _brakes()
        brakes.note_balance(BASE, _src([], T0), T0)
        first = brakes.note_balance(Decimal("30300"), _src([], T0 + timedelta(seconds=5)),
                                    T0 + timedelta(seconds=5))
        self.assertIsNone(first)
        second = brakes.note_balance(Decimal("30300"), _src([], T0 + timedelta(seconds=70)),
                                     T0 + timedelta(seconds=70))
        self.assertIsNone(second)
        self.assertEqual(brakes._net_transfers(DAY_TRANSFERS_FLAG), Decimal(0))
        halted = brakes.evaluate(Decimal("30300"), "USC", T0 + timedelta(seconds=71))
        self.assertFalse(halted.entry_allowed)
        self.assertTrue(halted.flatten)
        self.assertEqual(halted.reason, "daily_loss")

    def test_restart_and_backward_clock_do_not_invent_a_withdrawal(self):
        brakes = _brakes()
        brakes.note_balance(BASE, _src([], T0), T0)
        restarted = ExnessBrakes.from_env(brakes._store, {})
        found = restarted.note_balance(Decimal("30946.91"), _src([], T0 + timedelta(seconds=30)),
                                       T0 + timedelta(seconds=30))
        self.assertIsNone(found)
        mark = restarted._store.get_flag(BALANCE_MARK_FLAG)
        back = restarted.note_balance(Decimal("30946.91"), _src([], T0 - timedelta(seconds=30)),
                                      T0 - timedelta(seconds=30))
        self.assertIsNone(back)
        self.assertEqual(restarted._store.get_flag(BALANCE_MARK_FLAG), mark)
        self.assertEqual(restarted._net_transfers(DAY_TRANSFERS_FLAG), Decimal(0))

    def test_partial_close_and_deposit_beside_a_visible_loss(self):
        brakes = _brakes()
        brakes.note_balance(BASE, _src([], T0), T0)
        found = brakes.note_balance(
            Decimal("30980"), _src([_deal(T0 + timedelta(seconds=2), "-20")], T0 + timedelta(seconds=5)),
            T0 + timedelta(seconds=5))
        self.assertIsNone(found)
        brakes = _brakes()
        brakes.note_balance(BASE, _src([], T0), T0)
        found = brakes.note_balance(
            Decimal("35810"), _src([_deal(T0 + timedelta(seconds=2), "-190")], T0 + timedelta(seconds=5)),
            T0 + timedelta(seconds=5))
        self.assertIsNone(found)
        self.assertEqual(brakes._net_transfers(DAY_TRANSFERS_FLAG), Decimal(0))

    def test_deposit_without_a_cash_deal_stays_in_pl_and_warns(self):
        from execution.daily_loss_limit import trading_pnl
        from execution.exness_brakes import DAY_UNRECONCILED_FLAG, NOTICE_FLAG
        brakes = _brakes()
        brakes.note_balance(BASE, _src([], T0), T0)
        with self.assertLogs("ai_floor.exness", level="INFO") as logs:
            found = brakes.note_balance(Decimal("35810"), _src([], T0 + timedelta(seconds=5)),
                                        T0 + timedelta(seconds=5))
        self.assertIsNone(found)
        self.assertEqual(brakes._net_transfers(DAY_TRANSFERS_FLAG), Decimal(0))
        self.assertEqual(brakes._net_transfers(DAY_UNRECONCILED_FLAG), Decimal(0))
        self.assertIn("4810", brakes._store.get_flag(NOTICE_FLAG) or "")
        self.assertEqual(trading_pnl(Decimal("35810"), BASE, Decimal(0)), Decimal("4810"))
        self.assertTrue(any("TRANSFER_UNRECONCILED" in line for line in logs.output))
        status = brakes.evaluate(Decimal("35810"), "USC", T0 + timedelta(seconds=6))
        self.assertTrue(status.entry_allowed)
        self.assertFalse(status.flatten)

    def test_gain_before_its_deal_then_a_loss_does_not_flatten(self):
        """+300 with no deal, then −250 with a deal. Real P/L is +50 and the brake stays open."""
        from execution.daily_loss_limit import trading_pnl
        from execution.exness_brakes import DAY_UNRECONCILED_FLAG, NOTICE_FLAG
        brakes = _brakes()
        brakes.note_balance(BASE, _src([], T0), T0)
        with self.assertLogs("ai_floor.exness", level="INFO") as logs:
            parked = brakes.note_balance(
                Decimal("31300"), _src([], T0 + timedelta(seconds=5)), T0 + timedelta(seconds=5))
        self.assertIsNone(parked)
        self.assertEqual(brakes._net_transfers(DAY_UNRECONCILED_FLAG), Decimal(0))
        self.assertIn("300", brakes._store.get_flag(NOTICE_FLAG) or "")
        self.assertTrue(any("TRANSFER_UNRECONCILED" in line for line in logs.output))
        loss = _deal(T0 + timedelta(seconds=8), "-250")
        found = brakes.note_balance(
            Decimal("31050"), _src([loss], T0 + timedelta(seconds=10)), T0 + timedelta(seconds=10))
        self.assertIsNone(found)
        self.assertEqual(brakes._net_transfers(DAY_TRANSFERS_FLAG), Decimal(0))
        self.assertEqual(trading_pnl(Decimal("31050"), BASE, Decimal(0)), Decimal("50"))
        status = brakes.evaluate(Decimal("31050"), "USC", T0 + timedelta(seconds=11))
        self.assertTrue(status.entry_allowed)
        self.assertFalse(status.flatten)

    def test_cash_deposit_leaves_the_hidden_loss(self):
        from execution.daily_loss_limit import trading_pnl
        brakes = _brakes()
        brakes.note_balance(BASE, _src([], T0), T0)
        cash = _deal(T0 + timedelta(seconds=2), "5000", typ="deposit", position_id=None)
        found = brakes.note_balance(Decimal("35810"), _src([cash], T0 + timedelta(seconds=5)),
                                    T0 + timedelta(seconds=5))
        self.assertEqual(found, Decimal("5000"))
        self.assertEqual(trading_pnl(Decimal("35810"), BASE, Decimal("5000")), Decimal("-190"))
        status = brakes.evaluate(Decimal("35810"), "USC", T0 + timedelta(seconds=6))
        self.assertTrue(status.entry_allowed)
        self.assertFalse(status.flatten)

    def test_deal_without_position_id_still_explains_the_loss(self):
        brakes = _brakes()
        brakes.note_balance(BASE, _src([], T0), T0)
        deal = _deal(T0 + timedelta(seconds=3), "-53.09", position_id=None)
        found = brakes.note_balance(Decimal("30946.91"), _src([deal], T0 + timedelta(seconds=5)),
                                    T0 + timedelta(seconds=5))
        self.assertIsNone(found)
        self.assertEqual(brakes._net_transfers(DAY_TRANSFERS_FLAG), Decimal(0))

    def test_stale_source_does_not_compute_a_residual(self):
        brakes = _brakes()
        brakes.note_balance(BASE, _src([], T0), T0)
        stale = DealSource([], T0 - timedelta(seconds=120), live=True, complete=True)
        with self.assertLogs("ai_floor.exness", level="INFO") as logs:
            found = brakes.note_balance(Decimal("30300"), stale, T0 + timedelta(seconds=5))
        self.assertIsNone(found)
        self.assertTrue(any("TRANSFER_SOURCE_STALE" in line for line in logs.output))
        self.assertEqual(brakes._net_transfers(DAY_TRANSFERS_FLAG), Decimal(0))
        halted = brakes.evaluate(Decimal("30300"), "USC", T0 + timedelta(seconds=6))
        self.assertTrue(halted.flatten)
        cache = brakes.note_balance(Decimal("30300"), [], T0 + timedelta(seconds=5))
        self.assertIsNone(cache)

    def test_incomplete_live_page_is_not_a_fresh_source(self):
        class Client:
            account_id = "acct"

            def get_json(self, path):
                return {"items": [{"id": "d1", "type": "close", "profit": "-700",
                                   "event_time": T0.isoformat()}],
                        "has_more": True, "next_cursor": "next"}

        rows, complete = fetch_transfer_deals(Client(), T0 - timedelta(minutes=5), T0 + timedelta(seconds=5))
        self.assertFalse(complete)
        self.assertTrue(rows)
        brakes = _brakes()
        brakes.note_balance(BASE, _src([], T0), T0)
        source = DealSource(rows, T0 + timedelta(seconds=5), live=True, complete=complete)
        with self.assertLogs("ai_floor.exness", level="INFO") as logs:
            found = brakes.note_balance(Decimal("30300"), source, T0 + timedelta(seconds=5))
        self.assertIsNone(found)
        self.assertTrue(any("TRANSFER_SOURCE_STALE" in line for line in logs.output))
        self.assertTrue(brakes.evaluate(Decimal("30300"), "USC", T0 + timedelta(seconds=6)).flatten)

    def test_cash_deal_without_a_balance_change_is_an_anomaly(self):
        from execution.exness_brakes import ANOMALY_FLAG
        brakes = _brakes()
        brakes.note_balance(BASE, _src([], T0), T0)
        cash = _deal(T0 + timedelta(seconds=2), "-250", typ="withdrawal", position_id=None)
        cash["deal_id"] = "cash-250"
        with self.assertLogs("ai_floor.exness", level="INFO") as logs:
            found = brakes.note_balance(BASE, _src([cash], T0 + timedelta(seconds=5)),
                                        T0 + timedelta(seconds=5))
        self.assertIsNone(found)
        self.assertEqual(brakes._net_transfers(DAY_TRANSFERS_FLAG), Decimal(0))
        self.assertTrue(any("TRANSFER_ANOMALY" in line for line in logs.output))
        self.assertIn("-250", brakes._store.get_flag(ANOMALY_FLAG) or "")
        status = brakes.evaluate(BASE, "USC", T0 + timedelta(seconds=6))
        self.assertTrue(status.entry_allowed)
        self.assertFalse(status.flatten)

    def test_fresh_response_with_an_old_deal_stays_fresh(self):
        from execution.exness_brakes import anchor_deal_source
        old = _deal(T0 - timedelta(hours=2), "-10")
        source = anchor_deal_source([old], T0, complete=True)
        self.assertEqual(source.fetched_at, T0)
        brakes = _brakes()
        brakes.note_balance(BASE, _src([], T0 - timedelta(hours=3)), T0 - timedelta(hours=3))
        cash = _deal(T0 - timedelta(minutes=1), "5000", typ="deposit", position_id=None)
        cash["deal_id"] = "cash5000"
        # The old deal is in the source, but freshness follows the response clock (T0).
        found = brakes.note_balance(
            Decimal("36000"), DealSource([old, cash], T0, live=True, complete=True), T0)
        self.assertEqual(found, Decimal("5000"))
        self.assertNotEqual(source.fetched_at, T0 - timedelta(hours=2))

    def test_live_read_uses_the_response_clock_not_the_poll(self):
        from execution.panel_state import _live_deal_source
        old = datetime.now(timezone.utc) - timedelta(minutes=10)

        class Client:
            account_id = "acct"

            def get_json(self, path):
                return {"items": [{"id": "old", "type": "close", "profit": "-10",
                                   "event_time": old.isoformat()}], "has_more": False}

        class Session:
            broker = type("B", (), {"_transport": type("T", (), {"_client": Client()})()})()

        poll = datetime.now(timezone.utc)
        source = _live_deal_source(Session(), poll)
        self.assertIsNotNone(source)
        self.assertLess(abs((source.fetched_at - poll).total_seconds()), 5)
        self.assertGreater(abs((source.fetched_at - old).total_seconds()), 60)
        brakes = _brakes()
        opened = poll - timedelta(minutes=30)
        brakes.note_balance(BASE, _src([], opened), opened)
        found = brakes.note_balance(Decimal("30300"), source, poll)
        self.assertIsNone(found)
        self.assertEqual(brakes._net_transfers(DAY_TRANSFERS_FLAG), Decimal(0))
        self.assertTrue(brakes.evaluate(Decimal("30300"), "USC", T0 + timedelta(hours=2)).flatten)

    def test_deposit_without_a_deal_then_a_real_loss_still_flattens(self):
        """Case R: +5000 with no cash deal, then −700 with no deal. The loss still flattens."""
        from execution.exness_brakes import HALT_FLAG, NOTICE_FLAG
        brakes = _brakes()
        brakes.note_balance(BASE, _src([], T0), T0)
        brakes.note_balance(Decimal("36000"), _src([], T0 + timedelta(seconds=5)), T0 + timedelta(seconds=5))
        self.assertEqual(brakes.entry_block_reason(), "balance_unreconciled")
        self.assertIsNone(brakes._store.get_flag(HALT_FLAG))
        with self.assertLogs("ai_floor.exness", level="WARNING") as logs:
            self.assertEqual(brakes.refuse_new_entry(), "balance_unreconciled")
        self.assertTrue(any("ORDER_REFUSED reason=balance_unreconciled" in line for line in logs.output))
        self.assertIsNone(brakes._store.get_flag(HALT_FLAG))
        brakes.note_balance(Decimal("35300"), _src([], T0 + timedelta(seconds=15)), T0 + timedelta(seconds=15))
        self.assertIn("5000", brakes._store.get_flag(NOTICE_FLAG) or "")
        halted = brakes.evaluate(Decimal("35300"), "USC", T0 + timedelta(seconds=16))
        self.assertTrue(halted.flatten)
        self.assertEqual(halted.reason, "daily_loss")
        self.assertEqual(brakes.entry_block_reason(), "balance_unreconciled")

    def test_late_cash_deal_reconciles_and_unblocks_entries(self):
        from execution.daily_loss_limit import trading_pnl
        brakes = _brakes()
        brakes.note_balance(BASE, _src([], T0), T0)
        brakes.note_balance(Decimal("36000"), _src([], T0 + timedelta(seconds=5)), T0 + timedelta(seconds=5))
        self.assertEqual(brakes.entry_block_reason(), "balance_unreconciled")
        cash = _deal(T0 + timedelta(seconds=12), "5000", typ="deposit", position_id=None)
        cash["deal_id"] = "cash5000"
        with self.assertLogs("ai_floor.exness", level="INFO") as logs:
            found = brakes.note_balance(
                Decimal("36000"), _src([cash], T0 + timedelta(seconds=15)), T0 + timedelta(seconds=15))
        self.assertEqual(found, Decimal("5000"))
        self.assertTrue(any("TRANSFER_RECONCILED" in line for line in logs.output))
        self.assertIsNone(brakes.entry_block_reason())
        self.assertEqual(brakes._net_transfers(DAY_TRANSFERS_FLAG), Decimal("5000"))
        self.assertEqual(trading_pnl(Decimal("36000"), BASE, Decimal("5000")), Decimal(0))
        status = brakes.evaluate(Decimal("36000"), "USC", T0 + timedelta(seconds=16))
        self.assertTrue(status.entry_allowed)
        self.assertFalse(status.flatten)

    def test_operator_clear_unblocks_without_a_cash_deal(self):
        brakes = _brakes()
        brakes.note_balance(BASE, _src([], T0), T0)
        brakes.note_balance(Decimal("36000"), _src([], T0 + timedelta(seconds=5)), T0 + timedelta(seconds=5))
        with self.assertLogs("ai_floor.exness", level="INFO") as logs:
            brakes.clear_unreconciled()
        self.assertTrue(any("BALANCE_UNRECONCILED_CLEARED" in line for line in logs.output))
        self.assertIsNone(brakes.entry_block_reason())
        status = brakes.evaluate(Decimal("36000"), "USC", T0 + timedelta(seconds=6))
        self.assertTrue(status.entry_allowed)
        self.assertFalse(status.flatten)

    def test_late_trade_deal_clears_the_notice_without_a_transfer(self):
        """A close that hits the balance before its deal must not lock entries once the deal arrives."""
        for profit, balance in (("80", Decimal("31080")), ("-80", Decimal("30920"))):
            brakes = _brakes()
            brakes.note_balance(BASE, _src([], T0), T0)
            with self.assertLogs("ai_floor.exness", level="INFO") as first:
                brakes.note_balance(balance, _src([], T0 + timedelta(seconds=5)), T0 + timedelta(seconds=5))
            self.assertTrue(any("TRANSFER_UNRECONCILED" in line for line in first.output))
            self.assertEqual(brakes.entry_block_reason(), "balance_unreconciled")
            late = _deal(T0 + timedelta(seconds=3), profit)
            late["deal_id"] = f"trade{profit}"
            with self.assertLogs("ai_floor.exness", level="INFO") as second:
                found = brakes.note_balance(
                    balance, _src([late], T0 + timedelta(seconds=10)), T0 + timedelta(seconds=10))
            self.assertIsNone(found)
            self.assertTrue(any("TRANSFER_UNRECONCILED_CLEARED" in line for line in second.output))
            self.assertFalse(any("TRANSFER_RECONCILED" in line for line in second.output))
            self.assertIsNone(brakes.entry_block_reason())
            self.assertEqual(brakes._net_transfers(DAY_TRANSFERS_FLAG), Decimal(0))
            status = brakes.evaluate(balance, "USC", T0 + timedelta(seconds=11))
            self.assertFalse(status.flatten)


if __name__ == "__main__":
    unittest.main()
