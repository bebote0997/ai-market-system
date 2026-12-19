"""Week 2 hardening A-4 and A-5. Both flags are exact ``1`` and off otherwise.

Flag off keeps the fixed USC 200/1000 brakes (including the first-equity start) and the two
sizing formulas. No new broker read is added on that path.
"""
from collections.abc import Mapping
from datetime import datetime, timezone
from decimal import Decimal
import os
from unittest import TestCase
from unittest.mock import patch

from execution.broker_port import ACCEPTED, APPROVED, BrokerBalance, OrderPlan, RiskApproval
from execution.exness_brakes import (
    BLOCK_FLAG, DAY_EQUITY_FLAG, DAY_FLAG, DETECT_ENV, PCT_START_FLAG, START_FLAG, START_TRANSFERS_FLAG,
    STATE_FLAG,
    USC_DAILY, USC_DRAWDOWN, ExnessBrakes, MemoryFlags)
from execution.exness_broker import REAL_CONFIRM, ExnessBroker
from execution.exness_sizing import (
    RISK_CAP_ENV, UNIFIED_SIZING_ENV, InstrumentSpec, capped_lots, size_lots, spec_from_conditions,
    unified_lots)
from execution.exness_transport import FakeExnessTransport
from execution.session_combo import size_for_cap
from ui.exness_present import brake_view


NOW = datetime(2026, 11, 11, 15, 0, tzinfo=timezone.utc)
ENTRY = Decimal("1.100000")
STOP = Decimal("1.099075")
TARGET = Decimal("1.101850")
BALANCE = Decimal("20000")
# 20,000 USC, 1 percent, distance 0.000925, contract 1000, profit rate 100.
# size_lots floors 2.162162... to 2.16. capped_lots uses the 100 USC cap and floors 1.081081... to 1.08.
LOTS_UNCAPPED = Decimal("2.16")
LOTS_CAPPED = Decimal("1.08")
OFF_BYTES = b"2.16|1.08"
USC = {"volume_min": "0.01", "volume_max": "200", "volume_step": "0.01", "point_digits": 6,
       "contract_size": "1000", "quote_currency": "USD", "base_currency": "EUR"}


class EnvMap(Mapping):
    """Not a dict. ``os.environ`` is not a dict either; both must work through ``.get``."""

    def __init__(self, data):
        self._data = {key: value for key, value in data.items()}

    def __getitem__(self, key):
        return self._data[key]

    def __iter__(self):
        return iter(self._data)

    def __len__(self):
        return len(self._data)


def usc_spec(volume_max="200"):
    payload = dict(USC, volume_max=volume_max)
    spec, reason = spec_from_conditions(payload, "USC")
    if reason:
        raise AssertionError(reason)
    return spec


def pct_env(start, **extra):
    env = {"AI_FLOOR_PCT_BRAKES": "1", "AI_FLOOR_EXNESS_START_BALANCE": str(start)}
    env.update(extra)
    return env


def armed_env(**extra):
    env = {"AI_FLOOR_BROKER": "exness", "AI_FLOOR_EXNESS_REAL_EXECUTION": "1",
           "AI_FLOOR_EXNESS_REAL_CONFIRM": REAL_CONFIRM}
    env.update(extra)
    return env


def sizing_env(**extra):
    return armed_env(**{UNIFIED_SIZING_ENV: "1", **extra})


class CountingBook(FakeExnessTransport):
    def __init__(self):
        super().__init__(clock=lambda: NOW)
        self.reads = 0
        self.balance = BrokerBalance(BALANCE, BALANCE, Decimal("0"), "USC")
        self.instruments = ("EURUSD",)
        self.conditions = {"EURUSD": dict(USC)}
        self.push_tick(Decimal("1.099900"), ENTRY, NOW)

    def read_state(self):
        self.reads += 1
        return super().read_state()


def broker(env, book=None):
    fake = CountingBook() if book is None else book
    return ExnessBroker(fake, env=env, brakes=ExnessBrakes.from_env(fake, env), clock=lambda: NOW), fake


def plan(lots):
    quantity = Decimal(lots)
    return OrderPlan("EURUSD", "LONG", quantity, ENTRY, STOP, TARGET, "combo-lon-2026-11-11-LONG", "run-1")


