"""The operator clear script never writes unless --confirm is explicit."""
from pathlib import Path
import importlib.util
import os
import sqlite3
import stat
import tempfile
import unittest

_SPEC = importlib.util.spec_from_file_location(
    "clear_unreconciled_balance",
    Path(__file__).resolve().parent / "scripts" / "clear_unreconciled_balance.py")
_MODULE = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_MODULE)
main = _MODULE.main

NOTICE = "exness_brake_notice"


def _db(directory):
    path = Path(directory) / "state.db"
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE flags (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
    con.execute("INSERT INTO flags(key, value) VALUES (?, ?)", (NOTICE, '{"credit":"80","naked_loss":"0"}'))
    con.execute("INSERT INTO flags(key, value) VALUES ('exness_brake_day', '2026-12-10')")
    con.commit()
    con.close()
    os.chmod(path, 0o644)
    return path


def _rows(path):
    con = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
    try:
        return dict(con.execute("SELECT key, value FROM flags").fetchall())
    finally:
        con.close()


class ClearUnreconciledScriptTests(unittest.TestCase):
    def test_dry_run_prints_the_notice_and_does_not_change_the_file(self):
        with tempfile.TemporaryDirectory() as directory:
            path = _db(directory)
            before = path.read_bytes()
            mode = stat.S_IMODE(path.stat().st_mode)
            code = main(["--db", str(path), "--dry-run"])
            self.assertEqual(code, 0)
            self.assertEqual(path.read_bytes(), before)
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), mode)
            self.assertEqual(_rows(path)[NOTICE], '{"credit":"80","naked_loss":"0"}')
            self.assertEqual(_rows(path)["exness_brake_day"], "2026-12-10")

    def test_dry_run_does_not_create_a_missing_database(self):
        with tempfile.TemporaryDirectory() as directory:
            missing = Path(directory) / "absent" / "state.db"
            code = main(["--db", str(missing), "--dry-run"])
            self.assertEqual(code, 2)
            self.assertFalse(missing.parent.exists())

    def test_without_confirm_refuses_and_leaves_the_database(self):
        with tempfile.TemporaryDirectory() as directory:
            path = _db(directory)
            before = path.read_bytes()
            code = main(["--db", str(path)])
            self.assertEqual(code, 1)
            self.assertEqual(path.read_bytes(), before)
            self.assertIn(NOTICE, _rows(path))

    def test_confirm_clears_only_the_notice(self):
        with tempfile.TemporaryDirectory() as directory:
            path = _db(directory)
            code = main(["--db", str(path), "--confirm"])
            self.assertEqual(code, 0)
            rows = _rows(path)
            self.assertNotIn(NOTICE, rows)
            self.assertEqual(rows["exness_brake_day"], "2026-12-10")
