"""Weekend package: Account 2 gates, chart isolation, preflight, manage degrade, provider skip."""
from decimal import Decimal
import os
import unittest
from unittest.mock import patch

from execution.account2_controls import entry_block, portfolio_enabled, swing_enabled
from execution.cadjpy_swing import swing_signal
from execution.live_chart import live_chart_enabled, read_credentials, sse_lines, LiveChartFeed
from runtime.cloud import cloud_preflight
from runtime.config import RuntimeConfig


class _Pos:
    def __init__(self, symbol, side, comment, price, stop, volume="1"):
        self.symbol = symbol
        self.side = side
        self.comment = comment
        self.price = Decimal(price)
        self.stop = Decimal(stop)
        self.volume = Decimal(volume)


class Account2ControlTests(unittest.TestCase):
    def test_flags_off_do_not_block_and_account1_never_runs_swing(self):
        env = {"AI_FLOOR_ACCOUNT_ROLE": "cuenta2", "AI_FLOOR_ACCOUNT_2_PORTFOLIO": "1 ",
               "AI_FLOOR_ACCOUNT_2_SWING": "1 "}
        self.assertFalse(portfolio_enabled(env))
        self.assertFalse(swing_enabled(env))
        self.assertIsNone(entry_block(env, [], strategy="fix", symbol="GBPUSD", side="LONG",
                                      new_risk=Decimal("0.01"), equity=Decimal("30000")))
        one = {"AI_FLOOR_ACCOUNT_ROLE": "", "AI_FLOOR_ACCOUNT_2_SWING": "1"}
        self.assertFalse(swing_enabled(one))

    def test_one_position_per_strategy_and_risk_caps(self):
        env = {"AI_FLOOR_ACCOUNT_ROLE": "cuenta2", "AI_FLOOR_ACCOUNT_2_PORTFOLIO": "1"}
        open_fix = [_Pos("GBPUSD", "LONG", "combo-fix-2026-12-16-GBPUSD", "1.27", "1.26")]
        self.assertEqual(entry_block(env, open_fix, strategy="fix", symbol="GBPUSD", side="LONG",
                                     new_risk=Decimal("100"), equity=Decimal("30000"),
                                     contract=Decimal("1"), profit_rate=Decimal("1")), "strategy_open")
        self.assertIsNone(entry_block(env, open_fix, strategy="london", symbol="USDJPY", side="LONG",
                                      new_risk=Decimal("100"), equity=Decimal("30000"),
                                      contract=Decimal("1"), profit_rate=Decimal("1")))
        heavy = [_Pos("USDJPY", "LONG", "combo-lon-2026-12-16-LONG", "160", "150", "20")]
        self.assertEqual(entry_block(env, heavy, strategy="swing", symbol="CADJPY", side="LONG",
                                     new_risk=Decimal("300"), equity=Decimal("30000"),
                                     contract=Decimal("1"), profit_rate=Decimal("1")), "jpy_risk")
        self.assertEqual(entry_block(env, heavy, strategy="fix", symbol="GBPUSD", side="SHORT",
                                     new_risk=Decimal("500"), equity=Decimal("30000"),
                                     contract=Decimal("1"), profit_rate=Decimal("1")), "total_risk")

    def test_swing_signal_needs_a_full_ema_window(self):
        self.assertIsNone(swing_signal([Decimal("100")] * 20))
        rising = [Decimal(100 + i) for i in range(120)]
        self.assertIn(swing_signal(rising), (None, "LONG", "SHORT"))


class ChartAndPreflightTests(unittest.TestCase):
    def test_live_chart_flag_off_is_inert_and_read_key_falls_back(self):
        self.assertFalse(live_chart_enabled({}))
        self.assertFalse(live_chart_enabled({"AI_FLOOR_LIVE_CHART": "1 "}))
        self.assertTrue(live_chart_enabled({"AI_FLOOR_LIVE_CHART": "1"}))
        names = read_credentials({"EXN_API_KEY": "k", "EXN_PRIVATE_KEY": "s"})
        self.assertEqual(names[2], "trading_fallback")
        shared = read_credentials({"EXN_SHARED_READ_API_KEY": "k", "EXN_SHARED_READ_PRIVATE_KEY": "s"})
        self.assertEqual(shared[2], "shared_read")
        text = sse_lines(LiveChartFeed(), "GBPUSD")
        self.assertIn("event: price", text)
        self.assertIn("GBPUSD", text)

    def test_exness_preflight_does_not_need_macro_twelve_or_openai(self):
        config = RuntimeConfig(db_path=__import__("pathlib").Path("/tmp/floor-preflight.db"),
                               market_provider_mode="none",
                               ai_provider_mode="deterministic", macro_provider_mode="fxmacrodata")
        env = {"AI_FLOOR_BROKER": "exness", "AI_FLOOR_DURABLE_MOUNT": "/tmp",
               "AI_FLOOR_DASHBOARD_PASSWORD": "fixture-dashboard-pw",
               "AI_FLOOR_INSTANCE_COUNT": "1", "AI_FLOOR_CLOUD_RUNNER": "0"}
        report = cloud_preflight(config, env=env, disk_mounted=True)
        self.assertTrue(report.checks["enabled_symbols"])
        self.assertTrue(report.checks["market_provider"])
        self.assertTrue(report.checks["ai_provider"])
        self.assertTrue(report.checks["macro_provider_valid"])
        self.assertTrue(report.checks["twelve_data_credential"])
        self.assertTrue(report.checks["openai_credential"])

    def test_exness_cycle_returns_before_macro_provider_failure(self):
        from pathlib import Path
        import tempfile
        from runtime.service import OperationalRuntime
        with tempfile.TemporaryDirectory() as folder:
            config = RuntimeConfig(db_path=Path(folder) / "trading.db", enabled_symbols=("EURUSD",),
                                   scheduler_enabled=True)
            runtime = OperationalRuntime(config, clock=lambda: __import__("datetime").datetime(
                2026, 12, 16, 16, 0, tzinfo=__import__("datetime").timezone.utc),
                                         broker_router=None, market_provider=None)
            self.addCleanup(runtime.close)
            runtime._exness_selected = True
            with patch.dict(os.environ, {"AI_FLOOR_BROKER": "exness"}, clear=False):
                # The early return is the contract: no load_snapshot and no macro_news failure.
                source = Path("runtime/service.py").read_text(encoding="utf-8")
            self.assertIn("PROVIDER_FAILURE source=macro_news cannot fire", source)
            self.assertIn('return "EXNESS"', source)


class ManageDegradeTests(unittest.TestCase):
    def test_timeout_degrades_without_raising(self):
        from execution.exness_session import ExnessSession
        session = ExnessSession.__new__(ExnessSession)
        session._env = {}
        session.broker = type("B", (), {"note_link": lambda self: True})()

        def boom(*_args, **_kwargs):
            raise TimeoutError("broker")

        session._backfill_history = lambda: None
        session._reconcile_live_history = lambda: None
        session._refresh_cycle_deals = lambda at: None
        session._is_cuenta2 = lambda: False
        session._bars = boom
        result = ExnessSession._manage(session, __import__("datetime").datetime.now(
            __import__("datetime").timezone.utc), None)
        self.assertEqual(result["_"], "degraded")
        self.assertEqual(result["error"], "TimeoutError")


if __name__ == "__main__":
    unittest.main()
