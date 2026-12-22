"""Weekend package: D1 candle bursts, GET wait after a short 429 block, and dashboard link age.

Cuenta 1 and cuenta 2 keep separate API keys and account ids, so Exness REST limits stay
per account. The local_block seen when both run together is the cascade inside one process:
a candle 429, then the next account or candles GET refused without sending. Cuenta 2 also
rebuilt ~53 CADJPY M5 pages every poll, which stretched ``exness_link_at`` to ~88–90 s.
"""
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import unittest
from zoneinfo import ZoneInfo

from execution.exness_brakes import LINK_AT_FLAG, LINK_FLAG, ExnessBrakes, MemoryFlags
from execution.exness_broker import ExnessBroker
from execution.exness_client import GET_BLOCK_WAIT_MS, ExnessClient
from execution.exness_session import ExnessSession
from execution.exness_transport import Command, FakeExnessTransport, RestExnessTransport
from runtime.cuenta2_runner import run_once
from test_cadjpy_daily_bars import SWING_ENV, _broker, _session_candles
from test_exness_rate_limits import ENV, NOW, FakeServer
from ui.liquid.model import LINK_FRESH_SECONDS, build_dashboard


NY = ZoneInfo("America/New_York")
DASH_NOW = datetime(2026, 12, 21, 16, 0, tzinfo=timezone.utc)
DASH_ENV = {"AI_FLOOR_BROKER": "exness", "AI_FLOOR_EXNESS_STATE_DB_PATH": "/nonexistent/exness.db"}
CUENTA2_ENV = dict(DASH_ENV, AI_FLOOR_ACCOUNT_ROLE="cuenta2")


def _view(*, env, flags, now=DASH_NOW, health=None):
    return build_dashboard(
        env=env, now=now, flags=flags,
        health=health or {"runtime_heartbeat": now.isoformat(), "scheduler": "RUNNING", "status": "ONLINE"},
        errors=[])


class DailyBarCacheTests(unittest.TestCase):
    def test_a_second_daily_bars_read_in_the_same_ny_session_does_not_get_candles_again(self):
        now = datetime(2026, 12, 18, 18, 5, tzinfo=NY)
        candles = _session_candles(now, 12)
        _fake, broker = _broker(now, candles)
        first = broker.daily_bars("CADJPY", count=10)
        paths_after_first = list(broker._transport._client.paths)
        self.assertTrue(first)
        self.assertTrue(paths_after_first)
        second = broker.daily_bars("CADJPY", count=10)
        self.assertEqual(second, first)
        self.assertEqual(broker._transport._client.paths, paths_after_first)

    def test_the_cache_drops_when_the_next_seventeen_hundred_ny_session_opens(self):
        opened = datetime(2026, 12, 18, 16, 50, tzinfo=NY)
        clock = [opened]
        candles = _session_candles(opened, 4)
        fake, broker = _broker(opened, candles)
        broker._clock = lambda: clock[0]
        fake._clock = lambda: clock[0]
        broker.daily_bars("CADJPY", count=10)
        first_gets = len(broker._transport._client.paths)
        clock[0] = datetime(2026, 12, 18, 17, 0, tzinfo=NY)
        broker.daily_bars("CADJPY", count=10)
        self.assertGreater(len(broker._transport._client.paths), first_gets)

    def test_an_empty_failed_read_is_not_cached(self):
        now = datetime(2026, 12, 18, 18, 5, tzinfo=NY)
        _fake, broker = _broker(now, [])
        self.assertEqual(broker.daily_bars("CADJPY", count=10), ())
        self.assertIsNone(broker._daily_bars_cache)
        broker._transport._client.candles = _session_candles(now, 3)
        bars = broker.daily_bars("CADJPY", count=10)
        self.assertEqual(len(bars), 3)


