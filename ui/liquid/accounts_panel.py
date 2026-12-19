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


def cuenta2_read_env(base):
    """Env that can read only cuenta 2. None when that file is not configured (fail closed)."""
    from execution.account_env import account2_state_path
    path = account2_state_path(base)
    if not path:
        return None
    env = {key: value for key, value in dict(base).items() if key != "AI_FLOOR_DB_PATH"}
    env["AI_FLOOR_EXNESS_STATE_DB_PATH"] = path
    return env


def _pct(base, equity):
    from decimal import Decimal
    try:
        start = Decimal(str(base))
        now = Decimal(str(equity))
    except Exception:  # noqa: BLE001
        return None
    if start <= 0:
        return None
    return (now - start) / start * Decimal(100)


def comparison_columns(left, right):
    """Two columns, percent versus each base, and both equity curves."""
    def column(name, row):
        row = row or {}
        pct = _pct(row.get("base"), row.get("equity"))
        shown = "sin datos" if pct is None else f"{pct:.2f}%"
        return (
            f'<article data-column="{name}"><h2>{_e(row.get("title") or name)}</h2>'
            f'<p data-base>{_e(row.get("base"))}</p>'
            f'<p data-equity>{_e(row.get("equity"))}</p>'
            f'<p data-pnl-pct>{shown}</p></article>')

    def line(name, values):
        nums = []
        for item in values or ():
            raw = item.get("equity") if isinstance(item, dict) else item
            try:
                nums.append(float(raw))
            except (TypeError, ValueError):
                continue
        if len(nums) < 2:
            return ""
        low, high = min(nums), max(nums)
        span = high - low or 1
        points = []
        last = len(nums) - 1
        for index, value in enumerate(nums):
            x = 20 + (560 * index / last)
            y = 160 - ((value - low) / span) * 120
            points.append(f"{x:.1f},{y:.1f}")
        return f'<polyline data-curve="{name}" fill="none" stroke="currentColor" points="{" ".join(points)}"/>'

    curves = line("cuenta1", (left or {}).get("curve")) + line("cuenta2", (right or {}).get("curve"))
    return (
        '<div class="compare" data-compare="columns">'
        + column("cuenta1", left) + column("cuenta2", right)
        + f'<svg data-curves="2" viewBox="0 0 600 180">{curves}</svg></div>')


def comparison_block(closes):
    """Cuántos cierres manuales, su P/L, y el P/L que habría dado el cierre del programa."""
    summary = summarize_manual(closes)
    program = "sin precio" if summary["program_pnl"] is None else summary["program_pnl"]
    manual = "sin datos" if summary["manual_pnl"] is None else summary["manual_pnl"]
    return (
        '<article class="card" data-compare="manual">'
        f'<h2>Cierres manuales</h2><p data-manual-count>{summary["count"]}</p>'
        f'<p data-manual-pnl>P/L manual {_e(manual)}</p>'
        f'<p data-program-pnl>P/L del programa {_e(program)}</p>'
        '<p class="hint">El P/L del programa es la salida prevista (SL, TP o precio de esa salida). '
        'No es una copia del P/L manual.</p></article>')


def closed_cuenta2_panel():
    """Fail closed: no path, no cuenta 1 book, no close buttons."""
    return '<p data-cuenta2="closed">Cuenta 2 sin estado</p>'


def account_scope(cuenta, env):
    """Visible strategy line for the account on screen. Flags stay exact ``1``."""
    env = env or {}
    if cuenta == "cuenta2":
        bits = ["Cuenta 2", "USDJPY London", "GBPUSD Fix"]
        if env.get("AI_FLOOR_ACCOUNT_2_SWING") == "1":
            bits.append("CADJPY D1 Swing")
        note = " · ".join(bits)
        extra = '<p class="acct-scope" data-account-scope="cuenta2">' + _e(note) + "</p>"
        extra += '<p class="acct-mode" data-modo="manual">MODO Manual</p>'
        if env.get("AI_FLOOR_ACCOUNT_2_PORTFOLIO") == "1":
            extra += ('<p class="acct-caps" data-portfolio-caps="1">'
                      "Topes de cartera: 2% total · 1,5% JPY</p>")
        return extra
    if cuenta == "comparar":
        return '<p class="acct-scope" data-account-scope="comparar">Comparar Cuenta 1 y Cuenta 2</p>'
    return ('<p class="acct-scope" data-account-scope="cuenta1">'
            "Cuenta 1 · USDJPY London · GBPUSD Fix</p>")


