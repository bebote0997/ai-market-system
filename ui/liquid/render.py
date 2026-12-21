"""Pantallas Liquid Glass estáticas. Sin movimiento. Navegación, tema, filtros y CSV quedan en el navegador."""
import base64
import hashlib
import json
from decimal import Decimal, InvalidOperation
from functools import lru_cache
from html import escape

from ui.i18n_es import STATUS as _STATUS

_DIVERGED = _STATUS["STALE"]
from pathlib import Path

from execution.chart_cache import DEFAULT_TIMEFRAME, TIMEFRAMES, chart_symbols
from ui.liquid.model import MISSING, format_price

_ROOT = Path(__file__).resolve().parents[1] / "static" / "liquid"
SECTIONS = ("Inicio", "Posiciones", "Historial", "Riesgo", "Sistema")
RANGES = (("30", "30 Días"), ("90", "90 Días"), ("365", "1 Año"), ("all", "Todo"), ("custom", "Personalizado"))



def asset_src(name):
    """URL of a vendored script, with a content hash so a cached copy cannot outlive a change."""
    digest = hashlib.sha256((_ROOT / name).read_bytes()).hexdigest()[:12]
    return f"/liquid-assets/{name}?v={digest}"


def _css():
    """Panel CSS plus self-hosted Inter (SIL OFL). No CDN request."""
    css = (_ROOT / "glass.css").read_text(encoding="utf-8")
    faces = []
    for weight, name in (("400", "inter-latin-400.woff2"), ("600", "inter-latin-600.woff2")):
        path = _ROOT / "fonts" / name
        if not path.is_file():
            continue
        payload = base64.b64encode(path.read_bytes()).decode("ascii")
        faces.append(
            "@font-face{font-family:Inter;font-style:normal;font-weight:" + weight + ";"
            "font-display:swap;src:url(data:font/woff2;base64," + payload + ") format(\"woff2\")}"
        )
    return "".join(faces) + css


@lru_cache(maxsize=4)
def _png(name):
    try:
        raw = (_ROOT / name).read_bytes()
    except OSError:
        return ""
    return "data:image/png;base64," + base64.b64encode(raw).decode("ascii")


def _mark(kind):
    """Logo 1: blanco sobre azul marino u oscuro; transparente sobre fondo claro."""
    blanco, claro = _png("logo_1_blanco.png"), _png("logo_1_transparente.png")
    if not blanco:
        return "<b>Jt Trading Floor</b>"
    if kind == "navy":
        return f'<img class="mark" src="{blanco}" alt="Jt Trading Floor">'
    src = claro or blanco
    return (f'<img class="mark on-light" src="{src}" alt="Jt Trading Floor">'
            f'<img class="mark on-dark" src="{blanco}" alt="Jt Trading Floor">')


def _script():
    return (_ROOT / "panel.js").read_text(encoding="utf-8")


def _e(value):
    return escape(MISSING if value is None else str(value), quote=True)


_JPY_QUANTUM = Decimal("0.001")
_FX_QUANTUM = Decimal("0.00001")


def _history_price(value, symbol):
    """Entrada y salida del Historial. Solo el texto que se pinta.

    Tres decimales si el símbolo contiene ``JPY`` (USDJPY, EURJPY, …) y cinco
    en el resto. Medio hacia arriba. El número guardado no se toca. Si no es
    un precio (``sin datos``, un motivo, un lote), se deja igual.
    """
    if value is None:
        return MISSING
    text = str(value).strip()
    if text == MISSING:
        return MISSING
    try:
        amount = Decimal(text)
    except (InvalidOperation, ValueError):
        return str(value)
    if not amount.is_finite():
        return str(value)
    return format_price(amount, symbol)


def _bar(item):
    if not item or item.get("bar") is None:
        return ""
    width = max(0.0, min(100.0, float(item["bar"])))
    return f'<div class="bar" aria-hidden="true"><i style="width:{width:.1f}%"></i></div>'


def _chart_svg(points, *, ink, muted, chart, grad_id, base=None):
    """Standalone SVG. Axis type is large enough to stay at least 11 px when the image is narrow."""
    values = []
    for point in points:
        try:
            values.append(Decimal(point["equity"]))
        except (ArithmeticError, ValueError, KeyError):
            return ""
    if len(values) < 2:
        return ""
    base_value = None
    if base not in (None, ""):
        try:
            base_value = Decimal(str(base))
        except (ArithmeticError, ValueError):
            base_value = None
    low, high = min(values), max(values)
    if base_value is not None:
        low, high = min(low, base_value), max(high, base_value)
    span = high - low or Decimal(1)
    width, height, left, right, top, bottom = 640, 260, 132, 16, 28, 36
    plot_h = Decimal(height - top - bottom)
    step = Decimal(width - left - right) / Decimal(len(values) - 1)

    def y_of(value):
        return Decimal(top) + (high - value) / span * plot_h

    coords, xs, ys = [], [], []
    for index, value in enumerate(values):
        x = Decimal(left) + step * Decimal(index)
        y = y_of(value)
        xs.append(x)
        ys.append(y)
        coords.append(f"{x:.1f},{y:.1f}")
    floor = height - bottom
    area = f"{left:.1f},{floor:.1f} " + " ".join(coords) + f" {xs[-1]:.1f},{floor:.1f}"
    grid = []
    for step_i in range(5):
        gy = Decimal(top) + plot_h * Decimal(step_i) / Decimal(4)
        grid.append(f'<line x1="{left}" y1="{gy:.1f}" x2="{width - right}" y2="{gy:.1f}" stroke="{muted}" stroke-opacity="0.18"/>')
    for step_i in range(4):
        gx = Decimal(left) + Decimal(width - left - right) * Decimal(step_i) / Decimal(3)
        grid.append(f'<line x1="{gx:.1f}" y1="{top}" x2="{gx:.1f}" y2="{floor}" stroke="{muted}" stroke-opacity="0.12"/>')
    underwater = ""
    base_line = ""
    if base_value is not None:
        base_y = y_of(base_value)
        underwater = _underwater(xs, ys, values, base_value, base_y)
        base_line = (f'<line x1="{left}" y1="{base_y:.1f}" x2="{width - right}" y2="{base_y:.1f}" '
                     f'stroke="#64748b" stroke-dasharray="5 4" stroke-width="1.5"/>'
                     f'<text font-family="Inter, Segoe UI, sans-serif" font-size="20" fill="{muted}" '
                     f'x="{width - right}" y="{base_y - 6:.1f}" text-anchor="end">Base</text>')
    y_hi = _e(f"{high:,.2f}")
    y_lo = _e(f"{low:,.2f}")
    x0, x1 = _e(points[0].get("axis") or ""), _e(points[-1].get("axis") or "")
    label = _e(points[-1].get("text") or points[-1].get("y") or "")
    font = "Inter, Segoe UI, sans-serif"
    tip = _e(points[-1].get("text") or y_hi)
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
        f'viewBox="0 0 {width} {height}" role="img" aria-label="Curva de equity">'
        f'<title>{tip}</title>'
        f'<defs><linearGradient id="{grad_id}" x1="0" y1="0" x2="0" y2="1">'
        f'<stop offset="0" stop-color="{chart}" stop-opacity="0.28"/>'
        f'<stop offset="1" stop-color="{chart}" stop-opacity="0.02"/></linearGradient></defs>'
        + "".join(grid) +
        f'<polygon points="{area}" fill="url(#{grad_id})"/>'
        f'{underwater}{base_line}'
        f'<polyline points="{" ".join(coords)}" fill="none" stroke="{chart}" stroke-width="2.75" '
        f'stroke-linecap="round" stroke-linejoin="round"/>'
        f'<text font-family="{font}" font-size="20" fill="{muted}" x="8" y="{top + 8:.0f}">{y_hi}</text>'
        f'<text font-family="{font}" font-size="20" fill="{muted}" x="8" y="{floor:.0f}">{y_lo}</text>'
        f'<text font-family="{font}" font-size="20" fill="{muted}" x="{left:.0f}" y="{height - 10}">{x0}</text>'
        f'<text font-family="{font}" font-size="20" fill="{muted}" x="{xs[-1]:.0f}" y="{height - 10}" text-anchor="end">{x1}</text>'
        f'<text font-family="{font}" font-size="20" font-weight="600" fill="{ink}" x="{xs[-1]:.1f}" y="22" '
        f'text-anchor="end">{label}</text>'
        f'</svg>')


