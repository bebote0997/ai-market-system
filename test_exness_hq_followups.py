"""HQ follow-ups on the combo-exit branch. No account ids, hosts, or secrets in assertions."""
from datetime import datetime, timedelta
from decimal import Decimal
from unittest.mock import patch
from urllib.error import URLError
from zoneinfo import ZoneInfo
import unittest

from execution.exness_client import network_detail, safe_detail
from runtime import broker_alerts as ba
from execution.exness_live import urllib_caller
from execution.exness_session import ExnessSession
from execution.exness_transport import Position, WorkingOrder
from test_session_combo import env_armed, world
from test_weekend_ops import _client


NY = ZoneInfo("America/New_York")


class ComboOverdueSinkTests(unittest.TestCase):
    def test_every_overdue_reason_is_delivered(self):
        webhook = "https://hooks.slack.com/services/T000FAKE/B000FAKE/xxxxFAKExxxx"
        sent = []
        sink = ba.BrokerAlertSink(webhook, transport=lambda url, payload, timeout: sent.append((url, payload)),
                                  clock=lambda: 1000.0)
        reasons = ("fix_30m", "london_1100", "close_exhausted", "exit_unknown", "book_mismatch")
        for reason in reasons:
            detail = {"reason": reason, "severity": "CRITICAL" if reason == "close_exhausted" else "HIGH",
                      "symbol": "EURUSD"}
            text = ba.build_message("EXNESS_COMBO_OVERDUE", detail)
            self.assertIsNotNone(text)
            self.assertIn("[Exness]", text)
            self.assertNotIn("http", text.lower())
            sink("EXNESS_COMBO_OVERDUE", detail)
        self.assertEqual(sink.sent, len(reasons))
        self.assertEqual(len(sent), len(reasons))
        body = "\n".join(payload["text"] for _url, payload in sent)
        self.assertIn("30 min", body)
        self.assertIn("11:00 ET", body)
        self.assertIn("CRITICAL", body)
        self.assertIn("hora de salida", body)
        self.assertIn("figura cerrada", body)
        self.assertNotIn(webhook, body)


class SignatureRetryTests(unittest.TestCase):
    def test_get_retries_signature_once_and_an_order_does_not(self):
        gets = []
        posts = []
        deletes = []

        def caller(method, url, headers, body):
            del headers, body
            if "access-point" in url:
                return 200, {"access_point": "https://trade.example"}, {}
            if method == "GET":
                gets.append(url)
                if len(gets) == 1:
                    return 401, {"error_message": "AUTH_INVALID_SIGNATURE"}, {}
                return 200, {"ok": True}, {}
            if method == "POST":
                posts.append(method)
                return 401, {"error_message": "AUTH_INVALID_SIGNATURE"}, {}
            if method == "DELETE":
                deletes.append(method)
                return 401, {"error_message": "AUTH_INVALID_SIGNATURE"}, {}
            return 200, {}, {}

        client = _client(caller)
        with self.assertLogs("ai_floor.exness", "WARNING") as logs:
            payload = client.get_json("/v1/trading/accounts/100/snapshot")
        self.assertEqual(payload, {"ok": True})
        self.assertEqual(len(gets), 2)
        self.assertIn("AUTH_RETRY", logs.output[0])
        self.assertIn("AUTH_INVALID_SIGNATURE", logs.output[0])
        self.assertNotIn("test-key", "\n".join(logs.output))
        self.assertNotIn("trade.example", "\n".join(logs.output))
        posted = client.mutate("POST", "/v1/trading/accounts/100/positions", {"instrument": "EURUSD"}, "open-sig")
        deleted = client.mutate("DELETE", "/v1/trading/accounts/100/positions/1", None, "close-sig")
        self.assertEqual(posted["status"], 401)
        self.assertEqual(deleted["status"], 401)
        self.assertEqual(len(posts), 1)
        self.assertEqual(len(deletes), 1)
        self.assertEqual(len(gets), 2)


