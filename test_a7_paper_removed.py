"""A-7: Exness runtime does not load the PAPER execution engine.

The historical PAPER broker stays on disk for the certified suite. Importing
``runtime.cloud`` / ``runtime.service`` and running an Exness tick must not load it.
The unused ``execution.paper_broker_adapter`` module is gone.
"""
import ast
import json
import os
import subprocess
import sys
import textwrap
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SKIP = {".git", ".venv", "venv", "env", "__pycache__", ".ruff_cache"}
ENGINE = (
    "execution.paper_broker",
    "execution.paper_broker_adapter",
    "runtime.paper_contracts",
    "execution.pending_order_gate",
    "execution.position_catch_up",
)
REMOVED = "execution.paper_broker_adapter"
TOP_LEVEL_FORBIDDEN = {
    "execution.paper_broker",
    "execution.paper_broker_adapter",
    "runtime.paper_contracts",
    "execution.pending_order_gate",
    "execution.position_catch_up",
}

PROBE = textwrap.dedent("""
    import json, sys, tempfile
    from datetime import datetime, timezone
    from pathlib import Path
    import pandas as pd
    import runtime.cloud
    import runtime.service
    from runtime.config import RuntimeConfig
    from runtime.scheduler import Scheduler
    from runtime.service import OperationalRuntime

    ENGINE = %s
    loaded = [name for name in ENGINE if name in sys.modules]
    if loaded:
        raise SystemExit("import loaded " + ",".join(loaded))

    T = datetime(2026, 1, 15, 13, 30, tzinfo=timezone.utc)

    class Bars:
        def load_snapshot(self, symbol, slot):
            frame = pd.DataFrame(
                {"Open": [1.1], "High": [1.2], "Low": [1.0], "Close": [1.15],
                 "is_closed": [True], "symbol": [symbol]},
                index=pd.DatetimeIndex([T]))
            return {tf: frame.copy() for tf in ("1h", "15m", "5m")}

    class Session:
        def __init__(self):
            self.manage_calls = []
            self.cycle_calls = []
            self.desk = None
            self.last_manage_at = None

        def manage(self, at, bars=None):
            self.manage_calls.append(at.isoformat())
            self.last_manage_at = at
            return {}

        def on_cycle(self, context, status, at, h1_bars=None, m15_bars=None, h1_closes=None):
            self.cycle_calls.append(status)
            return self.manage(at)

    folder = tempfile.TemporaryDirectory()
    config = RuntimeConfig(
        db_path=Path(folder.name) / "trading.db", enabled_symbols=("EURUSD",),
        scheduler_enabled=True, market_provider_mode="none", ai_provider_mode="deterministic")
    runtime = OperationalRuntime(config, clock=lambda: T, market_provider=Bars())
    loaded = [name for name in ENGINE if name in sys.modules]
    if loaded:
        raise SystemExit("init loaded " + ",".join(loaded))
    session = Session()
    runtime.exness_session = session
    results = Scheduler(runtime, lambda: T).tick()
    loaded = [name for name in ENGINE if name in sys.modules]
    runtime.close()
    if loaded:
        raise SystemExit("tick loaded " + ",".join(loaded))
    print(json.dumps({"results": results, "manage": session.manage_calls, "cycles": session.cycle_calls}))
""") % (json.dumps(ENGINE),)


def _sources():
    for path in sorted(ROOT.rglob("*.py")):
        if SKIP.intersection(path.relative_to(ROOT).parts):
            continue
        yield path


def _imported(tree):
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield alias.name
        elif isinstance(node, ast.ImportFrom) and node.module:
            yield node.module
            for alias in node.names:
                yield f"{node.module}.{alias.name}"


