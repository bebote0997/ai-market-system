"""Week 2 hardening: daily base, cycle P/L, overnight book, ticket match. All flags default off."""
from collections.abc import Mapping
from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import json
from types import SimpleNamespace
import unittest

from execution.broker_port import BrokerBalance
from execution.chart_cache import ChartCache, positions_from_desk
from execution.exness_brakes import (
    DAILY_BASE_ENV, DAY_EQUITY_FLAG, DAY_FLAG, DAY_TRANSFERS_FLAG, ExnessBrakes, MemoryFlags,
    reconstruct_daily_base)
from execution.exness_broker import ExnessBroker
from execution.exness_session import ExnessSession
from execution.exness_sizing import InstrumentSpec, floating_pnl
from execution.exness_stream import QuoteBook
from execution.exness_transport import FakeExnessTransport, Position
from runtime.overnight_book import DESK_FLAG, FLAG as OVERNIGHT_ENV, in_window
from runtime.scheduler import Scheduler
from runtime.service import OperationalRuntime
from ui.liquid.model import CYCLE_PNL_ENV, MISSING, apply_chart_feed, build_dashboard
from ui.liquid.render import fragment


NOW = datetime(2026, 12, 9, 15, 0, tzinfo=timezone.utc)  # 10:00 ET, after the 17:00 boundary
AT_0230 = datetime(2026, 12, 9, 7, 30, tzinfo=timezone.utc)  # 02:30 ET
AT_1000 = datetime(2026, 12, 9, 15, 0, tzinfo=timezone.utc)  # 10:00 ET
STALE_AS_OF = "2026-12-08T21:45:00+00:00"  # 16:45 ET the previous session


class MapEnv(Mapping):
    """Not a dict. Flag checks must use Mapping.get, never isinstance(..., dict)."""

    def __init__(self, data):
        self._data = dict(data)

    def __getitem__(self, key):
        return self._data[key]

    def __iter__(self):
        return iter(self._data)

    def __len__(self):
        return len(self._data)

    def get(self, key, default=None):
        return self._data.get(key, default)


def _on(extra=None):
    data = {"AI_FLOOR_BROKER": "exness"}
    if extra:
        data.update(extra)
    return MapEnv(data)


class DailyBaseTests(unittest.TestCase):
    def brakes(self, limit="250"):
        store = MemoryFlags()
        return ExnessBrakes(store, daily_usd=Decimal(limit), drawdown_usd=Decimal("5000")), store

    def test_restart_after_a_loss_keeps_the_1700_balance(self):
        brakes, store = self.brakes()
        env = _on({DAILY_BASE_ENV: "1"})
        # 17:00 balance 10000, closed net -200, flat now at 9800. A restart must not adopt 9800.
        first = brakes.evaluate(Decimal("9800"), "USD", NOW, env=env, balance=Decimal("9800"),
                                closed_pnl=Decimal("-200"), transfers=Decimal("0"))
        self.assertTrue(first.entry_allowed)
        self.assertEqual(Decimal(store.get_flag(DAY_EQUITY_FLAG)), Decimal("10000"))
        self.assertEqual(reconstruct_daily_base("9800", "-200", "0"), Decimal("10000"))
        # A further 100 of loss is measured from 10000, so 300 >= 250 halts.
        second = brakes.evaluate(Decimal("9700"), "USD", NOW + timedelta(minutes=5), env=env)
        self.assertEqual(second.reason, "daily_loss")
        self.assertEqual(Decimal(store.get_flag(DAY_EQUITY_FLAG)), Decimal("10000"))

    def test_deposit_does_not_move_the_base_or_hide_the_loss(self):
        brakes, store = self.brakes("200")
        env = _on({DAILY_BASE_ENV: "1"})
        # 10000 - 203 closed + 500 deposit = balance/equity 10297.
        status = brakes.evaluate(
            Decimal("10297"), "USD", NOW, env=env, balance=Decimal("10297"),
            closed_pnl=Decimal("-203"), transfers=Decimal("500"))
        self.assertEqual(Decimal(store.get_flag(DAY_EQUITY_FLAG)), Decimal("10000"))
        self.assertEqual(Decimal(store.get_flag(DAY_TRANSFERS_FLAG)), Decimal("500"))
        self.assertEqual(status.reason, "daily_loss")

    def test_incomplete_deals_do_not_rebase_onto_current_equity(self):
        brakes, store = self.brakes()
        status = brakes.evaluate(Decimal("9800"), "USD", NOW, env=_on({DAILY_BASE_ENV: "1"}),
                                 balance=Decimal("9800"), closed_pnl=None, transfers=Decimal("0"))
        self.assertEqual(status.reason, "equity_unavailable")
        self.assertFalse(status.entry_allowed)
        self.assertIsNone(store.get_flag(DAY_EQUITY_FLAG))
        self.assertIsNone(store.get_flag(DAY_FLAG))
        self.assertIsNone(store.get_flag(DAY_TRANSFERS_FLAG))

    def test_flag_off_matches_the_first_equity_and_ignores_deals(self):
        brakes, store = self.brakes()
        env = _on({DAILY_BASE_ENV: "0"})
        status = brakes.evaluate(Decimal("9800"), "USD", NOW, env=env, balance=Decimal("10000"),
                                 closed_pnl=Decimal("-200"), transfers=Decimal("500"))
        self.assertTrue(status.entry_allowed)
        self.assertEqual(Decimal(store.get_flag(DAY_EQUITY_FLAG)), Decimal("9800"))
        self.assertIsNone(store.get_flag(DAY_TRANSFERS_FLAG))
        # The same inputs with the flag unset (not the string "1") stay on the old path.
        other, other_store = self.brakes()
        plain = other.evaluate(Decimal("9800"), "USD", NOW)
        self.assertTrue(plain.entry_allowed)
        self.assertEqual(Decimal(other_store.get_flag(DAY_EQUITY_FLAG)), Decimal("9800"))
        later = other.evaluate(Decimal("9700"), "USD", NOW + timedelta(minutes=5))
        self.assertTrue(later.entry_allowed)
        self.assertEqual(Decimal(other_store.get_flag(DAY_EQUITY_FLAG)), Decimal("9800"))

    def test_near_on_values_stay_off(self):
        brakes, store = self.brakes()
        brakes.evaluate(Decimal("9800"), "USD", NOW, env=_on({DAILY_BASE_ENV: "1 "}))
        self.assertEqual(store.get_flag(DAY_EQUITY_FLAG), "9800")


