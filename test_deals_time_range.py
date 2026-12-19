"""Exness GET .../deals rejects an invalid from/to with 400:3004:REQUEST_INVALID_TIME_RANGE."""
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlsplit
import unittest

from execution.combo_history import (
    cache_deals_from, deal_history_windows, fetch_deals, fetch_deals_result,
)
from execution.exness_brakes import MemoryFlags
from execution.live_history import refresh_live_history, reset_live_history_cache
from test_combo_history import FakeBroker
from test_live_history import ON, gbp_deals


# Saturday 19 Dec 2026, after the lookback from 4 Nov crossed a 45-day cap.
SATURDAY = datetime(2026, 12, 19, 15, 15, tzinfo=timezone.utc)
FRIDAY = datetime(2026, 12, 18, 15, 15, tzinfo=timezone.utc)
INVALID = RuntimeError("read_failed:400:3004:REQUEST_INVALID_TIME_RANGE:other")


def _parse(stamp):
    return datetime.strptime(stamp, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


class ExnessDealsClock:
    """GET .../deals that applies the public Exness time-range rules."""

    def __init__(self, now, *, range_days=30, age_days=90, deals=None, reject_future_to=True):
        self.account_id = "10001"
        self.now = now
        self.range_days = range_days
        self.age_days = age_days
        self.deals = list(deals or [])
        self.reject_future_to = reject_future_to
        self.paths = []
        self._deals_history_limits = (range_days, age_days)

    def get_json(self, path):
        self.paths.append(path)
        parsed = urlsplit(path)
        if parsed.path.endswith("/limits"):
            return {"limits": {"rest": {"methods": [{
                "api_operation_id": "getDealsHistory",
                "limits": {"history_range_days": self.range_days, "history_age_days": self.age_days},
            }]}}}
        if "/deals" not in parsed.path:
            raise AssertionError("not a deals history GET")
        query = parse_qs(parsed.query)
        if "cursor" in query:
            return {"items": [], "has_more": False}
        frm = _parse(query["from"][0])
        to = _parse(query["to"][0])
        if frm >= self.now or to <= frm:
            raise INVALID
        if self.reject_future_to and to > self.now:
            raise INVALID
        if (to - frm) > timedelta(days=self.range_days):
            raise INVALID
        if frm < self.now - timedelta(days=self.age_days):
            raise INVALID
        return {"items": list(self.deals), "has_more": False}


def _arm(broker):
    broker._env = ON
    return broker


class SaturdayLiveHistoryRangeTests(unittest.TestCase):
    def setUp(self):
        reset_live_history_cache()

    def test_raw_saturday_live_history_window_is_rejected(self):
        """The production query: from=cache lookback, to=now+1h, one shot, no clamp."""
        client = ExnessDealsClock(SATURDAY, range_days=45, age_days=90)
        start = cache_deals_from()
        end = SATURDAY + timedelta(hours=1)
        self.assertGreater((end - start).total_seconds() / 86400, 45)
        with self.assertRaises(RuntimeError) as caught:
            client.get_json(
                "/v1/history/accounts/10001/deals?from=%s&to=%s&limit=200" % (
                    start.strftime("%Y-%m-%dT%H:%M:%SZ"),
                    end.strftime("%Y-%m-%dT%H:%M:%SZ")))
        self.assertEqual(str(caught.exception), "read_failed:400:3004:REQUEST_INVALID_TIME_RANGE:other")

    def test_friday_same_lookback_still_fits_a_45_day_range(self):
        start = cache_deals_from()
        end = FRIDAY + timedelta(hours=1)
        self.assertLess((end - start).total_seconds() / 86400, 45)
        client = ExnessDealsClock(FRIDAY, range_days=45, age_days=90, deals=gbp_deals())
        rows, complete = fetch_deals_result(
            client, start, FRIDAY + timedelta(hours=1), now=FRIDAY, keep_unpositioned=True)
        self.assertTrue(complete)
        self.assertTrue(rows)

    def test_live_history_saturday_read_succeeds_inside_the_exness_window(self):
        client = ExnessDealsClock(SATURDAY, range_days=30, age_days=90, deals=gbp_deals())
        store = MemoryFlags()
        store.set_flag("exness_launch_start", "2026-12-01T00:00:00+00:00")
        broker = _arm(FakeBroker(store=store, client=client, clock=lambda: SATURDAY))
        with self.assertLogs("ai_floor.session_combo", level="INFO") as logs:
            result = refresh_live_history(broker, now=SATURDAY, force=True)
        text = "\n".join(logs.output)
        self.assertTrue(result["fetched"])
        self.assertTrue(result["complete"])
        self.assertIsNone(result["error"])
        self.assertIn("event=LIVE_HISTORY status=ok", text)
        self.assertNotIn("REQUEST_INVALID_TIME_RANGE", text)
        deal_paths = [path for path in client.paths if "/deals" in path]
        self.assertGreaterEqual(len(deal_paths), 2)
        for path in deal_paths:
            query = parse_qs(urlsplit(path).query)
            frm, to = _parse(query["from"][0]), _parse(query["to"][0])
            self.assertLess(frm, SATURDAY)
            self.assertLessEqual(to, SATURDAY)
            self.assertGreater(to, frm)
            self.assertLessEqual(to - frm, timedelta(days=30))

    def test_future_to_is_clamped_to_now(self):
        client = ExnessDealsClock(SATURDAY, range_days=90, age_days=90, deals=gbp_deals())
        rows = fetch_deals(client, SATURDAY - timedelta(hours=2), SATURDAY + timedelta(hours=1), now=SATURDAY)
        self.assertTrue(rows)
        query = parse_qs(urlsplit(client.paths[-1]).query)
        self.assertEqual(query["to"][0], SATURDAY.strftime("%Y-%m-%dT%H:%M:%SZ"))
        self.assertLessEqual(_parse(query["to"][0]), SATURDAY)

    def test_from_older_than_history_age_is_moved_forward(self):
        client = ExnessDealsClock(SATURDAY, range_days=90, age_days=45, deals=gbp_deals())
        start = cache_deals_from()
        self.assertLess(start, SATURDAY - timedelta(days=45))
        rows, complete = fetch_deals_result(
            client, start, SATURDAY + timedelta(hours=1), now=SATURDAY, keep_unpositioned=True)
        self.assertTrue(complete)
        self.assertTrue(rows)
        query = parse_qs(urlsplit([path for path in client.paths if "/deals" in path][0]).query)
        frm = _parse(query["from"][0])
        self.assertGreaterEqual(frm, SATURDAY - timedelta(days=45))
        self.assertLess(frm, SATURDAY)

    def test_windows_split_a_wide_range_and_keep_from_before_to(self):
        start = cache_deals_from()
        end = SATURDAY + timedelta(hours=1)
        windows = deal_history_windows(start, end, now=SATURDAY, range_days=30, age_days=90)
        self.assertGreaterEqual(len(windows), 2)
        self.assertEqual(windows[0][0], start)
        self.assertEqual(windows[-1][1], SATURDAY)
        for frm, to in windows:
            self.assertLess(frm, to)
            self.assertLess(frm, SATURDAY)
            self.assertLessEqual(to, SATURDAY)
            self.assertLessEqual(to - frm, timedelta(days=30))