class NetworkDetailTests(unittest.TestCase):
    def test_urlerror_logs_the_cause_class_and_not_the_host(self):
        host = "https://trade.example/v1/secret"
        cause = ConnectionResetError("reset by 203.0.113.5 " + host)

        class Boom:
            def open(self, request, timeout=10):
                del request, timeout
                raise URLError(cause)

        def boom(*_args, **_kwargs):
            raise ConnectionResetError("reset by 203.0.113.5 " + host)

        with patch("execution.exness_live.http.client.HTTPSConnection", side_effect=boom):
            with self.assertRaises(RuntimeError) as caught:
                urllib_caller("GET", host, {"EXN-API-KEY": "super-secret-key"}, b"")
        text = str(caught.exception)
        self.assertEqual(text, "URLError(ConnectionResetError)")
        self.assertNotIn("203.0.113.5", text)
        self.assertNotIn("trade.example", text)
        self.assertNotIn("super-secret-key", text)
        self.assertEqual(safe_detail(caught.exception), "URLError(ConnectionResetError)")
        self.assertEqual(network_detail(URLError(cause)), "URLError(ConnectionResetError)")
        leaked = URLError("down " + host)
        self.assertEqual(safe_detail(leaked), "URLError")
        self.assertNotIn("trade.example", safe_detail(leaked))
        self.assertEqual(safe_detail(OSError("connect to " + host + " failed")), "none")


class DeskRefreshTests(unittest.TestCase):
    def test_the_account_snapshot_refreshes_at_most_every_30_seconds(self):
        at = datetime(2026, 1, 16, 18, 0, tzinfo=NY)
        _clock, fake, broker, combo = world(at)
        fake.positions = [Position("9", "EURUSD", "SHORT", Decimal("0.99"), Decimal("1.08749"))]
        reads = {"n": 0}
        original = fake.read_state

        def counted():
            reads["n"] += 1
            return original()

        fake.read_state = counted
        session = ExnessSession(broker, env=env_armed(), clock=lambda: at)
        baseline = reads["n"]
        self.assertTrue(session._combo.refresh_desk(at))
        self.assertEqual(reads["n"], baseline + 1)
        self.assertEqual(session.desk["positions"][0]["position_id"], "9")
        self.assertFalse(session.refresh_account_desk(at + timedelta(seconds=29)))
        self.assertEqual(reads["n"], baseline + 1)
        fake.positions = []
        self.assertTrue(session.refresh_account_desk(at + timedelta(seconds=30)))
        self.assertEqual(reads["n"], baseline + 2)
        self.assertEqual(session.desk["positions"], [])
        # A manage that already holds the book does not take another snapshot.
        held = reads["n"]
        broker.cache_account_reads(True)
        broker._read()
        after_cache = reads["n"]
        self.assertTrue(session.refresh_account_desk(at + timedelta(seconds=61)))
        self.assertEqual(reads["n"], after_cache)
        self.assertGreater(after_cache, held)
        broker.cache_account_reads(False)
        self.assertIs(session._combo.refresh_desk.__func__, ExnessSession.refresh_account_desk)


class RolloverQuietTests(unittest.TestCase):
    def _alerts(self, at, positions=(), orders=()):
        _clock, fake, broker, _combo = world(at)
        fake.positions = list(positions)
        fake.orders = list(orders)
        fake.push_tick(Decimal("1.10000"), Decimal("1.10002"), at - timedelta(minutes=5))
        found = []
        broker._on_alert = lambda kind, detail: found.append((kind, detail.get("reason")))
        self.assertFalse(broker.note_link())
        return found

    def test_quote_stale_is_quiet_only_for_an_empty_book_during_rollover(self):
        winter = datetime(2026, 1, 15, 16, 58, tzinfo=NY)
        summer = datetime(2026, 7, 15, 16, 58, tzinfo=NY)
        self.assertEqual(winter.utcoffset(), timedelta(hours=-5))
        self.assertEqual(summer.utcoffset(), timedelta(hours=-4))
        self.assertEqual(self._alerts(winter), [])
        self.assertEqual(self._alerts(summer), [])
        self.assertEqual(self._alerts(datetime(2026, 1, 15, 17, 15, tzinfo=NY)), [])
        stale = ("EXNESS_DISCONNECTED", "quote_stale")
        self.assertEqual(self._alerts(datetime(2026, 1, 15, 16, 57, tzinfo=NY)), [stale])
        self.assertEqual(self._alerts(datetime(2026, 1, 15, 17, 16, tzinfo=NY)), [stale])
        self.assertEqual(self._alerts(datetime(2026, 7, 15, 17, 16, tzinfo=NY)), [stale])
        held = Position("9", "EURUSD", "SHORT", Decimal("0.01"), Decimal("1.1"))
        self.assertEqual(self._alerts(winter, positions=[held]), [stale])
        pending = WorkingOrder("1", "EURUSD", "LONG", Decimal("0.01"), Decimal("1.1"), kind="limit")
        self.assertEqual(self._alerts(summer, orders=[pending]), [stale])


if __name__ == "__main__":
    unittest.main()
