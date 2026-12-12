"""Cuenta 2 stays behind the flag. Fixtures are fake names, not a live account."""
from datetime import datetime, timezone
from decimal import Decimal
import json
from pathlib import Path
import tempfile
import unittest

from execution.account2_run import execute_signal
from execution.account_env import (account2_enabled, account2_mode, account2_state_path, child_environ,
                                   signal_path)
from execution.combo_signal import publish, publish_live, signal_fresh
from execution.manual_close import (button_view, drain_one, enqueue, list_closes, mark_operator_stop,
                                    motivo_code, open_tickets, program_pnl, should_flatten, summarize_manual,
                                    ticket_ok)
from runtime.cuenta2_runner import on_deploy_stop, run_once, step, stop_and_flatten
from runtime.cuenta2_supervisor import slot_for
from ui.liquid.accounts_panel import account_cards, close_controls, comparison_block, history_table
from ui.liquid.chart_feed import _chart_env, published_view
from ui.liquid.close_feed import decide


WHEN = datetime(2026, 12, 16, 7, 16, tzinfo=timezone.utc)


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
    def __init__(self, ticket, symbol="USDJPY", side="SHORT", **extra):
        self.ticket = ticket
        self.symbol = symbol
        self.side = side
        for key, value in extra.items():
            setattr(self, key, value)


def _mark_open(env, ticket):
    from execution.manual_close import _connect
    payload = json.dumps({"status": "filled", "position_id": ticket, "exited": False, "symbol": "USDJPY"})
    with _connect(account2_state_path(env)) as con:
        con.execute("INSERT OR REPLACE INTO flags(key, value) VALUES(?, ?)", (f"combo_lon_{ticket}", payload))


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
        for value in (None, "", "0", "true", "yes", "2", "1 ", " 1", "exits "):
            env = {} if value is None else {"AI_FLOOR_ACCOUNT_2_ENABLED": value}
            self.assertEqual(account2_mode(env), "off")
            self.assertFalse(account2_enabled(env))
            self.assertIsNone(child_environ(env))
            self.assertIsNone(slot_for(env, popen=lambda *a, **k: (_ for _ in ()).throw(AssertionError("spawn"))))

    def test_session_combo_2_must_be_exact_1(self):
        with tempfile.TemporaryDirectory() as folder:
            self.assertIsNone(child_environ(_env(folder, AI_FLOOR_SESSION_COMBO_2="1 ")))
            self.assertIsNone(child_environ(_env(folder, AI_FLOOR_SESSION_COMBO_2=" 1")))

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
            sent = execute_signal(env_a, first, signal, order=order, now=WHEN)
            rejected = execute_signal(env_b, second, signal, order=order, now=WHEN)
            again = execute_signal(env_b, second, signal, order=order, now=WHEN)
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
                                    now=datetime(2026, 12, 16, 16, 1, tzinfo=timezone.utc),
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
            _mark_open(env, "1001")
            queued = enqueue(env, ticket="1001", request_id=request)
            self.assertEqual(queued["status"], "queued")
            view = button_view(list_closes(env), "1001")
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

    def test_deploy_stop_does_not_flatten_until_the_operator_marks_it(self):
        with tempfile.TemporaryDirectory() as folder:
            parent = _env(folder)
            child = child_environ(parent)
            broker = _Broker(positions=[_Position("91", profit="12", current="157.1", entry="157.4", target="156.8")])
            self.assertEqual(on_deploy_stop(child, broker), [])
            self.assertEqual(broker.calls, [])
            self.assertFalse(should_flatten(child))
            mark_operator_stop(child)
            self.assertTrue(should_flatten(child))
            closed = stop_and_flatten(child, broker)
            self.assertEqual(closed, ["91"])
            held = child_environ(_env(folder, AI_FLOOR_ACCOUNT_2_FLATTEN_ON_STOP="0"))
            mark_operator_stop(held)
            other = _Broker(positions=[_Position("92")])
            self.assertEqual(stop_and_flatten(held, other), [])

    def test_step_reads_the_published_signal(self):
        with tempfile.TemporaryDirectory() as folder:
            env = _env(folder)
            env["AI_FLOOR_COMBO_SIGNAL_PATH"] = str(Path(folder) / "signal.json")
            signal = {"signal_id": "london-shared", "action": "enter", "kind": "london",
                      "symbol": "USDJPY", "side": "LONG", "trigger_at": "2026-12-16T07:00:00+00:00"}
            publish(signal_path(env), signal)
            broker = _Broker()
            order = {"quantity": Decimal("0.10"), "entry": Decimal("157"), "stop": Decimal("156")}
            result = step(env, broker, order_for=lambda item: order,
                          now=datetime(2026, 12, 16, 7, 2, tzinfo=timezone.utc))
        self.assertEqual(result["signal_id"], "london-shared")
        self.assertEqual(broker.calls[0][1]["side"], "LONG")

    def test_enqueue_does_not_touch_the_cuenta1_file(self):
        with tempfile.TemporaryDirectory() as folder:
            env = _env(folder)
            cuenta1 = Path(env["AI_FLOOR_EXNESS_STATE_DB_PATH"])
            cuenta1.write_bytes(b"")
            before = cuenta1.read_bytes()
            _mark_open(env, "1002")
            enqueue(env, ticket="1002", request_id="b" * 32)
            self.assertEqual(cuenta1.read_bytes(), before)
            self.assertTrue(Path(env["AI_FLOOR_EXNESS_STATE_DB_PATH_2"]).is_file())


