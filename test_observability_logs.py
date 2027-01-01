"""Observability-only logs: SWING_EVAL and HISTORY_BACKFILL account/error detail."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace
import logging
import re
import unittest
from zoneinfo import ZoneInfo

from execution.combo_history import refresh_cycle_deals
from execution.exness_brakes import MemoryFlags
from runtime.cuenta2_runner import _maybe_swing, reset_swing_eval_log
from execution.exness_transport import Position
from test_cadjpy_daily_bars import SWING_ENV, _broker, _session_candles
from test_combo_history import FakeBroker, FakeHistoryClient
from test_hq_audit_dec19 import _Bar, _long_entry_bars


NY = ZoneInfo("America/New_York")
UTC = timezone.utc
SWING_ON = dict(SWING_ENV)
SWING_OFF = {"AI_FLOOR_BROKER": "exness", "AI_FLOOR_ACCOUNT_ROLE": "cuenta2"}
EVAL_RE = re.compile(
    r"component=cuenta2 event=SWING_EVAL account=cuenta2 symbol=CADJPY "
    r"flag=(on|off) bars=(\d+) last_bar=(\S+) source=(cache|fetch|none) "
    r"evaluated=(true|false) signal=(LONG|SHORT|none) status=(\S+)")
UNSAFE = re.compile(r"(https?://|www\.|[A-Za-z0-9.-]+\.(?:com|net|org|io)\b|token=|api[_-]?key)",
                    re.IGNORECASE)


def _flat_bars(count, price=Decimal("110")):
    start = datetime(2026, 8, 1, 17, 0, tzinfo=NY)
    return [_Bar(price, high=price + 1, low=price - 1, open_time=start + timedelta(days=i))
            for i in range(count)]


class _SwingProbe:
    def __init__(self, bars, env=None, issue=None, source="fetch"):
        self._bars = list(bars or ())
        self._env = dict(env or SWING_ON)
        self.flag_store = MemoryFlags()
        self.opened = []
        self.closed = []
        self.daily_calls = []
        self.quote_calls = 0
        self._open = []
        self._daily_bars_source = source
        self._daily_bars_issue = issue

    def daily_bars(self, symbol="CADJPY", count=160):
        del count
        self.daily_calls.append(symbol)
        return tuple(self._bars)

    def daily_closes(self, symbol="CADJPY", count=160):
        return tuple(bar.close for bar in self.daily_bars(symbol, count))

    def open_trades(self):
        return list(self._open)

    def get_quote(self, symbol):
        del symbol
        self.quote_calls += 1
        return True, Decimal("109.99"), Decimal("110.01")

    def preview_size(self, symbol, entry, stop, risk):
        del symbol, entry, stop, risk
        spec = SimpleNamespace(contract_size=Decimal("100000"), profit_rate=Decimal("0.01"))
        return Decimal("0.10"), None, spec

    def open_market(self, **kwargs):
        self.opened.append(kwargs)
        self._open = [SimpleNamespace(ticket="845999", symbol="CADJPY", side=kwargs["side"],
                                      comment="", price=kwargs["entry"])]
        return SimpleNamespace(status="UNKNOWN", broker_ref="845999")

    def close_market(self, ticket, *, reason, client_id):
        self.closed.append((ticket, reason, client_id))
        self._open = []
        return SimpleNamespace(status="UNKNOWN")

    def _read(self):
        return SimpleNamespace(balance=SimpleNamespace(equity=Decimal("30000")))


class _Capture(logging.Handler):
    def __init__(self):
        super().__init__()
        self.lines = []

    def emit(self, record):
        self.lines.append(record.getMessage())


def _swing_lines(lines):
    return [line for line in lines if "event=SWING_EVAL" in line]


class SwingEvalLogTests(unittest.TestCase):
    def setUp(self):
        reset_swing_eval_log()
        self.capture = _Capture()
        self.logger = logging.getLogger("ai_floor.cuenta2")
        self.logger.addHandler(self.capture)
        self.logger.setLevel(logging.INFO)

    def tearDown(self):
        self.logger.removeHandler(self.capture)
        reset_swing_eval_log()

    def _run(self, env, broker, now):
        return _maybe_swing(env, broker, now)

    def test_flag_off_logs_once_and_does_not_read_bars(self):
        now = datetime(2026, 12, 18, 18, 5, tzinfo=NY)
        broker = _SwingProbe(_flat_bars(110), env=SWING_OFF)
        first = self._run(SWING_OFF, broker, now)
        second = self._run(SWING_OFF, broker, now)
        self.assertEqual(first, {"status": "off"})
        self.assertEqual(second, first)
        self.assertEqual(broker.daily_calls, [])
        lines = _swing_lines(self.capture.lines)
        self.assertEqual(len(lines), 1)
        self.assertRegex(lines[0], EVAL_RE)
        self.assertIn("flag=off", lines[0])
        self.assertIn("status=off", lines[0])
        self.assertIn("source=none", lines[0])
        self.assertIn("evaluated=false", lines[0])

    def test_fetch_then_cache_source_is_visible(self):
        first_at = datetime(2026, 12, 18, 18, 5, tzinfo=NY)
        second_at = datetime(2026, 12, 18, 18, 10, tzinfo=NY)
        candles = _session_candles(first_at, 110)
        fake, broker = _broker(first_at, candles)
        self._run(SWING_ON, broker, first_at)
        fake.positions.append(Position(
            "9001", "CADJPY", "LONG", Decimal("0.10"), Decimal("110.20"),
            comment="swing-cadjpy-2026-12-18", opened_at=first_at))
        broker._clock = lambda: second_at
        fake._clock = lambda: second_at
        self._run(SWING_ON, broker, second_at)
        lines = _swing_lines(self.capture.lines)
        self.assertGreaterEqual(len(lines), 2)
        self.assertIn("source=fetch", lines[0])
        self.assertTrue(any("source=cache" in line for line in lines[1:]))
        self.assertEqual(broker._daily_bars_source, "cache")

    def test_fewer_than_100_bars_is_no_setup_with_short_bars(self):
        now = datetime(2026, 12, 18, 18, 5, tzinfo=NY)
        broker = _SwingProbe(_flat_bars(40))
        result = self._run(SWING_ON, broker, now)
        self.assertEqual(result.get("status"), "no_setup")
        line = _swing_lines(self.capture.lines)[-1]
        self.assertIn("status=no_setup", line)
        self.assertIn("reason=short_bars", line)
        self.assertIn("bars=40", line)
        self.assertIn("evaluated=true", line)

    def test_empty_series_is_no_data(self):
        now = datetime(2026, 12, 18, 18, 5, tzinfo=NY)
        candles = []
        _fake, broker = _broker(now, candles)
        result = self._run(SWING_ON, broker, now)
        self.assertEqual(result.get("status"), "no_data")
        line = _swing_lines(self.capture.lines)[-1]
        self.assertIn("status=no_data", line)
        self.assertIn("reason=empty", line)
        self.assertIn("bars=0", line)
        self.assertIn("last_bar=none", line)

    def test_parse_error_is_distinguishable(self):
        now = datetime(2026, 12, 18, 18, 5, tzinfo=NY)
        _fake, broker = _broker(now, [])
        broker._transport._client.candles = None

        def bad(_path):
            return {"candles": "bad"}

        broker._transport._client.get_json = bad
        result = self._run(SWING_ON, broker, now)
        self.assertEqual(result.get("status"), "no_data")
        line = _swing_lines(self.capture.lines)[-1]
        self.assertIn("status=error:parse", line)
        self.assertIn("reason=parse", line)

    def test_symbol_not_allowed_is_distinguishable(self):
        now = datetime(2026, 12, 18, 18, 5, tzinfo=NY)
        account1 = {"AI_FLOOR_BROKER": "exness"}
        _fake, broker = _broker(now, _session_candles(now, 3), env=account1)
        result = self._run(SWING_ON, broker, now)
        self.assertEqual(result.get("status"), "no_data")
        line = _swing_lines(self.capture.lines)[-1]
        self.assertIn("status=error:symbol_not_allowed", line)
        self.assertIn("reason=symbol_not_allowed", line)
        self.assertEqual(broker.daily_bars("CADJPY"), ())

    def test_evening_evaluation_without_signal(self):
        now = datetime(2026, 12, 18, 18, 5, tzinfo=NY)
        broker = _SwingProbe(_flat_bars(110))
        result = self._run(SWING_ON, broker, now)
        self.assertEqual(result.get("status"), "no_setup")
        line = _swing_lines(self.capture.lines)[-1]
        self.assertIn("status=no_setup", line)
        self.assertIn("signal=none", line)
        self.assertIn("evaluated=true", line)
        self.assertNotIn("reason=short_bars", line)
        self.assertGreaterEqual(int(EVAL_RE.search(line).group(2)), 100)

    def test_long_signal_logs_entered(self):
        now = datetime(2026, 12, 18, 18, 5, tzinfo=NY)
        broker = _SwingProbe(_long_entry_bars())
        result = self._run(SWING_ON, broker, now)
        self.assertEqual(result.get("status"), "UNKNOWN")
        self.assertEqual(result.get("side"), "LONG")
        self.assertEqual(len(broker.opened), 1)
        line = _swing_lines(self.capture.lines)[-1]
        self.assertIn("status=entered", line)
        self.assertIn("signal=LONG", line)
        self.assertIn("evaluated=true", line)

    def test_wait_and_rollover_log_at_most_once(self):
        broker = _SwingProbe(_flat_bars(110))
        wait_at = datetime(2026, 12, 18, 10, 0, tzinfo=NY)
        roll_at = datetime(2026, 12, 18, 17, 10, tzinfo=NY)
        self.assertEqual(self._run(SWING_ON, broker, wait_at).get("status"), "wait")
        self.assertEqual(self._run(SWING_ON, broker, wait_at).get("status"), "wait")
        self.assertEqual(self._run(SWING_ON, broker, roll_at).get("status"), "rollover")
        self.assertEqual(self._run(SWING_ON, broker, roll_at).get("status"), "rollover")
        lines = _swing_lines(self.capture.lines)
        self.assertEqual(len(lines), 2)
        self.assertIn("status=wait", lines[0])
        self.assertIn("evaluated=false", lines[0])
        self.assertIn("status=rollover", lines[1])
        self.assertIn("evaluated=false", lines[1])

    def test_identical_consecutive_cycles_do_not_repeat(self):
        now = datetime(2026, 12, 18, 18, 5, tzinfo=NY)
        broker = _SwingProbe(_flat_bars(110))
        self._run(SWING_ON, broker, now)
        self._run(SWING_ON, broker, now)
        self._run(SWING_ON, broker, now)
        self.assertEqual(len(_swing_lines(self.capture.lines)), 1)

    def test_same_status_and_signal_with_new_evaluated_emits_again(self):
        broker = _SwingProbe((), issue="empty")
        morning = datetime(2026, 12, 18, 10, 0, tzinfo=NY)
        evening = datetime(2026, 12, 18, 18, 5, tzinfo=NY)
        self._run(SWING_ON, broker, morning)
        self._run(SWING_ON, broker, evening)
        lines = _swing_lines(self.capture.lines)
        self.assertEqual(len(lines), 2)
        self.assertIn("status=no_data", lines[0])
        self.assertIn("signal=none", lines[0])
        self.assertIn("evaluated=false", lines[0])
        self.assertIn("status=no_data", lines[1])
        self.assertIn("signal=none", lines[1])
        self.assertIn("evaluated=true", lines[1])

    def test_maybe_swing_results_and_broker_calls_stay_the_same_with_logging(self):
        now = datetime(2026, 12, 18, 18, 5, tzinfo=NY)
        broker = _SwingProbe(_flat_bars(110))
        first = self._run(SWING_ON, broker, now)
        calls_after_first = (list(broker.daily_calls), list(broker.opened), list(broker.closed),
                             broker.quote_calls)
        second = self._run(SWING_ON, broker, now)
        self.assertEqual(first, {"status": "no_setup"})
        self.assertEqual(second, first)
        self.assertEqual(broker.opened, [])
        self.assertEqual(broker.closed, [])
        self.assertEqual(calls_after_first[1:], ([], [], 0))
        self.assertEqual(broker.daily_calls, ["CADJPY", "CADJPY"])
        off = self._run(SWING_OFF, broker, now)
        self.assertEqual(off, {"status": "off"})
        wait = self._run(SWING_ON, broker, datetime(2026, 12, 18, 10, 0, tzinfo=NY))
        self.assertEqual(wait, {"status": "wait"})
        self.assertEqual(broker.opened, [])


class HistoryBackfillAccountTests(unittest.TestCase):
    def _broker(self, role, error):
        store = MemoryFlags()
        client = FakeHistoryClient(error=error)
        broker = FakeBroker(store, client, clock=lambda: datetime(2026, 12, 9, 15, 0, tzinfo=UTC))
        broker._env = {} if role == "cuenta1" else {"AI_FLOOR_ACCOUNT_ROLE": "cuenta2"}
        return broker

    def test_cycle_deals_unread_carries_error_and_account_for_both_roles(self):
        now = datetime(2026, 12, 9, 15, 0, tzinfo=UTC)
        for role in ("cuenta1", "cuenta2"):
            with self.subTest(role=role):
                broker = self._broker(role, RuntimeError("read_failed:429:3015:REQUEST_RATE_LIMIT:deals"))
                with self.assertLogs("ai_floor.session_combo", level=logging.INFO) as logs:
                    self.assertFalse(refresh_cycle_deals(broker, now))
                text = "\n".join(logs.output)
                self.assertIn("event=HISTORY_BACKFILL", text)
                self.assertIn("status=skip", text)
                self.assertIn("reason=cycle_deals_unread", text)
                self.assertIn("error_type=RuntimeError", text)
                self.assertIn("error=read_failed:429:3015:REQUEST_RATE_LIMIT:deals", text)
                self.assertIn("account=%s" % role, text)

    def test_sanitized_error_drops_url_host_and_token(self):
        now = datetime(2026, 12, 9, 15, 0, tzinfo=UTC)
        dirty = RuntimeError("https://trade.example.invalid/v1/history?token=abcd1234 host=gw.example")
        broker = self._broker("cuenta1", dirty)
        with self.assertLogs("ai_floor.session_combo", level=logging.INFO) as logs:
            self.assertFalse(refresh_cycle_deals(broker, now))
        text = "\n".join(logs.output)
        self.assertIn("reason=cycle_deals_unread", text)
        self.assertIn("error_type=RuntimeError", text)
        self.assertIn("error=none", text)
        self.assertIn("account=cuenta1", text)
        self.assertIsNone(UNSAFE.search(text))
        self.assertNotIn("example.invalid", text)
        self.assertNotIn("abcd1234", text)
        self.assertNotIn("gw.example", text)


class DashboardAccountFilterTests(unittest.TestCase):
    def test_dashboard_process_leaves_history_view_lines_untagged(self):
        from unittest.mock import patch
        from execution.account_log import install_account_filter
        install_account_filter()
        log = logging.getLogger("ai_floor.session_combo")
        lines = (
            "component=session_combo event=HISTORY_VIEW rows=0 tickets= curve_points=0 "
            "range_30=0 range_90=0 range_365=0 range_all=0 source=exness_flags",
            "component=session_combo event=HISTORY_DEALS_MERGE added=0",
            "component=session_combo event=LIVE_HISTORY_MERGE added=0",
        )
        with patch("execution.account_log.in_dashboard_process", return_value=True):
            with self.assertLogs("ai_floor.session_combo", level=logging.INFO) as panel:
                for line in lines:
                    log.info(line)
        panel_text = "\n".join(panel.output)
        for event in ("HISTORY_VIEW", "HISTORY_DEALS_MERGE", "LIVE_HISTORY_MERGE"):
            self.assertIn("event=%s" % event, panel_text)
        self.assertNotIn("account=cuenta1", panel_text)
        self.assertNotIn("account=cuenta2", panel_text)
        self.assertNotIn("account=panel", panel_text)
        with patch("execution.account_log.in_dashboard_process", return_value=False):
            with self.assertLogs("ai_floor.session_combo", level=logging.INFO) as trading:
                log.info(lines[0])
        self.assertIn("account=cuenta1", trading.output[0])

    def test_streamlit_argv_is_the_dashboard_process(self):
        from execution.account_log import in_dashboard_process
        self.assertTrue(in_dashboard_process(
            ["/usr/bin/python", "-m", "streamlit", "run", "ui/asgi_app.py"]))
        self.assertTrue(in_dashboard_process(
            ["/home/ubuntu/.local/lib/python3.12/site-packages/streamlit/__main__.py",
             "run", "ui/asgi_app.py"]))
        self.assertFalse(in_dashboard_process(["python", "-m", "unittest", "discover"]))


if __name__ == "__main__":
    unittest.main()
