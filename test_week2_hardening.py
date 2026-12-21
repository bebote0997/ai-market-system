"""Week 2 hardening: daily base, cycle P/L, overnight book. All flags default off."""
from collections.abc import Mapping
from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import json
import os
from types import SimpleNamespace
import unittest

from execution.broker_port import BrokerBalance
from execution.combo_history import (
    DEALS_AT_FLAG, DEALS_INCOMPLETE_FLAG, _json_deals, fetch_deals)
from execution.daily_loss_limit import day_key
from execution.exness_brakes import (
    DAILY_BASE_ENV, DAY_EQUITY_FLAG, DAY_FLAG, DAY_TRANSFERS_FLAG, DETECT_ENV, PCT_START_FLAG,
    START_FLAG, START_TRANSFERS_FLAG, BrakeStatus, DealSource, ExnessBrakes, MemoryFlags,
    reconstruct_daily_base, transfer_detect_enabled)
from execution.exness_broker import ExnessBroker
from execution.exness_session import ExnessSession
from execution.exness_transport import FakeExnessTransport
from runtime.overnight_book import DESK_FLAG, FLAG as OVERNIGHT_ENV, in_window
from runtime.scheduler import Scheduler
from runtime.service import OperationalRuntime
from test_combo_history import FakeBroker, FakeHistoryClient
from ui.liquid.model import CYCLE_PNL_ENV, MISSING, build_dashboard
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

    def test_extreme_drawdown_still_flattens_when_deals_fail(self):
        brakes, store = self.brakes("250")
        store.set_flag(START_FLAG, "10000")
        status = brakes.evaluate(Decimal("100"), "USD", NOW, env=_on({DAILY_BASE_ENV: "1"}),
                                 balance=Decimal("100"), closed_pnl=None, transfers=None)
        self.assertTrue(status.flatten)
        self.assertEqual(status.reason, "drawdown")
        self.assertIsNone(store.get_flag(DAY_EQUITY_FLAG))
        self.assertIsNone(store.get_flag(DAY_FLAG))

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
        self._deals_history_limits = (365, 365)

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


def _close_row(ticket, profit, when, commission="-1", swap="-0.5"):
    return {"deal": {"type": "close", "position_id": ticket, "profit": {"amount": profit},
                     "commission": commission, "swap": swap, "instrument": "EURUSD",
                     "create_time": when},
            "event_time": when}


class _Pages:
    def __init__(self):
        self.account_id = "99"
        self.n = 0
        self._deals_history_limits = (365, 365)

    def get_json(self, path):
        self.n += 1
        return {"items": [{"deal": {"type": "close", "position_id": str(self.n),
                                    "profit": {"amount": "-1"},
                                    "create_time": "2026-12-09T15:00:00+00:00"},
                           "event_time": "2026-12-09T15:00:00+00:00"}],
                "has_more": True, "next_cursor": "p%s" % self.n}


class DealCacheTests(unittest.TestCase):
    def test_json_deals_keep_commission_and_swap_when_present(self):
        kept = _json_deals([{"type": "close", "position_id": "40", "profit": {"amount": "-50"},
                             "commission": "-2", "swap": "-1"}])
        self.assertEqual(kept[0]["commission"], "-2")
        self.assertEqual(kept[0]["swap"], "-1")
        plain = _json_deals([{"type": "close", "position_id": "41", "profit": {"amount": "0"}}])
        self.assertNotIn("commission", plain[0])
        self.assertNotIn("swap", plain[0])

    def test_eight_pages_still_open_are_incomplete(self):
        client = _Pages()
        start = datetime(2026, 12, 8, 22, 0, tzinfo=timezone.utc)
        self.assertIsNone(fetch_deals(client, start, NOW, strict=True))
        self.assertEqual(client.n, 8)
        again = _Pages()
        rows = fetch_deals(again, start, NOW)
        self.assertEqual(len(rows), 8)
        self.assertEqual(again.n, 8)

    def test_truncated_pages_do_not_set_the_daily_base_and_back_off(self):
        history = _Pages()
        adapter, fake, history = BrokerDailyBaseTests().world("1", history)
        status = adapter.evaluate_brakes(NOW)
        self.assertEqual(status.reason, "equity_unavailable")
        self.assertFalse(status.flatten)
        self.assertIsNone(fake.get_flag(DAY_EQUITY_FLAG))
        self.assertEqual(history.n, 8)
        adapter.evaluate_brakes(NOW + timedelta(seconds=30))
        self.assertEqual(history.n, 8)

    def test_a_truncated_cycle_read_is_not_used_as_cycle_pnl(self):
        from execution.combo_history import refresh_cycle_deals
        store = MemoryFlags()
        store.set_flag("exness_closed_deals", json.dumps([{
            "type": "close", "position_id": "1", "profit": {"amount": "-10"},
            "event_time": "2026-12-09T16:00:00+00:00"}]))
        broker = FakeBroker(store, _Pages())
        self.assertFalse(refresh_cycle_deals(broker, NOW))
        self.assertEqual(store.get_flag(DEALS_INCOMPLETE_FLAG), "1")
        self.assertTrue(store.get_flag(DEALS_AT_FLAG))
        snapshot = {"as_of": NOW.isoformat(),
                    "account_state": {"balance": "10000", "equity": "10457", "currency": "USC"},
                    "positions": [], "orders": []}
        flags = {"exness_brake_start": "10000",
                 "exness_closed_deals": store.get_flag("exness_closed_deals"),
                 DEALS_INCOMPLETE_FLAG: store.get_flag(DEALS_INCOMPLETE_FLAG)}
        view = build_dashboard(env=_on({CYCLE_PNL_ENV: "1"}), now=NOW, flags=flags, snapshot=snapshot)
        self.assertEqual(view["kpis"]["total"]["text"], MISSING)
        self.assertNotIn("457", view["kpis"]["total"]["text"])