class ChildProcessTests(unittest.TestCase):
    """H1–H5 use the env the child actually runs, not the parent mapping."""

    def test_child_state_path_is_cuenta2_and_drain_calls_the_broker(self):
        with tempfile.TemporaryDirectory() as folder:
            parent = _env(folder)
            parent["AI_FLOOR_DB_PATH"] = str(Path(folder) / "trading.db")
            child = child_environ(parent)
            self.assertEqual(account2_state_path(child), parent["AI_FLOOR_EXNESS_STATE_DB_PATH_2"])
            self.assertNotEqual(account2_state_path(child), parent["AI_FLOOR_EXNESS_STATE_DB_PATH"])
            self.assertNotIn("AI_FLOOR_DB_PATH", child)
            cuenta1 = Path(parent["AI_FLOOR_EXNESS_STATE_DB_PATH"])
            cuenta1.write_bytes(b"cuenta1")
            _mark_open(child, "1001")
            queued = enqueue(child, ticket="1001", request_id="c" * 32)
            self.assertEqual(queued["status"], "queued")
            broker = _Broker(positions=[_Position("1001", profit="48.00", current="157.100",
                                                  entry="157.420", target="157.000")])
            result = drain_one(child, broker)
            self.assertEqual(result["status"], "closed")
            self.assertEqual(result["price"], "157.100")
            self.assertEqual(result["pnl"], "48.00")
            self.assertIsNotNone(result["program_pnl"])
            self.assertEqual(cuenta1.read_bytes(), b"cuenta1")
            self.assertNotIn("sin precio", comparison_block(list_closes(child)))

    def test_child_session_keeps_its_bars_and_run_once_manages(self):
        from execution.exness_session import ExnessSession
        with tempfile.TemporaryDirectory() as folder:
            child = child_environ(_env(folder))

            class Combo:
                def __init__(self):
                    self.bars = None

                def tick(self, at, bars):
                    self.bars = bars

            session = ExnessSession.__new__(ExnessSession)
            session._env = child
            session._combo = Combo()
            session._run_combo(WHEN, ("m5-bar",))
            self.assertEqual(session._combo.bars, ())

            class Live:
                def __init__(self):
                    self.broker = _Broker()
                    self.managed = []

                def manage(self, at):
                    self.managed.append(at)
                    return {"ok": True}

            live = Live()
            run_once(child, live, now=WHEN)
            self.assertEqual(live.managed, [WHEN])

    def test_bad_ticket_is_not_queued_and_unknown_ticket_is_404(self):
        with tempfile.TemporaryDirectory() as folder:
            child = child_environ(_env(folder))
            _mark_open(child, "1001")
            bad = enqueue(child, ticket="../../999/positions/123", request_id="d" * 32)
            self.assertEqual(bad["error"], "format")
            self.assertFalse(ticket_ok("../../999/positions/123"))
            missing = enqueue(child, ticket="999001", request_id="e" * 32)
            self.assertEqual(missing["error"], "missing")
            self.assertEqual(open_tickets(child), {"1001"})
            status, body = decide("POST", "/cuentas/cuenta2/cierres",
                                  json.dumps({"confirm": "CERRAR", "ticket": "999001",
                                              "request_id": "f" * 32}).encode(),
                                  _auth_env(child), _headers(), now=1_700_000_000)
            self.assertEqual((status, body["error"]), (404, "ticket_not_open"))

    def test_rate_limit_and_one_close_per_ticket(self):
        with tempfile.TemporaryDirectory() as folder:
            child = child_environ(_env(folder))
            for index in range(5):
                ticket = str(2000 + index)
                _mark_open(child, ticket)
                result = enqueue(child, ticket=ticket, request_id=("a" * 31) + str(index), now=WHEN)
                self.assertEqual(result["status"], "queued")
            _mark_open(child, "3001")
            limited = enqueue(child, ticket="3001", request_id="b" * 32, now=WHEN)
            self.assertEqual(limited["error"], "rate")
            again = enqueue(child, ticket="2000", request_id="c" * 32, now=WHEN + __import__("datetime").timedelta(minutes=2))
            self.assertEqual(again["error"], "duplicate_ticket")

    def test_stale_signal_is_not_sent_and_reject_is_retried_on_flatten(self):
        with tempfile.TemporaryDirectory() as folder:
            child = child_environ(_env(folder))
            signal = {"signal_id": "old", "action": "enter", "kind": "london", "symbol": "USDJPY",
                      "side": "SHORT", "trigger_at": "2026-12-16T07:00:00+00:00"}
            broker = _Broker()
            order = {"quantity": Decimal("0.1"), "entry": Decimal("157"), "stop": Decimal("158")}
            stale = execute_signal(child, broker, signal, order=order,
                                   now=WHEN + __import__("datetime").timedelta(minutes=10))
            self.assertEqual(stale["status"], "stale")
            self.assertEqual(broker.calls, [])
            self.assertFalse(signal_fresh(signal, WHEN + __import__("datetime").timedelta(minutes=10)))
            self.assertTrue(signal_fresh(signal, datetime(2026, 12, 16, 7, 3, tzinfo=timezone.utc)))
            mark_operator_stop(child)
            alerts = []
            rejected = _Broker(status="REJECTED", reason="broker_rejected", positions=[_Position("91")])
            done = stop_and_flatten(child, rejected, alert=lambda kind, detail: alerts.append((kind, detail)))
            self.assertEqual(done, [])
            self.assertEqual(len(rejected.calls), 3)
            self.assertTrue(alerts)

    def test_chart_query_and_panel_script(self):
        with tempfile.TemporaryDirectory() as folder:
            parent = _env(folder)
            _mark_open(parent, "1001")
            from execution.manual_close import _connect
            payload = json.dumps({"symbols": {"USDJPY": {
                "candles": [{"time": "1", "open": "1", "high": "2", "low": "1", "close": "2"}],
                "bid": "157.105", "ask": "157.110", "last_update": "2026-12-16T07:00:00+00:00",
                "stale": False}}})
            with _connect(parent["AI_FLOOR_EXNESS_STATE_DB_PATH_2"]) as con:
                con.execute("INSERT INTO flags(key, value) VALUES('chart_feed', ?)", (payload,))
            view = published_view(_chart_env(parent, "cuenta=cuenta2"), "USDJPY")
            self.assertEqual(view["bid"], "157.105")
            off = dict(parent)
            off["AI_FLOOR_ACCOUNT_2_ENABLED"] = "0"
            self.assertIsNone(_chart_env(off, "cuenta=cuenta2"))
        script = Path("ui/static/liquid/panel.js").read_text(encoding="utf-8")
        for piece in ("data-account-selector", "request_id", "X-Floor-Action", "Confirmar", "data-close-live"):
            self.assertIn(piece, script)


