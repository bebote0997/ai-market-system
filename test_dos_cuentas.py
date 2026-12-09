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
            self.assertIs(_chart_env(off, "cuenta=cuenta2"), off)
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


def _auth_env(env):
    out = dict(env)
    out["AI_FLOOR_ACCOUNT_2_ENABLED"] = "1"
    out["AI_FLOOR_DASHBOARD_PASSWORD"] = "fixture-password-ok"
    return out


def _headers():
    from ui.auth import REMEMBER_COOKIE, issue_remember_token
    token = issue_remember_token("fixture-password-ok", 1_700_000_000)
    return [(b"cookie", f"{REMEMBER_COOKIE}={token}".encode()), (b"x-floor-action", b"cerrar")]


if __name__ == "__main__":
    unittest.main()