def approval(lots):
    quantity = Decimal(lots)
    return RiskApproval(APPROVED, "run-1", "EURUSD", "LONG", quantity, ENTRY, STOP, TARGET)


class PercentageBrakeTests(TestCase):
    def test_flag_off_is_the_fixed_usc_limits_for_both_account_sizes(self):
        for base in (Decimal("31000"), Decimal("10000")):
            for raw in (None, "0", "true", "yes", "1 ", " 1", 1, "01"):
                env = {} if raw is None else {"AI_FLOOR_PCT_BRAKES": raw}
                store = MemoryFlags()
                brakes = ExnessBrakes.from_env(store, env)
                self.assertIsNotNone(brakes)
                self.assertFalse(brakes._pct_brakes)
                self.assertEqual(brakes._limits("USC"), (USC_DAILY, USC_DRAWDOWN))
                self.assertEqual(f"{brakes._limits('USC')[0]:f}|{brakes._limits('USC')[1]:f}".encode(), b"200|1000")
                first = brakes.evaluate(base, "USC", NOW, confirmed_deposit=Decimal("10000"))
                self.assertTrue(first.entry_allowed)
                self.assertEqual(store.get_flag(START_FLAG), format(base, "f"))
                lost = brakes.evaluate(base - USC_DAILY, "USC", NOW)
                self.assertEqual(lost.reason, "daily_loss")
                still = ExnessBrakes.from_env(MemoryFlags(), env)
                still.evaluate(base, "USC", NOW)
                self.assertTrue(still.evaluate(base - USC_DAILY + Decimal("1"), "USC", NOW).entry_allowed)

    def test_limits_scale_with_the_real_base(self):
        wide = ExnessBrakes.from_env(MemoryFlags(), pct_env(31000))
        narrow = ExnessBrakes.from_env(MemoryFlags(), pct_env(10000))
        hi = wide.percentage_limits("USC", Decimal("31000"))
        lo = narrow.percentage_limits("USC", Decimal("10000"))
        self.assertEqual(lo, (Decimal("200"), Decimal("1000")))
        self.assertEqual(hi, (Decimal("620"), Decimal("3100")))
        self.assertEqual(hi[0] / lo[0], Decimal("31000") / Decimal("10000"))
        self.assertEqual(hi[1] / lo[1], Decimal("31000") / Decimal("10000"))
        opened = wide.evaluate(Decimal("31000"), "USC", NOW)
        self.assertTrue(opened.entry_allowed)
        self.assertTrue(wide.evaluate(Decimal("31000") - Decimal("619"), "USC", NOW).entry_allowed)
        halted = wide.evaluate(Decimal("31000") - Decimal("620"), "USC", NOW)
        self.assertEqual((halted.entry_allowed, halted.flatten, halted.reason), (False, True, "daily_loss"))

    def test_drawdown_uses_the_deposit_not_the_midday_equity(self):
        store = MemoryFlags()
        store.set_flag(START_FLAG, "25000")
        brakes = ExnessBrakes.from_env(store, pct_env(31000))
        halted = brakes.evaluate(Decimal("25000"), "USC", NOW)
        self.assertEqual(halted.reason, "drawdown")
        self.assertEqual(store.get_flag(START_FLAG), "25000")
        self.assertEqual(store.get_flag(PCT_START_FLAG), "31000")
        fresh = ExnessBrakes.from_env(MemoryFlags(), pct_env(31000))
        self.assertTrue(fresh.evaluate(Decimal("28000"), "USC", NOW).entry_allowed)
        self.assertEqual(fresh.evaluate(Decimal("27900"), "USC", NOW).reason, "drawdown")

    def test_missing_real_base_does_not_store_equity(self):
        store = MemoryFlags()
        brakes = ExnessBrakes.from_env(store, {"AI_FLOOR_PCT_BRAKES": "1"})
        status = brakes.evaluate(Decimal("25000"), "USC", NOW)
        self.assertEqual((status.entry_allowed, status.flatten, status.reason), (False, False, "start_base_unconfirmed"))
        self.assertIsNone(store.get_flag(START_FLAG))
        self.assertIsNone(store.get_flag(DAY_FLAG))
        self.assertIsNone(store.get_flag(DAY_EQUITY_FLAG))
        again = brakes.evaluate(Decimal("24000"), "USC", NOW, confirmed_deposit=Decimal("0"))
        self.assertEqual(again.reason, "start_base_unconfirmed")
        self.assertIsNone(store.get_flag(START_FLAG))

    def test_confirmed_deposit_is_the_base_and_the_env_wins(self):
        store = MemoryFlags()
        brakes = ExnessBrakes.from_env(store, {"AI_FLOOR_PCT_BRAKES": "1"})
        self.assertTrue(brakes.evaluate(Decimal("30500"), "USC", NOW, confirmed_deposit="31000").entry_allowed)
        self.assertIsNone(store.get_flag(START_FLAG))
        self.assertEqual(store.get_flag(PCT_START_FLAG), "31000")
        self.assertTrue(brakes.evaluate(Decimal("30400"), "USC", NOW).entry_allowed)
        self.assertEqual(brakes.evaluate(Decimal("29880"), "USC", NOW).reason, "daily_loss")
        seeded = MemoryFlags()
        seeded.set_flag(START_FLAG, "31000")
        orphan = ExnessBrakes.from_env(seeded, {"AI_FLOOR_PCT_BRAKES": "1"})
        self.assertEqual(orphan.evaluate(Decimal("31000"), "USC", NOW).reason, "start_base_unconfirmed")
        self.assertEqual(seeded.get_flag(START_FLAG), "31000")
        both = ExnessBrakes.from_env(MemoryFlags(), pct_env(10000))
        self.assertEqual(both.confirmed_start_base(Decimal("31000")), Decimal("10000"))
        self.assertEqual(both.percentage_limits("USC", both.confirmed_start_base(Decimal("31000"))),
                         (Decimal("200"), Decimal("1000")))

    def test_percentages_stay_configurable_and_a_bad_value_fails_closed_only_when_on(self):
        tuned = ExnessBrakes.from_env(MemoryFlags(), pct_env(31000, AI_FLOOR_DAILY_LOSS_PCT="1",
                                                             AI_FLOOR_MAX_DRAWDOWN_PCT="5"))
        self.assertEqual(tuned.percentage_limits("USC", Decimal("31000")), (Decimal("310"), Decimal("1550")))
        half = ExnessBrakes.from_env(MemoryFlags(), pct_env(10000, AI_FLOOR_DAILY_LOSS_PCT="2.5"))
        self.assertEqual(half.percentage_limits("USC", Decimal("10000"))[0], Decimal("250"))
        usd = ExnessBrakes.from_env(MemoryFlags(), pct_env(5000))
        self.assertEqual(usd.percentage_limits("USD", Decimal("5000")), (Decimal("100"), Decimal("500")))
        self.assertTrue(usd.evaluate(Decimal("5000"), "USD", NOW).entry_allowed)
        self.assertTrue(usd.evaluate(Decimal("4990"), "USD", NOW).entry_allowed)
        for bad in ("nope", "0", "-1", "100.01", "inf"):
            self.assertIsNone(ExnessBrakes.from_env(MemoryFlags(), pct_env(31000, AI_FLOOR_DAILY_LOSS_PCT=bad)))
            self.assertIsNone(ExnessBrakes.from_env(MemoryFlags(), pct_env(31000, AI_FLOOR_MAX_DRAWDOWN_PCT=bad)))
            kept = ExnessBrakes.from_env(MemoryFlags(), {"AI_FLOOR_DAILY_LOSS_PCT": bad, "AI_FLOOR_MAX_DRAWDOWN_PCT": bad})
            self.assertEqual(kept._limits("USC"), (USC_DAILY, USC_DRAWDOWN))

    def test_mapping_and_os_environ_both_drive_the_flag(self):
        data = pct_env(31000)
        mapped = EnvMap(data)
        self.assertNotIsInstance(mapped, dict)
        self.assertNotIsInstance(os.environ, dict)
        via_map = ExnessBrakes.from_env(MemoryFlags(), mapped)
        self.assertEqual(via_map.percentage_limits("USC", Decimal("31000")), (Decimal("620"), Decimal("3100")))
        with patch.dict(os.environ, data, clear=False):
            via_os = ExnessBrakes.from_env(MemoryFlags(), os.environ)
            self.assertEqual(via_os.percentage_limits("USC", Decimal("10000")), (Decimal("200"), Decimal("1000")))
            self.assertEqual(brake_view(os.environ, flags={})["daily"], Decimal("620"))
        self.assertEqual(brake_view({}, flags={})["daily"], USC_DAILY)
        self.assertEqual(brake_view({}, flags={})["drawdown"], USC_DRAWDOWN)
        self.assertIsNone(os.environ.get("AI_FLOOR_PCT_BRAKES"))

    def test_pct_mode_does_not_add_a_broker_read(self):
        off_broker, off_book = broker({})
        on_broker, on_book = broker(pct_env(20000))
        self.assertTrue(off_broker.evaluate_brakes(NOW).entry_allowed)
        self.assertTrue(on_broker.evaluate_brakes(NOW).entry_allowed)
        self.assertEqual(off_book.reads, 1)
        self.assertEqual(on_book.reads, 1)

    def test_a_700_withdrawal_is_a_transfer_and_does_not_flatten(self):
        os.environ[DETECT_ENV] = "1"
        try:
            bare = ExnessBrakes.from_env(MemoryFlags(), pct_env(31000))
            self.assertTrue(bare.evaluate(Decimal("31000"), "USC", NOW).entry_allowed)
            lost = bare.evaluate(Decimal("30300"), "USC", NOW)
            self.assertEqual((lost.entry_allowed, lost.flatten, lost.reason), (False, True, "daily_loss"))
            brakes = ExnessBrakes.from_env(MemoryFlags(), pct_env(31000))
            self.assertTrue(brakes.evaluate(Decimal("31000"), "USC", NOW).entry_allowed)
            self.assertTrue(brakes.record_transfer(Decimal("-700"), NOW))
            after = brakes.evaluate(Decimal("30300"), "USC", NOW)
            self.assertTrue(after.entry_allowed)
            self.assertFalse(after.flatten)
            self.assertIsNone(after.reason)
        finally:
            os.environ.pop(DETECT_ENV, None)

    def test_a_3200_withdrawal_uses_the_pct_anchor_for_the_cycle_bucket(self):
        os.environ[DETECT_ENV] = "1"
        try:
            store = MemoryFlags()
            brakes = ExnessBrakes.from_env(store, pct_env(31000))
            self.assertTrue(brakes.evaluate(Decimal("31000"), "USC", NOW).entry_allowed)
            self.assertIsNone(store.get_flag(START_FLAG))
            self.assertEqual(store.get_flag(PCT_START_FLAG), "31000")
            self.assertTrue(brakes.record_transfer(Decimal("-3200"), NOW))
            self.assertEqual(store.get_flag(START_TRANSFERS_FLAG), "-3200")
            self.assertIsNone(store.get_flag(START_FLAG))
            after = brakes.evaluate(Decimal("27800"), "USC", NOW)
            self.assertTrue(after.entry_allowed)
            self.assertFalse(after.flatten)
            self.assertIsNone(after.reason)
            bare = ExnessBrakes.from_env(MemoryFlags(), pct_env(31000))
            bare.evaluate(Decimal("31000"), "USC", NOW)
            lost = bare.evaluate(Decimal("27800"), "USC", NOW)
            self.assertEqual((lost.flatten, lost.reason), (True, "daily_loss"))
            fixed = ExnessBrakes.from_env(MemoryFlags(), {})
            self.assertFalse(fixed.record_transfer(Decimal("-3200"), NOW))
            self.assertIsNone(fixed._store.get_flag(START_TRANSFERS_FLAG))
        finally:
            os.environ.pop(DETECT_ENV, None)

    def test_out_of_range_percentages_fail_closed(self):
        for bad in ("25", "80", "99.9", "20.01", "50.01", "0", "-1", "nan", "inf"):
            self.assertIsNone(ExnessBrakes.from_env(MemoryFlags(), pct_env(31000, AI_FLOOR_DAILY_LOSS_PCT=bad)))
        self.assertIsNone(ExnessBrakes.from_env(
            MemoryFlags(), pct_env(31000, AI_FLOOR_MAX_DRAWDOWN_PCT="80")))
        self.assertIsNone(ExnessBrakes.from_env(
            MemoryFlags(), pct_env(31000, AI_FLOOR_DAILY_LOSS_PCT="15", AI_FLOOR_MAX_DRAWDOWN_PCT="10")))
        kept = ExnessBrakes.from_env(MemoryFlags(), {"AI_FLOOR_DAILY_LOSS_PCT": "25", "AI_FLOOR_MAX_DRAWDOWN_PCT": "80"})
        self.assertEqual(kept._limits("USC"), (USC_DAILY, USC_DRAWDOWN))
        edge = ExnessBrakes.from_env(MemoryFlags(), pct_env(31000, AI_FLOOR_DAILY_LOSS_PCT="20",
                                                            AI_FLOOR_MAX_DRAWDOWN_PCT="50"))
        self.assertEqual(edge.percentage_limits("USC", Decimal("31000")), (Decimal("6200"), Decimal("15500")))
        forced = ExnessBrakes(MemoryFlags(), pct_brakes=True, daily_pct=Decimal("99"), drawdown_pct=Decimal("99"))
        self.assertEqual(forced.evaluate(Decimal("31000"), "USC", NOW).reason, "pct_config_invalid")

    def test_turning_percentage_mode_off_leaves_the_fixed_anchor(self):
        store = MemoryFlags()
        fixed = ExnessBrakes.from_env(store, {})
        self.assertTrue(fixed.evaluate(Decimal("25000"), "USC", NOW).entry_allowed)
        self.assertEqual(store.get_flag(START_FLAG), "25000")
        pct = ExnessBrakes.from_env(store, pct_env(31000))
        self.assertTrue(pct.evaluate(Decimal("31000"), "USC", NOW).entry_allowed)
        self.assertEqual(store.get_flag(START_FLAG), "25000")
        self.assertEqual(store.get_flag(PCT_START_FLAG), "31000")
        again = ExnessBrakes.from_env(store, {})
        self.assertEqual(again.evaluate(Decimal("24800"), "USC", NOW).reason, "daily_loss")
        self.assertEqual(store.get_flag(START_FLAG), "25000")

    def test_published_state_and_the_panel_show_the_effective_limits(self):
        import json
        from execution.exness_session import ExnessSession
        from ui.liquid.model import build_dashboard

        env = pct_env(31000)
        adapter, fake = broker(env)
        adapter._read_cache = fake.read_state()
        session = ExnessSession(adapter, env=env, clock=lambda: NOW)
        session._publish_state(NOW)
        published = json.loads(fake.get_flag(STATE_FLAG))
        self.assertEqual(published["daily"], "620")
        self.assertEqual(published["drawdown"], "3100")
        self.assertNotIn("block_reason", published)
        view = build_dashboard(env=env, now=NOW, flags={}, snapshot={
            "as_of": NOW.isoformat(),
            "account_state": {"balance": "31000", "equity": "31000", "currency": "USC"}})
        self.assertIn("620.00", view["brakes"]["daily"]["cap"])
        self.assertIn("3,100.00", view["brakes"]["total"]["cap"])
        self.assertNotIn("200.00", view["brakes"]["daily"]["cap"])
        self.assertIn("620", view["brakes"]["state_line"])

        blocked_env = {"AI_FLOOR_PCT_BRAKES": "1"}
        blocked_broker, blocked_book = broker(blocked_env)
        blocked_broker._read_cache = blocked_book.read_state()
        blocked_session = ExnessSession(blocked_broker, env=blocked_env, clock=lambda: NOW)
        with self.assertLogs("ai_floor.exness", level="WARNING") as logs:
            blocked_session.broker._brakes.evaluate(Decimal("31000"), "USC", NOW)
        self.assertTrue(any("BRAKE_BLOCK" in line and "start_base_unconfirmed" in line for line in logs.output))
        blocked_session._publish_state(NOW)
        blocked_state = json.loads(blocked_book.get_flag(STATE_FLAG))
        self.assertEqual(blocked_state["block_reason"], "start_base_unconfirmed")
        self.assertIsNone(blocked_book.get_flag(START_FLAG))
        self.assertEqual(blocked_book.get_flag(BLOCK_FLAG), "start_base_unconfirmed")
        blocked_view = build_dashboard(env=blocked_env, now=NOW, flags={
            STATE_FLAG: blocked_book.get_flag(STATE_FLAG), BLOCK_FLAG: "start_base_unconfirmed"})
        self.assertEqual(blocked_view["brakes"]["halt"], "Bloqueado")
        self.assertEqual(blocked_view["brakes"]["reason"], "base de inicio sin confirmar")
        self.assertEqual(blocked_view["brakes"]["daily"]["cap"], "bloqueado")
        self.assertIn("base de inicio sin confirmar", blocked_view["brakes"]["state_line"])
        plain = build_dashboard(env={}, now=NOW, flags={})
        self.assertIn("200.00", plain["brakes"]["daily"]["cap"])
        self.assertIn("1,000.00", plain["brakes"]["total"]["cap"])