class ReviewNTests(unittest.TestCase):
    def test_n1_shared_signal_not_own_combo(self):
        from execution.exness_session import ExnessSession
        with tempfile.TemporaryDirectory() as folder:
            child = child_environ(_env(folder))
            signal = {"signal_id": "london-shared-n1", "action": "enter", "kind": "london",
                      "symbol": "USDJPY", "side": "SHORT", "trigger_at": "2026-12-16T07:15:00+00:00",
                      "high": "157.860", "low": "157.200"}
            publish(signal_path(child), signal)

            class Combo:
                def __init__(self):
                    self.bars = "unset"

                def tick(self, at, bars):
                    self.bars = bars

            session = ExnessSession.__new__(ExnessSession)
            session._env = child
            session._combo = Combo()
            session._run_combo(WHEN, ("own-bar",))
            self.assertEqual(session._combo.bars, ())
            broker = _Broker()
            broker.quote = lambda symbol, side: Decimal("157.420")
            broker.lots_for = lambda price, stop: Decimal("0.10")

            class Live:
                def __init__(self):
                    self.broker = broker
                    self.managed = []

                def manage(self, at):
                    self.managed.append(at)

                def refresh_chart(self, at):
                    return None

            outcome = run_once(child, Live(), now=WHEN, order_for=lambda item: {
                "quantity": Decimal("0.10"), "entry": Decimal("157.420"), "stop": Decimal("157.860")})
            self.assertEqual(outcome["signal"]["status"], "sent")
            self.assertEqual(broker.calls[0][1]["side"], "SHORT")
            again = run_once(child, Live(), now=WHEN, order_for=lambda item: {
                "quantity": Decimal("0.10"), "entry": Decimal("157.420"), "stop": Decimal("157.860")})
            self.assertEqual(again["signal"]["status"], "duplicate")
            self.assertEqual(len(broker.calls), 1)

    def test_n2_close_script_paints_result(self):
        script = Path("ui/static/liquid/panel.js").read_text(encoding="utf-8")
        for piece in ("response.json", "data-close-live", "payload.price", "payload.pnl", "button.disabled = false"):
            self.assertIn(piece, script)
        self.assertNotIn("location.href", script)
        self.assertNotIn("<", script)

    def test_n3_boot_does_not_flatten_and_clears_mark(self):
        from execution.manual_close import clear_operator_stop, publish_operator_mode, watch_operator_mode
        from runtime.cuenta2_runner import prepare_boot
        with tempfile.TemporaryDirectory() as folder:
            parent = _env(folder)
            child = child_environ(parent)
            mark_operator_stop(child)
            broker = _Broker(positions=[_Position("91")])
            self.assertEqual(prepare_boot(child, broker), [])
            self.assertEqual(broker.calls, [])
            self.assertFalse(should_flatten(child))
            publish_operator_mode(parent)
            seen = {}
            self.assertEqual(watch_operator_mode(child, seen), "run")
            parent["AI_FLOOR_ACCOUNT_2_ENABLED"] = "exits"
            publish_operator_mode(parent)
            self.assertEqual(watch_operator_mode(child, seen), "flatten")
            mark_operator_stop(child)
            closed = stop_and_flatten(child, broker, alert=lambda kind, detail: None)
            self.assertEqual(closed, ["91"])
            clear_operator_stop(child)
            self.assertFalse(should_flatten(child))
            again = _Broker(positions=[_Position("92")])
            self.assertEqual(prepare_boot(child, again), [])
            self.assertEqual(again.calls, [])
            self.assertEqual(on_deploy_stop(child, again), [])

    def test_n4_run_once_refreshes_chart(self):
        with tempfile.TemporaryDirectory() as folder:
            child = child_environ(_env(folder))

            class Live:
                def __init__(self):
                    self.broker = _Broker()
                    self.chart = []

                def manage(self, at):
                    return None

                def refresh_chart(self, at):
                    self.chart.append(at)

            live = Live()
            run_once(child, live, now=WHEN)
            self.assertEqual(live.chart, [WHEN])

    def test_n5_flatten_reject_alerts_cuenta2_and_brake_is_separate(self):
        from decimal import Decimal as D
        from execution.exness_brakes import ExnessBrakes, SqliteFlags
        from runtime.cuenta2_runner import _tagged
        from runtime.broker_alerts import build_message
        seen = []
        _tagged(lambda kind, detail: seen.append((kind, detail)))("EXNESS_EXIT_FAILED", {"reason": "x"})
        self.assertEqual(seen[0][1]["cuenta"], "cuenta2")
        self.assertIn("cuenta2", build_message("EXNESS_EXIT_FAILED", seen[0][1]))
        with tempfile.TemporaryDirectory() as folder:
            parent = _env(folder)
            child = child_environ(parent)
            mark_operator_stop(child)
            alerts = []
            broker = _Broker(status="REJECTED", reason="broker_rejected", positions=[_Position("91")])
            done = stop_and_flatten(child, broker, alert=lambda kind, detail: alerts.append(detail))
            self.assertEqual(done, [])
            self.assertEqual(alerts[0]["cuenta"], "cuenta2")
            store = SqliteFlags(child["AI_FLOOR_EXNESS_STATE_DB_PATH"])
            brakes = ExnessBrakes(store, daily_usd=D("200"), drawdown_usd=D("1000"))
            brakes.evaluate(D("31000"), "USC", WHEN)
            brakes.evaluate(D("100"), "USC", WHEN)
            self.assertEqual(store.get_flag("exness_brake_halt"), "1")
            self.assertFalse(Path(parent["AI_FLOOR_EXNESS_STATE_DB_PATH"]).exists())

    def test_n6_comparison_two_columns_percent_and_curves(self):
        from ui.liquid.accounts_panel import comparison_columns
        html = comparison_columns(
            {"title": "Cuenta 1", "base": "31000", "equity": "31240", "curve": [31000, 31100, 31240]},
            {"title": "Cuenta 2", "base": "31000", "equity": "30910", "curve": [31000, 30950, 30910]},
        )
        self.assertIn('data-column="cuenta1"', html)
        self.assertIn('data-column="cuenta2"', html)
        self.assertIn("data-pnl-pct", html)
        self.assertIn('data-curve="cuenta1"', html)
        self.assertIn('data-curve="cuenta2"', html)
        self.assertIn("%", html)

    def test_n7_poll_is_fast_only_in_entry_windows(self):
        from zoneinfo import ZoneInfo
        from runtime.cuenta2_runner import poll_seconds
        ny = ZoneInfo("America/New_York")
        london = ZoneInfo("Europe/London")
        self.assertEqual(poll_seconds(datetime(2026, 12, 16, 3, 0, tzinfo=ny)), 5)
        self.assertEqual(poll_seconds(datetime(2026, 12, 16, 16, 2, tzinfo=london)), 5)
        self.assertEqual(poll_seconds(datetime(2026, 12, 16, 12, 0, tzinfo=ny)), 30)

    def test_n8_missing_path_is_closed_without_buttons(self):
        from ui.liquid.accounts_panel import closed_cuenta2_panel, cuenta2_read_env
        self.assertIsNone(cuenta2_read_env({"AI_FLOOR_ACCOUNT_2_ENABLED": "1"}))
        html = closed_cuenta2_panel()
        self.assertIn('data-cuenta2="closed"', html)
        self.assertNotIn("close-now", html)
        self.assertNotIn("AI_FLOOR_DB_PATH", html)


