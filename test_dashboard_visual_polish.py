"""Dashboard formatting, contrast CSS, date defaults, and Account 1 / Account 2 chrome."""
from datetime import datetime, timezone
from pathlib import Path
import json
import sqlite3
import tempfile
import unittest

from ui.liquid.accounts_panel import account_scope, selector_bar
from ui.liquid.model import MISSING, apply_panel_state, build_dashboard, panel_payload
from ui.liquid.preview import example_view
from ui.liquid.render import _kpi, fragment

ROOT = Path(__file__).resolve().parent
CSS = (ROOT / "ui/static/liquid/glass.css").read_text(encoding="utf-8")
LIVE = (ROOT / "ui/static/liquid/live.js").read_text(encoding="utf-8")
NOW = datetime(2026, 12, 19, 18, 0, tzinfo=timezone.utc)
ENV = {"AI_FLOOR_BROKER": "exness", "AI_FLOOR_EXNESS_STATE_DB_PATH": "/nonexistent/exness.db"}


def _view(**kwargs):
    base = dict(env=ENV, now=NOW, flags={}, book=None, health=None, errors=None, curve=None)
    base.update(kwargs)
    return build_dashboard(**base)


class KpiFormatTests(unittest.TestCase):
    def test_kpi_cards_show_usd_once(self):
        html = fragment(example_view(), section="Inicio")
        start = html.find('data-kpi="balance"')
        card = html[start:html.find("</article>", start)]
        self.assertEqual(card.count("USD"), 1)
        self.assertIn("USC", card)
        self.assertNotIn("USC ·", card)
        equity = html[html.find('data-kpi="equity"'):html.find("</article>", html.find('data-kpi="equity"'))]
        self.assertEqual(equity.count("USD"), 1)

    def test_live_refresh_keeps_usd_on_the_minor_line(self):
        self.assertIn('text.indexOf(" · ")', LIVE)
        self.assertIn('line.className = "minor"', LIVE)
        self.assertNotIn("node.textContent = text", LIVE.split("function writeTone", 1)[1].split("function safeTicket", 1)[0])

    def test_kpi_helper_drops_a_repeated_usd_minor(self):
        html = _kpi("Balance", {"text": "100.00 USC · 1.00 USD", "main": "100.00 USC · 1.00 USD",
                                "minor": "1.00 USD", "sub": "Saldo", "tone": ""}, "balance")
        self.assertEqual(html.count("USD"), 1)


