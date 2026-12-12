"""Week 3 polish. Every new path is off unless the flag is exactly ``1``."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import html
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from execution.account_env import account2_state_path
from execution.chart_cache import ChartCache, chart_symbols
from execution.demo_epoch import demo_day_from_epoch, demo_day_from_rollover
from execution.exness_brakes import RESUME_PHRASE, RESUME_PHRASE_2, ExnessBrakes, SqliteFlags
from execution.exness_session import ExnessSession
from execution.exness_stream import QuoteBook
from execution.manual_close import drain_one, enqueue, hypothetical_pnl, list_closes, program_pnl
from execution.panel_polish import polish_enabled, unified_day_enabled
from ui.auth import issue_remember_token
from ui.exness_present import session_clock
from ui.liquid.chart_feed import answer
from ui.liquid.chart_status import exness_source_line
from ui.liquid.live import panel_marks
from ui.liquid.model import MISSING, apply_panel_state, build_dashboard, panel_payload
from ui.liquid.page import load
from ui.liquid.render import fragment, live_island


UTC = timezone.utc
OPEN = datetime(2026, 12, 9, 15, 0, tzinfo=UTC)  # Wednesday 10:00 ET
EPOCH = datetime(2026, 12, 1, 15, 0, tzinfo=UTC)  # 10:00 ET, before the 17:00 roll
BEFORE_ROLL = datetime(2026, 12, 15, 21, 59, tzinfo=UTC)  # 16:59 ET
AFTER_ROLL = datetime(2026, 12, 15, 22, 1, tzinfo=UTC)  # 17:01 ET
BEFORE_MIDNIGHT = datetime(2026, 12, 16, 4, 59, tzinfo=UTC)  # 23:59 ET
AFTER_MIDNIGHT = datetime(2026, 12, 16, 5, 1, tzinfo=UTC)  # 00:01 ET
ENV = {"AI_FLOOR_BROKER": "exness", "AI_FLOOR_EXNESS_STATE_DB_PATH": "/nonexistent/exness.db"}
PASSWORD = "panel-password-1"
HEALTH = {"runtime_heartbeat": OPEN.isoformat(), "scheduler": "RUNNING", "status": "ONLINE"}


def _order_flags():
    body = json.dumps({"client_id": "combo-1", "opened_at": EPOCH.isoformat(),
                       "position_id": "pos-1", "status": "filled"})
    return {"combo_lon_2026-12-01": body}


def _day(env, now):
    return session_clock(env, now=now, flags=_order_flags())["day"]


def _view(**kwargs):
    base = dict(env=ENV, now=OPEN, flags={}, health=HEALTH, errors=[])
    base.update(kwargs)
    return build_dashboard(**base)


class FlagOffTests(unittest.TestCase):
    def test_anything_but_exact_1_is_off(self):
        for value in (None, "", "0", "true", "1 ", "yes"):
            env = {} if value is None else {"AI_FLOOR_PANEL_POLISH": value, "AI_FLOOR_UNIFIED_DAY_CLOCK": value}
            self.assertFalse(polish_enabled(env))
            self.assertFalse(unified_day_enabled(env))
        self.assertTrue(polish_enabled({"AI_FLOOR_PANEL_POLISH": "1"}))
        self.assertTrue(unified_day_enabled({"AI_FLOOR_UNIFIED_DAY_CLOCK": "1"}))

    def test_a_broken_mapping_stays_off(self):
        class Broken:
            def get(self, _name):
                raise RuntimeError("env")

        self.assertFalse(polish_enabled(Broken()))
        self.assertFalse(unified_day_enabled(Broken()))


class UnifiedDayClockTests(unittest.TestCase):
    def test_rollover_moves_at_1700_et_and_not_at_midnight(self):
        self.assertEqual(demo_day_from_epoch(EPOCH, BEFORE_ROLL), demo_day_from_epoch(EPOCH, AFTER_ROLL))
        self.assertNotEqual(demo_day_from_epoch(EPOCH, BEFORE_MIDNIGHT), demo_day_from_epoch(EPOCH, AFTER_MIDNIGHT))
        self.assertEqual(demo_day_from_rollover(EPOCH, BEFORE_ROLL) + 1, demo_day_from_rollover(EPOCH, AFTER_ROLL))
        self.assertEqual(demo_day_from_rollover(EPOCH, BEFORE_MIDNIGHT), demo_day_from_rollover(EPOCH, AFTER_MIDNIGHT))
        self.assertNotEqual(demo_day_from_rollover(EPOCH, BEFORE_ROLL), demo_day_from_rollover(EPOCH, AFTER_ROLL))

    def test_session_clock_uses_the_flag(self):
        off = {}
        on = {"AI_FLOOR_UNIFIED_DAY_CLOCK": "1"}
        self.assertEqual(_day(off, BEFORE_MIDNIGHT), demo_day_from_epoch(EPOCH, BEFORE_MIDNIGHT))
        self.assertEqual(_day(off, AFTER_MIDNIGHT), demo_day_from_epoch(EPOCH, AFTER_MIDNIGHT))
        self.assertNotEqual(_day(off, BEFORE_MIDNIGHT), _day(off, AFTER_MIDNIGHT))
        self.assertEqual(_day(off, BEFORE_ROLL), _day(off, AFTER_ROLL))
        self.assertEqual(_day(on, BEFORE_ROLL), demo_day_from_rollover(EPOCH, BEFORE_ROLL))
        self.assertEqual(_day(on, AFTER_ROLL), demo_day_from_rollover(EPOCH, AFTER_ROLL))
        self.assertNotEqual(_day(on, BEFORE_ROLL), _day(on, AFTER_ROLL))
        self.assertEqual(_day(on, BEFORE_MIDNIGHT), _day(on, AFTER_MIDNIGHT))


class PanelReadTests(unittest.TestCase):
    def test_polish_does_not_get_exness_and_logs_a_failed_snapshot(self):
        on = dict(ENV, AI_FLOOR_PANEL_POLISH="1", EXN_ACCOUNT_ID="100")
        off = dict(ENV, EXN_ACCOUNT_ID="100")
        with patch("ui.liquid.live._snapshot_marks", return_value={"positions": []}) as marks:
            panel_marks(off, now=OPEN)
        self.assertEqual(marks.call_count, 1)
        with patch("ui.liquid.live._snapshot_marks", side_effect=AssertionError("get")) as marks:
            self.assertIsNone(panel_marks(on, now=OPEN))
        self.assertEqual(marks.call_count, 0)
        with patch("ui.liquid.live.stored_marks", side_effect=RuntimeError("disk")):
            with self.assertLogs("ai_floor.panel", level="WARNING") as logs:
                self.assertIsNone(panel_marks(on, now=OPEN))
        self.assertIn("SNAPSHOT_READ_FAILED", logs.output[0])
        self.assertNotIn("disk", logs.output[0])

    def test_page_logs_a_reader_that_raises_only_when_polish_is_on(self):
        def boom(_env, _now):
            raise RuntimeError("snapshot")

        on = dict(ENV, AI_FLOOR_PANEL_POLISH="1")
        with self.assertLogs("ai_floor.panel", level="WARNING") as logs:
            load(env=on, now=OPEN, live_reader=boom, snapshot={})
        self.assertIn("SNAPSHOT_READ_FAILED", logs.output[0])
        self.assertNotIn("snapshot", logs.output[0])


class SnapshotAndChartTests(unittest.TestCase):
    def test_polish_snapshot_drops_candles_and_stays_under_3kb(self):
        candle = {"time": "2026-12-09T15:00:00+00:00", "open": "1.00000", "high": "1.00010",
                  "low": "0.99990", "close": "1.00005"}
        candles = [candle for _ in range(400)]
        snap = {"v": 1, "at": OPEN.isoformat(), "candles": candles,
                "symbols": {"USDJPY": {"candles": candles, "m1": candles}},
                "account": {"currency": "USC", "balance": "10", "equity_live": "10"}}
        raw = json.dumps(panel_payload(snap, OPEN, env={"AI_FLOOR_PANEL_POLISH": "1"}), separators=(",", ":"))
        self.assertLess(len(raw.encode("utf-8")), 3072)
        self.assertNotIn("candles", raw)
        self.assertIn("balance", raw)
        full = json.dumps(panel_payload(snap, OPEN, env={}), separators=(",", ":"))
        self.assertGreater(len(full.encode("utf-8")), 3072)
        self.assertIn('"candles"', full)

    def test_chart_poll_does_not_write_chart_view_when_polish_is_on(self):
        at = OPEN.timestamp()
        token = issue_remember_token(PASSWORD, at)
        headers = [("cookie", f"aif_remember={token}")]

        def once(polish):
            with tempfile.TemporaryDirectory() as folder:
                path = str(Path(folder) / "exness_state.db")
                SqliteFlags(path)
                env = {"AI_FLOOR_DASHBOARD_PASSWORD": PASSWORD, "AI_FLOOR_EXNESS_STATE_DB_PATH": path}
                if polish:
                    env["AI_FLOOR_PANEL_POLISH"] = "1"
                status, _body = answer("GET", "/chart/USDJPY.json", headers, env, now=at)
                self.assertEqual(status, 200)
                return SqliteFlags(path).get_flag("chart_view")

        self.assertIsNotNone(once(False))
        self.assertIsNone(once(True))


class TickFreshnessTests(unittest.TestCase):
    def _snap(self, now, tick):
        stamp = tick.isoformat()
        return {
            "v": 1, "seq": 1, "at": now.isoformat(),
            "sources": {"quote_at": stamp, "book_at": now.isoformat()},
            "state": {"stale": False, "stale_reason": None, "market_closed": False},
            "account": {"currency": "USC", "balance": "100", "equity_live": "100"},
            "positions": [{"ticket": "77", "symbol": "USDJPY", "side": "LONG", "mark": "157.1",
                           "floating": "1.5", "tick_at": stamp}],
            "quotes": {"USDJPY": {"bid": "157.1", "ask": "157.2", "tick_at": stamp}},
            "floating_total": "1.5",
        }

    def test_an_old_tick_is_stale_even_when_the_poll_just_ran(self):
        now = OPEN
        old = now - timedelta(seconds=13)
        snap = self._snap(now, old)
        fresh = apply_panel_state(_view(), json.dumps(self._snap(now, now)), now, env=ENV)
        self.assertNotEqual(fresh["fresh_badge"], "sin cotización")
        shown = apply_panel_state(_view(), json.dumps(snap), now, env=dict(ENV, AI_FLOOR_PANEL_POLISH="1"))
        self.assertEqual(shown["fresh_badge"], "sin cotización")
        self.assertIn("sin cotización", fragment(shown))
        body = json.loads(shown["panel_json"])
        self.assertEqual(body["state"]["stale_reason"], "quotes")
        off = apply_panel_state(_view(), json.dumps(snap), now, env=ENV)
        self.assertNotEqual(off["fresh_badge"], "sin cotización")

    def test_chart_cache_stamps_the_tick_not_the_poll(self):
        symbol = chart_symbols()[0]
        at = OPEN
        tick = at - timedelta(seconds=13)
        book = QuoteBook()
        book.note_tick(Decimal("157.100"), Decimal("157.120"), tick, symbol=symbol)
        with patch.dict(os.environ, {"AI_FLOOR_PANEL_POLISH": "1"}):
            cache = ChartCache()
            cache.refresh(at, quotes=book)
        view = cache.view(symbol)
        self.assertTrue(view["stale"])
        self.assertEqual(view["last_update"], tick.astimezone(UTC).isoformat())
        self.assertNotEqual(view["last_update"], at.isoformat())
        other = QuoteBook()
        other.note_tick(Decimal("157.100"), Decimal("157.120"), tick, symbol=symbol)
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("AI_FLOOR_PANEL_POLISH", None)
            plain = ChartCache()
            plain.refresh(at, quotes=other)
        kept = plain.view(symbol)
        self.assertFalse(kept["stale"])
        self.assertEqual(kept["last_update"], at.astimezone(UTC).isoformat())


class SlotUpdateTests(unittest.TestCase):
    def _book(self, stop):
        return {"positions": [{
            "position_id": "77", "instrument": "EURUSD", "side": "LONG", "volume": "0.01",
            "profit": "1.50", "open_price": "1.10000",
        }], "orders": [{
            "type": "sltp", "position_id": "77",
            "stop_loss_price": stop, "take_profit_price": "1.13000",
        }]}

    def _island(self, stop, polish):
        env = dict(ENV, AI_FLOOR_PANEL_POLISH="1") if polish else dict(ENV)
        view = _view(env=env, book=self._book(stop))
        raw = live_island(view).split('data-live="', 1)[1].split('"', 1)[0]
        return json.loads(html.unescape(raw)), view

    def test_an_sl_change_on_the_same_ticket_changes_the_stamp(self):
        first, _view_a = self._island("1.09000", True)
        second, _view_b = self._island("1.09500", True)
        self.assertEqual(first["rows"][0]["ticket"], second["rows"][0]["ticket"])
        self.assertNotEqual(first["rows"][0]["sl"], second["rows"][0]["sl"])
        self.assertNotEqual(first["tickets"], second["tickets"])
        self.assertIn("1.095", second["tickets"])
        off, _view_c = self._island("1.09000", False)
        moved, _view_d = self._island("1.09500", False)
        self.assertEqual(off["tickets"], moved["tickets"])
        self.assertNotIn("sl", off["rows"][0])
        node = shutil.which("node") or "/exec-daemon/node"
        script = r"""