def _underwater(xs, ys, values, base_value, base_y):
    """Drawdown area between the equity line and the cycle base, only while equity is below the base."""
    parts = []
    run = []
    for index, value in enumerate(values):
        below = value < base_value
        if below:
            if not run:
                run.append(f"{xs[index]:.1f},{base_y:.1f}")
            run.append(f"{xs[index]:.1f},{ys[index]:.1f}")
        elif run:
            run.append(f"{xs[index - 1]:.1f},{base_y:.1f}")
            parts.append(f'<polygon points="{" ".join(run)}" fill="#b4172e" fill-opacity="0.16"/>')
            run = []
    if run:
        run.append(f"{xs[len(values) - 1]:.1f},{base_y:.1f}")
        parts.append(f'<polygon points="{" ".join(run)}" fill="#b4172e" fill-opacity="0.16"/>')
    return "".join(parts)


def _chart_img(svg, klass, tip):
    if not svg:
        return ""
    payload = base64.b64encode(svg.encode("utf-8")).decode("ascii")
    title = _e(tip)
    return (
        f'<img class="equity {klass}" src="data:image/svg+xml;base64,{payload}" '
        f'width="640" height="260" alt="Curva de equity" title="{title}" data-tip="{title}">'
    )


def _chart(points, base=None):
    """Emit the curve as an HTML img. Streamlit 1.65 ``st.html`` sanitizes with
    DOMPurify ``USE_PROFILES: { html: true }``, which drops ``svg`` and
    descendants (polyline, polygon, defs, text, …). An ``img`` data-URI survives.
    Two copies follow the logo's light/dark swap because the image cannot see
    page CSS variables.
    """
    light = _chart_svg(points, ink="#14324a", muted="#4d6478", chart="#2563eb", grad_id="lg-area-light", base=base)
    dark = _chart_svg(points, ink="#e8eef8", muted="#b7c5d8", chart="#7dd3fc", grad_id="lg-area-dark", base=base)
    tip = ""
    if points:
        tip = str(points[-1].get("text") or points[-1].get("y") or "")
    return (f'<div class="equity-wrap">{_chart_img(light, "on-light", tip)}{_chart_img(dark, "on-dark", tip)}'
            f'<p class="tip" hidden></p></div>')


def _pill(text, tone):
    klass = tone if tone in ("buy", "sell", "wait", "run", "na", "done") else "na"
    return f'<span class="pill {klass}">{_e(text)}</span>'


def _side(row):
    return _pill(row["side"], row.get("side_tone"))


def _value(text):
    """El número grande y la divisa pequeña. El texto es el mismo."""
    raw = MISSING if text is None else str(text)
    for unit in (" USC", " USD"):
        if raw.endswith(unit):
            return f'{_e(raw[:-len(unit)])}<span class="unit">{unit.strip()}</span>'
    return _e(raw)


def _kpi_minor(item):
    """USD equivalent once. Drop it when the main figure already carries that amount."""
    minor = item.get("minor") if isinstance(item, dict) else ""
    if not minor:
        return ""
    main = str(item.get("main") or item.get("text") or "")
    if str(minor) in main:
        return ""
    return f'<div class="minor">{_e(minor)}</div>'


def _kpi(label, item, key=""):
    tone = item.get("tone") if item.get("tone") in ("pos", "neg") else ""
    minor = _kpi_minor(item)
    note = f'<div class="hint">{_e(item["note"])}</div>' if item.get("note") else ""
    marker = f' data-kpi="{_e(key)}"' if key else ""
    bind = f' data-bind="kpi.{_e(key)}"' if key else ""
    mark = f'<span class="badge wait">{_e(_DIVERGED)}</span>' if item.get("mark") == "stale" else ""
    return (f'<article class="card kpi"{marker}><div class="label">{_e(label)}{mark}</div>'
            f'<div class="value {tone}"{bind}>{_value(item.get("main") or item["text"])}</div>{minor}'
            f'<div class="hint">{_e(item["sub"])}</div>{note}</article>')


def _table(headers, rows, tickets=None):
    head = "".join(f"<th{(' class=\"desk-col\"' if desk else '')}>{_e(name)}</th>" for name, desk in headers)
    body = []
    for index, row in enumerate(rows):
        ticket = tickets[index] if tickets and index < len(tickets) else ""
        attr = f' data-ticket="{_e(ticket)}"' if ticket else ""
        body.append(f"<tr{attr}>" + "".join(cell for cell in row) + "</tr>")
    return f'<div class="table-wrap"><table><thead><tr>{head}</tr></thead><tbody>{"".join(body)}</tbody></table></div>'


def _td(value, desk=False, num=False):
    classes = []
    if desk:
        classes.append("desk-col")
    if num:
        classes.append("num")
    klass = f' class="{" ".join(classes)}"' if classes else ""
    return f"<td{klass}>{value}</td>"


def _price_badge(row):
    """One badge. A desynced price already says the mark is not the live one."""
    if row.get("desync"):
        return '<span class="badge bad">desincronizado</span>'
    if row.get("stale_mark"):
        return f'<span class="badge wait">{_e(_DIVERGED)}</span>'
    return ""