class GetBlockWaitTests(unittest.TestCase):
    def test_a_get_waits_out_a_short_block_and_then_reads_the_account(self):
        server = FakeServer()
        hits = {"candles": 0}

        def caller(method, url, headers, body):
            server.now[0] += server.latency
            path = url.split("example", 1)[1]
            server.calls.append((method, path))
            if "access-point" in path:
                return 200, {"access_point": "https://ap.example"}, {}
            if "/candles" in path:
                hits["candles"] += 1
                if hits["candles"] == 1:
                    return 429, {"code": 3015, "error_message": "REQUEST_RATE_LIMIT"}, {}
            return 200, {"ok": True, "candles": []}, {}

        client = ExnessClient(ENV, caller=caller, sign=lambda data: b"sig", now_ms=lambda: server.now[0],
                              sleep=server.sleep)
        with self.assertRaises(RuntimeError) as first:
            client.get_json("/v1/market-data/accounts/123456/candles?instrument=CADJPY")
        self.assertEqual(str(first.exception), "read_failed:429:3015:REQUEST_RATE_LIMIT:candles")
        payload = client.get_json("/v1/configuration/accounts/123456/account")
        self.assertEqual(payload, {"ok": True, "candles": []})
        account_calls = [path for method, path in server.calls if path.endswith("/account")]
        self.assertEqual(len(account_calls), 1)

    def test_an_order_during_the_block_is_rejected_without_waiting_or_sending(self):
        server = FakeServer()
        posts = []

        def caller(method, url, headers, body):
            server.now[0] += 20
            if "access-point" in url:
                return 200, {"access_point": "https://ap.example"}, {}
            if method == "GET":
                return 429, {"code": 3015, "error_message": "REQUEST_RATE_LIMIT"}, {}
            posts.append((method, url))
            return 200, {"ok": True}, {}

        client = ExnessClient(ENV, caller=caller, sign=lambda data: b"sig", now_ms=lambda: server.now[0],
                              sleep=server.sleep)
        with self.assertRaises(RuntimeError):
            client.get_json("/v1/market-data/accounts/123456/candles?instrument=EURUSD")
        before = server.now[0]
        transport = RestExnessTransport(client)
        command = Command("combo-fix-2026-12-21-GBPUSD", "MARKET", "GBPUSD", side="SHORT",
                          volume=Decimal("0.01"), stop=Decimal("1.3000"))
        result = transport.submit(command)
        self.assertEqual((result.status, result.reason), ("REJECTED", "rate_limited"))
        self.assertEqual(posts, [])
        self.assertEqual(server.now[0], before)

    def test_a_block_longer_than_the_get_wait_still_fails_closed(self):
        self.assertEqual(GET_BLOCK_WAIT_MS, 2000)
        server = FakeServer()
        client = server.client()
        client.discover()
        client._blocked_until_ms = server.now[0] + 5_000
        with self.assertRaises(RuntimeError) as caught:
            client.get_json("/v1/configuration/accounts/123456/account")
        self.assertEqual(str(caught.exception), "rate_limited:local_block:account")

    def test_two_account_clients_do_not_share_a_local_block(self):
        left = FakeServer()
        right = FakeServer()
        a = left.client()
        b = right.client()
        a.discover()
        b.discover()
        a._blocked_until_ms = left.now[0] + 1_000
        payload = b.get_json("/v1/configuration/accounts/123456/account")
        self.assertEqual(payload, {"ok": True})
        with self.assertRaises(RuntimeError) as caught:
            a._blocked_until_ms = left.now[0] + 5_000
            a.get_json("/v1/configuration/accounts/123456/account")
        self.assertEqual(str(caught.exception), "rate_limited:local_block:account")