const { aifSlotStamp } = require("./ui/static/liquid/panel.js");
const first = { tickets: "77", rows: [{ ticket: "77", sl: "1.09000", tp: "1.13000" }] };
const second = { tickets: "77", rows: [{ ticket: "77", sl: "1.09500", tp: "1.13000" }] };
const plain = { tickets: "77", rows: [{ ticket: "77" }] };
if (aifSlotStamp(plain) !== "77") process.exit(2);
if (aifSlotStamp(first) === aifSlotStamp(second)) process.exit(3);
function Box() { this.tickets = aifSlotStamp(first); this.html = "old"; }
const box = new Box();
function swap(box, data, html) {
  const stamp = aifSlotStamp(data);
  if (box.tickets === stamp) return false;
  box.html = html;
  box.tickets = stamp;
  return true;
}
if (swap(box, first, "same") !== false) process.exit(4);
if (swap(box, second, "updated") !== true) process.exit(5);
if (box.html !== "updated") process.exit(6);
if (String(require("fs").readFileSync("./ui/static/liquid/panel.js")).includes("location.reload")) process.exit(7);
"""
        run = subprocess.run([node, "-e", script], cwd=Path(__file__).resolve().parent,
                             capture_output=True, text=True, check=False)
        self.assertEqual(run.returncode, 0, run.stderr)


class SourceLineTests(unittest.TestCase):
    def test_empty_book_and_unreadable_source_differ_and_the_label_is_a_short_commit(self):
        on = dict(ENV, AI_FLOOR_PANEL_POLISH="1")
        flags = {"exness_last_read_at": "2026-12-09T15:00:00+00:00"}
        empty = _view(env=on, book={"positions": [], "orders": []}, flags=flags)
        unread = _view(env=on, book=None, flags=flags)
        self.assertEqual(empty["positions"]["state"], "empty")
        self.assertIn("0.00", empty["positions"]["floating"])
        self.assertNotIn("Sin conexión con Exness", empty["positions"]["note"])
        self.assertIn("Sin posiciones abiertas", fragment(empty, section="Posiciones"))
        self.assertNotIn("Sin conexión con Exness", fragment(empty, section="Posiciones"))
        self.assertIn("Sin conexión con Exness", unread["positions"]["note"])
        self.assertIn("10:00", unread["positions"]["note"])
        self.assertNotEqual(empty["positions"]["note"], unread["positions"]["note"])
        self.assertNotEqual(empty["positions"]["floating"], unread["positions"]["floating"])
        self.assertIn("Sin conexión con Exness", fragment(unread, section="Posiciones"))
        self.assertEqual(exness_source_line(readable=True), "")
        legacy = _view(book=None, flags=flags)
        self.assertEqual(legacy["positions"]["note"], "El libro de posiciones no está en el panel.")
        commit = _view(env=dict(on, RENDER_GIT_COMMIT="abcdef1234567890", RENDER_INSTANCE_ID="demo-instance"))
        self.assertEqual(commit["system"]["deploy"], "abcdef1")
        self.assertNotIn("demo-instance", fragment(commit, section="Sistema"))
        instance = _view(env=dict(on, RENDER_INSTANCE_ID="demo-instance"))
        self.assertEqual(instance["system"]["deploy"], MISSING)
        self.assertNotIn("demo-instance", fragment(instance, section="Sistema"))

    def test_mobile_rules_are_absent_until_the_flag_is_on(self):
        off = fragment(_view())
        on = fragment(_view(env=dict(ENV, AI_FLOOR_PANEL_POLISH="1")))
        self.assertNotIn("aif-polish-mobile", off)
        self.assertIn("aif-polish-mobile", on)
        self.assertIn("overflow-wrap:anywhere", on.split("aif-polish-mobile", 1)[1])


class AccountPolishTests(unittest.TestCase):
    def test_known_exit_does_not_use_take_profit(self):
        scaled = program_pnl("SHORT", "157.420", "157.100", "48", "157.000")
        known = hypothetical_pnl("SHORT", "157.420", "157.100", "48", "157.000")
        self.assertNotEqual(known, scaled)
        self.assertEqual(known, Decimal("48"))
        with tempfile.TemporaryDirectory() as folder:
            from test_dos_cuentas import _Broker, _env, _mark_open
            env = _env(folder, AI_FLOOR_PANEL_POLISH="1")
            _mark_open(env, "1001")
            queued = enqueue(env, ticket="1001", request_id="a" * 32)
            self.assertEqual(queued["status"], "queued")
            quote = {"price": "157.100", "pnl": "48.00", "entry": "157.420", "side": "SHORT",
                     "symbol": "USDJPY", "program_price": "157.000"}
            result = drain_one(env, _Broker(), price_of=lambda _ticket: quote)
            self.assertEqual(result["program_pnl"], Decimal("48"))
            self.assertEqual(Decimal(list_closes(env)[0]["program_pnl"]), Decimal("48"))
            self.assertNotEqual(Decimal(list_closes(env)[0]["program_pnl"]), scaled)

    def test_cuenta2_resume_phrase_is_not_the_cuenta1_phrase(self):
        class Store:
            def __init__(self):
                self.flags = {}

            def get_flag(self, key):
                return self.flags.get(key)

            def set_flag(self, key, value):
                if value is None:
                    self.flags.pop(key, None)
                else:
                    self.flags[key] = value

        shared = ExnessBrakes.from_env(Store(), {"AI_FLOOR_ACCOUNT_ROLE": "cuenta2"})
        self.assertTrue(shared.clear_halt(RESUME_PHRASE))
        separate = ExnessBrakes.from_env(Store(), {
            "AI_FLOOR_PANEL_POLISH": "1", "AI_FLOOR_ACCOUNT_ROLE": "cuenta2"})
        self.assertFalse(separate.clear_halt(RESUME_PHRASE))
        self.assertTrue(separate.clear_halt(RESUME_PHRASE_2))
        cuenta1 = ExnessBrakes.from_env(Store(), {"AI_FLOOR_PANEL_POLISH": "1"})
        self.assertTrue(cuenta1.clear_halt(RESUME_PHRASE))
        self.assertFalse(cuenta1.clear_halt(RESUME_PHRASE_2))

    def test_account_paths_resolve_only_when_polish_is_on(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            target = root / "cuenta2.db"
            target.write_bytes(b"")
            link = root / "link.db"
            link.symlink_to(target)
            messy = str(root / "sub" / ".." / "cuenta2.db")
            base = {
                "AI_FLOOR_EXNESS_STATE_DB_PATH": str(root / "cuenta1.db"),
                "AI_FLOOR_EXNESS_STATE_DB_PATH_2": str(link),
            }
            self.assertEqual(account2_state_path(base), str(link))
            on = dict(base, AI_FLOOR_PANEL_POLISH="1")
            self.assertEqual(account2_state_path(on), str(target.resolve()))
            relative = dict(on, AI_FLOOR_EXNESS_STATE_DB_PATH_2=messy)
            self.assertEqual(account2_state_path(relative), str(target.resolve()))

    def test_backfill_gets_are_throttled_only_when_polish_is_on(self):
        class Clock:
            def __init__(self, now):
                self.now = now

            def __call__(self):
                return self.now

        class Box:
            pass

        box = Box()
        box.broker = object()
        box._combo = object()
        box._history_backfill_done = False
        box._backfill_at = None
        box._env = {"AI_FLOOR_PANEL_POLISH": "1"}
        clock = Clock(OPEN)
        box._clock = clock
        with patch("execution.combo_history.backfill_combo_history",
                   return_value={"pending": 1, "updated": 0, "fetched": True}) as fetched:
            ExnessSession._backfill_history(box)
            clock.now = OPEN + timedelta(minutes=5)
            ExnessSession._backfill_history(box)
            self.assertEqual(fetched.call_count, 1)
            clock.now = OPEN + timedelta(minutes=16)
            ExnessSession._backfill_history(box)
            self.assertEqual(fetched.call_count, 2)
            box._env = {}
            box._history_backfill_done = False
            box._backfill_at = OPEN
            ExnessSession._backfill_history(box)
            ExnessSession._backfill_history(box)
            self.assertEqual(fetched.call_count, 4)


if __name__ == "__main__":
    unittest.main()