class LiveCycleDealsTests(unittest.TestCase):
    def session(self, env, client):
        store = MemoryFlags()
        broker = FakeBroker(store, client, clock=lambda: NOW)
        broker.note_link = lambda: True
        broker.evaluate_brakes = lambda at: BrakeStatus(True, False, None)
        session = ExnessSession.__new__(ExnessSession)
        session.broker = broker
        session._env = env
        session._clock = lambda: NOW
        session._history_backfill_done = False
        session._combo = SimpleNamespace(tick=lambda at, bars: None)
        session._store = store
        return session, store, client

    def test_a_close_after_the_backfill_latch_enters_cycle_pnl_without_restart(self):
        first = _close_row("40", "-10", "2026-12-09T16:00:00+00:00")
        session, store, client = self.session(_on({CYCLE_PNL_ENV: "1"}), FakeHistoryClient([first]))
        session._manage(NOW, bars=[])
        self.assertTrue(session._history_backfill_done)
        after_latch = len(client.paths)
        self.assertGreater(after_latch, 0)
        later = NOW + timedelta(minutes=30)
        session._clock = lambda: later
        client.deals.append(_close_row("41", "-5", "2026-12-09T16:30:00+00:00", swap="0"))
        session._manage(later, bars=[])
        self.assertTrue(session._history_backfill_done)
        self.assertIs(session._combo is not None, True)
        self.assertGreater(len(client.paths), after_latch)
        self.assertIn("41", store.get_flag("exness_closed_deals"))
        self.assertTrue(store.get_flag(DEALS_AT_FLAG))
        self.assertIsNone(store.get_flag(DEALS_INCOMPLETE_FLAG))
        snapshot = {"as_of": later.isoformat(),
                    "account_state": {"balance": "10000", "equity": "10000", "currency": "USC"},
                    "positions": [], "orders": []}
        flags = {"exness_brake_start": "10000",
                 "exness_closed_deals": store.get_flag("exness_closed_deals"),
                 DEALS_AT_FLAG: store.get_flag(DEALS_AT_FLAG)}
        view = build_dashboard(env=session._env, now=later, flags=flags, snapshot=snapshot)
        # -10-1-0.5 and -5-1+0 = -17.5. The same process, after the latch, picked up ticket 41.
        self.assertEqual(view["kpis"]["total"]["tone"], "neg")
        self.assertIn("17.50 USC", view["kpis"]["total"]["text"])

    def test_flag_off_does_not_refresh_deals_after_the_latch(self):
        client = FakeHistoryClient([_close_row("40", "-10", "2026-12-09T16:00:00+00:00")])
        session, store, client = self.session(_on(), client)
        session._manage(NOW, bars=[])
        after_latch = len(client.paths)
        client.deals.append(_close_row("41", "-5", "2026-12-09T16:30:00+00:00"))
        session._manage(NOW + timedelta(minutes=30), bars=[])
        self.assertEqual(len(client.paths), after_latch)
        cached = store.get_flag("exness_closed_deals") or ""
        self.assertNotIn("41", cached)
        self.assertIsNone(store.get_flag(DEALS_AT_FLAG))


