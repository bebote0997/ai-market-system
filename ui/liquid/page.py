"""Streamlit entry for the Liquid Glass panel. Reads existing stores. Does not write them."""
from datetime import datetime, timezone

PAGES = ("Inicio", "Posiciones", "Historial", "Riesgo", "Sistema")


def label(key):
    return key if key in PAGES else None


def _system(now):
    try:
        from ui.state import operational_store
        store = operational_store()
    except Exception:  # noqa: BLE001 - a schema the dashboard cannot open is sin datos, not a crash
        return None, None
    if store is None:
        return None, None
    snapshot, errors = None, None
    try:
        try:
            from runtime.health import health
            snapshot = health(store, now=now)
        except Exception:  # noqa: BLE001 - the panel shows sin datos and still closes the store
            snapshot = None
        try:
            errors = []
            for row in store.journal(limit=200):
                if isinstance(row, dict) and row.get("severity") == "ERROR":
                    errors.append({"at": row.get("timestamp"), "event": row.get("event_type")})
                if len(errors) >= 8:
                    break
        except Exception:  # noqa: BLE001
            errors = None
    finally:
        store.close()
    return snapshot, errors


def load(env=None, now=None, book=None, account_reader=None, curve=None, live_reader=None,
         snapshot=None):
    """Vista en vivo. La foto del ciclo y, si se pide, el precio cacheado. Sin libro de ejemplo."""
    import os
    from execution.chart_cache import FLAG as CHART_FLAG
    from ui.exness_present import _flags
    from ui.liquid.model import apply_chart_feed, build_dashboard
    from ui.liquid.snapshot import latest
    env = os.environ if env is None else env
    now = now or datetime.now(timezone.utc)
    health, errors = _system(now)
    marks = None
    if live_reader is not None:
        try:
            marks = live_reader(env, now)
        except Exception:  # noqa: BLE001 - el panel sigue con la foto si la lectura viva falla
            marks = None
    flags = _flags(env)
    # ``snapshot={}`` is an explicit empty book. None still reads the cycle database.
    snap = latest(env) if snapshot is None else snapshot
    view = build_dashboard(env=env, now=now, flags=flags, account_reader=account_reader, book=book,
                           health=health, errors=errors, curve=curve, snapshot=snap, marks=marks)
    return apply_chart_feed(view, flags.get(CHART_FLAG))


_CHROME = """<style>
section[data-testid="stSidebar"],[data-testid="stSidebarCollapsedControl"],
[data-testid="stHeader"],[data-testid="stToolbar"]{display:none !important}
.stApp > .aif-backdrop{display:none !important;pointer-events:none !important}
html .stApp.aif-nav-open .block-container,
html .stApp .block-container,
html [data-testid="stMainBlockContainer"]{
padding:0 !important;max-width:100% !important}
</style>"""


def _draw(st, body):
    # Streamlit 1.65 ``st.html`` always runs DOMPurify with USE_PROFILES html:true,
    # even when unsafe_allow_javascript=True. That profile drops svg/MathML, so
    # the Rendimiento curve is an <img data:image/svg+xml> rather than inline svg.
    html = getattr(st, "html", None)
    if callable(html):
        try:
            html(body, unsafe_allow_javascript=True)
        except TypeError:
            html(body)
    else:
        st.markdown(body, unsafe_allow_html=True)


def _choice(st, name, fallback, allowed):
    """Query param, then session state. The browser also keeps the same keys in sessionStorage."""
    params = getattr(st, "query_params", None)
    raw = None
    if params is not None:
        try:
            raw = params.get(name)
        except Exception:  # noqa: BLE001
            raw = None
    if isinstance(raw, (list, tuple)):
        raw = raw[0] if raw else None
    state = getattr(st, "session_state", None)
    if not isinstance(raw, str) or raw not in allowed:
        saved = state.get("liquid_" + name) if isinstance(state, dict) or hasattr(state, "get") else None
        raw = saved if isinstance(saved, str) and saved in allowed else fallback
    if state is not None:
        try:
            state["liquid_" + name] = raw
        except Exception:  # noqa: BLE001
            pass
    return raw


def render(st, section):
    """Shell once. Every 20 s only the live numbers are replaced, not the chart or the tab."""
    import os
    from execution.account_env import account2_enabled
    if account2_enabled(os.environ):
        from ui.liquid.accounts_panel import render_enabled
        render_enabled(st, section)
        return
    from execution.chart_cache import TIMEFRAMES, chart_symbols
    from ui.liquid.live import panel_marks
    from ui.liquid.render import fragment, live_island
    st.markdown(_CHROME, unsafe_allow_html=True)
    symbols = chart_symbols()
    tab = _choice(st, "tab", section if section in PAGES else "Inicio", PAGES)
    symbol = _choice(st, "chart", symbols[0] if symbols else "", symbols)
    timeframe = _choice(st, "tf", "M5", TIMEFRAMES)
    body = fragment(load(live_reader=panel_marks), section=tab, chart_symbol=symbol, chart_tf=timeframe)
    from execution.manual_close import cuenta1_manual_close_enabled, list_closes
    if cuenta1_manual_close_enabled(os.environ):
        from ui.liquid.accounts_panel import close_controls
        shown = load(live_reader=panel_marks)
        block = close_controls((shown.get("positions") or {}).get("rows"), list_closes(os.environ, cuenta="cuenta1"))
        if block:
            script_at = body.find("<script>")
            body = body[:script_at] + block + body[script_at:] if script_at >= 0 else body + block
    _draw(st, body)

    def _tick():
        _draw(st, live_island(load(live_reader=panel_marks)))

    # The fragment replaces only the data island. The chart keeps its pair and timeframe.
    paint = getattr(st, "fragment", None)
    if callable(paint):
        paint(run_every="20s")(_tick)()
    else:
        _tick()