def _mark_cell(row):
    price = _history_price(row.get("current"), row.get("symbol"))
    return (f'<span data-live-field="current" data-ticket="{_e(row["ticket"])}" '
            f'data-bind="pos.{_e(row["ticket"])}.mark">{_e(price)}</span>{_price_badge(row)}')


def _pl_html(row):
    """One line for the USC figure. The USD equivalent sits under it, in grey."""
    text = str(row.get("floating") or "")
    main, minor = text.split(" · ", 1) if " · " in text else (text, "")
    usd = f'<span class="usd">{_e(minor)}</span>' if minor else ""
    tone = row.get("floating_tone") or ""
    return (f'<span class="pl"><span class="pl-pill {_e(tone)}" data-live-field="floating" '
            f'data-ticket="{_e(row["ticket"])}" data-bind="pos.{_e(row["ticket"])}.floating">{_e(main)}</span>'
            f'{usd}</span>')


def _mini(title, pairs, ticket=""):
    lines = "".join(f'<div class="kv-row"><span>{_e(label)}</span><b>{value}</b></div>' for label, value in pairs)
    attr = f' data-ticket="{_e(ticket)}"' if ticket else ""
    return f'<article class="mini"{attr}><header>{title}</header>{lines}</article>'


def _position_cards(rows):
    cards = []
    for row in rows:
        title = f'{_e(row["symbol"])} {_side(row)}'
        cards.append(_mini(title, (
            ("Lotes", _e(row["lots"])), ("Entrada", _e(_history_price(row["entry"], row["symbol"]))),
            ("Precio actual", _mark_cell(row)),
            ("SL", _e(_history_price(row["sl"], row["symbol"]))), ("TP", _e(_history_price(row["tp"], row["symbol"]))),
            ("P/L flotante", _pl_html(row)),
            ("Ticket", _e(row["ticket"])), ("Cierre programado", _e(row["close"])),
        ), ticket=row.get("ticket") or ""))
    return f'<div class="row-cards">{"".join(cards)}</div>'


def _trade_cards(rows):
    cards = []
    for row in rows:
        if row["symbol"] == MISSING:
            cards.append(f'<article class="mini skip"><span>{_e(row["day"])}</span>'
                         f'<span>Sin operación · {_e(row.get("kind", ""))} · {_e(row.get("state", MISSING))}</span></article>')
            continue
        title = f'{_e(row["day"])} {_e(row["symbol"])} {_side(row)}'
        cards.append(_mini(title, (
            ("Lotes", _e(row["lots"])),
            ("Entrada", _e(_history_price(row.get("entry", MISSING), row.get("symbol")))),
            ("Salida", _e(_history_price(row["exit_price"], row.get("symbol")))),
            ("Motivo de salida", _e(row["reason"])),
            ("Resultado", f'<span class="{_e(row["pnl_tone"])}">{_e(row["pnl"])}</span>'),
        )))
    return f'<div class="row-cards">{"".join(cards)}</div>'


def _positions_table(rows, trades=False):
    headers = [("PAR", False), ("LADO", False), ("LOTES", False), ("ENTRADA", False), ("PRECIO ACTUAL", False),
               ("SL", False), ("TP", False), ("P/L FLOTANTE", False)]
    if not trades:
        headers += [("TICKET", True), ("CIERRE PROG.", True)]
    built = []
    for row in rows:
        cells = [_td(_e(row["symbol"])), _td(_side(row)), _td(_e(row["lots"]), num=True),
                 _td(_e(_history_price(row["entry"], row["symbol"])), num=True),
                 _td(_mark_cell(row), num=True),
                 _td(_e(_history_price(row["sl"], row["symbol"])), num=True),
                 _td(_e(_history_price(row["tp"], row["symbol"])), num=True),
                 _td(_pl_html(row))]
        if not trades:
            cells += [_td(_e(row["ticket"]), True), _td(_e(row["close"]), True)]
        built.append(cells)
    tickets = [row.get("ticket") or "" for row in rows]
    return _table(headers, built, tickets) + _position_cards(rows)


def _history_value(row, key):
    """Campo de una fila del Historial. Entrada y salida según el par."""
    raw = row.get(key, MISSING)
    if key in ("entry", "exit_price"):
        return _history_price(raw, row.get("symbol"))
    return raw


def _trade_table(rows, tagged=False):
    headers = ("FECHA", "PAR", "LADO", "LOTES", "ENTRADA", "SALIDA", "MOTIVO DE SALIDA", "RESULTADO USC")
    built = []
    for row in rows:
        attrs = ""
        if tagged:
            pairs = (("epoch", "epoch"), ("fecha", "day"), ("par", "symbol"), ("lado", "side"), ("lotes", "lots"),
                     ("entrada", "entry"), ("salida", "exit_price"), ("motivo", "reason"), ("resultado", "pnl"))
            # El CSV del navegador copia data-entrada y data-salida tal cual.
            attrs = " data-trade=\"1\" " + " ".join(
                f'data-{name}="{_e(_history_value(row, key))}"' for name, key in pairs)
        if row["symbol"] == MISSING:
            built.append((attrs + ' class="skip"', f'<td>{_e(row["day"])}</td><td colspan="7">Sin operación · '
                          f'{_e(row.get("kind", ""))} · {_e(row.get("state", MISSING))}</td>'))
            continue
        cells = (_e(row["day"]), _e(row["symbol"]), _side(row), _e(row["lots"]),
                 _e(_history_price(row.get("entry", MISSING), row.get("symbol"))),
                 _e(_history_price(row["exit_price"], row.get("symbol"))), _e(row["reason"]),
                 f'<span class="{_e(row["pnl_tone"])}">{_e(row["pnl"])}</span>')
        numeric = (False, False, False, True, True, True, False, True)
        built.append((attrs, "".join(f'<td{" class=\"num\"" if num else ""}>{cell}</td>' for cell, num in zip(cells, numeric))))
    head = "".join(f'<th{" class=\"num\"" if name in ("LOTES", "ENTRADA", "SALIDA", "RESULTADO USC") else ""}>{_e(name)}</th>' for name in headers)
    body = "".join(f"<tr{attrs}>{cells}</tr>" for attrs, cells in built)
    return (f'<div class="table-wrap"><table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>'
            + _trade_cards(rows))


def _book_body(view):
    """Inicio position list. The 20 s island replaces this markup, not the chart."""
    block = view["positions"]
    if block["state"] == "empty":
        return (f'<div class="empty"><i aria-hidden="true">▤</i><b>Sin posiciones abiertas</b>'
                f'<span class="hint">Libro: {_e(view["kpis"]["equity"]["sub"])}</span></div>')
    if block["state"] == "closed":
        return f'<div class="empty"><i aria-hidden="true">☾</i><b>{_e(block["note"])}</b></div>'
    if block["state"] != "rows":
        return f'<p class="na">{_e(MISSING)}</p><p class="hint">{_e(block["note"])}</p>'
    note = f'<p class="hint">{_e(block["note"])}</p>' if block["note"] else ""
    return note + _positions_table(block["rows"])