class _History:
    def __init__(self, items=None, fail=False):
        self.account_id = "99"
        self.paths = []
        self.items = [] if items is None else items
        self.fail = fail

    def get_json(self, path):
        self.paths.append(path)
        if self.fail:
            raise RuntimeError("down")
        return {"items": self.items, "has_more": False}


def _close(amount="-200", when="2026-12-09T15:00:00+00:00"):
    return {"deal": {"type": "close", "position_id": "77", "profit": {"amount": amount},
                     "instrument": "EURUSD", "direction": "sell", "create_time": when},
            "event_time": when}


class BrokerDailyBaseTests(unittest.TestCase):
    def world(self, flag, history):
        fake = FakeExnessTransport(clock=lambda: NOW)
        fake.balance = BrokerBalance(Decimal("9800"), Decimal("9800"), Decimal("0"), "USD")
        fake._client = history
        env = {"AI_FLOOR_BROKER": "exness", "EXN_ACCOUNT_ID": "99"}
        if flag is not None:
            env[DAILY_BASE_ENV] = flag
        brakes = ExnessBrakes(fake, daily_usd=Decimal("250"), drawdown_usd=Decimal("5000"))
        adapter = ExnessBroker(fake, env=env, brakes=brakes, clock=lambda: NOW)
        return adapter, fake, history

    def test_flag_on_reads_deals_once_and_stores_the_rollover_balance(self):
        adapter, fake, history = self.world("1", _History([_close()]))
        status = adapter.evaluate_brakes(NOW)
        self.assertTrue(status.entry_allowed)
        self.assertEqual(Decimal(fake.get_flag(DAY_EQUITY_FLAG)), Decimal("10000"))
        self.assertEqual(len(history.paths), 1)
        self.assertIn("/deals", history.paths[0])
        # The base is already stored: a second check does not GET again.
        adapter.evaluate_brakes(NOW + timedelta(minutes=1))
        self.assertEqual(len(history.paths), 1)
        self.assertEqual(Decimal(fake.get_flag(DAY_EQUITY_FLAG)), Decimal("10000"))

    def test_flag_off_does_not_get_deals_and_uses_current_equity(self):
        adapter, fake, history = self.world(None, _History([_close()]))
        status = adapter.evaluate_brakes(NOW)
        self.assertTrue(status.entry_allowed)
        self.assertEqual(history.paths, [])
        self.assertEqual(Decimal(fake.get_flag(DAY_EQUITY_FLAG)), Decimal("9800"))

    def test_a_failed_deal_read_does_not_write_the_current_equity(self):
        adapter, fake, history = self.world("1", _History(fail=True))
        status = adapter.evaluate_brakes(NOW)
        self.assertEqual(status.reason, "equity_unavailable")
        self.assertIsNone(fake.get_flag(DAY_EQUITY_FLAG))
        self.assertEqual(len(history.paths), 1)


