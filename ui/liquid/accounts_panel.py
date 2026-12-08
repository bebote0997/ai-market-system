"""Cuenta 2 chrome. Built only when the flag is on. Cuenta 1's fragment is unchanged."""
from html import escape

from execution.manual_close import button_view, motivo_code, summarize_manual


def _e(value):
    return escape("" if value is None else str(value), quote=True)


def account_cards(kpis, *, modo=False):
    """The five cuenta 1 cards, plus MODO Manual when this is cuenta 2."""
    order = (
        ("balance", "Balance"),
        ("equity", "Equity"),
        ("today", "P/L de hoy"),
        ("cycle", "Día del ciclo"),
        ("trades", "Operaciones"),
    )
    cards = []
    for key, label in order:
        item = (kpis or {}).get(key) or {}
        cards.append(
            f'<article class="card kpi"><div class="label">{label}</div>'
            f'<div class="value">{_e(item.get("main") or item.get("text") or "sin datos")}</div></article>')
    if modo:
        cards.append('<article class="card kpi"><div class="label">MODO</div><div class="value">Manual</div></article>')
    return f'<div class="kpis">{"".join(cards)}</div>'


def close_controls(rows, closes):
    """One control per open position. In flight the button is disabled. Then price and P/L, or the error."""
    parts = []
    for row in rows or ():
        ticket = str(row.get("ticket") or "")
        view = button_view(closes, ticket)
        if view["state"] == "closed":
            parts.append(
                f'<p class="hint" data-close="{_e(ticket)}">Cerrado · precio {_e(view.get("price"))} · '
                f'P/L {_e(view.get("pnl"))}</p>')
            continue
        disabled = " disabled" if view["disabled"] else ""
        error = ""
        if view["state"] == "rejected":
            error = f'<p class="hint" data-close-error="{_e(ticket)}">{_e(view.get("error"))}</p>'
        parts.append(
            f'<p data-ticket="{_e(ticket)}"><button type="button" class="close-now"{disabled}>'
            f'{_e(view["label"])}</button></p>{error}')
    return "".join(parts)


def history_table(rows):
    """Historial de la cuenta 2 con la columna Motivo (sl, tp, time o manual)."""
    body = []
    for row in rows or ():
        code = motivo_code(row.get("exit_reason") or row.get("reason"))
        body.append(
            f'<tr><td>{_e(row.get("symbol"))}</td><td>{_e(row.get("side"))}</td>'
            f'<td class="num">{_e(row.get("pnl"))}</td><td data-motivo="{_e(code)}">{_e(code or "sin datos")}</td></tr>')
    head = "<tr><th>Par</th><th>Lado</th><th>Resultado</th><th>Motivo</th></tr>"
    return f'<table data-history="cuenta2"><thead>{head}</thead><tbody>{"".join(body)}</tbody></table>'


def comparison_block(closes):
    """Cuántos cierres manuales, su P/L, y el P/L que habría dado el cierre del programa."""
    summary = summarize_manual(closes)
    program = "sin precio" if summary["program_pnl"] is None else summary["program_pnl"]
    manual = "sin datos" if summary["manual_pnl"] is None else summary["manual_pnl"]
    return (
        '<article class="card" data-compare="manual">'
        f'<h2>Cierres manuales</h2><p data-manual-count>{summary["count"]}</p>'
        f'<p data-manual-pnl>P/L manual {_e(manual)}</p>'
        f'<p data-program-pnl>P/L del programa {_e(program)}</p></article>')


def selector_bar(current):
    def button(key, label):
        mark = ' aria-current="true"' if key == current else ""
        return f'<button type="button"{mark}>{label}</button>'
    return (
        '<div class="acct" data-account-selector="1">'
        + button("cuenta1", "Cuenta 1")
        + button("cuenta2", "Cuenta 2")
        + button("comparar", "Comparar")
        + "</div>")


def render_enabled(st, section):
    """Same shell as today, with the selector and the cuenta 2 extras. Flag is already on."""
    import os
    from execution.account_env import account2_state_path
    from execution.manual_close import list_closes
    from ui.liquid.page import _CHROME, _choice, _draw, load
    from ui.liquid.render import fragment, live_island
    from execution.chart_cache import TIMEFRAMES, chart_symbols
    from ui.liquid.live import panel_marks

    st.markdown(_CHROME, unsafe_allow_html=True)
    symbols = chart_symbols()
    tab = _choice(st, "tab", section if section else "Inicio", ("Inicio", "Posiciones", "Historial", "Riesgo", "Sistema"))
    symbol = _choice(st, "chart", symbols[0] if symbols else "", symbols)
    timeframe = _choice(st, "tf", "M5", TIMEFRAMES)
    cuenta = _choice(st, "cuenta", "cuenta1", ("cuenta1", "cuenta2", "comparar"))
    env = os.environ
    snapshot = None
    if cuenta in ("cuenta2", "comparar"):
        path = account2_state_path(env)
        env = {key: value for key, value in os.environ.items() if key != "AI_FLOOR_DB_PATH"}
        if path:
            env["AI_FLOOR_EXNESS_STATE_DB_PATH"] = path
        # The cycle snapshot is cuenta 1. Cuenta 2 must not paint those tickets.
        snapshot = {}
    view = load(env=env, live_reader=None if cuenta != "cuenta1" else panel_marks, snapshot=snapshot)
    body = fragment(view, section=tab, chart_symbol=symbol, chart_tf=timeframe)
    extra = selector_bar(cuenta)
    if cuenta == "cuenta2":
        extra += account_cards(view.get("kpis"), modo=True)
        extra += close_controls((view.get("positions") or {}).get("rows"), list_closes(os.environ))
        if tab == "Historial":
            extra += history_table(_history_rows(view))
    if cuenta == "comparar":
        extra += comparison_block(list_closes(os.environ))
        extra += account_cards(view.get("kpis"), modo=False)
    script_at = body.find("<script>")
    if script_at >= 0:
        body = body[:script_at] + extra + body[script_at:]
    else:
        body += extra
    _draw(st, body)

    def _tick():
        _draw(st, live_island(load(env=env, live_reader=None if cuenta != "cuenta1" else panel_marks,
                                   snapshot=snapshot)))

    paint = getattr(st, "fragment", None)
    if callable(paint):
        paint(run_every="20s")(_tick)()
    else:
        _tick()


def _history_rows(view):
    rows = []
    for row in (view.get("history") or {}).get("rows") or []:
        rows.append({"symbol": row.get("symbol"), "side": row.get("side"), "pnl": row.get("pnl"),
                     "exit_reason": row.get("motivo") or row.get("reason")})
    return rows