def _positions_card(view, link=False):
    link_html = '<button type="button" class="linkish" data-nav="Posiciones">Ver todas →</button>' if link else ""
    return (f'<article class="card"><h2 class="with-link"><span>Posiciones abiertas</span>{link_html}</h2>'
            f'{_live_slot("book", view, _book_body(view))}</article>')


def _steps(steps, horizontal=False, pills=True):
    klass = "hline" if horizontal else "vline"
    rows = []
    for step in steps:
        mark = _pill(step["state"], step["tone"]) if pills else ""
        rows.append(f'<div class="step"><b>{_e(step["time"])}</b> <span>{_e(step["title"])}</span> {mark}</div>')
    return f'<div class="{klass}">{"".join(rows)}</div>'


def _pairs(pairs):
    rows = "".join(f'<div class="pair"><b>{_e(pair["symbol"])}</b>{_pill(pair["state"], pair["tone"])}</div>' for pair in pairs)
    return f'<div class="pairs">{rows}</div>'


def _strategy_card(view, horizontal=False):
    strategy = view["strategy"]
    steps = strategy["steps"] if horizontal else strategy["steps"][:3]
    body = (f'{_steps(steps, horizontal, pills=horizontal)}'
            f'<div><div class="pair-title">Estado por par</div>{_pairs(strategy["pairs"])}</div>')
    if horizontal:
        return (f'<article class="card"><h2>Estrategia de hoy</h2><p class="hint">{_e(strategy["now"])}</p>{body}</article>')
    return (f'<article class="card strategy"><h2>Estrategia de hoy</h2><p class="hint">{_e(strategy["now"])}</p>'
            f'<div class="split">{body}</div></article>')


def _short(text):
    if isinstance(text, str) and " · " in text:
        return text.split(" · ", 1)[0]
    return text


def _brake_row(title, item):
    cap = _short(item["cap"] if isinstance(item, dict) else item)
    used = item.get("text") if isinstance(item, dict) else ""
    consumo = ""
    pct = ""
    if isinstance(used, str) and "%" in used:
        pct = used.rsplit("·", 1)[-1].strip()
    if used and used != MISSING:
        consumo = f'<div class="hint">Consumo: {_e(used)}</div>'
    pct_html = f'<b class="pct">{_e(pct)}</b>' if pct else ""
    return (f'<div class="brake"><div class="brake-top"><span>{_e(title)}</span><b>{_e(cap)}</b>{pct_html}</div>'
            f'{consumo}{_bar(item) if isinstance(item, dict) else ""}</div>')


def _brakes_card(view):
    brakes = view["brakes"]
    trade = brakes.get("trade") or {"cap": brakes["trade_cap"], "text": "", "bar": None}
    rows = (f'{_brake_row("Tope por operación", trade)}'
            f'{_brake_row("Pérdida diaria", brakes["daily"])}'
            f'{_brake_row("Caída máxima", brakes["total"])}')
    halt_on = brakes.get("halt") == "Activo"
    chip = "Activo" if halt_on else "En calma"
    chip_tone = "bad" if halt_on else "ok"
    reason = brakes.get("reason") or ""
    motive = (f'<p class="hint">Motivo: {_e(reason)}</p>'
              if halt_on and reason not in ("", "ninguno", MISSING) else "")
    return (f'<article class="card"><h2 title="Solo lectura. Estos topes no se cambian desde el panel.">'
            f'Frenos de riesgo</h2>'
            f'<span class="chip {chip_tone}" data-bind="brakes.state_line">Freno: {_e(chip)}</span>'
            f'{motive}<div class="brake-split">{rows}</div></article>')


def _chart_card(view, key, title, *, show_title=True):
    ranges = view["curve"].get("ranges") or {}
    curve = ranges.get(key) or view["curve"]
    if curve.get("state") != "ok":
        body = f'<p class="na">{_e(MISSING)}</p><p class="hint">No hay una serie de equity guardada en ese rango.</p>'
    else:
        body = _chart(curve["points"], (view.get("curve") or {}).get("base"))
    # Al abrir el Historial solo se ve 30 días. «all» no sale junto con esa gráfica.
    if key == "home":
        hidden, attr = "", ""
    else:
        attr = f' data-chart="{key}"'
        hidden = "" if key == "30" else " hidden"
    head = f"<h2>{_e(title)}</h2>" if show_title and title else ""
    return f"<div{attr}{hidden}>{head}{body}</div>"


def _system_card(view, compact=False):
    system = view["system"]
    if system["state"] != "ok":
        headline, checks = MISSING, f'<p class="na">{_e(MISSING)}</p>'
    else:
        stable = system["status"] == "En línea" and system["scheduler"] == "En marcha" and system["errors_state"] != "rows"
        headline = "Sistema operativo y estable" if stable else system["status"]
        scheduler = "Sí" if system["scheduler"] == "En marcha" else (MISSING if system["scheduler"] == MISSING else "No")
        rows = [("Programador en marcha", scheduler, scheduler == "Sí"), ("Último ciclo", system["last_cycle"], system["last_cycle"] != MISSING),
                ("Conexión Exness", system.get("connection", MISSING), system.get("connection") == "Conectada"),
                ("Último despliegue", system.get("deploy", MISSING), system.get("deploy", MISSING) != MISSING)]
        if not compact:
            rows.append(("Latido", system["heartbeat"], system["heartbeat"] != MISSING))
        checks = "".join(
            f'<div class="check"><span>{_e(label)}</span><b class="{"ok" if good else ""}">{_e(value)}</b></div>'
            for label, value, good in rows)
        if system["errors_state"] == "rows":
            checks += "".join(f'<div class="check"><span>{_e(row["event"])}</span><b>{_e(row["at"])}</b></div>' for row in system["errors"])
        elif system["errors_state"] == "empty":
            checks += '<p class="hint">Sin errores recientes.</p>'
    return f'<article class="card"><h2>Salud del sistema</h2><p class="headline">{_e(headline)}</p>{checks}</article>'