class CyclePnlTests(unittest.TestCase):
    def view(self, env, deals, profit="10"):
        snapshot = {
            "as_of": NOW.isoformat(),
            "account_state": {"balance": "10447", "equity": "10457", "currency": "USC"},
            "positions": [{"position_id": "55", "instrument": "EURUSD", "side": "LONG",
                           "volume": "0.01", "open_price": "1.10000", "profit": profit}],
            "orders": [],
        }
        flags = {
            "exness_brake_start": "10000",
            "exness_brake_day_equity": "10000",
            "exness_closed_deals": json.dumps(deals),
        }
        return build_dashboard(env=env, now=NOW, flags=flags, snapshot=snapshot)

    def deals(self):
        return [
            {"type": "close", "position_id": "40", "profit": {"amount": "-50"},
             "commission": "-2", "swap": "-1", "event_time": "2026-12-09T15:00:00+00:00"},
            {"type": "balance", "profit": {"amount": "500"}, "event_time": "2026-12-09T16:00:00+00:00"},
            {"type": "balance", "profit": {"amount": "-200"}, "event_time": "2026-12-09T17:00:00+00:00"},
        ]

    def test_cycle_pnl_is_closed_deals_plus_floating_and_ignores_transfers(self):
        # -50 - 2 - 1 + floating 10 = -43. The +500 deposit and -200 withdrawal do not enter.
        view = self.view(_on({CYCLE_PNL_ENV: "1"}), self.deals())
        self.assertEqual(view["kpis"]["total"]["tone"], "neg")
        self.assertIn("43.00 USC", view["kpis"]["total"]["text"])
        self.assertNotIn("457", view["kpis"]["total"]["text"])

    def test_flag_off_stays_equity_minus_brake_start(self):
        view = self.view(_on(), self.deals())
        self.assertIn("457.00 USC", view["kpis"]["total"]["text"])
        self.assertEqual(view["kpis"]["total"]["tone"], "pos")

    def test_a_close_without_profit_is_not_replaced_with_equity_minus_start(self):
        deals = [{"type": "close", "position_id": "40", "event_time": "2026-12-09T15:00:00+00:00"},
                 {"type": "balance", "profit": {"amount": "500"}, "event_time": "2026-12-09T16:00:00+00:00"}]
        view = self.view(_on({CYCLE_PNL_ENV: "1"}), deals)
        self.assertEqual(view["kpis"]["total"]["text"], MISSING)
        self.assertNotIn("457", view["kpis"]["total"]["text"])


