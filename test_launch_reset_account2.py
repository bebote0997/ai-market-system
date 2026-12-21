"""Account 2 launch reset: one-shot, isolated from Account 1, same halt safety as Account 1."""
from datetime import datetime, timezone
from decimal import Decimal
import inspect
import sqlite3
import tempfile
import unittest
from pathlib import Path

from execution.account_env import child_environ
from execution.exness_brakes import (DAY_EQUITY_FLAG, HALT_FLAG, REASON_FLAG, START_FLAG, ExnessBrakes,
                                    SqliteFlags)
from execution.launch_reset import TOKEN_ENV, apply_launch_reset
from runtime.cuenta2_runner import main as cuenta2_main


UTC = timezone.utc
LAUNCH = datetime(2026, 12, 21, 15, 0, tzinfo=UTC)
LATER = datetime(2026, 12, 21, 18, 0, tzinfo=UTC)
TOKEN_2 = "AI_FLOOR_LAUNCH_RESET_TOKEN_2"
EQUITY = Decimal("30000")


def _parent(folder, **extra):
    env = {
        "AI_FLOOR_ACCOUNT_2_ENABLED": "1",
        "AI_FLOOR_SESSION_COMBO_2": "1",
        "EXN_API_KEY": "fixture-key-a",
        "EXN_PRIVATE_KEY": "fixture-secret-a",
        "EXN_ACCOUNT_ID": "1",
        "EXN_DISCOVERY_BASE_URL": "fixture-gateway-a",
        "EXN_API_KEY_2": "fixture-key-b",
        "EXN_PRIVATE_KEY_2": "fixture-secret-b",
        "EXN_ACCOUNT_ID_2": "2",
        "EXN_DISCOVERY_BASE_URL_2": "fixture-gateway-b",
        "AI_FLOOR_EXNESS_STATE_DB_PATH": str(Path(folder) / "cuenta1.db"),
        "AI_FLOOR_EXNESS_STATE_DB_PATH_2": str(Path(folder) / "cuenta2.db"),
        "AI_FLOOR_EXNESS_REAL_EXECUTION_2": "1",
        "AI_FLOOR_EXNESS_REAL_CONFIRM_2": "fixture-confirm",
        "AI_FLOOR_PCT_BRAKES": "1",
        "AI_FLOOR_EXNESS_START_BALANCE": "25000",
        "AI_FLOOR_EXNESS_START_BALANCE_2": "30000",
        TOKEN_ENV: "cuenta1-launch",
        TOKEN_2: "cuenta2-launch",
        "AI_FLOOR_DB_PATH": str(Path(folder) / "trading.db"),
        "AI_FLOOR_BROKER_STATE_DB_PATH": str(Path(folder) / "broker.db"),
    }
    env.update(extra)
    return env


def _seed_state(path, *, halt_reason, start, day_equity):
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE flags (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
    con.execute("INSERT INTO flags VALUES (?, '1')", (HALT_FLAG,))
    con.execute("INSERT INTO flags VALUES (?, ?)", (REASON_FLAG, halt_reason))
    con.execute("INSERT INTO flags VALUES (?, ?)", (START_FLAG, start))
    con.execute("INSERT INTO flags VALUES (?, ?)", (DAY_EQUITY_FLAG, day_equity))
    con.commit()
    con.close()


def _flag(path, key):
    con = sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True)
    try:
        row = con.execute("SELECT value FROM flags WHERE key = ?", (key,)).fetchone()
    finally:
        con.close()
    return None if row is None else row[0]