def _config(view):
    brakes = view["brakes"]
    trade = brakes.get("trade") or {"cap": brakes["trade_cap"], "text": "", "bar": None}
    riesgo = (f'{_brake_row("Tope por operación", trade)}'
              f'{_brake_row("Pérdida diaria", brakes["daily"])}{_brake_row("Caída máxima", brakes["total"])}'
              f'<div class="shield"><b>Freno activado: {_e(brakes["halt_badge"])}</b></div>')
    notes = f'<p class="na">{_e(MISSING)}</p><p class="hint">No hay un estado de notificaciones en las lecturas del panel.</p>'
    sistema = (f'<div class="check"><span>Ejecución</span><b>{_e(view["safety_short"])}</b></div>'
               f'<div class="check"><span>Planificador</span><b>{_e(view["system"]["scheduler"])}</b></div>'
               f'<div class="check"><span>Último ciclo</span><b>{_e(view["system"]["last_cycle"])}</b></div>'
               f'<button type="button" class="theme only-mob" data-theme-toggle="1" '
               f'aria-label="Cambiar tema claro u oscuro">Tema</button>')
    tabs = (("riesgo", "Riesgo", riesgo, False), ("avisos", "Notificaciones", notes, True), ("sistema", "Sistema", sistema, True))
    buttons = "".join(f'<button type="button" data-config="{name}"{" aria-current=\"page\"" if not hidden else ""}>{_e(label)}</button>'
                      for name, label, _body, hidden in tabs)
    panels = "".join(f'<div data-config-panel="{name}"{" hidden" if hidden else ""}>{body}</div>'
                     for name, _label, body, hidden in tabs)
    return (f'<article class="card"><h2>Configuración</h2><p class="hint">Solo lectura. No hay cambios que guardar.</p>'
            f'<div class="filters">{buttons}</div>{panels}</article>')


def _kpis(view, keys, kind="five"):
    labels = {"balance": "Balance", "equity": "Equity", "today": "P/L de hoy", "total": "P/L total",
              "cycle": "Día del ciclo", "trades": "Operaciones"}
    return f'<div class="kpis {kind}">{"".join(_kpi(labels[key], view["kpis"][key], key) for key in keys)}</div>'


def _inicio(view):
    keys = ("balance", "equity", "today", "cycle", "trades")
    mobile = (f'<div class="only-mob">{_kpis(view, keys, "mob")}'
              f'<div class="stack">{_positions_card(view, link=True)}{_strategy_card(view)}{_brakes_card(view)}'
              f'<article class="card">{_chart_card(view, "home", "Historial")}'
              f'{_cycle_stats(view)}{_trade_table(view["history"]["recent"])}</article>{_system_card(view, compact=True)}</div></div>')
    desktop = (f'<div class="only-desk">{_kpis(view, keys)}'
               f'<div class="row1">{_positions_card(view, link=True)}{_strategy_card(view)}</div>'
               f'<div class="row2"><div class="stack">{_brakes_card(view)}{_system_card(view, compact=True)}</div>'
               f'<article class="card">{_chart_card(view, "home", "Historial")}'
               f'{_cycle_stats(view)}{_trade_table(view["history"]["recent"])}</article></div></div>')
    return mobile + desktop



def _chart_default_symbol(view):
    """The open book's pair when it is on the chart, otherwise the London pair."""
    symbols = chart_symbols()
    block = view.get("positions") or {}
    if block.get("state") == "rows":
        for row in block.get("rows") or []:
            symbol = "".join(ch for ch in str(row.get("symbol") or "") if ch.isalpha()).upper()
            if symbol in symbols:
                return symbol
    return symbols[0] if symbols else ""


def _chart_ticket(view, symbol):
    """The open ticket when this pair has exactly one. Two tickets are not guessed."""
    rows = []
    for row in (view.get("positions") or {}).get("rows") or []:
        name = "".join(ch for ch in str(row.get("symbol") or "") if ch.isalpha()).upper()
        if name == symbol and row.get("ticket"):
            rows.append(str(row["ticket"]))
    return rows[0] if len(rows) == 1 else ""


def _live_chart_card(view, symbol=None, timeframe=None):
    symbols = chart_symbols()
    chosen = symbol if symbol in symbols else _chart_default_symbol(view)
    frame = timeframe if timeframe in TIMEFRAMES else DEFAULT_TIMEFRAME
    buttons = "".join(
        f'<button type="button" data-chart-symbol="{_e(name)}"'
        f'{" aria-current=\"page\"" if name == chosen else ""}>{_e(name)}</button>'
        for name in symbols)
    frames = "".join(
        f'<button type="button" data-chart-tf="{name}"'
        f'{" aria-current=\"page\"" if name == frame else ""}>{name}</button>'
        for name in TIMEFRAMES)
    ticket = _chart_ticket(view, chosen)
    ticket_attr = f' data-ticket="{_e(ticket)}"' if ticket else ""
    return (
        '<article class="card live-chart-card"><h2>Gráfico en vivo</h2>'
        f'<div class="chart-toolbar"><div class="filters">{buttons}</div>'
        f'<div class="filters">{frames}</div>'
        '<p class="hint chart-status" data-chart-status data-bind="chart.status"></p></div>'
        '<p class="hint chart-position" data-chart-position data-bind="chart.position">Sin posición · 0.00 USC</p>'
        f'<div class="live-chart" data-symbol="{_e(chosen)}" data-timeframe="{_e(frame)}"{ticket_attr} '
        f'role="img" aria-label="Gráfico {_e(frame)}"></div>'
        '<p class="chart-note">Powered by <a href="https://www.tradingview.com" '
        'target="_blank" rel="noopener noreferrer">TradingView</a></p></article>'
    )


def _ticket_stamp(view):
    rows = (view.get("positions") or {}).get("rows") or []
    if isinstance(view, dict) and view.get("panel_polish") is True:
        parts = []
        for row in rows:
            if isinstance(row, dict):
                parts.append(f"{row.get('ticket') or ''}:{row.get('sl') or ''}:{row.get('tp') or ''}")
        return "|".join(parts)
    return "|".join(str(row.get("ticket") or "") for row in rows if isinstance(row, dict))


def _live_slot(name, view, body):
    return f'<div data-live-slot="{name}" data-tickets="{_e(_ticket_stamp(view))}">{body}</div>'


def _positions_body(view):
    block = view["positions"]
    if block["state"] == "empty":
        body = '<article class="card"><h2>Posiciones</h2><p class="hint">Sin posiciones abiertas.</p></article>'
    elif block["state"] == "closed":
        body = f'<article class="card"><h2>Posiciones</h2><p class="hint">{_e(block["note"])}</p></article>'
    elif block["state"] != "rows":
        body = f'<article class="card"><h2>Posiciones</h2><p class="na">{_e(MISSING)}</p><p class="hint">{_e(block["note"])}</p></article>'
    else:
        cards = []
        for row in block["rows"]:
            fields = (("Par", row["symbol"]), ("Lado", row["side"]), ("Lotes", row["lots"]), ("Entrada", row["entry"]),
                      ("Precio actual", row["current"]), ("SL", row["sl"]), ("TP", row["tp"]),
                      ("P/L flotante", row["floating"]), ("Ticket", row["ticket"]), ("Cierre programado", row["close"]))
            lines = []
            for label, value in fields:
                extra = ""
                if label == "P/L flotante":
                    extra = (f' data-live-field="floating" data-ticket="{_e(row["ticket"])}" '
                             f'data-bind="pos.{_e(row["ticket"])}.floating" class="{_e(row["floating_tone"])}"')
                elif label == "Precio actual":
                    extra = (f' data-live-field="current" data-ticket="{_e(row["ticket"])}" '
                             f'data-bind="pos.{_e(row["ticket"])}.mark"')
                    value = _history_price(value, row.get("symbol"))
                    lines.append(f'<span>{_e(label)}</span><b{extra}>{_e(value)}</b>{_price_badge(row)}')
                    continue
                elif label in ("Entrada", "SL", "TP"):
                    value = _history_price(value, row.get("symbol"))
                lines.append(f'<span>{_e(label)}</span><b{extra}>{_e(value)}</b>')
            cards.append(f'<article class="card" data-ticket="{_e(row["ticket"])}"><h2>{_e(row["symbol"])}</h2><div class="kv">{"".join(lines)}</div></article>')
        body = "".join(cards)
    return body


