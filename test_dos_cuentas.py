"""Cuenta 2 stays behind the flag. Fixtures are fake names, not a live account."""
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
import tempfile
import unittest

from execution.account2_run import execute_signal
from execution.account_env import (account2_enabled, account2_mode, child_environ, flatten_on_stop,
                                   signal_path)
from execution.combo_signal import publish, publish_live
from execution.manual_close import (button_view, drain_one, enqueue, list_closes,
                                    motivo_code, program_pnl, summarize_manual)
from runtime.cuenta2_runner import step, stop_and_flatten
from runtime.cuenta2_supervisor import slot_for
from ui.liquid.accounts_panel import account_cards, close_controls, comparison_block, history_table
from ui.liquid.close_feed import decide


def _env(folder, **extra):
    base = {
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
    }
    base.update(extra)
    return base


class _Order:
    def __init__(self, status="ACCEPTED", reason=None):
        self.status = status
        self.reason = reason


class _Position:
    def __init__(self, ticket, symbol="USDJPY", side="SHORT"):
        self.ticket = ticket
        self.symbol = symbol
        self.side = side


class _Broker:
    def __init__(self, status="ACCEPTED", reason=None, positions=()):
        self.calls = []
        self._status = status
        self._reason = reason
        self._positions = list(positions)

    def open_market(self, **kwargs):
        self.calls.append(("open", kwargs))
        return _Order(self._status, self._reason)

    def close_market(self, ticket, **kwargs):
        self.calls.append(("close", ticket, kwargs.get("reason")))
        self._positions = [item for item in self._positions if item.ticket != ticket]
        return _Order(self._status, self._reason)

    def open_trades(self):
        return list(self._positions)


class FlagOffTests(unittest.TestCase):
    def test_anything_but_the_two_values_is_off(self):
        for value in (None, "", "0", "true", "yes", "2"):
            env = {} if value is None else {"AI_FLOOR_ACCOUNT_2_ENABLED": value}
            self.assertEqual(account2_mode(env), "off")
            self.assertFalse(account2_enabled(env))
            self.assertIsNone(child_environ(env))
            self.assertIsNone(slot_for(env, popen=lambda *a, **k: (_ for _ in ()).throw(AssertionError("spawn"))))

    def test_publish_does_not_create_a_file_when_off(self):
        with tempfile.TemporaryDirectory() as folder:
            path = str(Path(folder) / "signal.json")
            env = {"AI_FLOOR_ACCOUNT_2_ENABLED": "0", "AI_FLOOR_COMBO_SIGNAL_PATH": path}
            self.assertIsNone(publish_live(env, datetime.now(timezone.utc), (), path))
            self.assertFalse(Path(path).exists())

    def test_close_route_is_404_and_cuenta1_is_403(self):
        env = {"AI_FLOOR_ACCOUNT_2_ENABLED": "0"}
        status, body = decide("POST", "/cuentas/cuenta2/cierres", b"{}", env, ())
        self.assertEqual((status, body["error"]), (404, "cuenta_2_apagada"))
        status, body = decide("POST", "/cuentas/cuenta1/cierres", b"{}", {"AI_FLOOR_ACCOUNT_2_ENABLED": "1"}, ())
        self.assertEqual(status, 403)
        self.assertEqual(body["error"], "cierre_manual_no_permitido")

    def test_cards_without_modo_have_no_manual_indicator(self):
        html = account_cards({"balance": {"text": "1"}, "equity": {"text": "1"}, "today": {"text": "0"},
                              "cycle": {"text": "Dia 1"}, "trades": {"text": "0"}}, modo=False)
        self.assertNotIn("MODO", html)
        self.assertNotIn("Cerrar ahora", html)