class TotalPnlFallbackTests(unittest.TestCase):
    def test_total_pnl_uses_equity_minus_brake_start_when_cycle_figure_was_missing(self):
        flags = {
            "exness_brake_start": "30000",
            "exness_last_equity": "30120.50",
            "exness_last_balance": "30120.50",
            "exness_last_currency": "USC",
            "exness_last_read_at": NOW.isoformat(),
        }
        view = _view(flags=flags, snapshot={"account_state": {"balance": "30120.50", "equity": "30120.50", "currency": "USC"}})
        self.assertNotEqual(view["kpis"]["total"]["text"], MISSING)
        self.assertIn("120.50", view["kpis"]["total"]["text"])
        html = fragment(view, section="Historial")
        self.assertNotIn("sin datos", html[html.find('data-kpi="total"'):html.find("</article>", html.find('data-kpi="total"'))])

    def test_panel_snapshot_without_cycle_pl_falls_back_to_equity_minus_start(self):
        view = example_view()
        view["kpis"]["total"] = {"text": MISSING, "main": MISSING, "minor": "", "sub": MISSING, "tone": ""}
        snap = {
            "v": 1, "seq": 1, "at": NOW.isoformat(),
            "account": {"currency": "USC", "balance": "30644.6", "equity_live": "30644.6",
                        "brake_start": "30086", "cycle_pl": None},
            "positions": [],
        }
        painted = apply_panel_state(view, json.dumps(snap), NOW, env={"AI_FLOOR_PANEL_STATE": "1"})
        self.assertNotEqual(painted["kpis"]["total"]["text"], MISSING)
        self.assertIn("558.60", painted["kpis"]["total"]["text"].replace(",", ""))

    def test_deals_fill_total_when_start_is_absent_but_closed_deals_exist(self):
        flags = {
            "exness_launch_start": "2026-12-01T22:00:00+00:00",
            "exness_closed_deals": json.dumps([
                {"type": "close", "position_id": "1", "instrument": "USDJPY", "direction": "buy",
                 "volume": "0.01", "price": "159.1", "profit": {"amount": "25.00", "currency": "USC"},
                 "create_time": "2026-12-10T16:00:00+00:00"},
            ]),
            "exness_live_marks": json.dumps({"at": NOW.isoformat(), "positions": []}),
        }
        view = _view(flags=flags, snapshot={
            "as_of": NOW.isoformat(),
            "account_state": {"balance": "30025", "equity": "30025", "currency": "USC"},
            "positions": [],
        })
        self.assertNotEqual(view["kpis"]["total"]["text"], MISSING)
        self.assertIn("25.00", view["kpis"]["total"]["text"])

    def _flags_db(self, flags):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name) / "state.db"
        con = sqlite3.connect(path)
        con.execute("CREATE TABLE flags (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        con.executemany("INSERT INTO flags(key, value) VALUES(?, ?)", list(flags.items()))
        con.commit()
        con.close()
        return str(path)

    def test_live_refresh_keeps_sin_datos_when_deals_reading_is_incomplete(self):
        snap = {
            "v": 1, "seq": 3, "at": NOW.isoformat(),
            "account": {"currency": "USC", "balance": "30644.6", "equity_live": "30644.6",
                        "brake_start": "30086", "cycle_pl": None},
            "positions": [],
        }
        path = self._flags_db({
            "exness_closed_deals_incomplete": "1",
            "exness_closed_deals": json.dumps([
                {"type": "close", "position_id": "1", "profit": {"amount": "-10"},
                 "create_time": "2026-12-10T16:00:00+00:00"},
            ]),
            "exness_brake_start": "30086",
            "panel_state": json.dumps(snap),
        })
        env = {
            "AI_FLOOR_BROKER": "exness",
            "AI_FLOOR_PANEL_STATE": "1",
            "AI_FLOOR_CYCLE_PNL_FROM_DEALS": "1",
            "AI_FLOOR_EXNESS_STATE_DB_PATH": path,
        }
        view = example_view()
        view["kpis"]["total"] = {"text": MISSING, "main": MISSING, "minor": "", "sub": MISSING, "tone": ""}
        painted = apply_panel_state(view, json.dumps(snap), NOW, env=env)
        self.assertEqual(painted["kpis"]["total"]["text"], MISSING)
        self.assertNotIn("558.60", painted["kpis"]["total"]["text"])
        payload = panel_payload(snap, NOW, env=env)
        self.assertNotIn("total", payload.get("display") or {})
        self.assertNotIn("558.60", json.dumps(payload.get("display") or {}))
        from ui.liquid.chart_feed import panel_answer
        status, body, _extra = panel_answer(
            "GET", "/panel/snapshot.json", [], env, now=NOW.timestamp())
        self.assertEqual(status, 200)
        shown = json.loads(body.decode("utf-8"))
        self.assertNotIn("total", shown.get("display") or {})
        self.assertNotIn("558.60", json.dumps(shown.get("display") or {}))

    def test_live_fallback_subtracts_cycle_transfers(self):
        path = self._flags_db({
            "exness_brake_start": "30000",
            "exness_brake_transfers": "100",
        })
        env = {
            "AI_FLOOR_BROKER": "exness",
            "AI_FLOOR_PANEL_STATE": "1",
            "AI_FLOOR_EXNESS_STATE_DB_PATH": path,
        }
        view = example_view()
        view["kpis"]["total"] = {"text": MISSING, "main": MISSING, "minor": "", "sub": MISSING, "tone": ""}
        snap = {
            "v": 1, "seq": 4, "at": NOW.isoformat(),
            "account": {"currency": "USC", "balance": "30220.50", "equity_live": "30220.50",
                        "brake_start": "30000", "cycle_pl": None},
            "positions": [],
        }
        painted = apply_panel_state(view, json.dumps(snap), NOW, env=env)
        self.assertIn("120.50", painted["kpis"]["total"]["text"])
        self.assertNotIn("220.50", painted["kpis"]["total"]["text"])
        payload = panel_payload(snap, NOW, env=env)
        self.assertIn("120.50", payload["display"]["total"])
        self.assertNotIn("220.50", payload["display"]["total"])


class DateDefaultTests(unittest.TestCase):
    def test_history_dates_default_to_cycle_start_and_today_ny(self):
        flags = {"exness_launch_start": "2026-12-01T22:00:00+00:00"}
        view = _view(flags=flags)
        self.assertEqual(view["history_from"], "2026-12-01")
        self.assertEqual(view["history_to"], "2026-12-19")
        html = fragment(view, section="Historial")
        self.assertIn('data-from aria-label="Desde" value="2026-12-01"', html)
        self.assertIn('data-to aria-label="Hasta" value="2026-12-19"', html)

    def test_history_dates_fall_back_to_month_start(self):
        view = _view()
        html = fragment(view, section="Historial")
        self.assertIn('value="2026-12-01"', html)
        self.assertIn('value="2026-12-19"', html)
        self.assertNotIn('data-from aria-label="Desde">', html)


class ContrastCssTests(unittest.TestCase):
    def test_dark_and_light_rules_keep_buttons_kpis_tabs_and_dates_legible(self):
        self.assertIn('.lg[data-theme="dark"] .filters button', CSS)
        self.assertIn("background:#1b2d46;color:#f4f7fb", CSS)
        self.assertIn('.lg[data-theme="dark"] .kpi .value', CSS)
        self.assertIn("color:#f8fbff", CSS)
        self.assertIn('.lg[data-theme="dark"] .tabs button[aria-current="page"]{color:#93c5fd}', CSS)
        self.assertIn("background:#ffffff;color:#14324a", CSS)
        self.assertIn('.lg .tabs button[aria-current="page"]{color:#1d4ed8}', CSS)
        self.assertIn('input[type="date"]', CSS)
        self.assertIn("prefers-color-scheme:dark", CSS)
        self.assertIn("safe-area-inset-bottom", CSS)
        self.assertIn("padding-bottom:calc(128px + env(safe-area-inset-bottom))", CSS)

    def test_headings_use_sans_serif_not_the_streamlit_serif_stack(self):
        self.assertIn("font-family:Inter", CSS)
        self.assertNotIn("Didot", CSS)
        self.assertNotIn("Georgia,serif", CSS)
        chrome = (ROOT / "ui/liquid/page.py").read_text(encoding="utf-8")
        self.assertIn("font-family: Inter", chrome)


class AccountSelectorTests(unittest.TestCase):
    def test_selector_and_account_scopes_render_without_duplicate_kpis(self):
        bar = selector_bar("cuenta2")
        self.assertIn('data-account-selector="1"', bar)
        self.assertIn("Cuenta 1", bar)
        self.assertIn("Cuenta 2", bar)
        self.assertIn('aria-current="true"', bar)
        one = account_scope("cuenta1", {})
        self.assertIn("USDJPY London", one)
        self.assertIn("GBPUSD Fix", one)
        self.assertNotIn("CADJPY", one)
        two = account_scope("cuenta2", {"AI_FLOOR_ACCOUNT_2_SWING": "1", "AI_FLOOR_ACCOUNT_2_PORTFOLIO": "1"})
        self.assertIn("CADJPY D1 Swing", two)
        self.assertIn("2% total", two)
        self.assertIn("1,5% JPY", two)
        self.assertIn("MODO Manual", two)
        html = fragment(example_view(), section="Inicio", account_bar=bar, account_extra=two)
        # Inicio paints balance on the mobile shell, the desktop shell, and the hidden Historial panel.
        self.assertEqual(html.count('data-kpi="balance"'), 3)
        self.assertNotIn("MODO</div>", html)
        self.assertIn("CADJPY D1 Swing", html)
        self.assertLess(html.find("data-account-selector"), html.find('data-panel="Inicio"'))


class PositionsAndStatsLayoutTests(unittest.TestCase):
    def test_floating_pnl_puts_usd_on_the_subline(self):
        view = example_view()
        view["positions"]["floating"] = "0.00 USC · 0.00 USD"
        view["positions"]["floating_tone"] = "flat"
        html = fragment(view, section="Posiciones")
        start = html.find('data-kpi="positions-floating"')
        card = html[start:html.find("</article>", start)]
        self.assertIn("0.00", card)
        self.assertIn('class="unit">USC</span>', card)
        self.assertIn('class="minor">0.00 USD</div>', card)
        self.assertEqual(card.count("USD"), 1)
        self.assertNotIn("USC ·", card)

    def test_key_stats_keep_n_and_sample_on_one_compact_line(self):
        html = fragment(example_view(), section="Historial")
        self.assertIn('class="stat stat-n"', html)
        self.assertIn("muestra pequeña", html)
        self.assertIn("sample-inline", html)
        self.assertNotIn('<p class="hint sample">', html)
        self.assertIn(".cycle-stats .stat-n", CSS)
        self.assertIn("white-space:nowrap", CSS)