def _positions_page(view, chart_symbol=None, chart_tf=None):
    block = view["positions"]
    floating = str(block.get("floating") or "")
    float_main, float_minor = floating.split(" · ", 1) if " · " in floating else (floating, "")
    head = (f'<div class="kpis three">{_kpi("P/L flotante", {"text": floating, "main": float_main, "sub": "Suma de las abiertas", "tone": block["floating_tone"], "minor": float_minor}, "positions-floating")}'
            f'{_kpi("Operaciones activas", {"text": view["active"], "main": view["active"], "sub": "Libro del panel", "tone": "", "minor": ""}, "active")}</div>')
    return head + _live_chart_card(view, chart_symbol, chart_tf) + _live_slot("positions", view, _positions_body(view))


def _stat(label, value, tone=""):
    return f'<div class="stat"><span>{_e(label)}</span><b class="{_e(tone)}">{_e(value)}</b></div>'


def _cycle_stats(view):
    """Win rate, profit factor and expectancy in R. Display only, from the history already on the page."""
    stats = (view.get("history") or {}).get("stats") or {}
    count = stats.get("count")
    if count in (None, "", "0", MISSING):
        return ""
    sample = f'<span class="sample-inline">{_e(stats["sample_warning"])}</span>' if stats.get("sample_warning") else ""
    return (f'<div class="stats cycle-stats" data-n="{_e(count)}">'
            f'{_stat("Tasa de acierto", stats.get("win_pct"))}'
            f'{_stat("Profit factor", stats.get("profit_factor"))}'
            f'{_stat("Expectativa", stats.get("expectancy_r"))}'
            f'<div class="stat stat-n"><span>n</span><b>{_e(count)}</b>{sample}</div></div>')


def _summary_table(headers, rows, cells):
    if not rows:
        return '<p class="hint">Sin cierres.</p>'
    head = "".join(f"<th>{_e(name)}</th>" for name in headers)
    body = "".join("<tr>" + "".join(f"<td>{cell}</td>" for cell in cells(row)) + "</tr>" for row in rows)
    return f'<div class="table-wrap"><table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>'


def _journal_card(view):
    rows = (view.get("journal") or {}).get("rows") or []

    def cells(row):
        pnl = f'<span class="{_e(row.get("pnl_tone"))}">{_e(row.get("pnl"))}</span>'
        return (_e(row.get("day")), _e(row.get("count")), pnl, _e(row.get("origin") or ""))

    table = _summary_table(("DÍA", "OPERACIONES", "P/L", "ORIGEN"), rows, cells)
    return f'<article class="card"><h2>Diario</h2>{table}</article>'


def _months_card(view):
    rows = (view.get("months") or {}).get("rows") or []

    def cells(row):
        pnl = f'<span class="{_e(row.get("pnl_tone"))}">{_e(row.get("pnl"))}</span>'
        return (_e(row.get("label")), _e(row.get("count")), pnl, _e(row.get("origin") or ""))

    table = _summary_table(("MES", "OPERACIONES", "P/L", "ORIGEN"), rows, cells)
    return f'<article class="card"><h2>P/L mensual</h2>{table}</article>'


def _reconcile_note(view):
    check = view.get("reconcile") or {}
    if check.get("status") == "sin verificar":
        return '<p class="hint">Saldo de Exness: sin verificar.</p>'
    if check.get("ok") is False:
        return '<p class="hint">El saldo de Exness no cuadra con el P/L cerrado, el flotante y las transferencias.</p>'
    return ""


def _live_history_cards(view):
    """Diario and monthly P/L only when the live-history flag is on."""
    if not view.get("live_history"):
        return ""
    return f'{_journal_card(view)}{_months_card(view)}{_reconcile_note(view)}'


def _history_inputs(view):
    """ISO dates for Desde / Hasta. Empty strings stay empty only when the clock is missing."""
    desde = view.get("history_from") if isinstance(view, dict) else None
    hasta = view.get("history_to") if isinstance(view, dict) else None
    if isinstance(desde, str) and isinstance(hasta, str) and desde and hasta:
        return _e(desde), _e(hasta)
    from datetime import datetime, timezone
    from zoneinfo import ZoneInfo
    raw = view.get("now_epoch") if isinstance(view, dict) else None
    try:
        now = datetime.fromtimestamp(int(raw), timezone.utc)
    except (TypeError, ValueError, OSError):
        now = datetime.now(timezone.utc)
    today = now.astimezone(ZoneInfo("America/New_York")).date()
    return today.replace(day=1).isoformat(), today.isoformat()