class OvernightTests(unittest.TestCase):
    def snapshot(self):
        return {
            "as_of": STALE_AS_OF,
            "account_state": {"balance": "10000", "equity": "10000", "currency": "USC"},
            "positions": [],
            "orders": [],
        }

    def flags(self):
        desk = {
            "at": AT_0230.isoformat(),
            "balance": "10250.50",
            "equity": "10250.50",
            "currency": "USC",
            "positions": [{
                "position_id": "9001", "instrument": "USDJPY", "side": "LONG",
                "volume": "0.10", "open_price": "150.100", "profit": "12.50",
            }],
            "orders": [],
        }
        return {"exness_brake_start": "10000", "exness_brake_day_equity": "10000",
                DESK_FLAG: json.dumps(desk)}

    def test_0230_lists_the_open_position_and_current_equity(self):
        self.assertTrue(in_window(AT_0230))
        self.assertFalse(in_window(AT_1000))
        view = build_dashboard(env=_on({OVERNIGHT_ENV: "1"}), now=AT_0230, flags=self.flags(),
                               snapshot=self.snapshot())
        self.assertIn("10,250.50 USC", view["kpis"]["equity"]["text"])
        self.assertNotIn("10,000.00 USC", view["kpis"]["equity"]["text"])
        self.assertEqual(view["positions"]["state"], "rows")
        row = view["positions"]["rows"][0]
        self.assertEqual(row["ticket"], "9001")
        self.assertIn("USDJPY", row["symbol"])
        html = fragment(view, section="Posiciones")
        self.assertIn("9001", html)
        self.assertIn("USDJPY", html)
        self.assertIn("10,250.50", html)

    def test_flag_off_keeps_the_1645_snapshot(self):
        view = build_dashboard(env=_on(), now=AT_0230, flags=self.flags(), snapshot=self.snapshot())
        self.assertIn("10,000.00 USC", view["kpis"]["equity"]["text"])
        self.assertNotIn("10,250.50", view["kpis"]["equity"]["text"])
        self.assertEqual(view["positions"]["state"], "empty")
        html = fragment(view, section="Posiciones")
        self.assertNotIn("9001", html)

    def test_scheduler_refreshes_only_inside_the_window_when_the_flag_is_on(self):
        calls = []

        def runtime(env, at):
            store = SimpleNamespace(
                heartbeat=lambda *args, **kwargs: None,
                get_state=lambda key: None,
                set_state=lambda key, value: None,
                transaction=lambda: nullcontext(),
                event=lambda *args, **kwargs: None,
            )
            config = SimpleNamespace(scheduler_enabled=True, cadence_minutes=15, enabled_symbols=(),
                                     sessions=("LONDON", "NEW_YORK"))
            holder = SimpleNamespace(config=config, store=store, environ=env,
                                     refresh_overnight_book=lambda slot: calls.append(slot))
            return Scheduler(holder, lambda: at)

        runtime(_on({OVERNIGHT_ENV: "1"}), AT_0230).tick()
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0].astimezone(timezone.utc), AT_0230.replace(minute=30, second=0, microsecond=0))
        runtime(_on({OVERNIGHT_ENV: "1"}), AT_1000).tick()
        self.assertEqual(len(calls), 1)
        runtime(_on(), AT_0230).tick()
        self.assertEqual(len(calls), 1)

    def test_publish_writes_the_desk_only_when_the_flag_is_on_and_in_window(self):
        store = MemoryFlags()
        session = ExnessSession.__new__(ExnessSession)
        session.broker = SimpleNamespace(_brakes=SimpleNamespace(_store=store))
        desk = {"account_state": {"balance": "10250.50", "equity": "10250.50", "currency": "USC"},
                "positions": [{"position_id": "9001", "instrument": "USDJPY"}], "orders": []}
        session._env = _on()
        session._publish_overnight_book(desk, AT_0230)
        self.assertIsNone(store.get_flag(DESK_FLAG))
        session._env = _on({OVERNIGHT_ENV: "1"})
        session._publish_overnight_book(desk, AT_1000)
        self.assertIsNone(store.get_flag(DESK_FLAG))
        session._publish_overnight_book(desk, AT_0230)
        saved = json.loads(store.get_flag(DESK_FLAG))
        self.assertEqual(saved["equity"], "10250.50")
        self.assertEqual(saved["positions"][0]["position_id"], "9001")
        self.assertNotIn("account_id", json.dumps(saved))

    def test_runtime_refresh_calls_the_session_desk_read(self):
        seen = []
        session = SimpleNamespace(refresh_account_desk=lambda at: seen.append(at) or True)
        runtime = OperationalRuntime.__new__(OperationalRuntime)
        runtime.exness_session = session
        self.assertTrue(runtime.refresh_overnight_book(AT_0230))
        self.assertEqual(seen, [AT_0230])