T_MARK = datetime(2026, 12, 9, 22, 5, tzinfo=timezone.utc)  # 17:05 ET
T_DEAL = T_MARK + timedelta(minutes=10)
T_READ = T_DEAL + timedelta(minutes=5)
BOOK = Decimal("10000")


def _cash(deal_id, amount, when, kind):
    return {"type": kind, "profit": str(amount), "event_time": when.isoformat(),
            "deal_id": deal_id, "position_id": None}


def _loss_close(when, profit):
    return {"type": "close", "profit": str(profit), "event_time": when.isoformat(),
            "deal_id": "close-250", "position_id": "9"}


class BothFlagsTransferTests(unittest.TestCase):
    """Daily base and transfer detection must count each cash deal once, in either order."""

    def setUp(self):
        self._saved = os.environ.get(DETECT_ENV)
        os.environ[DETECT_ENV] = "1"

    def tearDown(self):
        if self._saved is None:
            os.environ.pop(DETECT_ENV, None)
        else:
            os.environ[DETECT_ENV] = self._saved

    def brakes(self):
        store = MemoryFlags()
        brakes = ExnessBrakes(store, daily_usd=Decimal("100"), drawdown_usd=Decimal("5000"))
        env = _on({DAILY_BASE_ENV: "1", DETECT_ENV: "1"})
        return brakes, store, env

    def _mark(self, brakes):
        self.assertIsNone(brakes.note_balance(BOOK, DealSource([], T_MARK, live=True, complete=True), T_MARK))

    def _later(self, brakes, balance, deals):
        when = T_READ + timedelta(seconds=30)
        brakes.note_balance(balance, DealSource(deals, when, live=True, complete=True), when)

    def test_spaced_detect_flag_stays_off(self):
        os.environ[DETECT_ENV] = "1 "
        self.assertFalse(transfer_detect_enabled())
        self.assertFalse(transfer_detect_enabled(os.environ))

    def test_deposit_evaluate_then_note_balance_counts_once(self):
        brakes, store, env = self.brakes()
        self._mark(brakes)
        deal = _cash("dep-100", "100", T_DEAL, "deposit")
        status = brakes.evaluate(BOOK + Decimal("100"), "USD", T_READ, env=env,
                                 balance=BOOK + Decimal("100"), closed_pnl=Decimal("0"),
                                 transfers=Decimal("100"), transfer_ids=["dep-100"])
        self._later(brakes, BOOK + Decimal("100"), [deal])
        self.assertEqual(Decimal(store.get_flag(DAY_TRANSFERS_FLAG)), Decimal("100"))
        self.assertTrue(status.entry_allowed)
        self.assertFalse(status.flatten)
        again = brakes.evaluate(BOOK + Decimal("100"), "USD", T_READ + timedelta(minutes=1), env=env)
        self.assertTrue(again.entry_allowed)
        self.assertFalse(again.flatten)

    def test_deposit_note_balance_then_evaluate_counts_once(self):
        brakes, store, env = self.brakes()
        self._mark(brakes)
        deal = _cash("dep-100", "100", T_DEAL, "deposit")
        when = T_READ
        brakes.note_balance(BOOK + Decimal("100"), DealSource([deal], when, live=True, complete=True), when)
        status = brakes.evaluate(BOOK + Decimal("100"), "USD", when, env=env,
                                 balance=BOOK + Decimal("100"), closed_pnl=Decimal("0"),
                                 transfers=Decimal("100"), transfer_ids=["dep-100"])
        self._later(brakes, BOOK + Decimal("100"), [deal])
        self.assertEqual(Decimal(store.get_flag(DAY_TRANSFERS_FLAG)), Decimal("100"))
        self.assertTrue(status.entry_allowed)
        self.assertFalse(status.flatten)

    def test_withdrawal_and_loss_evaluate_then_note_balance_still_flattens(self):
        brakes, store, env = self.brakes()
        self._mark(brakes)
        equity = BOOK - Decimal("450")
        deals = [_loss_close(T_DEAL, "-250"), _cash("wd-200", "-200", T_DEAL + timedelta(seconds=20), "withdrawal")]
        status = brakes.evaluate(equity, "USD", T_READ, env=env, balance=equity,
                                 closed_pnl=Decimal("-250"), transfers=Decimal("-200"),
                                 transfer_ids=["wd-200"])
        self._later(brakes, equity, deals)
        self.assertEqual(Decimal(store.get_flag(DAY_TRANSFERS_FLAG)), Decimal("-200"))
        self.assertFalse(status.entry_allowed)
        self.assertTrue(status.flatten)
        self.assertEqual(status.reason, "daily_loss")

    def test_withdrawal_and_loss_note_balance_then_evaluate_still_flattens(self):
        brakes, store, env = self.brakes()
        self._mark(brakes)
        equity = BOOK - Decimal("450")
        deals = [_loss_close(T_DEAL, "-250"), _cash("wd-200", "-200", T_DEAL + timedelta(seconds=20), "withdrawal")]
        when = T_READ
        brakes.note_balance(equity, DealSource(deals, when, live=True, complete=True), when)
        status = brakes.evaluate(equity, "USD", when, env=env, balance=equity,
                                 closed_pnl=Decimal("-250"), transfers=Decimal("-200"),
                                 transfer_ids=["wd-200"])
        self._later(brakes, equity, deals)
        self.assertEqual(Decimal(store.get_flag(DAY_TRANSFERS_FLAG)), Decimal("-200"))
        self.assertFalse(status.entry_allowed)
        self.assertTrue(status.flatten)
        self.assertEqual(status.reason, "daily_loss")