def _history_page(view):
    stats = view["history"]["stats"]
    has_curve = view["curve"].get("state") == "ok"
    ranges = "" if not has_curve else "".join(
        f'<button type="button" data-range="{key}"{" aria-current=\"page\"" if key == "30" else ""}>{_e(label)}</button>'
        for key, label in RANGES)
    charts = "".join(_chart_card(view, key, "Rendimiento", show_title=False) for key in ("30", "90", "365", "all")) if has_curve else (
        f'<p class="na">{_e(MISSING)}</p><p class="hint">No hay una serie de equity guardada.</p>')
    custom = f'<div data-chart="custom" hidden><p class="na">{_e(MISSING)}</p><p class="hint">El rango personalizado filtra la tabla. El gráfico no se inventa.</p></div>'
    table = _trade_table(view["history"]["rows"], tagged=True) if view["history"]["rows"] else '<p class="hint">Sin operaciones cerradas en el registro.</p>'
    resumen = f'<div class="stats">{_stat("Operaciones", stats["count"])}{_stat("Ganadoras", stats["winners"])}{_stat("Perdedoras", stats["losers"])}{_stat("Beneficio neto", stats["net"], stats["net_tone"])}</div>'
    periodo = (f'<div class="stats">{_stat("Operaciones totales", stats["count"])}{_stat("Ganadoras %", stats["win_pct"])}'
               f'{_stat("Perdedoras %", stats["loss_pct"])}{_stat("Ganancia bruta", stats["gross_win"])}'
               f'{_stat("Pérdida total", stats["gross_loss"])}{_stat("Beneficio neto", stats["net"], stats["net_tone"])}</div>')
    clave = (f'{_cycle_stats(view)}<div class="stats">{_stat("Profit factor", stats["profit_factor"])}{_stat("Drawdown máximo", stats["drawdown"])}'
             f'{_stat("Promedio ganancia", stats["avg_win"])}{_stat("Promedio pérdida", stats["avg_loss"])}</div>')
    desde, hasta = _history_inputs(view)
    return (f'<button type="button" class="back only-mob" data-nav="Inicio">← Historial</button>'
            f'{_kpis(view, ("balance", "equity", "total", "trades"))}'
            f'<article class="card"><h2>Rendimiento</h2><div class="filters">{ranges}</div>'
            f'<label class="hint">Desde <input type="date" data-from aria-label="Desde" value="{desde}"></label> '
            f'<label class="hint">Hasta <input type="date" data-to aria-label="Hasta" value="{hasta}"></label>'
            f'{charts}{custom}</article>'
            f'<article class="card"><h2>Resumen del historial</h2>{resumen}</article>'
            f'<article class="card"><h2>Detalle de operaciones</h2>'
            f'<button type="button" data-export="1">Exportar CSV</button>'
            f'<div class="filters"><span class="hint">Últimos 30 días al abrir · Todos los pares · Todos los lados</span></div>'
            f'{table}<div class="pager"><button type="button" data-prev="1">Anterior</button> '
            f'<span data-page-label>Página 1</span> <button type="button" data-next="1">Siguiente</button></div></article>'
            f'<article class="card"><h2>Estadísticas del periodo</h2>{periodo}</article>'
            f'<article class="card"><h2>Estadísticas clave</h2>{clave}</article>'
            f'{_live_history_cards(view)}')


# Nav icons: Lucide home, list, history, shield, settings. ISC license.
# https://github.com/lucide-icons/lucide — paths copied, no remote request.
_ICON_ATTRS = ('viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" '
               'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false"')
_ICONS = {
    "Inicio": '<path d="m3 9 9-7 9 7v11a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/><polyline points="9 22 9 12 15 12 15 22"/>',
    "Posiciones": ('<line x1="8" x2="21" y1="6" y2="6"/><line x1="8" x2="21" y1="12" y2="12"/>'
                   '<line x1="8" x2="21" y1="18" y2="18"/><line x1="3" x2="3.01" y1="6" y2="6"/>'
                   '<line x1="3" x2="3.01" y1="12" y2="12"/><line x1="3" x2="3.01" y1="18" y2="18"/>'),
    "Historial": ('<path d="M3 12a9 9 0 1 0 9-9 9.75 9.75 0 0 0-6.74 2.74L3 8"/>'
                  '<path d="M3 3v5h5"/><path d="M12 7v5l4 2"/>'),
    "Riesgo": '<path d="M20 13c0 5-3.5 7.5-7.66 8.95a1 1 0 0 1-.67-.01C7.5 20.5 4 18 4 13V6a1 1 0 0 1 1-1c2 0 4.5-1.2 6.24-2.72a1.17 1.17 0 0 1 1.52 0C14.51 3.81 17 5 19 5a1 1 0 0 1 1 1z"/>',
    "Sistema": ('<path d="M12.22 2h-.44a2 2 0 0 0-2 2v.18a2 2 0 0 1-1 1.73l-.43.25a2 2 0 0 1-2 0l-.15-.08a2 2 0 0 0-2.73.73l-.22.38a2 2 0 0 0 .73 2.73l.15.1a2 2 0 0 1 1 1.72v.51a2 2 0 0 1-1 1.74l-.15.09a2 2 0 0 0-.73 2.73l.22.38a2 2 0 0 0 2.73.73l.15-.08a2 2 0 0 1 2 0l.43.25a2 2 0 0 1 1 1.73V20a2 2 0 0 0 2 2h.44a2 2 0 0 0 2-2v-.18a2 2 0 0 1 1-1.73l.43-.25a2 2 0 0 1 2 0l.15.08a2 2 0 0 0 2.73-.73l.22-.39a2 2 0 0 0-.73-2.73l-.15-.08a2 2 0 0 1-1-1.74v-.5a2 2 0 0 1 1-1.74l.15-.09a2 2 0 0 0 .73-2.73l-.22-.38a2 2 0 0 0-2.73-.73l-.15.08a2 2 0 0 1-2 0l-.43-.25a2 2 0 0 1-1-1.73V4a2 2 0 0 0-2-2z"/>'
                '<circle cx="12" cy="12" r="3"/>'),
}


def _icon(name):
    return f'<svg {_ICON_ATTRS}>{_ICONS[name]}</svg>'


def _nav(current):
    return "".join(
        f'<button type="button" data-nav="{_e(name)}"{" aria-current=\"page\"" if name == current else ""}>'
        f'<i aria-hidden="true">{_icon(name)}</i><span>{_e(name)}</span></button>'
        for name in SECTIONS)


def live_island(view):
    """Numbers the 20 s fragment may replace. The chart shell is not in here."""
    kpis = {}
    for key in ("balance", "equity", "today", "total", "cycle", "trades"):
        item = (view.get("kpis") or {}).get(key) or {}
        tone = item.get("tone") if item.get("tone") in ("pos", "neg") else ""
        kpis[key] = {"html": _value(item.get("main") or item.get("text")), "tone": tone}
    block = view.get("positions") or {}
    float_tone = block.get("floating_tone") if block.get("floating_tone") in ("pos", "neg") else ""
    rows = []
    for row in block.get("rows") or []:
        if not isinstance(row, dict):
            continue
        item = {"ticket": str(row.get("ticket") or ""), "floating": str(row.get("floating") or ""),
                "tone": row.get("floating_tone") if row.get("floating_tone") in ("pos", "neg") else "",
                "current": str(row.get("current") or "")}
        if view.get("panel_polish") is True:
            item["sl"] = "" if row.get("sl") is None else str(row.get("sl"))
            item["tp"] = "" if row.get("tp") is None else str(row.get("tp"))
        rows.append(item)
    payload = {"kpis": kpis,
               "positions_floating": {"html": _value(block.get("floating")), "tone": float_tone},
               "active": {"html": _value(view.get("active")), "tone": ""},
               "rows": rows,
               "tickets": _ticket_stamp(view),
               "positions_html": _positions_body(view) if view.get("positions") else "",
               "book_html": _book_body(view) if view.get("positions") else ""}
    raw = _e(json.dumps(payload, ensure_ascii=True, separators=(",", ":")))
    return f'<div id="aif-live-slot" data-live="{raw}" hidden></div>'


