"""CADJPY D1 bars for Account 2 swing. Combo PIP stays on USDJPY, EURUSD and GBPUSD."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
import logging
import tempfile
import unittest
from urllib.parse import parse_qs, urlparse
from zoneinfo import ZoneInfo

from execution.broker_port import BrokerBalance
from execution.exness_brakes import ExnessBrakes
from execution.exness_broker import ExnessBroker
from execution.exness_m5 import parse_candle_payload
from execution.exness_transport import FakeExnessTransport
from execution.session_combo import BAR_SYMBOLS, M5Bar, PIP, pip_size
from runtime.cuenta2_runner import _maybe_swing, run_once


NY = ZoneInfo("America/New_York")
UTC = timezone.utc
SWING_ENV = {
    "AI_FLOOR_BROKER": "exness",
    "AI_FLOOR_ACCOUNT_ROLE": "cuenta2",
    "AI_FLOOR_ACCOUNT_2_SWING": "1",
}


def _live_candle(at, open_, high, low, close, volume=12.5):
    return {
        "time": at.astimezone(UTC).isoformat().replace("+00:00", "Z"),
        "open": open_,
        "high": high,
        "low": low,
        "close": close,
        "volume": volume,
    }


class _CandleClient:
    def __init__(self, candles):
        self.account_id = "100"
        self.candles = list(candles)
        self.paths = []

    def get_json(self, path):
        self.paths.append(path)
        query = parse_qs(urlparse(path).query)
        start = datetime.fromisoformat(query["from"][0].replace("Z", "+00:00"))
        end = datetime.fromisoformat(query["to"][0].replace("Z", "+00:00"))
        rows = []
        for row in self.candles:
            stamp = datetime.fromisoformat(row["time"].replace("Z", "+00:00"))
            if start <= stamp < end:
                rows.append(row)
        return {"candles": rows}


def _session_candles(now, days, price=Decimal("110.20")):
    """One live-shaped M5 candle inside each closed 17:00 NY session."""
    rows = []
    local_now = now.astimezone(NY)
    session_open = local_now.replace(hour=17, minute=0, second=0, microsecond=0)
    if local_now < session_open:
        session_open -= timedelta(days=1)
    # Last fully closed session ends at the most recent 17:00 NY that is already past.
    last_closed_open = session_open - timedelta(days=1)
    for offset in range(days):
        opened = last_closed_open - timedelta(days=days - 1 - offset)
        stamp = opened + timedelta(hours=1)
        close = price
        rows.append(_live_candle(stamp, float(close), float(close + Decimal("0.15")),
                                 float(close - Decimal("0.10")), float(close)))
    return rows


def _broker(now, candles, env=None):
    env = dict(SWING_ENV if env is None else env)
    fake = FakeExnessTransport(clock=lambda: now)
    fake.balance = BrokerBalance(Decimal("30000"), Decimal("30000"), Decimal("0"), "USC")
    fake.instruments = ("EURUSD", "GBPUSD", "USDJPY", "CADJPY")
    fake._client = _CandleClient(candles)
    broker = ExnessBroker(fake, env=env, brakes=ExnessBrakes.from_env(fake, env), clock=lambda: now)
    return fake, broker


class CadjpyDailyBarTests(unittest.TestCase):
    def test_parse_candle_payload_accepts_live_cadjpy_shape(self):
        live = {"candles": [_live_candle(datetime(2026, 11, 12, 0, 15, tzinfo=UTC),
                                         110.1, 110.4, 109.8, 110.2)]}
        bars, reason = parse_candle_payload(live, "CADJPY")
        self.assertIsNone(reason)
        self.assertEqual(len(bars), 1)
        self.assertEqual(bars[0].symbol, "CADJPY")
        self.assertEqual(bars[0].close, Decimal("110.2"))
        self.assertEqual(bars[0].open_time, datetime(2026, 11, 12, 0, 15, tzinfo=UTC))

    def test_daily_bars_builds_closed_ny_sessions_from_cadjpy_m5(self):
        now = datetime(2026, 12, 18, 18, 5, tzinfo=NY)
        candles = _session_candles(now, 3)
        _fake, broker = _broker(now, candles)
        bars = broker.daily_bars("CADJPY", count=10)
        self.assertEqual(len(bars), 3)
        self.assertTrue(all(bar.symbol == "CADJPY" for bar in bars))
        self.assertEqual(bars[0].open_time, datetime(2026, 12, 15, 17, 0, tzinfo=NY))
        self.assertEqual(bars[-1].open_time, datetime(2026, 12, 17, 17, 0, tzinfo=NY))
        self.assertEqual(bars[-1].close, Decimal("110.2"))
        self.assertTrue(all("instrument=CADJPY" in path for path in broker._transport._client.paths))

    def test_account2_runner_consumes_cadjpy_daily_bars_without_swing_bars_failed(self):
        now = datetime(2026, 12, 18, 18, 5, tzinfo=NY)
        candles = _session_candles(now, 110)
        fake, broker = _broker(now, candles)
        with tempfile.TemporaryDirectory() as folder:
            env = dict(SWING_ENV)
            env["AI_FLOOR_EXNESS_STATE_DB_PATH"] = str(Path(folder) / "cuenta2.db")
            env["AI_FLOOR_COMBO_SIGNAL_PATH"] = str(Path(folder) / "combo_signal.json")
            records = []

            class _Capture(logging.Handler):
                def emit(self, record):
                    records.append(record.getMessage())

            handler = _Capture()
            logger = logging.getLogger("ai_floor.cuenta2")
            logger.addHandler(handler)
            try:
                result = _maybe_swing(env, broker, now)
                run_once(env, broker, now=now)
            finally:
                logger.removeHandler(handler)
            self.assertNotIn("SWING_BARS_FAILED", "\n".join(records))
            self.assertNotEqual(result.get("status"), "no_data")
            self.assertEqual(result.get("status"), "no_setup")
        self.assertGreaterEqual(len(broker.daily_bars("CADJPY")), 100)
        self.assertEqual(fake.commands, [])

    def test_unsupported_symbols_are_still_rejected(self):
        opened = datetime(2026, 11, 12, 0, 15, tzinfo=UTC)
        live = {"candles": [_live_candle(opened, 1.1, 1.2, 1.0, 1.15)]}
        with self.assertRaises(ValueError) as raised:
            parse_candle_payload(live, "XAUUSD")
        self.assertEqual(str(raised.exception), "symbol")
        with self.assertRaises(ValueError):
            M5Bar(opened, Decimal("1.1"), Decimal("1.2"), Decimal("1.0"), Decimal("1.15"), "EURJPY")
        self.assertEqual(set(PIP), {"USDJPY", "EURUSD", "GBPUSD"})
        self.assertEqual(BAR_SYMBOLS, frozenset({"USDJPY", "EURUSD", "GBPUSD", "CADJPY"}))
        self.assertIsNone(pip_size("CADJPY"))
        self.assertEqual(pip_size("USDJPY"), Decimal("0.01"))
        now = datetime(2026, 12, 18, 18, 5, tzinfo=NY)
        account1 = {"AI_FLOOR_BROKER": "exness"}
        _fake, broker = _broker(now, _session_candles(now, 3), env=account1)
        self.assertEqual(broker.daily_bars("CADJPY"), ())
        usd, reason = parse_candle_payload(
            {"candles": [_live_candle(opened, 150.1, 150.4, 149.8, 150.2)]}, "USDJPY")
        self.assertIsNone(reason)
        self.assertEqual(usd[0].symbol, "USDJPY")


if __name__ == "__main__":
    unittest.main()