# 17:10 ET on 9 Dec 2026, after the 17:00 rollover. 17:15 ET is the later cash deal.
_TODAY = datetime(2026, 12, 9, 22, 10, tzinfo=timezone.utc)
_SECOND_AT = datetime(2026, 12, 9, 22, 16, tzinfo=timezone.utc)
_SECOND_DEAL_AT = datetime(2026, 12, 9, 22, 15, tzinfo=timezone.utc)
_MARK_AT = datetime(2026, 12, 9, 21, 40, tzinfo=timezone.utc)  # 16:40 ET, still yesterday's book
_PRIORS = (Decimal("0"), Decimal("500"), Decimal("-300"))


class RolloverTransferTests(unittest.TestCase):
    """Yesterday's day bucket must not survive the 17:00 roll, in either call order."""

    def setUp(self):
        self._saved = os.environ.get(DETECT_ENV)
        os.environ[DETECT_ENV] = "1"

    def tearDown(self):
        if self._saved is None:
            os.environ.pop(DETECT_ENV, None)
        else:
            os.environ[DETECT_ENV] = self._saved

    def world(self, prior, *, pct=False, daily="100", drawdown="5000"):
        store = MemoryFlags()
        yesterday = day_key(_TODAY - timedelta(days=1))
        self.assertNotEqual(yesterday, day_key(_TODAY))
        store.set_flag(DAY_FLAG, yesterday)
        store.set_flag(DAY_EQUITY_FLAG, "10000")
        store.set_flag(START_FLAG, "10000")
        store.set_flag(DAY_TRANSFERS_FLAG, format(prior, "f"))
        data = {
            "AI_FLOOR_BROKER": "exness", DAILY_BASE_ENV: "1", DETECT_ENV: "1",
            "AI_FLOOR_PCT_BRAKES": "1" if pct else "0",
            "AI_FLOOR_EXNESS_START_BALANCE": "10000",
            "AI_FLOOR_DAILY_LOSS_PCT": "1", "AI_FLOOR_MAX_DRAWDOWN_PCT": "1",
            "AI_FLOOR_EXNESS_DAILY_LOSS_USD": daily,
            "AI_FLOOR_EXNESS_MAX_DRAWDOWN_USD": drawdown,
        }
        brakes = ExnessBrakes.from_env(store, data)
        self.assertIsNotNone(brakes)
        self.assertIsNone(brakes.note_balance(
            BOOK, DealSource([], _MARK_AT, live=True, complete=True), _MARK_AT))
        return brakes, store, _on(data)

    def play(self, brakes, env, order, equity, closed, transfers, pairs, deals):
        source = DealSource(deals, _TODAY, live=True, complete=True)
        if order == "note":
            brakes.note_balance(equity, source, _TODAY)
            return brakes.evaluate(equity, "USD", _TODAY, env=env, balance=equity,
                                   closed_pnl=closed, transfers=transfers, transfer_deals=pairs)
        status = brakes.evaluate(equity, "USD", _TODAY, env=env, balance=equity,
                                 closed_pnl=closed, transfers=transfers, transfer_deals=pairs)
        brakes.note_balance(equity, source, _TODAY)
        return status

    def later(self, brakes, balance, deal):
        brakes.note_balance(balance, DealSource([deal], _SECOND_AT, live=True, complete=True), _SECOND_AT)

    def assert_buckets(self, store, day, cycle, *, pct):
        self.assertEqual(Decimal(store.get_flag(DAY_TRANSFERS_FLAG)), day)
        self.assertEqual(Decimal(store.get_flag(START_TRANSFERS_FLAG)), cycle)
        if pct:
            self.assertEqual(Decimal(store.get_flag(PCT_START_FLAG)), BOOK)
        else:
            self.assertIsNone(store.get_flag(PCT_START_FLAG))

    def test_deposit_and_withdrawal_ignore_yesterdays_day_bucket(self):
        for prior in _PRIORS:
            for order in ("evaluate", "note"):
                for pct in (False, True):
                    with self.subTest(prior=prior, order=order, pct=pct, cash="deposit"):
                        brakes, store, env = self.world(prior, pct=pct)
                        deal = _cash("dep-100", "100", _TODAY - timedelta(minutes=5), "deposit")
                        status = self.play(brakes, env, order, BOOK + Decimal("100"), Decimal("0"),
                                           Decimal("100"), [("dep-100", Decimal("100"))], [deal])
                        self.assert_buckets(store, Decimal("100"), Decimal("100"), pct=pct)
                        self.assertTrue(status.entry_allowed)
                        self.assertFalse(status.flatten)
                    with self.subTest(prior=prior, order=order, pct=pct, cash="withdrawal"):
                        brakes, store, env = self.world(prior, pct=pct, daily="10000", drawdown="150")
                        deal = _cash("wd-200", "-200", _TODAY - timedelta(minutes=5), "withdrawal")
                        status = self.play(
                            brakes, env, order, BOOK - Decimal("200"), Decimal("0"),
                            Decimal("-200"), [("wd-200", Decimal("-200"))], [deal])
                        self.assert_buckets(store, Decimal("-200"), Decimal("-200"), pct=pct)
                        self.assertTrue(status.entry_allowed, status.reason)
                        self.assertFalse(status.flatten)

    def test_a_later_transfer_adds_once_to_the_day_and_the_cycle(self):
        for prior in _PRIORS:
            for order in ("evaluate", "note"):
                for pct in (False, True):
                    with self.subTest(prior=prior, order=order, pct=pct, second="+50"):
                        brakes, store, env = self.world(prior, pct=pct, daily="10000")
                        first = _cash("dep-100", "100", _TODAY - timedelta(minutes=5), "deposit")
                        self.play(brakes, env, order, BOOK + Decimal("100"), Decimal("0"),
                                  Decimal("100"), [("dep-100", Decimal("100"))], [first])
                        second = _cash("dep-50", "50", _SECOND_DEAL_AT, "deposit")
                        self.later(brakes, BOOK + Decimal("150"), second)
                        self.assert_buckets(store, Decimal("150"), Decimal("150"), pct=pct)
                    with self.subTest(prior=prior, order=order, pct=pct, second="-50"):
                        brakes, store, env = self.world(prior, pct=pct, daily="10000")
                        first = _cash("wd-200", "-200", _TODAY - timedelta(minutes=5), "withdrawal")
                        self.play(brakes, env, order, BOOK - Decimal("200"), Decimal("0"),
                                  Decimal("-200"), [("wd-200", Decimal("-200"))], [first])
                        second = _cash("wd-50", "-50", _SECOND_DEAL_AT, "withdrawal")
                        self.later(brakes, BOOK - Decimal("250"), second)
                        self.assert_buckets(store, Decimal("-250"), Decimal("-250"), pct=pct)

    def test_real_loss_still_flattens_after_a_deposit_and_yesterdays_bucket(self):
        for prior in _PRIORS:
            for order in ("evaluate", "note"):
                for pct in (False, True):
                    with self.subTest(prior=prior, order=order, pct=pct):
                        brakes, store, env = self.world(prior, pct=pct, daily="100", drawdown="5000")
                        equity = BOOK + Decimal("100") - Decimal("150")
                        deals = [
                            _loss_close(_TODAY - timedelta(minutes=4), "-150"),
                            _cash("dep-100", "100", _TODAY - timedelta(minutes=5), "deposit"),
                        ]
                        status = self.play(
                            brakes, env, order, equity, Decimal("-150"), Decimal("100"),
                            [("dep-100", Decimal("100"))], deals)
                        self.assert_buckets(store, Decimal("100"), Decimal("100"), pct=pct)
                        self.assertFalse(status.entry_allowed)
                        self.assertTrue(status.flatten)
                        self.assertEqual(status.reason, "daily_loss")


if __name__ == "__main__":
    unittest.main()
