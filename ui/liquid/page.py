"""Streamlit entry for the Liquid Glass panel. Reads existing stores. Does not write them."""
from datetime import datetime, timezone
import logging

LOG = logging.getLogger("ai_floor.panel")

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
    """Vista en vivo. La foto del ciclo y, si se pide, el precio cacheado. Sin libro de ejemplo.

    ``snapshot={}`` is an explicit empty book (Cuenta 2). None still reads the cycle database.
    ``AI_FLOOR_PANEL_STATE=1`` reads one snapshot and does not call the broker.
    Unset keeps the cycle photo, the cached marks, and the chart feed exactly as on main.
    """
    import os
    from execution.chart_cache import FLAG as CHART_FLAG
    from execution.panel_state import FLAG as PANEL_FLAG
    from execution.panel_state import enabled as panel_enabled
    from ui.exness_present import _flags
    from ui.liquid.model import apply_chart_feed, apply_panel_state, build_dashboard
    from ui.liquid.snapshot import latest
    env = os.environ if env is None else env
    now = now or datetime.now(timezone.utc)
    health, errors = _system(now)
    flags = _flags(env)
    # ``snapshot={}`` is an explicit empty book. None still reads the cycle database.
    snap = latest(env) if snapshot is None else snapshot
    if panel_enabled(env):
        view = build_dashboard(env=env, now=now, flags=flags, account_reader=account_reader, book=book,
                               health=health, errors=errors, curve=curve, snapshot=snap, marks=None)
        return apply_panel_state(view, flags.get(PANEL_FLAG), now, env=env)
    marks = None
    if live_reader is not None:
        try:
            marks = live_reader(env, now)
        except Exception as exc:  # noqa: BLE001 - el panel sigue con la foto si la lectura viva falla
            from execution.panel_polish import polish_enabled
            if polish_enabled(env):
                LOG.warning("component=panel event=SNAPSHOT_READ_FAILED error_type=%s", type(exc).__name__)
            marks = None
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
.stApp, .stApp h1, .stApp h2, .stApp h3, .stApp p, .stApp button, .stApp input, .stApp label {
font-family: Inter, "Segoe UI", system-ui, sans-serif !important}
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
    try:
        from execution.account_env import account2_enabled
        from ui.liquid.accounts_panel import render_enabled
    except ImportError:
        account2_enabled = None
        render_enabled = None
    # The real helper requires the env. Calling it with no argument raises TypeError.
    if account2_enabled is not None and render_enabled is not None and account2_enabled(os.environ):
        return render_enabled(st, section)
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
    from execution.panel_state import enabled as panel_enabled
    if panel_enabled():
        return
    paint = getattr(st, "fragment", None)
    if callable(paint):
        paint(run_every="20s")(_tick)()
    else:
        _tick()


def start_numbers_loop(st, tick):
    """The 20 s island. It does not start when the shared snapshot already polls every 5 s."""
    from execution.panel_state import enabled as panel_enabled
    if panel_enabled():
        return False
    paint = getattr(st, "fragment", None)
    if callable(paint):
        paint(run_every="20s")(tick)()
    else:
        tick()
    return True