def _dump(path):
    path = Path(path)
    if not path.is_file():
        return None
    con = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
    try:
        names = [row[0] for row in con.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY 1")]
        return {name: con.execute(f'SELECT * FROM "{name}"').fetchall() for name in names}
    finally:
        con.close()


def _tokens(path):
    path = Path(path)
    if not path.is_file():
        return set()
    con = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
    try:
        names = {row[0] for row in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "launch_resets" not in names:
            return set()
        return {row[0] for row in con.execute("SELECT token FROM launch_resets")}
    finally:
        con.close()


def _reset(env, now, equity=EQUITY, currency="USC"):
    return apply_launch_reset(env, now=now, equity_reader=lambda: (equity, currency))


class Account2LaunchResetTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.folder = Path(self.tmp.name)
        self.cuenta1 = self.folder / "cuenta1.db"
        self.cuenta2 = self.folder / "cuenta2.db"
        _seed_state(self.cuenta1, halt_reason="drawdown", start="25000", day_equity="25000")
        _seed_state(self.cuenta2, halt_reason="drawdown", start="0", day_equity="0")
        backups = self.folder / "launch_backups"
        backups.mkdir()
        marker = backups / "cuenta1_keep.db"
        marker.write_bytes(b"account-1-backup")
        self.account1_backup = marker
        self.account1_backup_bytes = marker.read_bytes()
        (self.folder / "trading.db").write_bytes(b"trading-keep")
        (self.folder / "broker.db").write_bytes(b"broker-keep")
        self.parent = _parent(self.folder)
        self.child = child_environ(self.parent)
        self.cuenta1_before = _dump(self.cuenta1)

    def test_clears_zero_equity_halt_and_account2_can_operate(self):
        self.assertEqual(self.child[TOKEN_ENV], "cuenta2-launch")
        self.assertEqual(self.child["AI_FLOOR_EXNESS_START_BALANCE"], "30000")
        self.assertEqual(self.child["AI_FLOOR_EXNESS_STATE_DB_PATH"], str(self.cuenta2))
        result = _reset(self.child, LAUNCH)
        self.assertEqual(result.reason, "applied")
        self.assertIsNone(_flag(self.cuenta2, HALT_FLAG))
        self.assertIsNone(_flag(self.cuenta2, REASON_FLAG))
        self.assertEqual(_flag(self.cuenta2, START_FLAG), "30000")
        self.assertEqual(_flag(self.cuenta2, DAY_EQUITY_FLAG), "30000")
        self.assertEqual(_tokens(self.cuenta2), {"cuenta2-launch"})
        brakes = ExnessBrakes.from_env(SqliteFlags(self.cuenta2), self.child)
        status = brakes.evaluate(EQUITY, "USC", LAUNCH)
        self.assertTrue(status.entry_allowed)
        self.assertFalse(status.flatten)
        self.assertNotEqual(status.reason, "start_base_unconfirmed")
        self.assertFalse(brakes.halted())
        self.assertIn("apply_launch_reset", inspect.getsource(cuenta2_main))

    def test_same_token_does_not_rerun_or_clear_a_later_real_drawdown(self):
        first = _reset(self.child, LAUNCH)
        self.assertEqual(first.reason, "applied")
        again = _reset(self.child, LATER)
        self.assertEqual(again.reason, "already_applied")
        self.assertEqual(_tokens(self.cuenta2), {"cuenta2-launch"})
        store = SqliteFlags(self.cuenta2)
        store.set_flag(DAY_EQUITY_FLAG, "27000")
        brakes = ExnessBrakes.from_env(store, self.child)
        halted = brakes.evaluate(Decimal("26999"), "USC", LATER)
        self.assertEqual(halted.reason, "drawdown")
        self.assertTrue(brakes.halted())
        restart = _reset(self.child, LATER)
        self.assertEqual(restart.reason, "already_applied")
        self.assertEqual(_flag(self.cuenta2, HALT_FLAG), "1")
        self.assertEqual(_flag(self.cuenta2, REASON_FLAG), "drawdown")
        self.assertEqual(_flag(self.cuenta2, START_FLAG), "30000")
        self.assertEqual(len(list((self.folder / "launch_backups_2").glob("*.db"))), len(first.backups))

    def test_non_positive_equity_does_not_clear_halt_or_consume_token(self):
        for equity in (Decimal("0"), Decimal("-1")):
            with self.subTest(equity=equity):
                result = _reset(self.child, LAUNCH, equity=equity)
                self.assertEqual((result.applied, result.reason), (False, "equity_unavailable"))
        unread = apply_launch_reset(self.child, now=LAUNCH, equity_reader=lambda: None)
        self.assertEqual((unread.applied, unread.reason), (False, "equity_unavailable"))
        self.assertEqual(_flag(self.cuenta2, HALT_FLAG), "1")
        self.assertEqual(_flag(self.cuenta2, REASON_FLAG), "drawdown")
        self.assertEqual(_flag(self.cuenta2, START_FLAG), "0")
        self.assertEqual(_tokens(self.cuenta2), set())
        folder = self.folder / "launch_backups_2"
        self.assertEqual([] if not folder.exists() else list(folder.glob("*.db")), [])

    def test_account2_reset_does_not_touch_account1_and_account1_token_does_not_touch_account2(self):
        empty = dict(self.child)
        empty[TOKEN_ENV] = "  "
        self.assertEqual(apply_launch_reset(empty, now=LAUNCH).reason, "disabled")
        self.assertEqual(_flag(self.cuenta2, HALT_FLAG), "1")
        leaked = child_environ(_parent(self.folder, **{TOKEN_2: ""}))
        self.assertNotIn(TOKEN_ENV, leaked)
        self.assertEqual(apply_launch_reset(leaked, now=LAUNCH, equity_reader=lambda: (EQUITY, "USC")).reason,
                         "disabled")
        applied = _reset(self.child, LAUNCH)
        self.assertEqual(applied.reason, "applied")
        self.assertEqual(_dump(self.cuenta1), self.cuenta1_before)
        self.assertEqual(_tokens(self.cuenta1), set())
        self.assertEqual(self.account1_backup.read_bytes(), self.account1_backup_bytes)
        self.assertEqual((self.folder / "trading.db").read_bytes(), b"trading-keep")
        self.assertEqual((self.folder / "broker.db").read_bytes(), b"broker-keep")
        self.assertFalse((self.folder / "launch_backups" / "launch_reset_ran").exists())
        self.assertEqual(sorted(path.name for path in (self.folder / "launch_backups").iterdir()),
                         ["cuenta1_keep.db"])
        account1 = {
            "AI_FLOOR_EXNESS_STATE_DB_PATH": str(self.cuenta1),
            "AI_FLOOR_DB_PATH": str(self.folder / "missing-trading.db"),
            "AI_FLOOR_BROKER_STATE_DB_PATH": str(self.folder / "missing-broker.db"),
            TOKEN_2: "cuenta2-launch",
        }
        self.assertEqual(apply_launch_reset(account1, now=LAUNCH, equity_reader=lambda: (EQUITY, "USC")).reason,
                         "disabled")
        self.assertEqual(_dump(self.cuenta1), self.cuenta1_before)
        cuenta2_after = _dump(self.cuenta2)
        account1[TOKEN_ENV] = "cuenta1-launch"
        reset1 = apply_launch_reset(account1, now=LATER, equity_reader=lambda: (Decimal("25000"), "USC"))
        self.assertEqual(reset1.reason, "applied")
        self.assertEqual(_dump(self.cuenta2), cuenta2_after)
        self.assertEqual(_tokens(self.cuenta2), {"cuenta2-launch"})
        self.assertEqual(_tokens(self.cuenta1), {"cuenta1-launch"})


if __name__ == "__main__":
    unittest.main()