class PaperEngineUnloadedTests(unittest.TestCase):
    def test_exness_import_init_and_tick_load_no_paper_engine(self):
        env = {
            "PATH": os.environ.get("PATH", ""),
            "HOME": os.environ.get("HOME", ""),
            "LANG": os.environ.get("LANG", "C.UTF-8"),
            "PYTHONDONTWRITEBYTECODE": "1",
            "AI_FLOOR_BROKER": "exness",
            "AI_FLOOR_MARKET_PROVIDER": "none",
            "AI_FLOOR_AI_PROVIDER": "deterministic",
        }
        proc = subprocess.run(
            [sys.executable, "-c", PROBE], cwd=ROOT, env=env,
            capture_output=True, text=True, timeout=60, check=False)
        self.assertEqual(proc.returncode, 0, proc.stderr[-2000:] or proc.stdout[-2000:])
        payload = json.loads(proc.stdout.strip().splitlines()[-1])
        self.assertEqual(payload["results"], ["EXNESS"])
        self.assertEqual(payload["cycles"], ["EXNESS"])
        self.assertEqual(len(payload["manage"]), 1)

    def test_service_does_not_import_the_engine_at_module_level(self):
        tree = ast.parse((ROOT / "runtime" / "service.py").read_text(encoding="utf-8"))
        top = []
        for node in tree.body:
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                top.extend(_imported(node))
        self.assertFalse(set(top) & TOP_LEVEL_FORBIDDEN)

    def test_removed_adapter_is_not_imported(self):
        self.assertFalse((ROOT / "execution" / "paper_broker_adapter.py").exists())
        offenders = []
        for path in _sources():
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for name in _imported(tree):
                if name == REMOVED or name.startswith(REMOVED + "."):
                    offenders.append(f"{path.relative_to(ROOT).as_posix()}: {name}")
        self.assertEqual(offenders, [])
        import importlib
        with self.assertRaises(ModuleNotFoundError):
            importlib.import_module(REMOVED)

    def test_shared_instrument_specs_match(self):
        from runtime.instruments import paper_instruments as shared
        from runtime.paper_contracts import paper_instruments as frozen
        self.assertEqual(shared(), frozen())
        self.assertNotIn("runtime.instruments", (ROOT / "runtime" / "paper_contracts.py").read_text(encoding="utf-8"))

    def test_exness_final_status_does_not_break_summary_or_panel(self):
        from datetime import datetime, timedelta, timezone
        from storage.database import Store
        from storage.daily_summary import build_daily_summary
        from runtime.health import health
        from runtime.notifications import paper_summary_text
        from ui.i18n_es import status_text
        from ui.liquid.model import build_dashboard
        from ui.views.system import health_rows
        import tempfile
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name) / "trading.db"
        at = datetime(2026, 9, 19, tzinfo=timezone.utc)
        run_at = at - timedelta(hours=4)
        store = Store(path)
        self.addCleanup(store.close)
        store.set_state("enabled_symbols", '["EURUSD"]')
        store.set_state("scheduler", "RUNNING")
        store.set_state("heartbeat", run_at.isoformat())
        store.set_state("market_data_provider", "CURRENT")
        store.db.execute(
            "INSERT INTO runs(slot_key,run_id,symbol,as_of,started_at,completed_at,status,final_status) "
            "VALUES(?,?,?,?,?,?,?,?)",
            ("eur-exness", "eur-exness", "EURUSD", run_at.isoformat(), run_at.isoformat(),
             run_at.isoformat(), "COMPLETED", "EXNESS"))
        store.save_snapshot("EURUSD", {"schema_version": "1.0", "symbol": "EURUSD", "as_of": run_at.isoformat(),
                                        "state": "CURRENT", "freshness": "CURRENT"})
        store.db.commit()
        summary = build_daily_summary(store, at)
        text = paper_summary_text(summary)
        self.assertEqual(summary["cycles"], 1)
        self.assertEqual(summary["last_cycle_status"], "COMPLETED")
        self.assertEqual(summary["last_cycle_final_status"], "EXNESS")
        self.assertEqual(summary["realized_pnl_day"], 0)
        self.assertIn("last_cycle_final_status: EXNESS", text)
        report = health(store, now=run_at)
        self.assertEqual(report["last_cycle_status"], "EXNESS")
        self.assertEqual(report["status"], "ONLINE")
        labels = dict(health_rows(report))
        self.assertEqual(labels["Estado del último ciclo"], "EXNESS")
        self.assertNotIn(labels["Estado del último ciclo"], {"ERROR", "CRITICAL", "FAILED", "Fallido", "Error"})
        self.assertEqual(status_text("EXNESS"), "EXNESS")
        view = build_dashboard(env={"AI_FLOOR_BROKER": "exness"}, now=run_at, flags={}, health=report, errors=[])
        self.assertEqual(view["system"]["last_cycle"], "Exness")
        self.assertEqual(view["system"]["state"], "ok")
        self.assertNotIn("Último ciclo", view["unavailable"])


if __name__ == "__main__":
    unittest.main()