class LinkRefreshAndDashboardTests(unittest.TestCase):
    def test_cuenta2_poll_renews_the_link_from_quotes_without_a_broker_read(self):
        now = datetime(2026, 12, 21, 18, 5, tzinfo=NY)
        fake, broker = _broker(now, _session_candles(now, 3))
        fake.push_tick(Decimal("110.20"), Decimal("110.22"), now.astimezone(timezone.utc), symbol="CADJPY")
        session = ExnessSession.__new__(ExnessSession)
        session.broker = broker
        session._env = dict(SWING_ENV)
        session.refresh_chart = lambda at: None
        session.manage = lambda at: {"ok": True}
        session.refresh_link = lambda at: ExnessSession.refresh_link(session, at)
        reads = {"n": 0}
        original = fake.read_state

        def counted():
            reads["n"] += 1
            return original()

        fake.read_state = counted
        run_once(dict(SWING_ENV, AI_FLOOR_ACCOUNT_2_MODE="exits"), session, now=now.astimezone(timezone.utc))
        store = broker._brakes._store
        self.assertEqual(store.get_flag(LINK_FLAG), "1")
        self.assertEqual(store.get_flag(LINK_AT_FLAG), now.astimezone(timezone.utc).isoformat())
        self.assertEqual(reads["n"], 0)

    def test_a_slow_cuenta2_cycle_keeps_the_link_up_when_ticks_arrive_during_the_cycle(self):
        start = datetime(2026, 12, 21, 18, 5, tzinfo=NY).astimezone(timezone.utc)
        clock = [start]
        fake, broker = _broker(start, _session_candles(start, 3))
        broker._clock = lambda: clock[0]
        fake._clock = lambda: clock[0]
        fake.push_tick(Decimal("110.20"), Decimal("110.22"), start, symbol="CADJPY")
        session = ExnessSession.__new__(ExnessSession)
        session.broker = broker
        session._clock = lambda: clock[0]
        session._env = dict(SWING_ENV)
        session.refresh_chart = lambda at: None

        def manage(at):
            del at
            clock[0] = start + timedelta(seconds=8)
            fake.push_tick(Decimal("110.21"), Decimal("110.23"), clock[0], symbol="CADJPY")
            return {"ok": True}

        session.manage = manage
        session.refresh_link = lambda at: ExnessSession.refresh_link(session, at)
        run_once(dict(SWING_ENV, AI_FLOOR_ACCOUNT_2_MODE="exits"), session, now=start)
        store = broker._brakes._store
        self.assertEqual(store.get_flag(LINK_FLAG), "1")
        self.assertEqual(store.get_flag(LINK_AT_FLAG), clock[0].isoformat())
        self.assertNotEqual(store.get_flag(LINK_AT_FLAG), start.isoformat())

    def test_a_slow_cuenta2_cycle_marks_the_link_down_when_quotes_stay_stale(self):
        start = datetime(2026, 12, 21, 18, 5, tzinfo=NY).astimezone(timezone.utc)
        clock = [start]
        fake, broker = _broker(start, [])
        broker._clock = lambda: clock[0]
        fake.push_tick(Decimal("110.20"), Decimal("110.22"), start, symbol="CADJPY")
        session = ExnessSession.__new__(ExnessSession)
        session.broker = broker
        session._clock = lambda: clock[0]
        session.refresh_chart = lambda at: None

        def manage(at):
            del at
            clock[0] = start + timedelta(seconds=8)
            return {"ok": True}

        session.manage = manage
        session.refresh_link = lambda at: ExnessSession.refresh_link(session, at)
        run_once(dict(SWING_ENV, AI_FLOOR_ACCOUNT_2_MODE="exits"), session, now=start)
        self.assertEqual(broker._brakes._store.get_flag(LINK_FLAG), "0")
        self.assertEqual(broker._brakes._store.get_flag(LINK_AT_FLAG), clock[0].isoformat())

    def test_stale_quotes_mark_the_cuenta2_link_down(self):
        now = datetime(2026, 12, 21, 18, 5, tzinfo=NY)
        fake, broker = _broker(now, [])
        session = ExnessSession.__new__(ExnessSession)
        session.broker = broker
        self.assertIs(ExnessSession.refresh_link(session, now.astimezone(timezone.utc)), False)
        self.assertEqual(broker._brakes._store.get_flag(LINK_FLAG), "0")

    def test_cuenta1_and_cuenta2_stay_connected_inside_the_normal_margin(self):
        self.assertEqual(LINK_FRESH_SECONDS, 180)
        for env in (DASH_ENV, CUENTA2_ENV):
            for age in (0, 30, 89, 90, 120, 180):
                with self.subTest(role=env.get("AI_FLOOR_ACCOUNT_ROLE", "cuenta1"), age=age):
                    stamp = (DASH_NOW - timedelta(seconds=age)).isoformat()
                    view = _view(env=env, flags={LINK_FLAG: "1", LINK_AT_FLAG: stamp})
                    self.assertEqual(view["system"]["connection"], "Conectada")

    def test_a_real_disconnect_is_still_sin_conexion_for_both_accounts(self):
        for env in (DASH_ENV, CUENTA2_ENV):
            with self.subTest(role=env.get("AI_FLOOR_ACCOUNT_ROLE", "cuenta1"), case="flag"):
                view = _view(env=env, flags={LINK_FLAG: "0", LINK_AT_FLAG: DASH_NOW.isoformat()})
                self.assertEqual(view["system"]["connection"], "Sin conexión")
            with self.subTest(role=env.get("AI_FLOOR_ACCOUNT_ROLE", "cuenta1"), case="stale"):
                stamp = (DASH_NOW - timedelta(seconds=LINK_FRESH_SECONDS + 1)).isoformat()
                view = _view(env=env, flags={LINK_FLAG: "1", LINK_AT_FLAG: stamp})
                self.assertEqual(view["system"]["connection"], "Sin conexión")

    def test_cuenta1_tick_refresh_path_is_unchanged(self):
        from pathlib import Path
        text = Path("runtime/cloud_runner.py").read_text(encoding="utf-8")
        self.assertIn("_refresh_exness_link(runner)", text)
        now = NOW
        fake = FakeExnessTransport(clock=lambda: now)
        fake.push_tick(Decimal("1.10000"), Decimal("1.10020"), now)
        broker = ExnessBroker(fake, env=dict(DASH_ENV), brakes=ExnessBrakes.from_env(MemoryFlags(), {}),
                              clock=lambda: now)
        session = ExnessSession.__new__(ExnessSession)
        session.broker = broker
        self.assertIs(ExnessSession.refresh_link(session, now), True)
        self.assertEqual(broker._brakes._store.get_flag(LINK_FLAG), "1")


if __name__ == "__main__":
    unittest.main()