class TicketMatchTests(unittest.TestCase):
    def spec(self):
        return InstrumentSpec(Decimal("0.01"), Decimal("0.01"), 5, Decimal("1000"), Decimal("100"))

    def book(self, quotes, *rows):
        return SimpleNamespace(positions=rows, specs={"EURUSD": self.spec()}, quotes=quotes)

    def test_two_positions_on_one_symbol_keep_distinct_floating_pnl(self):
        quotes = QuoteBook()
        at = datetime(2026, 12, 9, 15, 0, tzinfo=timezone.utc)
        quotes.note_tick(Decimal("1.08100"), Decimal("1.08120"), at, symbol="EURUSD")
        first = Position("1", "EURUSD", "LONG", Decimal("0.01"), Decimal("1.08000"))
        second = Position("2", "EURUSD", "LONG", Decimal("0.01"), Decimal("1.07000"))
        desk = {"positions": [
            {"position_id": "1", "instrument": "EURUSD", "side": "LONG", "volume": "0.01",
             "open_price": "1.08000", "profit": "9"},
            {"position_id": "2", "instrument": "EURUSD", "side": "LONG", "volume": "0.01",
             "open_price": "1.07000", "profit": "8"},
        ], "orders": []}
        listed = positions_from_desk("EURUSD", desk)
        self.assertEqual([row["ticket"] for row in listed], ["1", "2"])
        self.assertNotEqual(listed[0]["floating"], listed[1]["floating"])
        cache = ChartCache()
        cache.refresh(at, quotes=quotes, desk=desk, book=self.book(quotes, first, second), ticket_match=True)
        rows = cache.view("EURUSD")["positions"]
        expect_first = format(floating_pnl("LONG", Decimal("1.08000"), Decimal("1.08100"),
                                            Decimal("0.01"), self.spec()), "f")
        expect_second = format(floating_pnl("LONG", Decimal("1.07000"), Decimal("1.08100"),
                                             Decimal("0.01"), self.spec()), "f")
        self.assertNotEqual(expect_first, expect_second)
        self.assertEqual([row["ticket"] for row in rows], ["1", "2"])
        self.assertEqual(rows[0]["floating"], expect_first)
        self.assertEqual(rows[1]["floating"], expect_second)
        panel = {"currency": "USC", "positions": {"state": "rows", "rows": [
            {"symbol": "EURUSD", "ticket": "1", "floating": "0", "floating_tone": ""},
            {"symbol": "EURUSD", "ticket": "2", "floating": "0", "floating_tone": ""},
        ]}}
        raw = json.dumps({"symbols": {"EURUSD": {"positions": rows}}})
        fed = apply_chart_feed(panel, raw, env=_on({"AI_FLOOR_TICKET_MATCH": "1"}))
        left = fed["positions"]["rows"][0]["floating"]
        right = fed["positions"]["rows"][1]["floating"]
        self.assertNotEqual(left, right)
        self.assertIn("1.00 USC", left)
        self.assertNotIn("11.00", left)
        self.assertIn("11.00 USC", right)

    def test_flag_off_still_copies_the_single_symbol_position(self):
        quotes = QuoteBook()
        at = datetime(2026, 12, 9, 15, 0, tzinfo=timezone.utc)
        quotes.note_tick(Decimal("1.08100"), Decimal("1.08120"), at, symbol="EURUSD")
        first = Position("1", "EURUSD", "LONG", Decimal("0.01"), Decimal("1.08000"))
        second = Position("2", "EURUSD", "LONG", Decimal("0.01"), Decimal("1.07000"))
        desk = {"positions": [
            {"position_id": "1", "instrument": "EURUSD", "side": "LONG", "volume": "0.01",
             "open_price": "1.08000", "profit": "9"},
            {"position_id": "2", "instrument": "EURUSD", "side": "LONG", "volume": "0.01",
             "open_price": "1.07000", "profit": "8"},
        ], "orders": []}
        cache = ChartCache()
        cache.refresh(at, quotes=quotes, desk=desk, book=self.book(quotes, first, second))
        view = cache.view("EURUSD")
        self.assertNotIn("positions", view)
        expect_first = format(floating_pnl("LONG", Decimal("1.08000"), Decimal("1.08100"),
                                            Decimal("0.01"), self.spec()), "f")
        self.assertEqual(view["position"]["floating"], expect_first)
        panel = {"currency": "USC", "positions": {"state": "rows", "rows": [
            {"symbol": "EURUSD", "ticket": "1", "floating": "0", "floating_tone": ""},
            {"symbol": "EURUSD", "ticket": "2", "floating": "0", "floating_tone": ""},
        ]}}
        raw = json.dumps({"symbols": {"EURUSD": {"position": view["position"]}}})
        fed = apply_chart_feed(panel, raw, env=_on())
        self.assertEqual(fed["positions"]["rows"][0]["floating"], fed["positions"]["rows"][1]["floating"])
        self.assertIn("1.00 USC", fed["positions"]["rows"][0]["floating"])
        self.assertNotIn("11.00", fed["positions"]["rows"][0]["floating"])


if __name__ == "__main__":
    unittest.main()
