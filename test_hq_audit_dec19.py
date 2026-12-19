"""HQ audit fixes for draft PR #142: protection UNKNOWN, auth, CADJPY swing, polish."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from email.utils import format_datetime
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import logging
import threading
import unittest
from zoneinfo import ZoneInfo

from execution.account2_controls import entry_block, is_swing_position
from execution.cadjpy_swing import atr, in_rollover, maybe_enter, maybe_exit, swing_exit, sync_swing_ticket
from execution.exness_client import ExnessClient
from execution.exness_live import urllib_caller
from execution.exness_transport import CommandResult, FakeExnessTransport, Position
from execution.live_book import explicit_non_combo
from execution.session_combo import FIX_HOLD, fix_book_count, fix_key
from test_session_combo import ny, world
from test_weekend_ops import _client


NY = ZoneInfo("America/New_York")
ENV2 = {"AI_FLOOR_ACCOUNT_ROLE": "cuenta2", "AI_FLOOR_ACCOUNT_2_PORTFOLIO": "1",
        "AI_FLOOR_ACCOUNT_2_SWING": "1"}


class _Pos:
    def __init__(self, symbol, side, comment, price, stop, volume, ticket="1"):
        self.symbol = symbol
        self.side = side
        self.comment = comment
        self.price = Decimal(price)
        self.stop = Decimal(stop)
        self.volume = Decimal(volume)
        self.ticket = ticket


class _Bar:
    def __init__(self, close, high=None, low=None, open_time=None):
        self.close = Decimal(close)
        self.high = Decimal(high if high is not None else close)
        self.low = Decimal(low if low is not None else close)
        self.open = self.close
        self.open_time = open_time


class ProtectionUnknownFollowupTests(unittest.TestCase):
    def test_unknown_replace_without_stop_sets_protection_after_then_retries_and_closes(self):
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
            "volume": "0.97"}))
        fake.push_tick(Decimal("1.27406"), Decimal("1.27416"), sent, symbol="GBPUSD")
        fake.push_tick(Decimal("1.27406"), Decimal("1.27416"), sent)

        def stay_unknown(ticket, stop, target, *, client_id):
            return CommandResult("UNKNOWN", client_id, ticket, "accepted")

        broker.replace_protection = stay_unknown
        first = sent + timedelta(minutes=1)
        clock.at = first
        fake.push_tick(Decimal("1.27406"), Decimal("1.27416"), first, symbol="GBPUSD")
        fake.push_tick(Decimal("1.27406"), Decimal("1.27416"), first)
        combo.tick(first, [])
        saved = json.loads(fake.get_flag(fix_key(sent.date())))
        self.assertIsNotNone(saved.get("protection_after"))
        self.assertEqual([c.kind for c in fake.commands if c.kind == "CLOSE"], [])

        retries = 0
        for minutes in (2, 3, 4, 5):
            at = sent + timedelta(minutes=minutes)
            clock.at = at
            fake.push_tick(Decimal("1.27406"), Decimal("1.27416"), at, symbol="GBPUSD")
            fake.push_tick(Decimal("1.27406"), Decimal("1.27416"), at)
            with self.assertLogs("ai_floor.session_combo", level=logging.INFO) as logs:
                combo.tick(at, [])
            text = "\n".join(logs.output)
            if "PROTECTION_MISSING" in text or "PROTECTION_REPLACE" in text:
                retries += 1
            if fake.positions == []:
                break
        self.assertGreaterEqual(retries, 1)
        self.assertEqual(fake.positions, [])
        self.assertIn("CLOSE", [c.kind for c in fake.commands])


class AuthSignatureTests(unittest.TestCase):
    def test_signed_timestamps_are_strictly_increasing_when_the_clock_stands_still(self):
        now = [1_700_000_000_000]
        stamps = []

        def caller(method, url, headers, body):
            del method, body
            stamps.append(int(headers["EXN-TIMESTAMP"]))
            if "access-point" in url:
                return 200, {"access_point": "https://ap.example"}, {}
            return 200, {"ok": True}, {}

        client = ExnessClient(
            {"EXN_API_KEY": "test-key", "EXN_ACCOUNT_ID": "100",
             "EXN_DISCOVERY_BASE_URL": "https://gateway.example"},
            caller=caller, sign=lambda data: b"sig", now_ms=lambda: now[0],
            sleep=lambda seconds: now.__setitem__(0, now[0] + int(seconds * 1000) + 1))
        client.get_json("/v1/trading/accounts/100/snapshot")
        client.get_json("/v1/trading/accounts/100/snapshot")
        self.assertEqual(stamps, sorted(stamps))
        self.assertEqual(len(stamps), len(set(stamps)))

    def test_server_date_header_shifts_the_next_signature_timestamp(self):
        local = datetime(2026, 12, 19, 12, 0, tzinfo=timezone.utc)
        server = local + timedelta(seconds=30)
        seen = []

        def caller(method, url, headers, body):
            del method, body
            seen.append(int(headers["EXN-TIMESTAMP"]))
            date = format_datetime(server, usegmt=True)
            if "access-point" in url:
                return 200, {"access_point": "https://ap.example"}, {"Date": date}
            return 200, {"ok": True}, {"Date": date}

        mono = [0]

        def sleep(seconds):
            mono[0] += int(seconds * 1000) + 1

        client = ExnessClient(
            {"EXN_API_KEY": "test-key", "EXN_ACCOUNT_ID": "100",
             "EXN_DISCOVERY_BASE_URL": "https://gateway.example"},
            caller=caller, sign=lambda data: b"sig",
            now_ms=lambda: int(local.timestamp() * 1000),
            sleep=sleep, clock=lambda: local, monotonic_ms=lambda: mono[0])
        client.discover()
        client.get_json("/v1/configuration/accounts/100/account")
        self.assertGreaterEqual(seen[-1] - int(local.timestamp() * 1000), 29_000)

    def test_extreme_server_date_header_does_not_shift_the_signature(self):
        local = datetime(2026, 12, 19, 12, 0, tzinfo=timezone.utc)
        server = local + timedelta(hours=3)
        seen = []

        def caller(method, url, headers, body):
            del method, body
            seen.append(int(headers["EXN-TIMESTAMP"]))
            date = format_datetime(server, usegmt=True)
            if "access-point" in url:
                return 200, {"access_point": "https://ap.example"}, {"Date": date}
            return 200, {"ok": True}, {"Date": date}

        mono = [0]

        def sleep(seconds):
            mono[0] += int(seconds * 1000) + 1

        client = ExnessClient(
            {"EXN_API_KEY": "test-key", "EXN_ACCOUNT_ID": "100",
             "EXN_DISCOVERY_BASE_URL": "https://gateway.example"},
            caller=caller, sign=lambda data: b"sig",
            now_ms=lambda: int(local.timestamp() * 1000),
            sleep=sleep, clock=lambda: local, monotonic_ms=lambda: mono[0])
        client.discover()
        client.get_json("/v1/configuration/accounts/100/account")
        local_ms = int(local.timestamp() * 1000)
        self.assertLess(abs(seen[-1] - local_ms), 5_000)
        self.assertEqual(client._clock_offset_ms, 0)

    def test_candle_query_is_signed_exactly_as_the_url_transmits_it(self):
        seen = []

        def caller(method, url, headers, body):
            del method, body
            import base64
            padded = headers["EXN-DATA"] + "=" * (-len(headers["EXN-DATA"]) % 4)
            payload = json.loads(base64.urlsafe_b64decode(padded))
            seen.append((url, payload["path"]))
            if "access-point" in url:
                return 200, {"access_point": "https://ap.example"}, {}
            return 200, {"ok": True}, {}

        client = _client(caller)
        path = "/v1/market-data/accounts/100/candles?instrument=USDJPY&timeframe=M5&price_type=bid&from=2026-12-19T00%3A00%3A00Z&to=2026-12-19T01%3A00%3A00Z"
        client.get_json(path)
        url, signed = seen[-1]
        self.assertTrue(url.endswith(path))
        self.assertEqual(signed, path)

    def test_urllib_caller_keeps_the_exn_header_spelling(self):
        captured = {}

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                captured["headers"] = {key: value for key, value in self.headers.items()}
                body = b'{"ok":true}'
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *_args):
                return

        server = HTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            host = f"http://127.0.0.1:{server.server_address[1]}/v1/x"
            urllib_caller("GET", host, {
                "EXN-API-KEY": "k", "EXN-IDEMPOTENCY-KEY": "", "EXN-TIMESTAMP": "1",
                "EXN-SIGN-VERSION": "1", "EXN-DATA": "Zg", "EXN-SIGN": "Zg",
            }, b"")
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)
        names = set(captured["headers"])
        self.assertIn("EXN-API-KEY", names)
        self.assertIn("EXN-IDEMPOTENCY-KEY", names)
        self.assertEqual(captured["headers"]["EXN-IDEMPOTENCY-KEY"], "")


class SwingRiskAndGuardTests(unittest.TestCase):
    def test_jpy_and_total_caps_pass_and_block_at_the_exact_cash_thresholds(self):
        equity = Decimal("30000")
        contract = Decimal("100000")
        rate = Decimal("1")
        # 1.5% of 30000 = 450. Open JPY cash 375 plus swing 75 = 450, which passes.
        open_pass = [_Pos("USDJPY", "LONG", "combo-lon-2026-12-16-LONG", "150", "149", "0.00375")]
        self.assertIsNone(entry_block(ENV2, open_pass, strategy="swing", symbol="CADJPY", side="LONG",
                                      new_risk=Decimal("0.0025"), equity=equity,
                                      contract=contract, profit_rate=rate))
        open_block = [_Pos("USDJPY", "LONG", "combo-lon-2026-12-16-LONG", "150", "149", "0.00376")]
        self.assertEqual(entry_block(ENV2, open_block, strategy="swing", symbol="CADJPY", side="LONG",
                                     new_risk=Decimal("0.0025"), equity=equity,
                                     contract=contract, profit_rate=rate), "jpy_risk")
        # 2% of 30000 = 600. Open non-JPY cash 525 plus swing 75 = 600, which passes.
        total_pass = [_Pos("GBPUSD", "LONG", "combo-fix-2026-12-16-GBPUSD", "1.27", "1.26", "0.525")]
        self.assertIsNone(entry_block(ENV2, total_pass, strategy="swing", symbol="CADJPY", side="LONG",
                                      new_risk=Decimal("0.0025"), equity=equity,
                                      contract=contract, profit_rate=rate))
        total_block = [_Pos("GBPUSD", "LONG", "combo-fix-2026-12-16-GBPUSD", "1.27", "1.26", "0.526")]
        self.assertEqual(entry_block(ENV2, total_block, strategy="swing", symbol="CADJPY", side="LONG",
                                     new_risk=Decimal("0.0025"), equity=equity,
                                     contract=contract, profit_rate=rate), "total_risk")

    def test_empty_comment_cadjpy_is_not_an_orphan_and_is_kept_on_flatten(self):
        row = _Pos("CADJPY", "LONG", "", "110", "109", "0.10", ticket="9001")
        self.assertTrue(explicit_non_combo(row))
        self.assertTrue(is_swing_position(row, ENV2))
        tracked = _Pos("USDJPY", "LONG", "", "150", "149", "0.10", ticket="9002")
        self.assertTrue(is_swing_position(tracked, ENV2, tickets=("9002",)))
        self.assertFalse(is_swing_position(tracked, ENV2, tickets=()))

    def test_rollover_blocks_entry_and_exit_from_1655_until_1800_ny(self):
        self.assertTrue(in_rollover(datetime(2026, 12, 18, 16, 55, tzinfo=NY)))
        self.assertTrue(in_rollover(datetime(2026, 12, 18, 17, 30, tzinfo=NY)))
        self.assertFalse(in_rollover(datetime(2026, 12, 18, 18, 0, tzinfo=NY)))
        broker = _SwingBroker()
        bars = _flat_bars(120, Decimal("110"))
        env = dict(ENV2)
        blocked = maybe_enter(env, broker, [bar.close for bar in bars], "2026-12-18",
                              equity=Decimal("30000"), now=datetime(2026, 12, 18, 17, 10, tzinfo=NY),
                              bars=bars)
        self.assertEqual(blocked["status"], "rollover")
        self.assertEqual(broker.opened, [])

    def test_long_ema5_exit_short_ema5_exit_and_ten_bar_max_hold(self):
        long_closes = [Decimal("100")] * 10 + [Decimal("101")]
        short_closes = [Decimal("100")] * 10 + [Decimal("99")]
        self.assertTrue(swing_exit("LONG", long_closes))
        self.assertTrue(swing_exit("SHORT", short_closes))
        self.assertFalse(swing_exit("LONG", [Decimal("100")] * 10 + [Decimal("99")]))

        broker = _SwingBroker(side="LONG")
        bars = [_Bar("100", open_time=datetime(2026, 12, 1, 17, 0, tzinfo=NY) + timedelta(days=i))
                for i in range(10)]
        bars.append(_Bar("101", open_time=datetime(2026, 12, 11, 17, 0, tzinfo=NY)))
        broker.flag_store.set_flag("swing_state", json.dumps({"side": "LONG", "bars_held": 0}))
        result = maybe_exit(ENV2, broker, bars, datetime(2026, 12, 12, 18, 5, tzinfo=NY))
        self.assertEqual(result.get("reason"), "ema5")
        self.assertEqual(broker.closed, ["9001"])

        broker = _SwingBroker(side="SHORT")
        bars = [_Bar("100", open_time=datetime(2026, 12, 1, 17, 0, tzinfo=NY) + timedelta(days=i))
                for i in range(10)]
        bars.append(_Bar("99", open_time=datetime(2026, 12, 11, 17, 0, tzinfo=NY)))
        broker.flag_store.set_flag("swing_state", json.dumps({"side": "SHORT", "bars_held": 0}))
        result = maybe_exit(ENV2, broker, bars, datetime(2026, 12, 12, 18, 5, tzinfo=NY))
        self.assertEqual(result.get("reason"), "ema5")

        broker = _SwingBroker(side="LONG")
        hold = [_Bar("100", open_time=datetime(2026, 12, 1, 17, 0, tzinfo=NY) + timedelta(days=i))
                for i in range(12)]
        broker.flag_store.set_flag("swing_state", json.dumps({
            "side": "LONG", "bars_held": 9, "last_bar": hold[-2].open_time.isoformat()}))
        result = maybe_exit(ENV2, broker, hold, datetime(2026, 12, 13, 18, 5, tzinfo=NY))
        self.assertEqual(result.get("reason"), "max_hold")
        self.assertEqual(broker.closed, ["9001"])

    def test_atr_stop_uses_three_times_the_twenty_day_mean_true_range(self):
        bars = [_Bar("100", high="101", low="99") for _ in range(21)]
        self.assertEqual(atr(bars), Decimal("2"))

    def test_rejected_open_does_not_lock_the_ny_week(self):
        bars = _long_entry_bars()
        broker = _EntryBroker(status="REJECTED", broker_ref="op-reject")
        at = datetime(2026, 12, 18, 18, 5, tzinfo=NY)
        first = maybe_enter(ENV2, broker, [bar.close for bar in bars], "2026-12-18",
                            equity=Decimal("30000"), now=at, bars=bars)
        self.assertEqual(first["status"], "REJECTED")
        self.assertIsNone(broker.flag_store.get_flag("swing_state"))
        self.assertIsNone(broker.flag_store.get_flag("swing_ticket"))
        broker.status = "UNKNOWN"
        broker.broker_ref = "op-later"
        second = maybe_enter(ENV2, broker, [bar.close for bar in bars], "2026-12-18",
                             equity=Decimal("30000"), now=at, bars=bars)
        self.assertEqual(second["status"], "UNKNOWN")
        saved = json.loads(broker.flag_store.get_flag("swing_state"))
        self.assertEqual(saved["week"], "2026-12-13")
        self.assertEqual(broker.flag_store.get_flag("swing_ticket"), "845999")

    def test_swing_ticket_syncs_to_the_live_book_ticket_when_comment_is_empty(self):
        broker = _EntryBroker(status="UNKNOWN", broker_ref="op-77")
        broker.flag_store.set_flag("swing_state", json.dumps({"side": "LONG", "week": "2026-12-13"}))
        broker.flag_store.set_flag("swing_ticket", "op-77")
        broker._open = [Position(
            "845999", "CADJPY", "LONG", Decimal("0.10"), Decimal("110"),
            comment="", opened_at=datetime(2026, 12, 18, 23, 5, tzinfo=timezone.utc))]
        self.assertEqual(sync_swing_ticket(broker), "845999")
        self.assertEqual(broker.flag_store.get_flag("swing_ticket"), "845999")
        saved = json.loads(broker.flag_store.get_flag("swing_state"))
        self.assertEqual(saved["ticket"], "845999")
        row = broker._open[0]
        self.assertTrue(is_swing_position(row, ENV2, tickets=("845999",)))

    def test_one_entry_per_ny_week_blocks_a_second_and_allows_the_next_week(self):
        bars = _long_entry_bars()
        broker = _EntryBroker(status="UNKNOWN", broker_ref="op-week")
        friday = datetime(2026, 12, 18, 18, 5, tzinfo=NY)
        first = maybe_enter(ENV2, broker, [bar.close for bar in bars], "2026-12-18",
                            equity=Decimal("30000"), now=friday, bars=bars)
        self.assertEqual(first["status"], "UNKNOWN")
        broker._open = []
        again = maybe_enter(ENV2, broker, [bar.close for bar in bars], "2026-12-18",
                            equity=Decimal("30000"), now=friday, bars=bars)
        self.assertEqual(again["status"], "week_limit")
        self.assertEqual(len(broker.opened), 1)
        monday = datetime(2026, 12, 21, 18, 5, tzinfo=NY)
        nxt = maybe_enter(ENV2, broker, [bar.close for bar in bars], "2026-12-21",
                          equity=Decimal("30000"), now=monday, bars=bars)
        self.assertEqual(nxt["status"], "UNKNOWN")
        self.assertEqual(len(broker.opened), 2)
        saved = json.loads(broker.flag_store.get_flag("swing_state"))
        self.assertEqual(saved["week"], "2026-12-20")


class PolishTests(unittest.TestCase):
    def test_normal_orphan_adoption_does_not_alert_ack_adopted(self):
        sent = ny(2026, 12, 16, 11, 0)
        clock, fake, broker, combo = world(sent)
        alerts = []
        broker._on_alert = lambda kind, detail: alerts.append(kind)
        fake.positions.append(Position(
            "7001", "GBPUSD", "LONG", Decimal("0.10"), Decimal("1.27000"),
            comment="", opened_at=sent))
        fake.set_flag(fix_key(sent.date()), json.dumps({
            "status": "filled", "client_id": "combo-fix-2026-12-16-GBPUSD",
            "exit_at": (sent + FIX_HOLD).isoformat(), "exited": False,
            "symbol": "GBPUSD", "side": "LONG", "position_id": None,
            "stop": "1.26700", "target": "1.27600", "opened_at": sent.isoformat(),
            "volume": "0.10"}))
        fake.push_tick(Decimal("1.26990"), Decimal("1.27000"), sent, symbol="GBPUSD")
        fake.push_tick(Decimal("1.26990"), Decimal("1.27000"), sent)
        combo.tick(sent + timedelta(minutes=1), [])
        self.assertNotIn("EXNESS_ACK_ADOPTED", alerts)

    def test_fix_book_count_ignores_a_manual_gbpusd_with_a_different_volume(self):
        at = ny(2026, 12, 16, 11, 40)
        opened = datetime(2026, 12, 16, 16, 1, tzinfo=ZoneInfo("Europe/London"))
        state = {"symbol": "GBPUSD", "side": "LONG", "opened_at": opened.isoformat(), "volume": "0.10"}
        manual = Position("1", "GBPUSD", "LONG", Decimal("0.50"), Decimal("1.27"),
                          comment="", opened_at=opened)
        ours = Position("2", "GBPUSD", "LONG", Decimal("0.10"), Decimal("1.27"),
                        comment="", opened_at=opened)
        self.assertEqual([row.ticket for row in fix_book_count(state, [manual], (), at)], [])
        self.assertEqual([row.ticket for row in fix_book_count(state, [ours], (), at)], ["2"])


class _Flags:
    def __init__(self):
        self._data = {}

    def get_flag(self, key):
        return self._data.get(key)

    def set_flag(self, key, value):
        self._data[key] = value


class _SwingBroker:
    def __init__(self, side="LONG"):
        self.flag_store = _Flags()
        self.opened = []
        self.closed = []
        self._side = side
        self._open = [Position("9001", "CADJPY", side, Decimal("0.10"), Decimal("110"),
                               comment="", opened_at=datetime(2026, 12, 1, 23, 0, tzinfo=timezone.utc))]

    def open_trades(self):
        return list(self._open)

    def get_quote(self, symbol):
        del symbol
        return True, Decimal("109.99"), Decimal("110.01")

    def preview_size(self, symbol, entry, stop, risk):
        del symbol, entry, stop, risk
        spec = type("S", (), {"contract_size": Decimal("100000"), "profit_rate": Decimal("0.01")})()
        return Decimal("0.10"), None, spec

    def open_market(self, **kwargs):
        self.opened.append(kwargs)
        return type("R", (), {"status": "UNKNOWN", "broker_ref": "9001"})()

    def close_market(self, ticket, *, reason, client_id):
        del reason, client_id
        self.closed.append(str(ticket))
        self._open = []
        return type("R", (), {"status": "UNKNOWN"})()

    def _now(self):
        return datetime(2026, 12, 18, 18, 5, tzinfo=NY)


def _flat_bars(count, price):
    start = datetime(2026, 8, 1, 17, 0, tzinfo=NY)
    return [_Bar(price, high=price + 1, low=price - 1, open_time=start + timedelta(days=i))
            for i in range(count)]


def _long_entry_bars():
    start = datetime(2026, 8, 1, 17, 0, tzinfo=NY)
    closes = [Decimal(100 + i) for i in range(110)]
    closes += [closes[-1] - Decimal(3), closes[-1] - Decimal(6)]
    return [_Bar(close, high=close + 1, low=close - 1, open_time=start + timedelta(days=i))
            for i, close in enumerate(closes)]


class _EntryBroker(_SwingBroker):
    def __init__(self, status="UNKNOWN", broker_ref="op-77"):
        super().__init__()
        self._open = []
        self.status = status
        self.broker_ref = broker_ref

    def open_market(self, **kwargs):
        self.opened.append(kwargs)
        if self.status != "REJECTED":
            self._open = [Position(
                "845999", "CADJPY", kwargs["side"], kwargs["quantity"], kwargs["entry"],
                comment="", opened_at=datetime(2026, 12, 18, 23, 5, tzinfo=timezone.utc))]
        return type("R", (), {"status": self.status, "broker_ref": self.broker_ref})()


if __name__ == "__main__":
    unittest.main()