class Account2Tests(unittest.TestCase):
    def test_child_env_drops_cuenta1_secrets(self):
        with tempfile.TemporaryDirectory() as folder:
            env = _env(folder)
            child = child_environ(env)
        self.assertEqual(child["EXN_API_KEY"], "fixture-key-b")
        self.assertEqual(child["EXN_PRIVATE_KEY"], "fixture-secret-b")
        self.assertEqual(child["EXN_ACCOUNT_ID"], "2")
        self.assertNotIn("fixture-key-a", child.values())
        self.assertNotIn("fixture-secret-a", child.values())
        self.assertEqual(child["AI_FLOOR_ACCOUNT_ROLE"], "cuenta2")
        self.assertNotEqual(child["AI_FLOOR_EXNESS_STATE_DB_PATH"], env["AI_FLOOR_EXNESS_STATE_DB_PATH"])

    def test_same_signal_is_sent_once_per_account_and_a_reject_stays_there(self):
        with tempfile.TemporaryDirectory() as folder:
            env_a = _env(folder)
            env_b = dict(env_a)
            env_b["AI_FLOOR_EXNESS_STATE_DB_PATH_2"] = str(Path(folder) / "other.db")
            signal = {"signal_id": "london-fixture-bar", "action": "enter", "kind": "london",
                      "symbol": "USDJPY", "side": "SHORT", "trigger_at": "2026-12-16T07:15:00+00:00"}
            order = {"quantity": Decimal("0.10"), "entry": Decimal("157.420"), "stop": Decimal("157.860")}
            first = _Broker()
            second = _Broker(status="REJECTED", reason="min_volume_over_cap")
            sent = execute_signal(env_a, first, signal, order=order)
            rejected = execute_signal(env_b, second, signal, order=order)
            again = execute_signal(env_b, second, signal, order=order)
        self.assertEqual(sent["status"], "sent")
        self.assertEqual(rejected["status"], "rejected")
        self.assertEqual(again["status"], "duplicate")
        self.assertEqual(len(first.calls), 1)
        self.assertEqual(len(second.calls), 1)
        self.assertEqual(first.calls[0][1]["symbol"], second.calls[0][1]["symbol"])
        self.assertEqual(first.calls[0][1]["side"], "SHORT")

    def test_exits_mode_does_not_send_the_entry(self):
        with tempfile.TemporaryDirectory() as folder:
            env = _env(folder, AI_FLOOR_ACCOUNT_2_ENABLED="exits")
            broker = _Broker()
            signal = {"signal_id": "fix-fixture-bar", "action": "enter", "kind": "fix",
                      "symbol": "GBPUSD", "side": "LONG", "trigger_at": "2026-12-16T16:00:00+00:00"}
            result = execute_signal(env, broker, signal, mode="exits",
                                    order={"quantity": Decimal("0.1"), "entry": Decimal("1.2"), "stop": Decimal("1.1")})
        self.assertEqual(result["status"], "skip")
        self.assertEqual(broker.calls, [])

    def test_cards_match_cuenta1_plus_modo_manual(self):
        html = account_cards({
            "balance": {"text": "31000"}, "equity": {"text": "31000"}, "today": {"text": "0"},
            "cycle": {"text": "Dia 1 de 30"}, "trades": {"text": "0"},
        }, modo=True)
        for label in ("Balance", "Equity", "P/L de hoy", "Día del ciclo", "Operaciones", "MODO"):
            self.assertIn(label, html)
        self.assertIn(">Manual<", html)

    def test_button_disables_in_flight_then_shows_price_or_error(self):
        flying = close_controls([{"ticket": "t-1"}], [{
            "ticket": "t-1", "status": "queued", "reason": "manual"}])
        self.assertIn("disabled", flying)
        self.assertIn("Cierre pedido", flying)
        done = close_controls([{"ticket": "t-1"}], [{
            "ticket": "t-1", "status": "closed", "reason": "manual", "price": "157.100", "pnl": "48.00"}])
        self.assertIn("157.100", done)
        self.assertIn("48.00", done)
        self.assertNotIn(">Cerrar ahora<", done)
        failed = close_controls([{"ticket": "t-1"}], [{
            "ticket": "t-1", "status": "rejected", "reason": "manual", "detail": "min_volume_over_cap"}])
        self.assertIn("min_volume_over_cap", failed)

    def test_drain_records_manual_price_and_program_pnl(self):
        with tempfile.TemporaryDirectory() as folder:
            env = _env(folder)
            request = "a" * 32
            queued = enqueue(env, ticket="t-1", request_id=request)
            self.assertEqual(queued["status"], "queued")
            view = button_view(list_closes(env), "t-1")
            self.assertTrue(view["disabled"])
            broker = _Broker()
            quote = {"price": "157.100", "pnl": "48.00", "entry": "157.420", "side": "SHORT",
                     "symbol": "USDJPY", "program_price": "157.000"}
            result = drain_one(env, broker, price_of=lambda ticket: quote)
            self.assertEqual(result["status"], "closed")
            self.assertEqual(broker.calls[0][2], "manual")
            row = list_closes(env)[0]
            self.assertEqual(row["reason"], "manual")
            self.assertEqual(row["price"], "157.100")
            self.assertIsNotNone(row["program_pnl"])
            summary = summarize_manual(list_closes(env))
            self.assertEqual(summary["count"], 1)
            self.assertEqual(summary["manual_pnl"], Decimal("48.00"))
            self.assertIsNotNone(summary["program_pnl"])

    def test_history_motivo_and_comparison(self):
        rows = [
            {"symbol": "USDJPY", "side": "SHORT", "pnl": "10", "exit_reason": "london_1100"},
            {"symbol": "GBPUSD", "side": "LONG", "pnl": "-3", "exit_reason": "manual"},
            {"symbol": "EURUSD", "side": "SHORT", "pnl": "4", "exit_reason": "sl"},
            {"symbol": "EURUSD", "side": "LONG", "pnl": "8", "exit_reason": "tp"},
        ]
        html = history_table(rows)
        self.assertIn(">Motivo<", html)
        for code in ("time", "manual", "sl", "tp"):
            self.assertIn(f'data-motivo="{code}"', html)
        self.assertEqual(motivo_code("fix_30m"), "time")
        self.assertEqual(program_pnl("SHORT", "157.420", "157.100", "48", "157.000"),
                         Decimal("48") * (Decimal("157.420") - Decimal("157.000")) / (Decimal("157.420") - Decimal("157.100")))
        block = comparison_block([
            {"reason": "manual", "status": "closed", "pnl": "48.00", "program_pnl": "30"},
            {"reason": "shutdown", "status": "closed", "pnl": "1", "program_pnl": "1"},
        ])
        self.assertIn(">1<", block)
        self.assertIn("48.00", block)
        self.assertIn("30", block)

    def test_shutdown_flattens_by_default(self):
        with tempfile.TemporaryDirectory() as folder:
            env = _env(folder)
            broker = _Broker(positions=[_Position("t-9")])
            closed = stop_and_flatten(env, broker)
            self.assertEqual(closed, ["t-9"])
            self.assertEqual(broker.calls[0][0], "close")
            held = _env(folder, AI_FLOOR_ACCOUNT_2_FLATTEN_ON_STOP="0")
            other = _Broker(positions=[_Position("t-8")])
            self.assertEqual(stop_and_flatten(held, other), [])
            self.assertEqual(other.calls, [])
            self.assertTrue(flatten_on_stop(env))
            self.assertFalse(flatten_on_stop(held))

    def test_step_reads_the_published_signal(self):
        with tempfile.TemporaryDirectory() as folder:
            env = _env(folder)
            env["AI_FLOOR_COMBO_SIGNAL_PATH"] = str(Path(folder) / "signal.json")
            signal = {"signal_id": "london-shared", "action": "enter", "kind": "london",
                      "symbol": "USDJPY", "side": "LONG", "trigger_at": "2026-12-16T07:00:00+00:00"}
            publish(signal_path(env), signal)
            broker = _Broker()
            order = {"quantity": Decimal("0.10"), "entry": Decimal("157"), "stop": Decimal("156")}
            result = step(env, broker, order_for=lambda item: order)
        self.assertEqual(result["signal_id"], "london-shared")
        self.assertEqual(broker.calls[0][1]["side"], "LONG")

    def test_enqueue_does_not_touch_the_cuenta1_file(self):
        with tempfile.TemporaryDirectory() as folder:
            env = _env(folder)
            cuenta1 = Path(env["AI_FLOOR_EXNESS_STATE_DB_PATH"])
            cuenta1.write_bytes(b"")
            before = cuenta1.read_bytes()
            enqueue(env, ticket="t-1", request_id="b" * 32)
            self.assertEqual(cuenta1.read_bytes(), before)
            self.assertTrue(Path(env["AI_FLOOR_EXNESS_STATE_DB_PATH_2"]).is_file())


if __name__ == "__main__":
    unittest.main()