class UnifiedSizingTests(TestCase):
    def spec(self, volume_max="200"):
        return usc_spec(volume_max)

    def test_unified_sizing_flag_off_is_byte_identical(self):
        spec = self.spec()
        tight = self.spec("1")
        for raw in (None, "0", "true", "yes", "1 ", " 1", 1, "01"):
            env = None if raw is None else {UNIFIED_SIZING_ENV: raw}
            kwargs = {} if env is None else {"env": env, "equity": BALANCE, "currency": "USC"}
            sized, size_reason = size_lots(BALANCE, Decimal("0.01"), ENTRY, STOP, spec, **kwargs)
            capped, cap_reason = capped_lots(BALANCE, BALANCE, ENTRY, STOP, spec, usd_cap=Decimal("100"),
                                              currency="USC", env=env)
            ignored, ignored_reason = capped_lots(BALANCE, BALANCE, ENTRY, STOP, tight, usd_cap=Decimal("100"),
                                                   env=env)
            self.assertEqual((sized, size_reason, capped, cap_reason), (LOTS_UNCAPPED, None, LOTS_CAPPED, None))
            self.assertEqual(f"{sized:f}|{capped:f}".encode(), OFF_BYTES)
            self.assertEqual((ignored, ignored_reason), (LOTS_CAPPED, None))
            self.assertEqual(f"{ignored:f}".encode(), b"1.08")
        bare_size, _ = size_lots(BALANCE, Decimal("0.01"), ENTRY, STOP, self.spec("1"))
        self.assertEqual(bare_size, Decimal("1.00"))

    def test_unified_function_enforces_the_risk_cap_and_volume_max(self):
        on = {UNIFIED_SIZING_ENV: "1"}
        wide = self.spec()
        limited, reason = unified_lots(BALANCE, BALANCE, ENTRY, STOP, wide, risk_cap=Decimal("100"))
        self.assertEqual((limited, reason), (LOTS_CAPPED, None))
        smaller, reason = unified_lots(BALANCE, BALANCE, ENTRY, STOP, wide, risk_cap=Decimal("50"))
        self.assertEqual((smaller, reason), (Decimal("0.54"), None))
        both, reason = unified_lots(BALANCE, BALANCE, ENTRY, STOP, self.spec("1"), risk_cap=Decimal("1000"))
        self.assertEqual((both, reason), (Decimal("1.00"), None))
        clamped, reason = size_lots(BALANCE, Decimal("0.01"), ENTRY, STOP, self.spec("0.50"),
                                    equity=BALANCE, currency="USC", env={**on, RISK_CAP_ENV: "1000"})
        capped, cap_reason = capped_lots(BALANCE, BALANCE, ENTRY, STOP, self.spec("0.50"), usd_cap=Decimal("1000"),
                                         currency="USC", env={**on, RISK_CAP_ENV: "1000"})
        self.assertEqual((clamped, reason, capped, cap_reason), (Decimal("0.50"), None, Decimal("0.50"), None))
        blocked, why = unified_lots(BALANCE, BALANCE, ENTRY, STOP,
                                    InstrumentSpec(Decimal("0.01"), Decimal("0.01"), 6, Decimal("1000"),
                                                   Decimal("100"), Decimal("0.005")),
                                    risk_cap=Decimal("100"))
        self.assertEqual((blocked, why), (Decimal("0"), "min_volume_over_cap"))
        equity_bound, reason = unified_lots(Decimal("5000"), BALANCE, ENTRY, STOP, wide, risk_cap=Decimal("1000"))
        self.assertEqual((equity_bound, reason), (Decimal("0.54"), None))

    def test_balance_20000_is_the_same_size_on_every_path(self):
        env = sizing_env()
        spec = self.spec()
        direct, direct_reason = unified_lots(BALANCE, BALANCE, ENTRY, STOP, spec, risk_cap=Decimal("100"))
        via_size, size_reason = size_lots(BALANCE, Decimal("0.01"), ENTRY, STOP, spec,
                                          equity=BALANCE, currency="USC", env=env)
        via_cap, cap_reason = capped_lots(BALANCE, BALANCE, ENTRY, STOP, spec, usd_cap=Decimal("100"),
                                          currency="USC", env=env)
        via_combo, combo_reason = size_for_cap(BALANCE, BALANCE, ENTRY, STOP, spec, "USC", env=env)
        preview_broker, _book = broker(env)
        preview, preview_reason, _spec = preview_broker.preview_size("EURUSD", ENTRY, STOP, Decimal("0.01"))
        opened_broker, opened = broker(env)
        opened_result = opened_broker.open_market(symbol="EURUSD", side="LONG", quantity=LOTS_UNCAPPED, entry=ENTRY,
                                                  stop=STOP, target=TARGET, client_id="combo-lon-2026-11-11-LONG",
                                                  source_run_id="run-1")
        sent_broker, sent = broker(env)
        sent_result = sent_broker.submit_plan(plan("1.50"), approval("1.50"))
        self.assertEqual((direct, via_size, via_cap, via_combo, preview),
                         (LOTS_CAPPED, LOTS_CAPPED, LOTS_CAPPED, LOTS_CAPPED, LOTS_CAPPED))
        self.assertEqual((direct_reason, size_reason, cap_reason, combo_reason, preview_reason),
                         (None, None, None, None, None))
        self.assertEqual(opened_result.status, ACCEPTED)
        self.assertEqual(opened.commands[0].volume, LOTS_CAPPED)
        self.assertEqual(sent_result.reason, "above_risk")
        self.assertEqual(sent.commands, [])
        off_preview, off_book = broker(armed_env())
        self.assertEqual(off_preview.preview_size("EURUSD", ENTRY, STOP, Decimal("0.01"))[0], LOTS_UNCAPPED)
        off_open, off_opened = broker(armed_env())
        off_result = off_open.open_market(symbol="EURUSD", side="LONG", quantity=LOTS_UNCAPPED, entry=ENTRY,
                                          stop=STOP, target=TARGET, client_id="combo-lon-2026-11-11-LONG",
                                          source_run_id="run-1")
        self.assertEqual(off_result.status, ACCEPTED)
        self.assertEqual(off_opened.commands[0].volume, LOTS_CAPPED)
        self.assertEqual(off_book.reads, 1)
        fresh_off, fresh_off_book = broker(armed_env())
        fresh_on, fresh_on_book = broker(env)
        fresh_off.preview_size("EURUSD", ENTRY, STOP, Decimal("0.01"))
        fresh_on.preview_size("EURUSD", ENTRY, STOP, Decimal("0.01"))
        self.assertEqual(fresh_off_book.reads, fresh_on_book.reads)

    def test_mapping_and_os_environ_both_drive_unified_sizing(self):
        spec = self.spec()
        mapped = EnvMap(sizing_env())
        self.assertNotIsInstance(mapped, dict)
        self.assertNotIsInstance(os.environ, dict)
        via_map, reason = size_for_cap(BALANCE, BALANCE, ENTRY, STOP, spec, "USC", env=mapped)
        self.assertEqual((via_map, reason), (LOTS_CAPPED, None))
        with patch.dict(os.environ, {UNIFIED_SIZING_ENV: "1", RISK_CAP_ENV: "50"}, clear=False):
            via_os, os_reason = size_lots(BALANCE, Decimal("0.01"), ENTRY, STOP, spec,
                                         equity=BALANCE, currency="USC", env=os.environ)
            self.assertEqual((via_os, os_reason), (Decimal("0.54"), None))
        self.assertIsNone(os.environ.get(UNIFIED_SIZING_ENV))
        self.assertEqual(size_lots(BALANCE, Decimal("0.01"), ENTRY, STOP, spec)[0], LOTS_UNCAPPED)