class RealBrokerReviewTests(unittest.TestCase):
    """N1, N13, N3, N6, N8 and N2 against ExnessBroker, load() and the chart route."""

    def _child(self, folder, **extra):
        from execution.exness_broker import REAL_CONFIRM
        parent = _env(folder, AI_FLOOR_EXNESS_REAL_CONFIRM_2=REAL_CONFIRM,
                      AI_FLOOR_EXNESS_RISK_CAP_2="400", **extra)
        return child_environ(parent), parent

    def _book(self, clock):
        from execution.broker_port import BrokerBalance
        from execution.exness_transport import FakeExnessTransport
        fake = FakeExnessTransport(clock=clock)
        fake.balance = BrokerBalance(Decimal("31000"), Decimal("31000"), Decimal("0"), "USC")
        fake.instruments = ("USDJPY", "EURUSD", "GBPUSD")
        fake.conditions = {
            "USDJPY": {"volume_min": "0.01", "volume_step": "0.01", "volume_max": "200",
                       "point_digits": 3, "contract_size": "100000", "quote_currency": "JPY"},
            "EURUSD": {"volume_min": "0.01", "volume_step": "0.01", "volume_max": "200",
                       "point_digits": 5, "contract_size": "100000", "quote_currency": "USD"},
        }
        return fake

    def _ticks(self, fake, at):
        fake.push_tick(Decimal("157.150"), Decimal("157.160"), at, symbol="USDJPY")
        fake.push_tick(Decimal("1.10000"), Decimal("1.10002"), at, symbol="EURUSD")

    def test_n1_main_sizes_combo_leg_and_exits_on_time(self):
        import signal as signal_mod
        from execution.exness_sizing import account_risk_cap
        from execution.session_combo import size_for_cap
        from runtime.cuenta2_runner import main
        when = WHEN
        london_exit = datetime(2026, 12, 16, 16, 1, tzinfo=timezone.utc)
        fix_exit = datetime(2026, 12, 16, 16, 31, tzinfo=timezone.utc)

        class Clock:
            def __init__(self):
                self.at = when

            def __call__(self):
                return self.at

        with tempfile.TemporaryDirectory() as folder:
            child, _parent = self._child(folder)
            clock = Clock()
            fake = self._book(clock)
            self._ticks(fake, when)
            publish(signal_path(child), {
                "signal_id": "london-2026-12-16T02:15:00-05:00", "action": "enter", "kind": "london",
                "symbol": "USDJPY", "side": "SHORT", "trigger_at": "2026-12-16T07:15:00+00:00",
                "high": "157.250", "low": "157.200"})
            seen = []

            def sleep(_seconds):
                seen.append({
                    "tickets": set(open_tickets(child)),
                    "markets": [item.idempotency_key for item in fake.commands if item.kind == "MARKET"],
                })
                if len(seen) == 1:
                    clock.at = london_exit
                    publish(signal_path(child), {
                        "signal_id": "fix-2026-12-16T16:00:00+00:00", "action": "enter", "kind": "fix",
                        "symbol": "EURUSD", "side": "SHORT", "trigger_at": "2026-12-16T16:00:00+00:00",
                        "high": None, "low": None})
                else:
                    clock.at = fix_exit
                self._ticks(fake, clock.at)

            try:
                session = main(child, transport=fake, clock=clock, sleep=sleep, cycles=3)
            finally:
                signal_mod.signal(signal_mod.SIGTERM, signal_mod.SIG_DFL)
                signal_mod.signal(signal_mod.SIGINT, signal_mod.SIG_DFL)
            markets = [item for item in fake.commands if item.kind == "MARKET"]
            closes = [item for item in fake.commands if item.kind == "CLOSE"]
            self.assertEqual(len(markets), 2)
            self.assertEqual(markets[0].symbol, "USDJPY")
            self.assertTrue(markets[0].idempotency_key.startswith("combo-lon-"))
            self.assertEqual(markets[1].symbol, "EURUSD")
            self.assertTrue(markets[1].idempotency_key.startswith("combo-fix-"))
            self.assertIsNotNone(markets[0].stop)
            self.assertIsNotNone(markets[0].target)
            self.assertIsNotNone(markets[1].stop)
            self.assertIsNotNone(markets[1].target)
            book = session.broker._read()
            jpy_lots, jpy_why = size_for_cap(
                Decimal("31000"), Decimal("31000"), Decimal("157.150"), Decimal("157.250"),
                book.specs["USDJPY"], "USC", env=child)
            eur_lots, eur_why = size_for_cap(
                Decimal("31000"), Decimal("31000"), markets[1].price, markets[1].stop,
                book.specs["EURUSD"], "USC", env=child)
            self.assertIsNone(jpy_why)
            self.assertIsNone(eur_why)
            self.assertEqual(markets[0].volume, jpy_lots)
            self.assertEqual(markets[1].volume, eur_lots)
            self.assertLess(jpy_lots * Decimal("157.250") - jpy_lots * Decimal("157.150"),
                            account_risk_cap("USC", child) + 1)
            self.assertEqual(len(closes), 2)
            self.assertEqual(fake.positions, [])
            self.assertTrue(seen[0]["tickets"])
            html = close_controls([{"ticket": ticket} for ticket in seen[0]["tickets"]], [])
            self.assertIn("close-now", html)
            self.assertIn(next(iter(seen[0]["tickets"])), html)
            flags = {}
            import sqlite3
            con = sqlite3.connect(child["AI_FLOOR_EXNESS_STATE_DB_PATH"])
            for key, raw in con.execute("SELECT key, value FROM flags"):
                flags[key] = raw
            con.close()
            london = json.loads(flags["combo_lon_2026-12-16"])
            fix = json.loads(flags["combo_fix_2026-12-16"])
            self.assertEqual(london["exit_reason"], "london_1100")
            self.assertEqual(london["status"], "done")
            self.assertEqual(fix["exit_reason"], "fix_30m")
            self.assertEqual(fix["status"], "done")

    def test_n13_exits_cycles_manual_close_and_time_exit(self):
        import signal as signal_mod
        from execution.exness_brakes import SqliteFlags
        from execution.exness_transport import Position
        from runtime.cuenta2_runner import main
        when = WHEN

        class Clock:
            def __init__(self):
                self.at = when

            def __call__(self):
                return self.at

        with tempfile.TemporaryDirectory() as folder:
            child, _parent = self._child(folder, AI_FLOOR_ACCOUNT_2_ENABLED="exits")
            self.assertEqual(child["AI_FLOOR_ACCOUNT_2_MODE"], "exits")
            clock = Clock()
            fake = self._book(clock)
            self._ticks(fake, when)
            fake.positions.append(Position(
                "11", "USDJPY", "SHORT", Decimal("0.01"), Decimal("157.150"), Decimal("157.250"),
                Decimal("156.950"), "combo-lon-2026-12-16-SHORT", when, -4.0))
            later = when + __import__("datetime").timedelta(hours=2)
            fake.positions.append(Position(
                "12", "EURUSD", "SHORT", Decimal("0.01"), Decimal("1.10000"), Decimal("1.10300"),
                Decimal("1.09400"), "combo-fix-2026-12-16-EURUSD", when, -3.0))
            store = SqliteFlags(child["AI_FLOOR_EXNESS_STATE_DB_PATH"])
            store.set_flag("combo_lon_2026-12-16", json.dumps({
                "status": "filled", "exited": False, "position_id": "11", "symbol": "USDJPY",
                "side": "SHORT", "client_id": "combo-lon-2026-12-16-SHORT",
                "exit_at": "2026-12-16T21:00:00+00:00", "opened_at": when.isoformat(),
                "stop": "157.250", "target": "156.950", "entry": "157.150"}))
            store.set_flag("combo_fix_2026-12-16", json.dumps({
                "status": "filled", "exited": False, "position_id": "12", "symbol": "EURUSD",
                "side": "SHORT", "client_id": "combo-fix-2026-12-16-EURUSD",
                "exit_at": later.isoformat(), "opened_at": when.isoformat(),
                "stop": "1.10300", "target": "1.09400", "entry": "1.10000"}))
            queued = enqueue(child, ticket="11", request_id="a" * 32, now=when)
            self.assertEqual(queued["status"], "queued")
            publish(signal_path(child), {
                "signal_id": "london-should-not-send", "action": "enter", "kind": "london",
                "symbol": "USDJPY", "side": "SHORT", "trigger_at": when.isoformat(),
                "high": "157.250", "low": "157.200"})

            def sleep(_seconds):
                clock.at = later
                self._ticks(fake, clock.at)

            try:
                main(child, transport=fake, clock=clock, sleep=sleep, cycles=2)
            finally:
                signal_mod.signal(signal_mod.SIGTERM, signal_mod.SIG_DFL)
                signal_mod.signal(signal_mod.SIGINT, signal_mod.SIG_DFL)
            markets = [item for item in fake.commands if item.kind == "MARKET"]
            closed = {item.position_ref for item in fake.commands if item.kind == "CLOSE"}
            self.assertEqual(markets, [])
            self.assertEqual(closed, {"11", "12"})
            self.assertEqual(fake.positions, [])
            rows = list_closes(child)
            self.assertTrue(any(row["ticket"] == "11" and row["reason"] == "manual" and row["status"] == "closed"
                                for row in rows))

    def test_exits_mode_main_opens_no_entries(self):
        import signal as signal_mod
        from runtime.cuenta2_runner import main

        class Clock:
            def __init__(self):
                self.at = WHEN

            def __call__(self):
                return self.at

        with tempfile.TemporaryDirectory() as folder:
            child, _parent = self._child(folder)
            child["AI_FLOOR_ACCOUNT_2_MODE"] = "exits"
            clock = Clock()
            fake = self._book(clock)
            self._ticks(fake, WHEN)
            publish(signal_path(child), {
                "signal_id": "london-exits-no-entry", "action": "enter", "kind": "london",
                "symbol": "USDJPY", "side": "SHORT", "trigger_at": WHEN.isoformat(),
                "high": "157.250", "low": "157.200"})
            try:
                main(child, transport=fake, clock=clock, sleep=lambda _seconds: None, cycles=1)
            finally:
                signal_mod.signal(signal_mod.SIGTERM, signal_mod.SIG_DFL)
                signal_mod.signal(signal_mod.SIGINT, signal_mod.SIG_DFL)
            self.assertEqual([item for item in fake.commands if item.kind == "MARKET"], [])
            self.assertEqual(fake.positions, [])

    def test_n3_stop_file_flattens_clears_and_stops(self):
        import os
        import signal as signal_mod
        from execution.exness_brakes import SqliteFlags
        from execution.exness_transport import Position
        from execution.manual_close import stop_request_path, write_stop_request
        from runtime.cuenta2_runner import main, on_deploy_stop
        when = WHEN

        class Clock:
            def __init__(self):
                self.at = when

            def __call__(self):
                return self.at

        with tempfile.TemporaryDirectory() as folder:
            child, _parent = self._child(folder)
            clock = Clock()
            fake = self._book(clock)
            self._ticks(fake, when)
            fake.positions.append(Position(
                "21", "USDJPY", "SHORT", Decimal("0.01"), Decimal("157.150"), Decimal("157.250"),
                Decimal("156.950"), "combo-lon-2026-12-16-SHORT", when))
            SqliteFlags(child["AI_FLOOR_EXNESS_STATE_DB_PATH"]).set_flag("combo_lon_2026-12-16", json.dumps({
                "status": "filled", "exited": False, "position_id": "21", "symbol": "USDJPY", "side": "SHORT"}))
            path = stop_request_path(child)
            wrote = {"n": 0}

            def sleep(_seconds):
                wrote["n"] += 1
                if wrote["n"] == 1:
                    write_stop_request(child)
                self._ticks(fake, clock.at)

            try:
                main(child, transport=fake, clock=clock, sleep=sleep, cycles=3)
            finally:
                signal_mod.signal(signal_mod.SIGTERM, signal_mod.SIG_DFL)
                signal_mod.signal(signal_mod.SIGINT, signal_mod.SIG_DFL)
            self.assertTrue(path.is_file())
            self.assertEqual(fake.positions, [])
            self.assertTrue(any(item.kind == "CLOSE" and item.position_ref == "21" for item in fake.commands))

            fake.commands.clear()
            fake.positions.append(Position(
                "22", "USDJPY", "SHORT", Decimal("0.01"), Decimal("157.150"), Decimal("157.250"),
                Decimal("156.950"), "combo-lon-2026-12-16-SHORT", when))
            write_stop_request(child)
            from execution.exness_broker import ExnessBroker
            from execution.exness_brakes import ExnessBrakes
            broker = ExnessBroker(fake, env=child, brakes=ExnessBrakes.from_env(
                SqliteFlags(child["AI_FLOOR_EXNESS_STATE_DB_PATH"]), child), clock=clock)
            self.assertEqual(on_deploy_stop(child, broker), [])
            self.assertEqual([item.ticket for item in fake.positions], ["22"])
            self.assertTrue(path.is_file())

            write_stop_request(child)
            try:
                main(child, transport=fake, clock=clock, sleep=lambda _seconds: None, cycles=1)
            finally:
                signal_mod.signal(signal_mod.SIGTERM, signal_mod.SIG_DFL)
                signal_mod.signal(signal_mod.SIGINT, signal_mod.SIG_DFL)
            self.assertTrue(path.is_file())
            self.assertEqual([item.ticket for item in fake.positions], ["22"])
            self.assertFalse(any(item.kind == "CLOSE" and item.position_ref == "22" for item in fake.commands))
            path.unlink()

            stopped = {"hit": False}

            def sigterm(_seconds):
                if not stopped["hit"]:
                    stopped["hit"] = True
                    os.kill(os.getpid(), signal_mod.SIGTERM)

            try:
                main(child, transport=fake, clock=clock, sleep=sigterm, cycles=3)
            finally:
                signal_mod.signal(signal_mod.SIGTERM, signal_mod.SIG_DFL)
                signal_mod.signal(signal_mod.SIGINT, signal_mod.SIG_DFL)
            self.assertTrue(stopped["hit"])
            self.assertEqual([item.ticket for item in fake.positions], ["22"])

    def test_n14_stop_marker_persists_and_supervisor_does_not_relaunch(self):
        import threading
        from execution.exness_transport import Position
        from execution.manual_close import stop_request_path, write_stop_request
        from runtime.cuenta2_runner import main
        from runtime.cuenta2_supervisor import Account2Slot
        when = WHEN

        class Clock:
            def __init__(self):
                self.at = when

            def __call__(self):
                return self.at

        with tempfile.TemporaryDirectory() as folder:
            child, parent = self._child(folder)
            clock = Clock()
            fake = self._book(clock)
            self._ticks(fake, when)
            fake.positions.append(Position(
                "31", "USDJPY", "SHORT", Decimal("0.01"), Decimal("157.150"), Decimal("157.250"),
                Decimal("156.950"), "combo-lon-2026-12-16-SHORT", when))
            ready, go = threading.Event(), threading.Event()
            starts = []

            def sleep(_seconds):
                ready.set()
                go.wait(5)

            def popen(_argv, env=None, **_kwargs):
                starts.append(env)

                class Proc:
                    def __init__(self):
                        self.thread = threading.Thread(
                            target=lambda: main(env, transport=fake, clock=clock, sleep=sleep))
                        self.thread.start()

                    def poll(self):
                        return None if self.thread.is_alive() else 0

                    def terminate(self):
                        return None

                return Proc()

            slot = Account2Slot(parent, popen=popen)
            self.assertIsNotNone(slot.start())
            self.assertEqual(len(starts), 1)
            self.assertTrue(ready.wait(5))
            self.assertTrue(write_stop_request(parent))
            go.set()
            slot.child.thread.join(5)
            self.assertFalse(slot.child.thread.is_alive())
            slot.tend()
            closes = [item for item in fake.commands if item.kind == "CLOSE"]
            self.assertEqual([item.position_ref for item in closes], ["31"])
            self.assertEqual(fake.positions, [])
            marker = stop_request_path(parent)
            self.assertTrue(marker.is_file())
            self.assertFalse(marker.is_symlink())
            self.assertEqual(len(starts), 1)
            again = Account2Slot(parent, popen=popen)
            self.assertIsNone(again.start())
            self.assertEqual(len(starts), 1)
            before = len(closes)
            main(child, transport=fake, clock=clock, sleep=lambda _seconds: None, cycles=2)
            self.assertEqual(len([item for item in fake.commands if item.kind == "CLOSE"]), before)
            self.assertTrue(marker.is_file())

    def test_n17_marker_without_flatten_keeps_time_and_manual_exits(self):
        import signal as signal_mod
        from execution.exness_brakes import SqliteFlags
        from execution.exness_transport import Position
        from execution.manual_close import stop_request_path, write_stop_request
        from runtime.cuenta2_runner import main
        when = WHEN
        london_exit = datetime(2026, 12, 16, 16, 1, tzinfo=timezone.utc)

        class Clock:
            def __init__(self):
                self.at = when

            def __call__(self):
                return self.at

        with tempfile.TemporaryDirectory() as folder:
            child, parent = self._child(folder, AI_FLOOR_ACCOUNT_2_FLATTEN_ON_STOP="0")
            self.assertEqual(child["AI_FLOOR_ACCOUNT_2_FLATTEN_ON_STOP"], "0")
            clock = Clock()
            fake = self._book(clock)
            self._ticks(fake, when)
            fake.positions.append(Position(
                "41", "EURUSD", "SHORT", Decimal("0.01"), Decimal("1.10000"), Decimal("1.10300"),
                Decimal("1.09400"), "combo-fix-2026-12-16-EURUSD", when, -2.0))
            fake.positions.append(Position(
                "42", "USDJPY", "SHORT", Decimal("0.01"), Decimal("157.150"), Decimal("157.250"),
                Decimal("156.950"), "combo-lon-2026-12-16-SHORT", when, -3.0))
            store = SqliteFlags(child["AI_FLOOR_EXNESS_STATE_DB_PATH"])
            store.set_flag("combo_fix_2026-12-16", json.dumps({
                "status": "filled", "exited": False, "position_id": "41", "symbol": "EURUSD",
                "side": "SHORT", "client_id": "combo-fix-2026-12-16-EURUSD",
                "exit_at": "2026-12-16T20:00:00+00:00", "opened_at": when.isoformat(),
                "stop": "1.10300", "target": "1.09400", "entry": "1.10000"}))
            store.set_flag("combo_lon_2026-12-16", json.dumps({
                "status": "filled", "exited": False, "position_id": "42", "symbol": "USDJPY",
                "side": "SHORT", "client_id": "combo-lon-2026-12-16-SHORT",
                "exit_at": "2026-12-16T16:00:00+00:00", "opened_at": when.isoformat(),
                "stop": "157.250", "target": "156.950", "entry": "157.150"}))
            self.assertEqual(enqueue(child, ticket="41", request_id="d" * 32, now=when)["status"], "queued")
            self.assertTrue(write_stop_request(parent))
            publish(signal_path(child), {
                "signal_id": "london-must-not-open", "action": "enter", "kind": "london",
                "symbol": "USDJPY", "side": "SHORT", "trigger_at": when.isoformat(),
                "high": "157.250", "low": "157.200"})

            def sleep(_seconds):
                clock.at = london_exit
                self._ticks(fake, clock.at)
                publish(signal_path(child), {
                    "signal_id": "london-still-must-not-open", "action": "enter", "kind": "london",
                    "symbol": "USDJPY", "side": "SHORT", "trigger_at": london_exit.isoformat(),
                    "high": "157.250", "low": "157.200"})

            try:
                main(child, transport=fake, clock=clock, sleep=sleep, cycles=2)
            finally:
                signal_mod.signal(signal_mod.SIGTERM, signal_mod.SIG_DFL)
                signal_mod.signal(signal_mod.SIGINT, signal_mod.SIG_DFL)
            markets = [item for item in fake.commands if item.kind == "MARKET"]
            closes = [item for item in fake.commands if item.kind == "CLOSE"]
            self.assertEqual(markets, [])
            self.assertEqual({item.position_ref for item in closes}, {"41", "42"})
            self.assertFalse(any("shutdown" in item.idempotency_key for item in closes))
            self.assertEqual(fake.positions, [])
            self.assertTrue(any(row["ticket"] == "41" and row["reason"] == "manual" and row["status"] == "closed"
                                for row in list_closes(child)))
            import sqlite3
            con = sqlite3.connect(child["AI_FLOOR_EXNESS_STATE_DB_PATH"])
            raw = con.execute("SELECT value FROM flags WHERE key = 'combo_lon_2026-12-16'").fetchone()[0]
            con.close()
            self.assertEqual(json.loads(raw)["exit_reason"], "london_1100")
            self.assertTrue(stop_request_path(parent).is_file())

    def test_n19_supervisor_exits_only_when_flatten_is_off(self):
        from execution.manual_close import write_stop_request
        from runtime.cuenta2_supervisor import Account2Slot

        class Proc:
            def __init__(self):
                self.code = None

            def poll(self):
                return self.code

            def terminate(self):
                self.code = 0

        def run(flatten):
            launches = []

            def popen(_argv, env=None, **_kwargs):
                launches.append(env)
                return Proc()

            with tempfile.TemporaryDirectory() as folder:
                _child, parent = self._child(folder, AI_FLOOR_ACCOUNT_2_FLATTEN_ON_STOP=flatten)
                self.assertTrue(write_stop_request(parent))
                slot = Account2Slot(parent, popen=popen)
                first = slot.start()
                if flatten == "0":
                    self.assertIsNotNone(first)
                    self.assertEqual(launches[0]["AI_FLOOR_ACCOUNT_2_MODE"], "exits")
                    slot.child.code = 1
                    slot.tend()
                    self.assertEqual(len(launches), 2)
                    self.assertEqual(launches[1]["AI_FLOOR_ACCOUNT_2_MODE"], "exits")
                else:
                    self.assertIsNone(first)
                    self.assertEqual(launches, [])
                    slot.child = Proc()
                    slot.child.code = 1
                    slot.tend()
                    self.assertEqual(launches, [])

        run("0")
        run("1")

    def test_risk_cap_2_unset_inherits_account1_cap(self):
        from execution.exness_sizing import account_risk_cap, spec_from_conditions
        from execution.session_combo import size_for_cap
        with tempfile.TemporaryDirectory() as folder:
            parent = _env(folder, AI_FLOOR_EXNESS_RISK_CAP="250")
            parent.pop("AI_FLOOR_EXNESS_RISK_CAP_2", None)
            child = child_environ(parent)
            self.assertNotIn("AI_FLOOR_EXNESS_RISK_CAP_2", child)
            self.assertEqual(child["AI_FLOOR_EXNESS_RISK_CAP"], "250")
            spec, reason = spec_from_conditions(
                {"volume_min": "0.01", "volume_step": "0.01", "volume_max": "200", "point_digits": 3,
                 "contract_size": "100000", "quote_currency": "JPY"},
                "USC", Decimal("157.20"))
            self.assertIsNone(reason)
            equity = balance = Decimal("31000")
            entry, stop = Decimal("157.150"), Decimal("157.250")
            one, why = size_for_cap(equity, balance, entry, stop, spec, "USC", env=parent)
            two, why2 = size_for_cap(equity, balance, entry, stop, spec, "USC", env=child)
            self.assertEqual((why, why2, one), (None, None, two))
            self.assertEqual(account_risk_cap("USC", parent), account_risk_cap("USC", child))
            bare, _ = size_for_cap(equity, balance, entry, stop, spec, "USC", env={})
            self.assertNotEqual(one, bare)

    def test_n15_default_risk_matches_account1(self):
        from execution.exness_sizing import USC_RISK_CAP, account_risk_cap, spec_from_conditions
        from execution.session_combo import size_for_cap
        with tempfile.TemporaryDirectory() as folder:
            parent = _env(folder)
            parent.pop("AI_FLOOR_EXNESS_RISK_CAP", None)
            parent.pop("AI_FLOOR_EXNESS_RISK_CAP_2", None)
            child = child_environ(parent)
            self.assertNotIn("AI_FLOOR_EXNESS_RISK_CAP", child)
            spec, reason = spec_from_conditions(
                {"volume_min": "0.01", "volume_step": "0.01", "volume_max": "200", "point_digits": 3,
                 "contract_size": "100000", "quote_currency": "JPY"},
                "USC", Decimal("157.20"))
            self.assertIsNone(reason)
            equity = balance = Decimal("31000")
            entry, stop = Decimal("157.150"), Decimal("157.250")
            one, why = size_for_cap(equity, balance, entry, stop, spec, "USC", env=parent)
            two, why2 = size_for_cap(equity, balance, entry, stop, spec, "USC", env=child)
            self.assertEqual((why, why2), (None, None))
            self.assertEqual(one, two)
            self.assertEqual(account_risk_cap("USC", parent), USC_RISK_CAP)
            self.assertEqual(account_risk_cap("USC", child), USC_RISK_CAP)
            wider, wider_why = size_for_cap(
                equity, balance, entry, stop, spec, "USC", env={"AI_FLOOR_EXNESS_RISK_CAP": "310"})
            self.assertIsNone(wider_why)
            self.assertGreater(wider, one)

    def test_n16_stop_file_rejects_symlink_and_is_private(self):
        import os
        import stat
        from execution.manual_close import stop_request_path, stop_requested, write_stop_request
        with tempfile.TemporaryDirectory() as folder:
            child = child_environ(_env(folder))
            marker = stop_request_path(child)
            target = Path(folder) / "other"
            target.write_text("keep", encoding="utf-8")
            marker.symlink_to(target)
            self.assertFalse(write_stop_request(child))
            self.assertFalse(stop_requested(child))
            self.assertEqual(target.read_text(encoding="utf-8"), "keep")
            marker.unlink()
            self.assertTrue(write_stop_request(child))
            self.assertTrue(stop_requested(child))
            self.assertFalse(marker.is_symlink())
            self.assertEqual(stat.S_IMODE(os.lstat(marker).st_mode), 0o600)

    def test_n6_load_compares_real_bases_percents_and_curves(self):
        import sqlite3
        from ui.liquid.accounts_panel import comparison_html
        from ui.liquid.page import load
        when = datetime(2026, 12, 16, 20, 0, tzinfo=timezone.utc)

        def seed(path, base, equity, pnl, ticket):
            con = sqlite3.connect(path)
            con.execute("CREATE TABLE flags (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
            rows = {
                "exness_brake_start": base,
                "exness_last_equity": equity,
                "exness_last_balance": equity,
                "exness_last_currency": "USC",
                "exness_last_read_at": when.isoformat(),
                "combo_lon_2026-12-02": json.dumps({
                    "status": "done", "exited": True, "symbol": "USDJPY", "side": "SHORT",
                    "position_id": ticket, "pnl": pnl, "exit_reason": "london_1100",
                    "opened_at": "2026-12-02T14:00:00+00:00", "exit_at": "2026-12-02T16:00:00+00:00",
                    "entry": "157.200", "exit_price": "157.000"}),
            }
            con.executemany("INSERT INTO flags(key, value) VALUES(?, ?)", rows.items())
            con.commit()
            con.close()

        with tempfile.TemporaryDirectory() as folder:
            one = str(Path(folder) / "cuenta1.db")
            two = str(Path(folder) / "cuenta2.db")
            seed(one, "31000", "31240", "240", "501")
            seed(two, "28000", "27500", "-500", "502")
            left = load(env={"AI_FLOOR_EXNESS_STATE_DB_PATH": one, "AI_FLOOR_BROKER": "exness"},
                        now=when, snapshot={})
            right_env = {"AI_FLOOR_EXNESS_STATE_DB_PATH": two, "AI_FLOOR_BROKER": "exness"}
            right = load(env=right_env, now=when, snapshot={})
            html = comparison_html(left, right)
            self.assertIn('data-column="cuenta1"', html)
            self.assertIn('data-column="cuenta2"', html)
            self.assertIn(">31000<", html)
            self.assertIn(">28000<", html)
            self.assertIn("0.77%", html)
            self.assertIn("-1.79%", html)
            self.assertNotIn("sin datos", html)
            self.assertIn('data-curve="cuenta1"', html)
            self.assertIn('data-curve="cuenta2"', html)
            self.assertGreaterEqual(html.count("<polyline"), 2)

    def test_n8_chart_without_cuenta2_path_is_empty(self):
        import sqlite3
        from ui.liquid.chart_feed import answer
        with tempfile.TemporaryDirectory() as folder:
            path = str(Path(folder) / "cuenta1.db")
            con = sqlite3.connect(path)
            con.execute("CREATE TABLE flags (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
            feed = json.dumps({"symbols": {"USDJPY": {
                "candles": [{"time": 1, "open": 1, "high": 2, "low": 1, "close": 2}],
                "bid": "157.777", "ask": "157.779", "last_update": "2026-12-16T07:00:00+00:00",
                "stale": False}}})
            con.execute("INSERT INTO flags(key, value) VALUES('chart_feed', ?)", (feed,))
            con.commit()
            con.close()
            env = _auth_env({"AI_FLOOR_EXNESS_STATE_DB_PATH": path, "AI_FLOOR_BROKER": "exness"})
            env.pop("AI_FLOOR_EXNESS_STATE_DB_PATH_2", None)
            status, body = answer("GET", "/chart/USDJPY.json", _headers(), env, now=1_700_000_000,
                                  query="cuenta=cuenta2")
            text = body.decode("utf-8")
            self.assertEqual(status, 404)
            self.assertIn("cuenta2_sin_estado", text)
            self.assertNotIn("157.777", text)
            own = answer("GET", "/chart/USDJPY.json", _headers(), env, now=1_700_000_000, query="")
            self.assertEqual(own[0], 200)
            self.assertIn("157.777", own[1].decode("utf-8"))

    def test_n2_headless_close_paints_price_pnl_and_error(self):
        import subprocess
        page = Path(tempfile.mkdtemp()) / "close.html"
        script = Path("ui/static/liquid/panel.js").resolve()
        page.write_text(
            "<!doctype html><meta charset=\"utf-8\"><div class=\"lg\">"
            "<p data-ticket=\"1001\"><button type=\"button\" class=\"close-now\" id=\"ok\">x</button></p>"
            "<p data-ticket=\"1002\"><button type=\"button\" class=\"close-now\" id=\"bad\">x</button></p>"
            "</div><script>window.fetch=function(url, options){var body=options&&options.body?JSON.parse(options.body):null;"
            "if(!body){var id=String(url).split('request_id=')[1];"
            "if(window.__err&&window.__err[id]){return Promise.resolve({status:400,json:function(){return Promise.resolve({error:'ticket_not_open'});}});}"
            "return Promise.resolve({status:200,json:function(){return Promise.resolve({status:'closed',price:'157.25',pnl:'-12.50'});}});} "
            "if(body.ticket==='1002'){window.__err=window.__err||{};window.__err[body.request_id]=true;"
            "return Promise.resolve({status:400,json:function(){return Promise.resolve({error:'ticket_not_open'});}});} "
            "return Promise.resolve({status:202,json:function(){return Promise.resolve({status:'queued'});}});};</script>"
            f"<script src=\"{script.as_uri()}\"></script>"
            "<script>function press(id){var b=document.getElementById(id);b.click();b.click();}press('ok');press('bad');</script>",
            encoding="utf-8")
        import os
        import select
        import shutil
        import signal
        import time
        chrome = shutil.which("google-chrome") or shutil.which("chromium") or shutil.which("chromium-browser")
        if chrome is None and Path("/usr/local/bin/google-chrome").is_file():
            chrome = "/usr/local/bin/google-chrome"
        if not chrome:
            self.skipTest("headless Chrome is not installed")

        def dump():
            proc = subprocess.Popen(
                [chrome, "--headless=new", "--disable-gpu", "--no-sandbox", "--disable-dev-shm-usage",
                 "--virtual-time-budget=8000", "--dump-dom", page.as_uri()],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True)
            buf = b""
            err = b""
            deadline = time.monotonic() + 20
            while time.monotonic() < deadline and b"precio 157.25" not in buf:
                ready, _, _ = select.select([proc.stdout, proc.stderr], [], [], 0.5)
                for stream in ready:
                    chunk = stream.read1(65536)
                    if not chunk:
                        continue
                    if stream is proc.stdout:
                        buf += chunk
                    else:
                        err += chunk
                if proc.poll() is not None:
                    rest = proc.stdout.read()
                    if rest:
                        buf += rest
                    break
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            proc.wait(timeout=5)
            proc.stdout.close()
            proc.stderr.close()
            return buf.decode("utf-8", "replace"), err.decode("utf-8", "replace")

        dom, err = dump()
        if "precio 157.25" not in dom:
            dom, err = dump()
        self.assertIn("precio 157.25", dom, err[-400:])
        self.assertIn("P/L -12.50", dom)
        self.assertIn("ticket_not_open", dom)
        self.assertNotIn("location.reload", dom)
        self.assertIn("disabled", dom)


def _auth_env(env):
    out = dict(env)
    out["AI_FLOOR_ACCOUNT_2_ENABLED"] = "1"
    out["AI_FLOOR_DASHBOARD_PASSWORD"] = "fixture-password-ok"
    return out


def _headers():
    from ui.auth import REMEMBER_COOKIE, issue_remember_token
    token = issue_remember_token("fixture-password-ok", 1_700_000_000)
    return [(b"cookie", f"{REMEMBER_COOKIE}={token}".encode()), (b"x-floor-action", b"cerrar")]


class A3IntegrationTests(unittest.TestCase):
    """Cuenta 2 keeps one clock, and a cuenta2 query never paints cuenta 1."""

    def _restore(self, saved):
        import os
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

    def test_cuenta2_render_has_one_clock_and_skips_cuenta1_snapshot(self):
        import os
        import ui.liquid.snapshot as snapmod
        from ui.liquid.page import render

        keys = (
            "AI_FLOOR_ACCOUNT_2_ENABLED", "AI_FLOOR_PANEL_STATE",
            "AI_FLOOR_EXNESS_STATE_DB_PATH", "AI_FLOOR_EXNESS_STATE_DB_PATH_2",
        )
        saved = {key: os.environ.get(key) for key in keys}

        class St:
            def __init__(self, cuenta="cuenta1"):
                self.session_state = {}
                self.query_params = {} if cuenta == "cuenta1" else {"cuenta": cuenta}
                self.fragments = []
                self.drawn = []

            def markdown(self, body, **kwargs):
                self.drawn.append(body)

            def html(self, body, **kwargs):
                self.drawn.append(body)

            def fragment(self, **kwargs):
                self.fragments.append(kwargs.get("run_every"))

                def wrap(fn):
                    def inner():
                        fn()
                    return inner
                return wrap

        original = snapmod.latest

        def boom(_env):
            raise AssertionError("cuenta 2 must not read cuenta 1")

        try:
            os.environ["AI_FLOOR_ACCOUNT_2_ENABLED"] = "0"
            os.environ.pop("AI_FLOOR_PANEL_STATE", None)
            cuenta1 = St()
            render(cuenta1, "Inicio")
            self.assertEqual(cuenta1.fragments, ["20s"])

            os.environ["AI_FLOOR_ACCOUNT_2_ENABLED"] = "1"
            os.environ["AI_FLOOR_EXNESS_STATE_DB_PATH"] = "/tmp/a3-cuenta1.db"
            os.environ["AI_FLOOR_EXNESS_STATE_DB_PATH_2"] = "/tmp/a3-cuenta2.db"
            snapmod.latest = boom
            open_book = St("cuenta2")
            render(open_book, "Inicio")
            self.assertEqual(open_book.fragments, ["20s"])

            os.environ["AI_FLOOR_PANEL_STATE"] = "1"
            polling = St("cuenta2")
            render(polling, "Inicio")
            self.assertEqual(polling.fragments, [])

            os.environ.pop("AI_FLOOR_PANEL_STATE", None)
            os.environ.pop("AI_FLOOR_EXNESS_STATE_DB_PATH_2", None)
            closed = St("cuenta2")
            render(closed, "Inicio")
            self.assertEqual(closed.fragments, ["20s"])
            self.assertTrue(any('data-cuenta2="closed"' in piece for piece in closed.drawn))
        finally:
            snapmod.latest = original
            self._restore(saved)

    def test_cuenta2_bytes_query_does_not_return_cuenta1(self):
        import sqlite3
        from ui.liquid.chart_feed import _panel_env, _query_value, panel_answer
        self.assertEqual(_query_value(b"cuenta=Cuenta2", "cuenta"), "cuenta2")
        with tempfile.TemporaryDirectory() as folder:
            path = str(Path(folder) / "cuenta1.db")
            other = str(Path(folder) / "cuenta2.db")
            payload = json.dumps({
                "v": 1, "seq": 7, "at": "2026-12-12T00:00:00+00:00",
                "account": {"balance": "919191.91", "currency": "USC"},
            })
            con = sqlite3.connect(path)
            con.execute("CREATE TABLE flags (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
            con.execute("INSERT INTO flags(key, value) VALUES('panel_state', ?)", (payload,))
            con.commit()
            con.close()
            other_db = sqlite3.connect(other)
            other_db.execute("CREATE TABLE flags (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
            other_db.commit()
            other_db.close()
            env = _auth_env({"AI_FLOOR_EXNESS_STATE_DB_PATH": path, "AI_FLOOR_BROKER": "exness"})
            env["AI_FLOOR_ACCOUNT_2_ENABLED"] = "0"
            status, body, _extra = panel_answer(
                "GET", "/panel/snapshot.json", _headers(), env, now=1_700_000_000,
                query=b"cuenta=cuenta2")
            text = body.decode("utf-8")
            self.assertEqual(status, 404)
            self.assertEqual(json.loads(text)["error"], "cuenta2_sin_estado")
            self.assertNotIn("919191.91", text)
            self.assertIsNone(_panel_env(env, b"cuenta=CUENTA2"))
            env["AI_FLOOR_ACCOUNT_2_ENABLED"] = "1"
            env["AI_FLOOR_EXNESS_STATE_DB_PATH_2"] = other
            status, body, _extra = panel_answer(
                "GET", "/panel/snapshot.json", _headers(), env, now=1_700_000_000,
                query=b"cuenta=cuenta2")
            text = body.decode("utf-8")
            self.assertEqual(status, 200)
            self.assertNotIn("919191.91", text)

    def test_disabled_cuenta2_chart_is_404(self):
        import sqlite3
        from ui.liquid.chart_feed import answer
        with tempfile.TemporaryDirectory() as folder:
            path = str(Path(folder) / "cuenta1.db")
            con = sqlite3.connect(path)
            con.execute("CREATE TABLE flags (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
            feed = json.dumps({"symbols": {"USDJPY": {
                "candles": [{"time": 1, "open": 1, "high": 2, "low": 1, "close": 2}],
                "bid": "157.777", "ask": "157.779", "last_update": "2026-12-16T07:00:00+00:00",
                "stale": False}}})
            con.execute("INSERT INTO flags(key, value) VALUES('chart_feed', ?)", (feed,))
            con.commit()
            con.close()
            env = _auth_env({"AI_FLOOR_EXNESS_STATE_DB_PATH": path, "AI_FLOOR_BROKER": "exness"})
            env["AI_FLOOR_ACCOUNT_2_ENABLED"] = "0"
            status, body = answer(
                "GET", "/chart/USDJPY.json", _headers(), env, now=1_700_000_000, query="cuenta=cuenta2")
            text = body.decode("utf-8")
            self.assertEqual(status, 404)
            self.assertIn("cuenta2_sin_estado", text)
            self.assertNotIn("157.777", text)
            status, body = answer(
                "GET", "/chart/USDJPY.json", _headers(), env, now=1_700_000_000, query=b"cuenta=cuenta2")
            self.assertEqual(status, 404)
            self.assertNotIn("157.777", body.decode("utf-8"))
            own = answer("GET", "/chart/USDJPY.json", _headers(), env, now=1_700_000_000, query="")
            self.assertEqual(own[0], 200)
            self.assertIn("157.777", own[1].decode("utf-8"))

    def test_chart_url_uses_cuenta_and_clears_a_missing_position(self):
        import shutil
        import subprocess
        source = Path("ui/static/liquid/chart.js").read_text(encoding="utf-8")
        fetch = source.split("function tick()", 1)[1].split("function quoteFromSnapshot", 1)[0]
        self.assertIn("aifCuentaQuery()", fetch)
        self.assertIn('fetch("/chart/"', fetch)
        self.assertIn("aifChartCuentaSuffix(cuenta)", fetch)
        node = shutil.which("node") or "/exec-daemon/node"
        script = r"""
const { aifChartUrl, aifQuoteFromSnapshot } = require("./ui/static/liquid/chart.js");
const { aifCuentaQuery } = require("./ui/static/liquid/live.js");
global.window = { location: { search: "?tab=Posiciones&cuenta=cuenta2" } };
const url = aifChartUrl("USDJPY", "M5", aifCuentaQuery());
if (url !== "/chart/USDJPY.json?timeframe=M5&cuenta=cuenta2") process.exit(2);
global.window = { location: { search: "" } };
if (aifChartUrl("EURUSD", "H1", aifCuentaQuery()) !== "/chart/EURUSD.json?timeframe=H1") process.exit(3);
const chart = {
  bid: "157.777",
  position: { entry: "157.100", stop: "156.800", target: "158.000", side: "LONG", floating: "12" }
};
const empty = aifQuoteFromSnapshot(chart, {
  positions: [],
  quotes: { USDJPY: { bid: "157.200", ask: "157.210" } },
  at: "t",
  state: {}
}, "USDJPY", "");
if (empty.position !== null) process.exit(4);
if (empty.bid !== "157.200") process.exit(5);
if (String(JSON.stringify(empty)).indexOf("157.100") >= 0) process.exit(6);
const held = aifQuoteFromSnapshot(chart, {
  positions: [{ symbol: "USDJPY", ticket: "9", entry: "157.500", sl: "157.000", tp: "159.000",
    side: "SHORT", floating: "-4" }]
}, "USDJPY", "9");
if (!held.position || held.position.entry !== "157.500" || held.position.stop !== "157.000") process.exit(7);
if (held.position.target !== "159.000") process.exit(8);
"""
        result = subprocess.run([node, "-e", script], cwd=Path(".").resolve(), capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr or result.stdout)


if __name__ == "__main__":
    unittest.main()