def selector_bar(current):
    def button(key, label):
        mark = ' aria-current="true"' if key == current else ""
        return f'<button type="button" data-cuenta="{key}"{mark}>{label}</button>'
    return (
        '<div class="acct" data-account-selector="1" role="group" aria-label="Cuenta">'
        + button("cuenta1", "Cuenta 1")
        + button("cuenta2", "Cuenta 2")
        + button("comparar", "Comparar")
        + "</div>")


def render_enabled(st, section):
    """Same shell as today, with the selector and the cuenta 2 extras. Flag is already on."""
    import os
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
    closed = False
    if cuenta == "cuenta2":
        env = cuenta2_read_env(os.environ)
        if env is None:
            closed = True
        else:
            snapshot = {}
    elif cuenta == "comparar":
        env = os.environ
        snapshot = None
    view = None if closed else load(
        env=env, live_reader=None if cuenta != "cuenta1" else panel_marks, snapshot=snapshot)
    extra = ""
    if closed:
        extra = closed_cuenta2_panel()
    elif cuenta == "cuenta2" and view is not None:
        extra += account_scope(cuenta, os.environ)
        extra += close_controls((view.get("positions") or {}).get("rows"), list_closes(os.environ))
    elif cuenta == "cuenta1" and view is not None:
        extra += account_scope(cuenta, os.environ)
        from execution.manual_close import cuenta1_manual_close_enabled
        if cuenta1_manual_close_enabled(os.environ):
            extra += close_controls(
                (view.get("positions") or {}).get("rows"), list_closes(os.environ, cuenta="cuenta1"))
        if tab == "Historial":
            extra += history_table(_history_rows(view))
    if cuenta == "comparar":
        extra += account_scope(cuenta, os.environ)
        other = cuenta2_read_env(os.environ)
        right = load(env=other, live_reader=None, snapshot={}) if other is not None else None
        extra += comparison_html(view, right)
        extra += comparison_block(list_closes(os.environ) if other is not None else [])
    if closed:
        from ui.liquid.render import _css, _script
        body = (
            '<div class="lg" data-now="0" data-page="0">'
            f'<style>{_css()}</style>'
            '<div class="main">'
            f'<div class="acct-wrap">{selector_bar("cuenta2")}</div>'
            f'{extra}'
            '</div>'
            f'<script>{_script()}</script></div>'
        )
    else:
        body = fragment(
            view, section=tab, chart_symbol=symbol, chart_tf=timeframe,
            account_bar=selector_bar(cuenta), account_extra=extra)
    _draw(st, body)

    def _tick():
        # Closed cuenta 2 has no book. Refreshing here would read the process env (cuenta 1).
        if closed:
            return
        _draw(st, live_island(load(env=env, live_reader=None if cuenta != "cuenta1" else panel_marks,
                                   snapshot=snapshot)))

    # One numbers loop. The 20 s island stays off while the shared snapshot polls.
    from ui.liquid.page import start_numbers_loop
    start_numbers_loop(st, _tick)


def comparison_html(left_view, right_view):
    """Two columns from two ``load()`` views: each base, the percent, and both curves."""
    return comparison_columns(_column_from_view("Cuenta 1", left_view), _column_from_view("Cuenta 2", right_view))


def _column_from_view(title, view):
    if not isinstance(view, dict):
        return {"title": title, "base": None, "equity": None, "curve": []}
    brakes = view.get("brakes") if isinstance(view.get("brakes"), dict) else {}
    curve = view.get("curve") if isinstance(view.get("curve"), dict) else {}
    points = []
    for item in curve.get("points") or ():
        if isinstance(item, dict):
            points.append(item.get("equity"))
        else:
            points.append(item)
    return {
        "title": title,
        "base": brakes.get("brake_start"),
        "equity": brakes.get("equity_amount"),
        "curve": points,
    }


def _history_rows(view):
    rows = []
    for row in (view.get("history") or {}).get("rows") or []:
        rows.append({"symbol": row.get("symbol"), "side": row.get("side"), "pnl": row.get("pnl"),
                     "exit_reason": row.get("motivo") or row.get("reason")})
    return rows