def _polish_css(view):
    """Mobile rules that keep a table or row inside the screen. Empty when the flag is off."""
    if not isinstance(view, dict) or view.get("panel_polish") is not True:
        return ""
    return (
        "@media (max-width:900px){"
        ".aif-polish-mobile,.lg,.shell,.main,.card,.row-cards,.mini,.table-wrap{max-width:100%;min-width:0}"
        ".table-wrap{overflow-x:auto}"
        ".mini,.row-cards,.kv-row{max-width:100%}"
        ".mini .kv-row b,.kv-row b{min-width:0;max-width:100%;overflow-wrap:anywhere}"
        ".kpi .value{white-space:normal;overflow-wrap:normal;word-break:normal}"
        ".kpi .value .unit{white-space:nowrap}"
        "table{max-width:100%}"
        ".main{padding-bottom:calc(128px + env(safe-area-inset-bottom))}"
        "}"
    )


def fragment(view, *, section="Inicio", theme=None, chart_symbol=None, chart_tf=None,
             account_bar="", account_extra=""):
    """One self-contained panel. ``theme`` is only for a labelled screenshot."""
    chosen = section if section in SECTIONS else "Inicio"
    panels = {"Inicio": _inicio(view), "Posiciones": _positions_page(view, chart_symbol, chart_tf), "Historial": _history_page(view),
              "Riesgo": _strategy_card(view, horizontal=True) + _brakes_card(view),
              "Sistema": _system_card(view) + _config(view)}
    body = "".join(f'<section data-panel="{_e(name)}"{"" if name == chosen else " hidden"}>{panels[name]}</section>'
                   for name in SECTIONS)
    banner = f'<div class="banner">{_e(view.get("banner"))}</div>' if view.get("banner") else ""
    theme_attr = f' data-theme="{theme}"' if theme in ("light", "dark") else ""
    live = "live" if view.get("live") else "live off"
    nav = _nav(chosen)
    root = "lg aif-polish-mobile" if isinstance(view, dict) and view.get("panel_polish") is True else "lg"
    page = (
        f'<div class="{root}"{theme_attr} data-now="{_e(view.get("now_epoch"))}" data-page="0">'
        f'<style>{_css()}{_polish_css(view)}</style>{banner}'
        f'<div class="aif-backdrop" hidden></div>'
        f'<div class="shell"><aside class="side"><div class="logo">'
        f'{_mark("navy")}</div><nav aria-label="Secciones">{nav}</nav>'
        f'<div class="foot"><button type="button" class="theme" data-theme-toggle="1" '
        f'aria-label="Cambiar tema claro u oscuro">Tema</button>'
        f'<b>JT GROUP HOLDINGS</b><span>v2.0.0</span></div></aside><div class="main">'
        f'<header class="mob-bar"><button type="button" class="burger" data-menu="1" aria-label="Abrir menú">☰</button>'
        f'{_mark("navy")}'
        f'<div class="tools"><span class="{live}">{_e(view["safety_short"])}</span></div></header>'
        f'{_mobile_when(view)}'
        f'<header class="desk-head"><div class="brand-row">{_mark("page")}'
        f'{_header_when(view)}</div>'
        f'<div class="tools"><span class="{live}">{_e(view["safety_short"])}</span>'
        f'</div></header>'
        f'{(f"<div class=\"acct-wrap\">{account_bar}</div>" if account_bar else "")}'
        f'{account_extra}{body}'
        f'<p class="hint">Solo lectura. Este panel no cierra operaciones ni cambia frenos.</p>'
        f'</div></div><nav class="tabs" aria-label="Secciones">{nav}</nav><script>{_script()}</script>'
        f'{_snap(view)}<script src="{asset_src("lightweight-charts.js")}"></script>'
        f'<script src="{asset_src("chart.js")}"></script>{_live(view)}</div>'
    )
    return page


def _age_chip(view):
    chip = view.get("age_chip") if isinstance(view, dict) else None
    if not isinstance(chip, dict) or not chip.get("text"):
        return ""
    state = chip.get("state") if chip.get("state") in ("fresh", "aging", "stale") else "fresh"
    return (f'<span class="age" data-state="{state}" data-bind="head.age"><i></i>'
            f'<b data-bind="head.age-text">{_e(chip["text"])}</b></span>')


def _header_when(view):
    """One freshness chip next to the data's own date. Flag off keeps the old line."""
    chip = _age_chip(view)
    if chip:
        note = ""
        if view.get("reconcile") == "sin conciliar":
            note = '<span class="badge wait">sin conciliar</span>'
        elif view.get("reconcile") == "aviso":
            note = '<span class="badge wait">aviso de saldo</span>'
        elif view.get("reconcile") == "anomalia":
            note = '<span class="badge bad">anomalia de caja</span>'
        return (f'<p class="when">{_e(view["clock"])} {chip}{note}'
                f'<span class="fresh" data-bind="head.fresh" hidden></span></p>')
    sub = (view.get("kpis") or {}).get("equity") or {}
    return (f'<p>{_e(view["clock"])} '
            f'<span class="fresh" data-bind="head.fresh">Datos: {_e(sub.get("sub"))}</span>'
            f'{_badge(view)}</p>')


def _mobile_when(view):
    chip = _age_chip(view)
    if not chip:
        return ""
    return f'<p class="mob-when">{_e(view["clock"])} {chip}</p>'


def _badge(view):
    text = view.get("fresh_badge") if isinstance(view, dict) else ""
    if not text:
        return ""
    tone = view.get("fresh_tone") if view.get("fresh_tone") in ("wait", "bad") else ""
    klass = f"badge {tone}".strip()
    return f'<span class="{klass}" data-bind="head.badge">{_e(text)}</span>'


def _snap(view):
    raw = view.get("panel_json") if isinstance(view, dict) else None
    if not isinstance(raw, str) or not raw.startswith("{"):
        return ""
    return f'<script type="application/json" id="aif-snap">{raw}</script><script>window.__aifUnified=1;</script>'


def _live(view):
    if not isinstance(view, dict) or not view.get("panel_on"):
        return ""
    return f'<script src="{asset_src("live.js")}"></script>'


def document(view, *, section="Inicio", theme=None):
    """Full page for a screenshot. The Streamlit panel uses ``fragment``."""
    icon = _png("logo_1_48.png")
    favicon = f'<link rel="icon" href="{icon}">' if icon else ""
    locked = fragment(view, section=section, theme=theme)
    if theme in ("light", "dark"):
        locked = locked.replace(' data-now=', f' data-theme-lock="{theme}" data-now=', 1)
    return ("<!DOCTYPE html><html lang=\"es\"><head><meta charset=\"utf-8\">"
            "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">"
            f"{favicon}<title>Jt Trading Floor</title></head><body style=\"margin:0\">"
            + locked + "</body></html>")
