"""London Asian-range breakout (USDJPY) and London 16:00 fix fade (GBPUSD, then EURUSD).

Off unless ``AI_FLOOR_SESSION_COMBO`` is exactly ``1`` and ``AI_FLOOR_BROKER`` is exactly ``exness``.
The flag never sends an order by itself: ``ExnessBroker`` still requires the real-execution double key.

Stop entries are emulated. The Exness pending-order page names types ``limit``, ``stop`` and ``sltp`` but not the
JSON field, so this module does not send a broker stop. It arms both prices and sends a market order only when
the bar that is open at ``at`` crosses one side and the live quote is through that side. A bar that already
closed does not open a trade. A bar that crosses both sides skips the day.

London entries are allowed only while ``at`` is in ``[02:00, 05:00)`` America/New_York. The fix entry is allowed
only in the first five minutes of the 16:00 Europe/London bar. Each leg is stored in the broker flag store
(``combo_lon_YYYY-MM-DD`` / ``combo_fix_YYYY-MM-DD``) so a restart, a time exit, or a stop cannot send that
day's trade again.

The fill is the live ask (LONG) or bid (SHORT). Stop stays at the other side of the range (London) or 30 pips
from that fill (fix). Take-profit is twice the real fill-to-stop distance. On the fix that is 2R of the stop
the position actually has, so the target moves if that stop moves. If the minimum lot would risk more than
the lesser of 1% and $5 at that distance, the trade is not sent.

An HTTP 200/202 from Exness is ``UNKNOWN`` (the body is an ack, not a fill). That ack is not a skip: the
position is read again until it is visible, and only then is the leg ``filled``. Until that read confirms
it, the leg stays ``submitted`` and nothing is logged as ``SIZE_SKIP`` or unfilled. With
``AI_FLOOR_ORPHAN_RECONCILE`` exactly ``1``, ``submitted`` after ``ack_unconfirmed`` is not terminal
for exits: the live book is read again and a single symbol, side, volume and open-time match is adopted,
including a ``done`` / ``skipped`` / ``cancelled`` leg inside its session window. Volume must agree
within half a lot step. Two matches alert and close nothing. A non-combo comment is left alone. A
truncated ``combo-f`` / ``combo-fi`` can still match. ``AI_FLOOR_ORPHAN_AUTOCLOSE`` exactly ``1`` may
close one unlinked ticket that does match the volume, at most three times. Both flags are off otherwise,
and then this path sends no close. If the book already shows that fill, the leg stays ``filled`` with
its id and exit time: it is not put back to ``armed``. A ``False`` return from ``_commit`` always logs
``COMMIT_ABORTED`` and a reason. A position that
is open still gets an ``sltp`` order when its stop (and take-profit, when the leg has one) is missing,
even if the position id was not stored. The 11:00 ET exit closes the live ticket, including when
``combo_lon`` has no id. If that path did not close, ``_close_london_by_book`` reads the broker book and
closes the matching USDJPY. Each cycle also closes a ``combo-fix-`` or ``combo-lon-`` position that is
already past its exit, and records a combo position that left the book by reading the closing deal.
"""
from collections.abc import Mapping
from datetime import datetime, time, timedelta
from decimal import Decimal
import json
import logging
import time as time_mod
from zoneinfo import ZoneInfo

from execution.exness_sizing import RISK_FRACTION_CAP, account_risk_cap, capped_lots
from execution.live_book import explicit_non_combo, live_open_positions, position_ticket, row_field, volumes_match


LOG = logging.getLogger("ai_floor.session_combo")
try:
    from execution.account_log import install_account_filter
    install_account_filter()
except Exception:  # noqa: BLE001 - logging must not block the combo
    pass
NY = ZoneInfo("America/New_York")
LONDON = ZoneInfo("Europe/London")
FLAG = "AI_FLOOR_SESSION_COMBO"
BROKER_FLAG = "AI_FLOOR_BROKER"
# Both off unless the value is exactly ``1``. Off keeps the pre-reconcile book path.
ORPHAN_RECONCILE_FLAG = "AI_FLOOR_ORPHAN_RECONCILE"
ORPHAN_AUTOCLOSE_FLAG = "AI_FLOOR_ORPHAN_AUTOCLOSE"
_ORPHAN_CLOSE_CAP = 3
FIX_PIPS = Decimal("15")
FIX_SL_PIPS = Decimal("30")
FIX_HOLD = timedelta(minutes=30)
FIX_TOLERANCE = timedelta(minutes=5)
PIP = {"USDJPY": Decimal("0.01"), "EURUSD": Decimal("0.0001"), "GBPUSD": Decimal("0.0001")}
# Combo pip math stays on PIP. CADJPY bars are Account 2 D1 only; M5Bar still rejects anything else.
BAR_SYMBOLS = frozenset(PIP) | {"CADJPY"}
LONDON_SYMBOL = "USDJPY"
FIX_SYMBOLS = ("GBPUSD", "EURUSD")
_FIELDS = ("status", "client_id", "exit_at", "exited", "symbol", "side", "logged_range",
           "position_id", "volume", "opened_at", "stop", "target", "sltp_sent", "sltp_target",
           "protection_after", "protection_retry_done", "protection_close_done",
           "protection_miss_reads", "protection_unknown", "protection_unknown_retries",
           "entry", "exit_price", "pnl", "exit_reason", "exit_unknown_seen",
           "book_alert", "entry_logged", "close_requested", "overdue_critical")
_MATCH_SECONDS = 120
_TERMINAL = ("filled", "skipped", "cancelled", "done", "submitted")
_FILL_POLLS = 5
_SLTP_ATTEMPTS = 3
# Real pauses between fill re-reads. The first read is immediate; later ones back off.
_FILL_PAUSE_S = (0.2, 0.4, 0.8, 1.6)
# The 7-hour window is 84 M5 bars. The first and the last alone are not a range.
MIN_RANGE_BARS = 3


def combo_enabled(env):
    return env.get(FLAG) == "1" and str(env.get(BROKER_FLAG) or "").strip().lower() == "exness"


def orphan_reconcile_enabled(env):
    """Exact ``1`` links a live book position onto a leg. Anything else is off.

    ``os.environ`` is a mapping, not a ``dict``. Account 1 passes that object.
    """
    return isinstance(env, Mapping) and env.get(ORPHAN_RECONCILE_FLAG) == "1"


def orphan_autoclose_enabled(env):
    """Exact ``1`` may close one unlinked ticket. Off never sends that close."""
    return isinstance(env, Mapping) and env.get(ORPHAN_AUTOCLOSE_FLAG) == "1"


def entry_window(at):
    """True while an entry can still be on time: London ``[02:00, 05:00)`` New York, or the fix's first 5 minutes."""
    if not _aware(at):
        return False
    ny = _ny(at)
    if ny.weekday() < 5 and time(2, 0) <= ny.time() < time(5, 0):
        return True
    lon = _lon(at)
    return lon.weekday() < 5 and time(16, 0) <= lon.time() < time(16, 5)


def _aware(at):
    return isinstance(at, datetime) and at.tzinfo is not None and at.utcoffset() is not None


class M5Bar:
    def __init__(self, open_time, open_, high, low, close, symbol):
        if not _aware(open_time):
            raise ValueError("bar open_time must be timezone-aware")
        if symbol not in BAR_SYMBOLS:
            raise ValueError("symbol")
        self.open_time = open_time
        self.open = open_
        self.high = high
        self.low = low
        self.close = close
        self.symbol = symbol


def pip_size(symbol):
    return PIP.get(symbol)


def range_window(day):
    """``[19:00 NY on the previous date, 02:00 NY on day)``."""
    start = datetime.combine(day - timedelta(days=1), time(19, 0), tzinfo=NY)
    end = datetime.combine(day, time(2, 0), tzinfo=NY)
    return start, end


def _ny(at):
    return at.astimezone(NY)


def _lon(at):
    return at.astimezone(LONDON)


def _floor_m5(at, zone):
    local = at.astimezone(zone).replace(second=0, microsecond=0)
    return local.replace(minute=(local.minute // 5) * 5)


def asian_range(bars, day, symbol=LONDON_SYMBOL):
    """``(high, low, bars, reason)``. Missing the 19:00 bar, the 01:55 bar, or all but those two is incomplete.

    Incomplete is not final. The runner keeps asking until 05:00 NY, then skips.
    """
    start, end = range_window(day)
    chosen = [bar for bar in bars if bar.symbol == symbol and start <= _ny(bar.open_time) < end]
    if not chosen:
        return None, None, (), "range_incomplete"
    last_open = end - timedelta(minutes=5)
    if len(chosen) < MIN_RANGE_BARS:
        return None, None, tuple(chosen), "range_incomplete"
    if not any(_ny(bar.open_time) == start for bar in chosen):
        return None, None, tuple(chosen), "range_incomplete"
    if not any(_ny(bar.open_time) == last_open for bar in chosen):
        return None, None, tuple(chosen), "range_incomplete"
    high = max(bar.high for bar in chosen)
    low = min(bar.low for bar in chosen)
    if high <= low:
        return None, None, tuple(chosen), "range_flat"
    return high, low, tuple(chosen), None


def spans_both(bar, high, low):
    return bar.high >= high and bar.low <= low


def london_fill(bars, day, high, low, symbol=LONDON_SYMBOL):
    """``(None, reason)`` when a 02:00-05:00 bar spans both sides. Never returns a historical entry."""
    start = datetime.combine(day, time(2, 0), tzinfo=NY)
    end = datetime.combine(day, time(5, 0), tzinfo=NY)
    for bar in bars:
        if bar.symbol != symbol:
            continue
        opened = _ny(bar.open_time)
        if start <= opened < end and spans_both(bar, high, low):
            return None, "both_sides_one_bar"
    return None, None


def live_cross(bar, high, low):
    """Side touched by the bar that is open now, or a skip when that bar spans both."""
    if bar is None:
        return None, None
    if spans_both(bar, high, low):
        return None, "both_sides_one_bar"
    if bar.high >= high:
        return "LONG", None
    if bar.low <= low:
        return "SHORT", None
    return None, None


def fix_move(bars, symbol, at):
    """``(side, move)`` inside the 16:00 entry window, else ``incomplete`` / ``below`` / ``closed``."""
    pip = pip_size(symbol)
    if pip is None or not _aware(at):
        return "closed"
    day = _lon(at).date()
    start_at = datetime.combine(day, time(15, 45), tzinfo=LONDON)
    last_at = datetime.combine(day, time(15, 55), tzinfo=LONDON)
    entry_at = datetime.combine(day, time(16, 0), tzinfo=LONDON)
    if not entry_at <= _lon(at) < entry_at + FIX_TOLERANCE:
        return "closed"
    own = [bar for bar in bars if bar.symbol == symbol]
    opened = next((bar for bar in own if _lon(bar.open_time) == start_at), None)
    closed = next((bar for bar in own if _lon(bar.open_time) == last_at), None)
    if opened is None or closed is None:
        return "incomplete"
    move = (closed.close - opened.open) / pip
    if abs(move) < FIX_PIPS:
        return "below"
    return ("SHORT" if move > 0 else "LONG"), move


def target_at_two_r(entry, stop, side):
    """TP a 2R: el doble de la distancia real entre la entrada y el SL. None si el SL no está del lado correcto."""
    if side not in ("LONG", "SHORT") or not isinstance(entry, Decimal) or not isinstance(stop, Decimal):
        return None
    if not entry.is_finite() or not stop.is_finite() or entry <= 0 or stop <= 0:
        return None
    distance = entry - stop if side == "LONG" else stop - entry
    if distance <= 0:
        return None
    return entry + distance * 2 if side == "LONG" else entry - distance * 2


def fix_prices(fill, side, symbol):
    """SL de 30 pips y TP a 2R de esa distancia, no un número fijo de pips."""
    pip = pip_size(symbol)
    if pip is None or side not in ("LONG", "SHORT") or not isinstance(fill, Decimal):
        return None, None
    distance = FIX_SL_PIPS * pip
    stop = fill - distance if side == "LONG" else fill + distance
    return stop, target_at_two_r(fill, stop, side)


def fix_signal(bars, symbol, at):
    """``(side, move, entry_at)`` or None. Entry is allowed only in ``[16:00, 16:05)`` London."""
    outcome = fix_move(bars, symbol, at)
    if not isinstance(outcome, tuple):
        return None
    side, move = outcome
    entry_at = datetime.combine(_lon(at).date(), time(16, 0), tzinfo=LONDON)
    return side, move, entry_at


def size_for_cap(equity, balance, entry, stop, spec, currency="USD", env=None):
    """Budget is the lesser of 1% of equity, 1% of balance, and the currency cap. ``entry`` is the fill.

    ``AI_FLOOR_UNIFIED_SIZING`` exact ``1`` on ``env`` also clamps to ``volume_max``. Any other value keeps
    the formula below.
    """
    cap = account_risk_cap(currency, env)
    if cap is None:
        return Decimal(0), "currency_unsupported"
    return capped_lots(equity, balance, entry, stop, spec, usd_cap=cap, currency=currency, env=env)


def _log(event, **detail):
    parts = " ".join(f"{key}={value}" for key, value in detail.items() if value is not None)
    LOG.info("component=session_combo event=%s%s%s", event, " " if parts else "", parts)


def _blank():
    return {"status": "pending", "client_id": None, "exit_at": None, "exited": False,
            "symbol": None, "side": None, "logged_range": False, "position_id": None,
            "volume": None, "opened_at": None, "stop": None, "target": None, "entry": None,
            "exit_price": None, "pnl": None, "exit_reason": None, "exit_unknown_seen": False, "sltp_sent": None,
            "protection_after": None, "protection_retry_done": False, "protection_close_done": False,
            "protection_miss_reads": 0}


class _SendResult:
    """In-process stand-in when the broker was not called."""

    def __init__(self, status, reason):
        self.status = status
        self.reason = reason
        self.broker_ref = None


def _same_price(left, right):
    """Igual a un punto de GBP (0.00001). Sirve para no reenviar un TP que el broker ya redondeó."""
    if left is None or right is None:
        return False
    return abs(left - right) <= Decimal("0.000005")


def _as_decimal(value):
    if isinstance(value, Decimal):
        return value if value.is_finite() else None
    if value is None or value == "":
        return None
    try:
        out = Decimal(str(value))
    except (ArithmeticError, ValueError):
        return None
    return out if out.is_finite() else None


def _parse_stamp(value):
    """Datetime con zona, o None si viene vacío, naive o ilegible."""
    if isinstance(value, datetime):
        return value if _aware(value) else None
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    return parsed if _aware(parsed) else None


def _row_open_time(row):
    """Hora de apertura de una posición. ``open_time`` vacío no cuenta como hora."""
    for name in ("opened_at", "open_time"):
        raw = row.get(name) if isinstance(row, dict) else getattr(row, name, None)
        if raw is None or raw is False or (isinstance(raw, str) and not raw.strip()):
            continue
        return _parse_stamp(raw)
    return None


def london_book_count(state, positions, linked, at, asked=()):
    """USDJPY que coinciden con la pata de Londres.

    Un ``open_time`` vacío o ausente no entra en la ventana: no se cuenta ni tumba el ciclo.
    Respaldo: sin hora, el ticket solo cuenta si una orden ``sltp`` lo liga.
    """
    if not _aware(at) or not isinstance(state, dict):
        return []
    local = _ny(at)
    side = state.get("side")
    if side not in ("LONG", "SHORT"):
        return []
    window_start = datetime.combine(local.date(), time(2, 0), tzinfo=NY)
    window_end = datetime.combine(local.date(), time(5, 0), tzinfo=NY)
    opened_flag = _parse_stamp(state.get("opened_at"))
    linked = {str(item) for item in linked or ()}
    asked = {str(item) for item in asked or ()}
    matches = []
    for row in positions or ():
        symbol = row.get("symbol") if isinstance(row, dict) else getattr(row, "symbol", None)
        row_side = row.get("side") if isinstance(row, dict) else getattr(row, "side", None)
        ticket = row.get("ticket") if isinstance(row, dict) else getattr(row, "ticket", None)
        if symbol != LONDON_SYMBOL or row_side != side or str(ticket) in asked:
            continue
        comment = row.get("comment") if isinstance(row, dict) else getattr(row, "comment", None)
        if _london_exit_due(comment, at):
            continue
        opened = _row_open_time(row)
        in_window = opened is not None and window_start <= opened.astimezone(NY) < window_end
        near_flag = False
        if opened is not None and opened_flag is not None:
            try:
                near_flag = abs((opened - opened_flag).total_seconds()) <= _MATCH_SECONDS
            except (TypeError, OverflowError, ValueError):
                near_flag = False
        by_link = str(ticket) in linked
        if (in_window and (near_flag or by_link)) or (opened is None and by_link):
            matches.append(row)
    return matches


def fix_book_count(state, positions, linked, at, asked=()):
    """Fix-leg positions that match the flag. The comment is not required.

    A blank comment is the live Exness snapshot. The open time must sit in the
    16:00 London window and within two minutes of the flag, or an ``sltp`` order
    must link the ticket. A ``combo-lon-`` comment is left to the London path.
    """
    if not _aware(at) or not isinstance(state, dict):
        return []
    symbol = state.get("symbol")
    side = state.get("side")
    if symbol not in FIX_SYMBOLS or side not in ("LONG", "SHORT"):
        return []
    opened_flag = _parse_stamp(state.get("opened_at"))
    linked = {str(item) for item in linked or ()}
    asked = {str(item) for item in asked or ()}
    matches = []
    for row in positions or ():
        row_symbol = row.get("symbol") if isinstance(row, dict) else getattr(row, "symbol", None)
        row_side = row.get("side") if isinstance(row, dict) else getattr(row, "side", None)
        ticket = row.get("ticket") if isinstance(row, dict) else getattr(row, "ticket", None)
        if row_symbol != symbol or row_side != side or str(ticket) in asked:
            continue
        comment = str((row.get("comment") if isinstance(row, dict) else getattr(row, "comment", None)) or "")
        if comment.startswith("combo-lon-"):
            continue
        if comment and not comment.startswith("combo-fix-") and not comment.startswith("combo-f"):
            continue
        opened = _row_open_time(row)
        near_flag = False
        if opened is not None and opened_flag is not None:
            try:
                near_flag = abs((opened - opened_flag).total_seconds()) <= _MATCH_SECONDS
            except (TypeError, OverflowError, ValueError):
                near_flag = False
        by_link = str(ticket) in linked
        in_window = False
        if opened is not None:
            local = opened.astimezone(LONDON)
            start = datetime.combine(local.date(), time(16, 0), tzinfo=LONDON)
            in_window = start <= local < start + FIX_TOLERANCE
        if (in_window and (near_flag or by_link)) or (opened is None and by_link):
            # When the flag stored a volume, a different lot size is a different ticket.
            # A missing flag volume cannot invent a size; the window and the link still match.
            wanted = _as_decimal(state.get("volume"))
            if wanted is not None:
                raw = row.get("volume") if isinstance(row, dict) else getattr(row, "volume", None)
                have = raw if isinstance(raw, Decimal) else _as_decimal(raw)
                if not volumes_match(wanted, have):
                    continue
            matches.append(row)
    return matches


def _comment_day(comment, marker):
    text = str(comment or "")
    if not text.startswith(marker):
        return None
    try:
        return datetime.strptime(text[len(marker):len(marker) + 10], "%Y-%m-%d").date()
    except ValueError:
        return None


def _london_exit_due(comment, at):
    """True when ``comment`` is ``combo-lon-YYYY-MM-DD-...`` and ``at`` is at or after 11:00 ET that day."""
    day = _comment_day(comment, "combo-lon-")
    if day is None or not _aware(at):
        return False
    return at >= datetime.combine(day, time(11, 0), tzinfo=NY)


def _opened_stamp(value):
    if _aware(value):
        return value
    return _parse_stamp(value)


def _fix_exit_at(comment, row, state=None):
    """When the position has no open time, use the flag, then the date in the client id.

    The client id only carries the London date. That date's 16:00 plus ``FIX_HOLD`` is the
    last fallback. None when the deadline still cannot be computed.
    """
    opened = _opened_stamp(getattr(row, "opened_at", None) if row is not None else None)
    if opened is None and isinstance(state, dict):
        opened = _opened_stamp(state.get("opened_at"))
    if opened is not None:
        return opened + FIX_HOLD
    if isinstance(state, dict):
        stored = _opened_stamp(state.get("exit_at"))
        if stored is not None:
            return stored
    day = _comment_day(comment, "combo-fix-")
    if day is None:
        return None
    return datetime.combine(day, time(16, 0), tzinfo=LONDON) + FIX_HOLD


def _combo_binding(comment, row, state=None):
    """``(flag key, exit reason, exit_at)`` for a combo client id, or None.

    Fix exit is the open time plus ``FIX_HOLD`` when that time is known. London is 11:00 ET.
    """
    fix_day = _comment_day(comment, "combo-fix-")
    if fix_day is not None:
        return fix_key(fix_day), "fix_30m", _fix_exit_at(comment, row, state)
    lon_day = _comment_day(comment, "combo-lon-")
    if lon_day is not None:
        return london_key(lon_day), "london_1100", datetime.combine(lon_day, time(11, 0), tzinfo=NY)
    return None


def _volume_equal(state, row):
    """True when both sides have a volume and they agree within half a lot step."""
    wanted = _as_decimal(state.get("volume") if isinstance(state, dict) else None)
    raw = row_field(row, "volume")
    have = raw if isinstance(raw, Decimal) else _as_decimal(raw)
    return volumes_match(wanted, have)


def _near_leg_time(state, row):
    """Open time within ``_MATCH_SECONDS`` of the leg. A missing stamp is not a match."""
    opened = state.get("opened_at") if isinstance(state, dict) else None
    if isinstance(opened, str):
        opened = _parse_stamp(opened)
    stamp = _row_open_time(row)
    if not isinstance(opened, datetime) or stamp is None:
        return False
    try:
        return abs((stamp - opened).total_seconds()) <= _MATCH_SECONDS
    except (TypeError, OverflowError, ValueError):
        return False


def _in_key_window(key, row):
    """True when the position opened inside that leg's entry window."""
    stamp = _row_open_time(row)
    if stamp is None or not isinstance(key, str):
        return False
    if key.startswith("combo_fix_"):
        try:
            day = datetime.strptime(key[len("combo_fix_"):], "%Y-%m-%d").date()
        except ValueError:
            return False
        start = datetime.combine(day, time(16, 0), tzinfo=LONDON)
        local = stamp.astimezone(LONDON)
        return start <= local < start + FIX_TOLERANCE
    if key.startswith("combo_lon_"):
        try:
            day = datetime.strptime(key[len("combo_lon_"):], "%Y-%m-%d").date()
        except ValueError:
            return False
        start = datetime.combine(day, time(2, 0), tzinfo=NY)
        end = datetime.combine(day, time(5, 0), tzinfo=NY)
        local = stamp.astimezone(NY)
        return start <= local < end
    return False


def _position_matches_leg(state, row):
    """Symbol, side, volume and open time. The comment is not read."""
    if not isinstance(state, dict) or explicit_non_combo(row):
        return False
    symbol, side = state.get("symbol"), state.get("side")
    if not symbol or side not in ("LONG", "SHORT"):
        return False
    if row_field(row, "symbol") != symbol or row_field(row, "side") != side:
        return False
    if not _volume_equal(state, row) or not _near_leg_time(state, row):
        return False
    return True


def london_key(day):
    return f"combo_lon_{day.isoformat()}"


def fix_key(day):
    return f"combo_fix_{day.isoformat()}"


class SessionCombo:
    def __init__(self, broker, store=None, sleep=None):
        self._broker = broker
        self._store = store if store is not None else broker.flag_store
        self._phase = {}
        self._logged_bars = False
        self._sltp_attempts = {}
        self._sltp_sent = set()
        self._asked_usdjpy = set()
        self._overdue_track = {}
        self._exit_unknown_seen = set()
        self._orphan_alerted = set()
        self._orphan_attempts = {}
        self._sleep = time_mod.sleep if sleep is None else sleep

    def tick(self, at, bars):
        if not _aware(at):
            return
        self._load_recent(at)
        self._reconcile_live_book(at)
        self._reconcile_absent()
        self._touch_desk(at)
        self._reconcile_submitted()
        self._exits(at)
        try:
            if not bars and entry_window(at):
                if not self._logged_bars:
                    self._logged_bars = True
                    _log("SESSION_COMBO_NO_BARS", reason="m5_unavailable")
                return
            if self._position_open() or not self._fresh():
                return
            self._london(at, bars)
            if self._position_open():
                return
            self._fix(at, bars)
        finally:
            self._reconcile_live_book(at)
            self._adopt_open_combo()

    def _load_recent(self, at):
        ny_day = _ny(at).date()
        lon_day = _lon(at).date()
        for key in (london_key(ny_day), london_key(ny_day - timedelta(days=1)),
                    fix_key(lon_day), fix_key(lon_day - timedelta(days=1))):
            self._leg(key)

    def _leg(self, key):
        if key in self._phase:
            return self._phase[key]
        state = _blank()
        raw = self._read_flag(key)
        if raw:
            try:
                parsed = json.loads(raw)
            except (TypeError, ValueError):
                parsed = None
            if not isinstance(parsed, dict) or parsed.get("status") not in (
                    "pending", "armed", "submitted", "filled", "skipped", "cancelled", "done"):
                state["status"] = "done"
                _log("SIZE_SKIP", reason="state_unreadable")
                self._phase[key] = state
                self._put(key, state)
                return state
            for field in _FIELDS:
                if field in parsed:
                    state[field] = parsed[field]
            state["exit_at"] = _parse_stamp(state.get("exit_at"))
            state["opened_at"] = _parse_stamp(state.get("opened_at"))
            state["protection_after"] = _parse_stamp(state.get("protection_after"))
            state["exited"] = bool(state["exited"])
            state["logged_range"] = bool(state["logged_range"])
            state["protection_retry_done"] = bool(state.get("protection_retry_done"))
            state["protection_close_done"] = bool(state.get("protection_close_done"))
            state["protection_unknown"] = bool(state.get("protection_unknown"))
            try:
                state["protection_unknown_retries"] = int(state.get("protection_unknown_retries") or 0)
            except (TypeError, ValueError):
                state["protection_unknown_retries"] = 0
            sent = state.get("sltp_sent")
            if sent:
                self._sltp_sent.add(sent)
        self._phase[key] = state
        return state

    def _read_flag(self, key):
        try:
            return self._store.get_flag(key)
        except Exception:  # noqa: BLE001
            return None

    def _put(self, key, state):
        payload = dict(state)
        for field in ("exit_at", "opened_at", "protection_after"):
            if isinstance(payload.get(field), datetime):
                payload[field] = payload[field].isoformat()
        self._store.set_flag(key, json.dumps(payload, sort_keys=True))

    def _persist_exit(self, key, state, ticket=None):
        """Store deal entry, exit_price and pnl when missing. A failed GET does not undo the close."""
        try:
            from execution.combo_history import remember_exit
            remember_exit(state, ticket, key=key, broker=self._broker)
        except Exception:  # noqa: BLE001
            _log("HISTORY_BACKFILL", status="failed", reason="read_failed",
                 account=self._account_role())
        self._put(key, state)

    def _reconcile_submitted(self):
        for key, state in list(self._phase.items()):
            if state["status"] != "submitted":
                continue
            try:
                kind, row = self._locate(state)
            except Exception:  # noqa: BLE001
                continue
            if kind == "held":
                self._settle_fill(state, row)
                state["status"] = "filled"
                self._note_ack_adopted(state, row)
                self._put(key, state)
                continue
            if kind == "gone":
                state["status"] = "done"
                state["exited"] = True
                self._persist_exit(key, state, state.get("position_id"))
                continue
            # Not confirmed. Stay submitted: do not SIZE_SKIP and do not mark the leg unfilled.

    def _fresh(self):
        try:
            return bool(self._broker.note_link())
        except Exception:  # noqa: BLE001
            return False

    def _position_open(self):
        """True when a position or a resting entry is open. A leftover ``sltp`` order is not an entry."""
        try:
            if self._broker.open_trades():
                return True
            return any(getattr(order, "kind", "") != "sltp" for order in self._broker.pending_orders())
        except Exception:  # noqa: BLE001
            return True

    def enter_shared(self, signal, at):
        """Open cuenta 1's signal on this book. Lots use this account's equity. No second signal is priced."""
        if not isinstance(signal, dict) or signal.get("action") != "enter" or not _aware(at):
            return {"status": "skip", "signal_id": None if not isinstance(signal, dict) else signal.get("signal_id")}
        kind, symbol, side = signal.get("kind"), signal.get("symbol"), signal.get("side")
        if kind not in ("london", "fix") or side not in ("LONG", "SHORT") or not isinstance(symbol, str):
            return {"status": "skip", "signal_id": signal.get("signal_id")}
        fill = self._fill_price(symbol, side)
        if fill is None:
            return {"status": "rejected", "signal_id": signal.get("signal_id"), "error": "quote_missing"}
        blocked = self._account2_block(kind, symbol, side)
        if blocked:
            return {"status": "rejected", "signal_id": signal.get("signal_id"), "error": blocked}
        if kind == "london":
            high, low = _as_decimal(signal.get("high")), _as_decimal(signal.get("low"))
            if high is None or low is None or high <= low:
                return {"status": "rejected", "signal_id": signal.get("signal_id"), "error": "range_missing"}
            if (side == "LONG" and fill < high) or (side == "SHORT" and fill > low):
                return {"status": "rejected", "signal_id": signal.get("signal_id"), "error": "not_through"}
            stop = low if side == "LONG" else high
            distance = fill - stop if side == "LONG" else stop - fill
            if distance <= 0:
                return {"status": "rejected", "signal_id": signal.get("signal_id"), "error": "entry_through_stop"}
            target = fill + distance * 2 if side == "LONG" else fill - distance * 2
            day = _ny(at).date()
            key = london_key(day)
            client = f"combo-lon-{day.isoformat()}-{side}"
            exit_at = datetime.combine(day, time(11, 0), tzinfo=NY)
        else:
            stop, target = fix_prices(fill, side, symbol)
            if stop is None or target is None:
                return {"status": "rejected", "signal_id": signal.get("signal_id"), "error": "price_invalid"}
            day = _lon(at).date()
            key = fix_key(day)
            client = f"combo-fix-{day.isoformat()}-{symbol}"
            exit_at = at + FIX_HOLD
        state = self._leg(key)
        if state["status"] in _TERMINAL:
            return {"status": "duplicate", "signal_id": signal.get("signal_id")}
        opened = self._commit(key, state, day, symbol, side, fill, stop, target, client, exit_at, at)
        if opened or state.get("status") == "filled":
            return {"status": "sent", "signal_id": signal.get("signal_id"), "ticket": state.get("position_id")}
        return {"status": "rejected", "signal_id": signal.get("signal_id"), "error": "not_filled"}

    def _london(self, at, bars):
        local = _ny(at)
        if local.weekday() >= 5:
            return
        day = local.date()
        key = london_key(day)
        state = self._leg(key)
        if state["status"] in _TERMINAL:
            return
        high, low, window, reason = asian_range(bars, day)
        if reason == "range_incomplete" and local.time() < time(5, 0):
            return
        if reason:
            _log("LONDON_OCO_SKIPPED", symbol=LONDON_SYMBOL, reason=reason)
            state["status"] = "skipped"
            self._put(key, state)
            return
        if not state["logged_range"]:
            _log("ASIAN_RANGE", symbol=LONDON_SYMBOL, high=format(high, "f"), low=format(low, "f"))
            state["logged_range"] = True
            self._put(key, state)
        if any(spans_both(bar, high, low) for bar in window):
            _log("LONDON_OCO_SKIPPED", symbol=LONDON_SYMBOL, reason="both_sides_one_bar")
            state["status"] = "skipped"
            self._put(key, state)
            return
        if local.time() < time(2, 0):
            return
        _side, skip = london_fill(bars, day, high, low)
        if skip:
            event = "LONDON_OCO_CANCELLED" if state["status"] == "armed" else "LONDON_OCO_SKIPPED"
            _log(event, symbol=LONDON_SYMBOL, reason=skip)
            state["status"] = "skipped"
            self._put(key, state)
            return
        if local.time() >= time(5, 0):
            _log("LONDON_OCO_CANCELLED", symbol=LONDON_SYMBOL, reason="unfilled_0500")
            state["status"] = "cancelled"
            self._put(key, state)
            return
        if state["status"] == "pending":
            _log("LONDON_OCO_PLACED", symbol=LONDON_SYMBOL, high=format(high, "f"), low=format(low, "f"),
                 mode="tick_cross")
            state["status"] = "armed"
            self._put(key, state)
        live = next((bar for bar in bars if bar.symbol == LONDON_SYMBOL and _ny(bar.open_time) == _floor_m5(at, NY)),
                    None)
        side, live_skip = live_cross(live, high, low)
        if live_skip:
            event = "LONDON_OCO_CANCELLED" if state["status"] == "armed" else "LONDON_OCO_SKIPPED"
            _log(event, symbol=LONDON_SYMBOL, reason=live_skip)
            state["status"] = "skipped"
            self._put(key, state)
            return
        if side is None:
            return
        fill = self._fill_price(LONDON_SYMBOL, side)
        if fill is None:
            _log("SIZE_SKIP", symbol=LONDON_SYMBOL, reason="quote_missing")
            return
        if (side == "LONG" and fill < high) or (side == "SHORT" and fill > low):
            return
        stop = low if side == "LONG" else high
        distance = fill - stop if side == "LONG" else stop - fill
        if distance <= 0:
            _log("SIZE_SKIP", symbol=LONDON_SYMBOL, reason="entry_through_stop")
            return
        target = fill + distance * 2 if side == "LONG" else fill - distance * 2
        client = f"combo-lon-{day.isoformat()}-{side}"
        exit_at = datetime.combine(day, time(11, 0), tzinfo=NY)
        self._commit(key, state, day, LONDON_SYMBOL, side, fill, stop, target, client, exit_at, at)

    def _fix(self, at, bars):
        local = _lon(at)
        if local.weekday() >= 5 or local.time() < time(16, 0):
            return
        day = local.date()
        key = fix_key(day)
        state = self._leg(key)
        if state["status"] in _TERMINAL:
            return
        if _lon(at) >= datetime.combine(day, time(16, 0), tzinfo=LONDON) + FIX_TOLERANCE:
            _log("FIX_SKIPPED", reason="window_closed")
            state["status"] = "skipped"
            state["exit_reason"] = "window_closed"
            self._put(key, state)
            return
        waiting = False
        signaled = False
        for symbol in FIX_SYMBOLS:
            if self._position_open():
                return
            outcome = fix_move(bars, symbol, at)
            if outcome == "incomplete":
                waiting = True
                break
            if outcome == "below":
                continue
            side, move = outcome
            signaled = True
            _log("FIX_SIGNAL", symbol=symbol, side=side, move_pips=format(move, "f"))
            fill = self._fill_price(symbol, side)
            if fill is None:
                _log("SIZE_SKIP", symbol=symbol, reason="quote_missing")
                return
            stop, target = fix_prices(fill, side, symbol)
            if stop is None or target is None:
                _log("SIZE_SKIP", symbol=symbol, reason="price_invalid")
                return
            client = f"combo-fix-{day.isoformat()}-{symbol}"
            if self._commit(key, state, day, symbol, side, fill, stop, target, client, at + FIX_HOLD, at):
                return
        if waiting or signaled:
            return
        _log("FIX_SKIPPED", reason="below_threshold")
        state["status"] = "skipped"
        state["exit_reason"] = "below_threshold"
        self._put(key, state)

    def _account2_block(self, kind, symbol, side):
        """Account 2 portfolio caps. Flag off returns None and does not read the book."""
        from execution.account2_controls import FIX_RISK, entry_block, portfolio_enabled
        env = getattr(self._broker, "_env", None)
        if not portfolio_enabled(env):
            return None
        try:
            book = self._broker._read()
        except Exception:  # noqa: BLE001
            return "book_unread"
        equity = None if book.balance is None else book.balance.equity
        spec = (book.specs or {}).get(symbol)
        contract = None if spec is None else getattr(spec, "contract_size", None)
        rate = None if spec is None else getattr(spec, "profit_rate", None)
        risk = FIX_RISK if kind == "fix" else FIX_RISK
        return entry_block(env, book.positions, strategy=kind, symbol=symbol, side=side,
                           new_risk=risk, equity=equity, contract=contract, profit_rate=rate)

    def _fill_price(self, symbol, side):
        try:
            book = self._broker._read()
        except Exception:  # noqa: BLE001
            return None
        slot = book.quotes.quote(symbol)
        if slot is None or slot.bid is None or slot.ask is None or slot.tick_at is None:
            return None
        return slot.ask if side == "LONG" else slot.bid

    def _commit(self, key, state, day, symbol, side, entry, stop, target, client_id, exit_at, opened_at):
        if state["status"] in _TERMINAL:
            return self._abort_commit("already_terminal", symbol)
        state.update(status="submitted", client_id=client_id, exit_at=exit_at, symbol=symbol, side=side,
                     exited=False, opened_at=opened_at, position_id=None, stop=format(stop, "f"),
                     entry=format(entry, "f"),
                     target=None if target is None else format(target, "f"))
        self._put(key, state)
        result, lots = self._send(day, symbol, side, entry, stop, target, client_id)
        if lots is not None:
            state["volume"] = format(lots, "f")
        status = getattr(result, "status", None)
        if status == "ACCEPTED":
            return self._finish_commit_fill(
                key, state, None, ticket=getattr(result, "broker_ref", None), lots=lots,
                opened_at=opened_at, exit_at=exit_at)
        if status == "UNKNOWN" and getattr(result, "reason", None) == "book_unread":
            # The read failed before any order. Stay armed only when the book does not already show the fill.
            held = self._held_on_book(state)
            if held is not None:
                return self._finish_commit_fill(key, state, held, lots=lots, opened_at=opened_at, exit_at=exit_at)
            state.update(status="armed", client_id=None, exit_at=None, symbol=None, side=None, position_id=None,
                         volume=None, opened_at=None, stop=None, target=None)
            self._put(key, state)
            return self._abort_commit("book_unread", symbol)
        if status == "UNKNOWN":
            kind, row = self._await_held(state)
            if kind != "held":
                row = self._held_on_book(state)
                kind = "held" if row is not None else kind
            if kind == "held" and row is not None:
                return self._finish_commit_fill(key, state, row, lots=lots, opened_at=opened_at, exit_at=exit_at)
            # Ack without a visible position yet. Keep the submitted leg and do not call it unfilled.
            # One more read of the live book: the fill can land after the poll and still before the abort.
            self._put(key, state)
            if _aware(opened_at):
                self._reconcile_live_book(opened_at)
            if state.get("status") == "filled" and state.get("position_id"):
                return True
            return self._abort_commit("ack_unconfirmed", symbol)
        try:
            kind, row = self._locate(state)
        except Exception:  # noqa: BLE001
            kind, row = "unknown", None
        if kind != "held":
            row = self._held_on_book(state)
            kind = "held" if row is not None else kind
        if kind == "held" and row is not None:
            return self._finish_commit_fill(key, state, row, lots=lots, opened_at=opened_at, exit_at=exit_at)
        state.update(status="armed", client_id=None, exit_at=None, symbol=None, side=None, position_id=None,
                     volume=None, opened_at=None, stop=None, target=None)
        self._put(key, state)
        return self._abort_commit("not_held", symbol)

    def _abort_commit(self, reason, symbol):
        """Every ``False`` return names why. The fill itself logs ``FIX_ENTRY``."""
        _log("COMMIT_ABORTED", reason=reason, symbol=symbol)
        return False

    def _orphan_env(self):
        env = getattr(self._broker, "_env", None)
        return env if isinstance(env, Mapping) else {}

    def _held_on_book(self, state):
        """Comment match, then one symbol/side/volume/time match when reconcile is on.

        Two economic matches are not a link. The flag off leaves only the comment.
        """
        trades = live_open_positions(self._broker)
        if not trades:
            return None
        client = str(state.get("client_id") or "")
        if client:
            for row in trades:
                if str(row_field(row, "comment") or "") == client:
                    return row
        if not orphan_reconcile_enabled(self._orphan_env()):
            return None
        matches = [row for row in trades if _position_matches_leg(state, row)]
        if len(matches) == 1:
            return matches[0]
        return None

    def _finish_commit_fill(self, key, state, row, ticket=None, lots=None, opened_at=None, exit_at=None):
        """The broker position is open. Keep ``filled``, the id, and the exit. Do not go back to ``armed``."""
        if exit_at is not None:
            state["exit_at"] = exit_at
        if opened_at is not None:
            state["opened_at"] = opened_at
        if row is not None:
            if getattr(row, "ticket", None):
                state["position_id"] = row.ticket
            if getattr(row, "symbol", None):
                state["symbol"] = row.symbol
            if getattr(row, "side", None) in ("LONG", "SHORT"):
                state["side"] = row.side
            opened = getattr(row, "opened_at", None)
            if _aware(opened):
                state["opened_at"] = opened
        elif ticket:
            state["position_id"] = ticket
        state["status"] = "filled"
        state["exited"] = False
        try:
            self._settle_fill(state, row, ticket=ticket or state.get("position_id"), lots=lots,
                              opened_at=state.get("opened_at"))
        except Exception:  # noqa: BLE001 - the fill is real even if the flag write is not
            _log("COMMIT_BOOKKEEPING", reason="settle_failed", symbol=state.get("symbol"))
        state["status"] = "filled"
        state["exited"] = False
        if not state.get("position_id") and ticket:
            state["position_id"] = ticket
        if str(state.get("client_id") or "").startswith("combo-fix-") and _aware(state.get("opened_at")):
            state["exit_at"] = state["opened_at"] + FIX_HOLD
        elif exit_at is not None and state.get("exit_at") is None:
            state["exit_at"] = exit_at
        self._log_fix_entry(state)
        try:
            self._put(key, state)
        except Exception:  # noqa: BLE001
            _log("COMMIT_BOOKKEEPING", reason="flag_write_failed", symbol=state.get("symbol"))
        return True

    def _log_fix_entry(self, state):
        """One ``FIX_ENTRY`` per leg. Adopt and commit share this so a fill is not logged twice."""
        if not str(state.get("client_id") or "").startswith("combo-fix-") or state.get("entry_logged"):
            return
        state["entry_logged"] = True
        _log("FIX_ENTRY", symbol=state.get("symbol"), side=state.get("side"))

    def _send(self, day, symbol, side, entry, stop, target, client_id):
        try:
            book = self._broker._read()
        except Exception:  # noqa: BLE001 - the order was not sent; the leg stays retryable
            _log("ORDER_UNREAD", symbol=symbol, status="UNKNOWN", reason="book_unread")
            return _SendResult("UNKNOWN", "book_unread"), None
        broker_env = getattr(self._broker, "_env", None)
        if book.balance is None or account_risk_cap(book.balance.currency, broker_env) is None:
            _log("SIZE_SKIP", symbol=symbol, reason="currency_unsupported")
            return None, None
        lots, reason = size_for_cap(book.balance.equity, book.balance.balance, entry, stop, book.specs.get(symbol),
                                    book.balance.currency, env=broker_env)
        if reason:
            _log("SIZE_SKIP", symbol=symbol, reason=reason)
            return None, None
        # TP stays 2R of the SL being sent, so the market order already carries that target.
        two_r = target_at_two_r(entry, stop, side)
        if two_r is not None:
            target = two_r
        result = self._broker.open_market(symbol=symbol, side=side, quantity=lots, entry=entry, stop=stop,
                                           target=target, client_id=client_id,
                                           source_run_id=f"session-combo-{day}", risk_fraction=RISK_FRACTION_CAP)
        if getattr(result, "status", None) == "REJECTED":
            _log("SIZE_SKIP", symbol=symbol, reason=getattr(result, "reason", None) or "not_accepted")
        return result, lots

    def _adopt(self, state, row, ticket=None, lots=None, opened_at=None):
        if row is not None:
            state["position_id"] = row.ticket
            state["symbol"] = row.symbol
            state["side"] = row.side
            state["volume"] = format(row.volume, "f")
            if getattr(row, "opened_at", None) is not None:
                state["opened_at"] = row.opened_at
            return row
        if ticket:
            state["position_id"] = ticket
        if lots is not None:
            state["volume"] = format(lots, "f")
        if opened_at is not None and state.get("opened_at") is None:
            state["opened_at"] = opened_at
        if not state.get("position_id"):
            return None
        try:
            trades = self._positions()
        except Exception:  # noqa: BLE001
            return None
        for item in trades:
            if item.ticket == state["position_id"]:
                return self._adopt(state, item)
        return None

    def _positions(self, fresh=False):
        """Open positions. ``fresh`` bypasses the manage-cycle cache after an ack that just cleared it."""
        if fresh:
            read = getattr(self._broker, "_read", None)
            if read is not None:
                return list(read(fresh=True).positions)
        return list(self._broker.open_trades())

    def _await_held(self, state):
        """Re-read until the position is visible. ``gone`` is only returned when a stored id is absent.

        Reads after the first one wait (0.2 s, then 0.4, 0.8, 1.6). A tight loop was reading the same
        snapshot before the ack became a position.
        """
        last = ("unknown", None)
        for attempt in range(_FILL_POLLS):
            if attempt:
                self._sleep(_FILL_PAUSE_S[attempt - 1])
            try:
                kind, row = self._locate(state, fresh=True)
            except Exception:  # noqa: BLE001
                return "unknown", None
            if kind in ("held", "gone"):
                return kind, row
            last = (kind, row)
        return last

    def _settle_fill(self, state, row, ticket=None, lots=None, opened_at=None):
        bound = row
        try:
            bound = self._adopt(state, row, ticket=ticket, lots=lots, opened_at=opened_at) or row
        except Exception:  # noqa: BLE001 - protection does not wait for the flag write
            if row is not None and not state.get("position_id"):
                state["position_id"] = getattr(row, "ticket", None)
            bound = row
        price = getattr(bound, "price", None)
        if isinstance(price, Decimal) and price.is_finite():
            state["entry"] = format(price, "f")
        self._ensure_protection(state, bound)

    def _retarget_fix(self, state, row):
        """El TP del Fix queda a 2R del SL que la posición tiene ahora. No envía la orden."""
        if not str(state.get("client_id") or "").startswith("combo-fix-"):
            return
        entry = getattr(row, "price", None) if row is not None else None
        if not isinstance(entry, Decimal) or not entry.is_finite() or entry <= 0:
            entry = _as_decimal(state.get("entry"))
        stop = getattr(row, "stop", None) if row is not None else None
        if not isinstance(stop, Decimal) or not stop.is_finite() or stop <= 0:
            stop = _as_decimal(state.get("stop"))
        side = state.get("side") or (getattr(row, "side", None) if row is not None else None)
        target = target_at_two_r(entry, stop, side)
        if target is None:
            return
        state["entry"] = format(entry, "f")
        state["stop"] = format(stop, "f")
        state["target"] = format(target, "f")

    def _account_role(self):
        """cuenta2 only when the existing role env is exactly that; otherwise cuenta1."""
        env = getattr(self._broker, "_env", None) or {}
        return "cuenta2" if str(env.get("AI_FLOOR_ACCOUNT_ROLE") or "") == "cuenta2" else "cuenta1"

    def _protection_fields(self, state, ticket, stop):
        price = stop if isinstance(stop, Decimal) else _as_decimal(stop)
        return {"symbol": None if state is None else state.get("symbol"),
                "ticket": ticket, "account": self._account_role(),
                "stop": None if price is None else format(price, "f")}

    def _ensure_protection(self, state, row):
        """Coloca el sltp si falta el stop. Un SL ya correcto no se reemplaza solo porque el TP no es 2R."""
        planned_stop = _as_decimal(state.get("stop"))
        self._retarget_fix(state, row)
        stop = _as_decimal(state.get("stop"))
        target = _as_decimal(state.get("target"))
        ticket = getattr(row, "ticket", None) if row is not None else state.get("position_id")
        if not ticket or stop is None:
            return
        seen_stop = getattr(row, "stop", None) if row is not None else None
        seen_target = getattr(row, "target", None) if row is not None else None
        fix = str(state.get("client_id") or "").startswith("combo-fix-")
        if seen_stop is not None and planned_stop is not None and _same_price(seen_stop, planned_stop):
            return
        if seen_stop is not None and target is None:
            return
        if seen_stop is not None and seen_target is not None and (not fix or _same_price(seen_target, target)):
            return
        if fix and _same_price(_as_decimal(state.get("sltp_target")), target):
            return
        if self._sltp_attempts.get(ticket, 0) >= _SLTP_ATTEMPTS:
            return
        if not fix and self._sltp_remembered(ticket):
            return
        attempt = self._sltp_attempts.get(ticket, 0) + 1
        self._sltp_attempts[ticket] = attempt
        try:
            result = self._broker.replace_protection(ticket, stop, target, client_id=f"sltp-{ticket}-{attempt}")
        except Exception:  # noqa: BLE001
            return
        status = getattr(result, "status", None)
        verified = self._protection_on_book(ticket)
        fields = self._protection_fields(state, ticket, stop)
        if status == "UNKNOWN":
            if verified:
                _log("PROTECTION_VERIFIED", ack=status, verified="yes", **fields)
            else:
                self._high_alert("EXNESS_PROTECTION_UNKNOWN", "replace_unknown", state.get("symbol"), ticket,
                                 account=fields["account"], stop=fields["stop"])
                # Keep going: ``protection_after`` is what lets ``_protect_followup`` retry and close.
        elif verified:
            _log("PROTECTION_VERIFIED", ack=status or "UNKNOWN", verified="yes", **fields)
        if status != "REJECTED":
            if fix and target is not None:
                state["sltp_target"] = format(target, "f")
            self._remember_sltp(state, ticket)
            self._reconcile_sltp(row if row is not None else ticket)

    def _sltp_remembered(self, ticket):
        """True when this process, or a previous one, already accepted an ``sltp`` for ``ticket``."""
        if not ticket or ticket in self._sltp_sent:
            return bool(ticket and ticket in self._sltp_sent)
        try:
            remembered = self._store.get_flag(f"sltp_sent_{ticket}") == "1"
        except Exception:  # noqa: BLE001
            return False
        if remembered:
            self._sltp_sent.add(ticket)
        return remembered

    def _remember_sltp(self, state, ticket):
        self._sltp_sent.add(ticket)
        state["sltp_sent"] = ticket
        if state.get("protection_after") is None:
            opened = state.get("opened_at")
            if isinstance(opened, datetime):
                state["protection_after"] = opened
            else:
                clock = getattr(self._broker, "_now", None)
                if callable(clock):
                    try:
                        state["protection_after"] = clock()
                    except Exception:  # noqa: BLE001 - a missing clock leaves the follow-up idle
                        pass
        try:
            self._store.set_flag(f"sltp_sent_{ticket}", "1")
        except Exception:  # noqa: BLE001 - the leg flag still carries sltp_sent
            pass

    def _orders_snapshot_ok(self):
        """True only when this read's book carries a real ``orders`` list. A missing field is not 'no stop'."""
        try:
            book = self._broker._read(fresh=True)
        except Exception:  # noqa: BLE001
            return False
        if getattr(book, "orders_present", True) is False:
            return False
        return isinstance(getattr(book, "orders", None), (list, tuple))

    def _alert_once(self, key, state, kind, reason, symbol=None):
        """La misma alerta de libro no se repite en cada ciclo para una pata vieja."""
        token = f"{kind}:{reason}"
        if state.get("book_alert") == token:
            return
        self._high_alert(kind, reason, symbol)
        state["book_alert"] = token
        try:
            self._put(key, state)
        except Exception:  # noqa: BLE001
            pass

    def _retire_flat_london(self, key, state, rows):
        """El broker ya no tiene el USDJPY: marca la pata salida y guarda el P/L si el deal se cruza."""
        from execution.combo_history import settle_flat_leg
        if not settle_flat_leg(state, key, self._broker, rows=rows):
            return
        try:
            self._put(key, state)
        except Exception:  # noqa: BLE001
            pass

    def _note_ack_adopted(self, state, row):
        """Structured log and HIGH alert when a live ticket is tied to an unconfirmed ack."""
        ticket = getattr(row, "ticket", None) if row is not None else state.get("position_id")
        symbol = state.get("symbol") or getattr(row, "symbol", None)
        side = state.get("side") or getattr(row, "side", None)
        _log("ACK_ADOPTED", ticket=ticket, symbol=symbol, side=side, reason="ack_unconfirmed")
        _log("ORPHAN_ADOPTED", ticket=ticket, symbol=symbol, side=side)
        token = f"ack:{ticket}"
        if token in self._orphan_alerted:
            return
        self._orphan_alerted.add(token)
        self._high_alert("EXNESS_ACK_ADOPTED", "ack_unconfirmed", symbol, ticket)

    def _note_orphan_adopted(self, state, row):
        """A normal orphan adoption. This is not an ``ack_unconfirmed`` recovery."""
        ticket = getattr(row, "ticket", None) if row is not None else state.get("position_id")
        symbol = state.get("symbol") or getattr(row, "symbol", None)
        side = state.get("side") or getattr(row, "side", None)
        _log("ORPHAN_ADOPTED", ticket=ticket, symbol=symbol, side=side)

    def _reconcile_sltp(self, row_or_ticket):
        """Ask the broker to drop leftover sltp ids once a new order id is on the book."""
        ticket = row_or_ticket if isinstance(row_or_ticket, str) else getattr(row_or_ticket, "ticket", None)
        reconcile = getattr(self._broker, "reconcile_sltp", None)
        if not ticket or not callable(reconcile):
            return
        try:
            reconcile(ticket)
        except Exception:  # noqa: BLE001 - a failed cleanup never removes the live stop
            return

    def _protection_on_book(self, ticket):
        """True when a fresh book read shows a stop on ``ticket``. A failed read is not a verification."""
        if not ticket:
            return False
        try:
            rows = self._positions(fresh=True)
        except Exception:  # noqa: BLE001
            _log("PROTECTION_BOOK", reason="unread", ticket=ticket)
            return False
        found = next((row for row in rows if str(getattr(row, "ticket", "")) == str(ticket)), None)
        stop = getattr(found, "stop", None) if found is not None else None
        return isinstance(stop, Decimal) and stop.is_finite() and stop > 0

    def _high_alert(self, kind, reason, symbol=None, ticket=None, account=None, stop=None):
        """Immediate operator alert. The broker sink delivers it when alerts are on."""
        _log(kind, severity="HIGH", reason=reason, symbol=symbol, ticket=ticket, account=account, stop=stop)
        alert = getattr(self._broker, "_alert", None)
        if not callable(alert):
            return
        detail = {"reason": reason, "severity": "HIGH"}
        if symbol:
            detail["symbol"] = symbol
        if ticket:
            detail["ticket"] = str(ticket)
        try:
            alert(kind, detail)
        except Exception:  # noqa: BLE001 - an alert never changes the close
            _log("ALERT_FAILED", reason=kind)

    def _protect_followup(self, key, state, row, at, asked):
        """One replace on a later manage if the stop is still missing.

        Closing for ``protection_missing`` needs two consecutive reads that both show no stop and a
        valid ``orders`` list. A snapshot with no ``orders`` field resets that streak and never closes.
        The check does not run on the manage that sent the first sltp (``at <= protection_after``).
        """
        if state.get("protection_close_done"):
            return
        if getattr(row, "stop", None) is not None:
            state["protection_miss_reads"] = 0
            state["protection_unknown"] = False
            return
        sent = state.get("protection_after")
        if not isinstance(sent, datetime) or not isinstance(at, datetime) or at <= sent:
            return
        if not self._orders_snapshot_ok():
            state["protection_miss_reads"] = 0
            _log("PROTECTION_ORDERS_ABSENT", symbol=state.get("symbol"))
            return
        misses = int(state.get("protection_miss_reads") or 0) + 1
        state["protection_miss_reads"] = misses
        ticket = getattr(row, "ticket", None)
        if not ticket:
            return
        if not state.get("protection_retry_done"):
            stop = _as_decimal(state.get("stop"))
            if stop is None:
                return
            fields = self._protection_fields(state, ticket, stop)
            _log("PROTECTION_MISSING", **fields)
            try:
                result = self._broker.replace_protection(
                    ticket, stop, _as_decimal(state.get("target")), client_id=f"sltp-retry-{ticket}")
            except Exception:  # noqa: BLE001
                result = None
            status = getattr(result, "status", None)
            verified = self._protection_on_book(ticket)
            _log("PROTECTION_REPLACE", ack=status or "UNKNOWN", verified="yes" if verified else "no",
                 status=status, reason=getattr(result, "reason", None), **fields)
            self._reconcile_sltp(ticket)
            verified = self._protection_on_book(ticket)
            if verified:
                state["protection_retry_done"] = True
                state["protection_unknown"] = False
                state["protection_miss_reads"] = 0
                _log("PROTECTION_VERIFIED", ack=status or "UNKNOWN", verified="yes", **fields)
                return
            if status == "UNKNOWN" or result is None:
                state["protection_unknown"] = True
                retries = int(state.get("protection_unknown_retries") or 0) + 1
                state["protection_unknown_retries"] = retries
                self._high_alert("EXNESS_PROTECTION_UNKNOWN", "replace_unknown", state.get("symbol"), ticket,
                                 account=fields["account"], stop=fields["stop"])
                # One more replace on the next manage. After that the miss streak may close.
                state["protection_retry_done"] = retries >= 2
                return
            state["protection_retry_done"] = True
            return
        if misses < 2:
            return
        done = self._finish_close(ticket, "protection_missing", f"protect-{ticket}", state.get("symbol"), asked)
        _log("PROTECTION_CLOSE", symbol=state.get("symbol"), status="closed" if done else "open",
             reason="protection_missing")
        if not done:
            self._high_alert("EXNESS_PROTECTION_CLOSE_FAILED", "protection_missing")
            return
        state["protection_close_done"] = True
        state["exited"] = True
        state["status"] = "done"
        state["exit_reason"] = "protection_missing"
        self._persist_exit(key, state, state.get("position_id"))

    def _locate(self, state, fresh=False):
        """``(held, row)``, ``(gone, None)``, ``(unknown, None)`` or ``(ambiguous, None)``.

        A known position id that a successful read does not show is gone. No id and no single
        symbol/side/volume/time match is not proof the position is gone.
        """
        trades = self._positions(fresh=fresh)
        ticket = state.get("position_id")
        if ticket:
            found = next((row for row in trades if row.ticket == ticket), None)
            return ("held", found) if found is not None else ("gone", None)
        client = state.get("client_id")
        if client:
            by_comment = next((row for row in trades if row.comment == client), None)
            if by_comment is not None:
                return "held", by_comment
        symbol, side = state.get("symbol"), state.get("side")
        if not symbol or side not in ("LONG", "SHORT"):
            return "unknown", None
        matches = [row for row in trades if row.symbol == symbol and row.side == side]
        volume = state.get("volume")
        if volume:
            wanted = _as_decimal(volume)
            matches = [row for row in matches if volumes_match(wanted, _as_decimal(getattr(row, "volume", None)))]
        opened = state.get("opened_at")
        if isinstance(opened, datetime):
            timed = []
            for row in matches:
                stamp = getattr(row, "opened_at", None)
                if stamp is None or abs((stamp - opened).total_seconds()) <= _MATCH_SECONDS:
                    timed.append(row)
            matches = timed
        if len(matches) == 1:
            return "held", matches[0]
        if len(matches) > 1:
            return "ambiguous", None
        return "unknown", None

    def _exits(self, at):
        asked = set()
        self._asked_usdjpy = set()
        for key, state in list(self._phase.items()):
            if state.get("exited") or state.get("status") not in ("filled", "submitted"):
                continue
            exit_at = state.get("exit_at")
            due = isinstance(exit_at, datetime) and at >= exit_at
            try:
                kind, row = self._locate(state)
            except Exception:  # noqa: BLE001
                kind, row = "unknown", None
            if kind == "held" and row is not None:
                try:
                    self._adopt(state, row)
                except Exception:  # noqa: BLE001
                    if not state.get("position_id"):
                        state["position_id"] = row.ticket
                self._reconcile_sltp(row)
                self._ensure_protection(state, row)
                self._protect_followup(key, state, row, at, asked)
                if state.get("exited"):
                    continue
                try:
                    self._put(key, state)
                except Exception:  # noqa: BLE001
                    pass
            elif kind == "gone":
                state["exited"] = True
                state["status"] = "done"
                self._put(key, state)
                continue
            elif not due:
                continue
            if not due:
                continue
            ticket = getattr(row, "ticket", None) if row is not None else None
            if not ticket and kind != "gone":
                ticket = state.get("position_id")
            if not ticket:
                continue
            self._close_leg(key, state, ticket, row, asked, at)
        self._close_overdue_book(at, asked)
        self._close_london_without_flag(at, asked)
        self._close_london_by_book(at, asked)
        self._close_fix_by_book(at, asked)

    def _reconcile_absent(self):
        """A combo position that left the book is recorded from the closing deal. No order is sent."""
        from execution.combo_history import reconcile_absent_combos
        try:
            reconcile_absent_combos(self._broker, self._phase, self._leg, self._put)
        except Exception:  # noqa: BLE001 - the next cycle retries; this one still manages exits
            _log("COMBO_RECONCILED", reason="failed")

    def _touch_desk(self, at):
        """The chart's account snapshot, at most every 30 s, from the same cycle as reconciliation."""
        hook = getattr(self, "refresh_desk", None)
        if not callable(hook):
            return
        try:
            hook(at)
        except Exception:  # noqa: BLE001
            _log("DESK_REFRESH", reason="failed")

    def _reconcile_live_book(self, at):
        """Link or close from the live book. Both switches are off unless exactly ``1``.

        Off does not read the book for this path and does not send a close.
        A non-combo comment is left alone. Two volume matches alert and close nothing.
        A different lot size is not a match.
        """
        if not _aware(at):
            return
        env = self._orphan_env()
        adopt = orphan_reconcile_enabled(env)
        close = orphan_autoclose_enabled(env)
        if not adopt and not close:
            return
        try:
            rows = live_open_positions(self._broker)
        except Exception:  # noqa: BLE001
            _log("BOOK_RECONCILE", reason="unread")
            return
        if rows is None:
            return
        linked = {str(state.get("position_id")) for state in self._phase.values() if state.get("position_id")}
        pending = []
        for row in rows:
            ticket = position_ticket(row)
            if not ticket or ticket in linked or explicit_non_combo(row):
                continue
            pending.append(row)
        tracked = []
        for state in self._phase.values():
            if not isinstance(state, dict) or state.get("exited"):
                continue
            if state.get("status") not in ("submitted", "filled"):
                continue
            # Autoclose without reconcile must not touch a manual trade near a leg the bot already filled.
            if state.get("status") == "filled" and not adopt:
                continue
            tracked.append({
                "symbol": state.get("symbol"), "side": state.get("side"),
                "opened_at": state.get("opened_at"), "volume": state.get("volume"),
            })
        claimed = set()
        ambiguous = set()
        if adopt:
            for row in pending:
                ticket = position_ticket(row)
                if ticket in claimed or ticket in ambiguous:
                    continue
                leg = self._sole_live_leg(row)
                if leg is None:
                    continue
                mates = [item for item in pending if _position_matches_leg(leg[1], item)]
                if len(mates) == 1:
                    self._adopt_live_leg(leg[0], leg[1], mates[0])
                    claimed.add(position_ticket(mates[0]))
                elif len(mates) > 1:
                    for item in mates:
                        ambiguous.add(position_ticket(item))
                    self._alert_ambiguous(leg[0], leg[1])
        if not close:
            return
        for row in pending:
            ticket = position_ticket(row)
            if ticket in claimed or ticket in ambiguous:
                continue
            if self._mark_ambiguous(row, pending, tracked):
                continue
            if self._unlinked_should_close(row, tracked):
                self._close_unlinked(row)

    def _sole_live_leg(self, row):
        """The one leg this row can belong to, or None when the link is not safe."""
        found = []
        for key, state in self._phase.items():
            if not self._leg_can_take(key, state, row):
                continue
            if _position_matches_leg(state, row):
                found.append((key, state))
        if len(found) == 1:
            return found[0]
        return None

    def _leg_can_take(self, key, state, row):
        """Submitted is never terminal here. A finished leg only takes a fill inside its window."""
        if not isinstance(state, dict) or explicit_non_combo(row):
            return False
        ticket = position_ticket(row)
        stored = str(state.get("position_id") or "")
        if stored and stored != ticket:
            return False
        status = state.get("status")
        if status == "submitted":
            return True
        if status in ("done", "skipped", "cancelled") or state.get("exited"):
            return _in_key_window(key, row)
        if status in ("filled", "armed", "pending"):
            return True
        return False

    def _adopt_live_leg(self, key, state, row):
        """The book position is this leg. Keep the exit clock. Do not invent a comment."""
        ticket = position_ticket(row)
        state["status"] = "filled"
        state["exited"] = False
        state["position_id"] = ticket
        symbol = row_field(row, "symbol")
        side = row_field(row, "side")
        if symbol:
            state["symbol"] = symbol
        if side in ("LONG", "SHORT"):
            state["side"] = side
        volume = row_field(row, "volume")
        if volume is not None:
            state["volume"] = format(volume, "f") if isinstance(volume, Decimal) else str(volume)
        opened = _row_open_time(row) or _opened_stamp(state.get("opened_at"))
        if opened is not None:
            state["opened_at"] = opened
        if str(key).startswith("combo_fix_") and state.get("exit_at") is None and _aware(state.get("opened_at")):
            state["exit_at"] = state["opened_at"] + FIX_HOLD
        elif str(key).startswith("combo_lon_") and state.get("exit_at") is None:
            try:
                day = datetime.strptime(key[len("combo_lon_"):], "%Y-%m-%d").date()
            except ValueError:
                day = None
            if day is not None:
                state["exit_at"] = datetime.combine(day, time(11, 0), tzinfo=NY)
        self._log_fix_entry(state)
        self._note_orphan_adopted(state, row)
        try:
            self._ensure_protection(state, row)
        except Exception:  # noqa: BLE001
            _log("COMMIT_BOOKKEEPING", reason="protect_failed", symbol=state.get("symbol"))
        try:
            self._put(key, state)
        except Exception:  # noqa: BLE001
            _log("COMMIT_BOOKKEEPING", reason="flag_write_failed", symbol=state.get("symbol"))

    def _attempt_matches(self, state, row):
        if state.get("symbol") != row_field(row, "symbol") or state.get("side") != row_field(row, "side"):
            return False
        return _near_leg_time(state, row) and _volume_equal(state, row)

    def _mark_ambiguous(self, row, pending, submitted):
        """Two or more volume matches: one alert, and this ticket is not closed."""
        ticket = position_ticket(row)
        for state in submitted:
            mates = [item for item in pending if self._attempt_matches(state, item)]
            if len(mates) > 1 and any(position_ticket(item) == ticket for item in mates):
                self._alert_ambiguous(state.get("symbol"), state)
                return True
        return False

    def _alert_ambiguous(self, key, state):
        token = f"ambiguous:{key}"
        if token in self._orphan_alerted:
            return
        self._orphan_alerted.add(token)
        symbol = state.get("symbol") if isinstance(state, dict) else None
        self._high_alert("EXNESS_ORPHAN_POSITION", "ambiguous", symbol)

    def _unlinked_should_close(self, row, submitted):
        """Volume, symbol, side and open time all match one unconfirmed attempt.

        A different lot size is not closed. A combo comment stays on the overdue path.
        A non-combo comment was already excluded. Two matches are handled earlier.
        """
        comment = str(row_field(row, "comment") or "").strip()
        if comment.startswith("combo-fix-") or comment.startswith("combo-lon-") or explicit_non_combo(row):
            return False
        if comment:
            return False
        mates = [state for state in submitted if self._attempt_matches(state, row)]
        return len(mates) == 1

    def _close_unlinked(self, row):
        """Close one ticket, at most ``_ORPHAN_CLOSE_CAP`` times. Then one exhausted alert."""
        ticket = position_ticket(row)
        if not ticket:
            return
        attempts = self._orphan_attempts.get(ticket, 0)
        if attempts >= _ORPHAN_CLOSE_CAP:
            return
        self._orphan_attempts[ticket] = attempts + 1
        symbol = row_field(row, "symbol")
        if ticket not in self._orphan_alerted:
            self._orphan_alerted.add(ticket)
            self._high_alert("EXNESS_ORPHAN_POSITION", "unlinked", symbol, ticket)
        if self._finish_close(ticket, "orphan_unlinked", f"orphan-{ticket}", symbol, set()):
            self._orphan_attempts[ticket] = _ORPHAN_CLOSE_CAP
            return
        if self._orphan_attempts[ticket] >= _ORPHAN_CLOSE_CAP:
            self._high_alert("EXNESS_ORPHAN_POSITION", "close_exhausted", symbol, ticket)

    def _adopt_open_combo(self):
        """A visible combo position is ``filled`` with its exit. An armed flag does not clear that."""
        try:
            rows = self._positions()
        except Exception:  # noqa: BLE001
            return
        for row in rows:
            comment = str(getattr(row, "comment", "") or "")
            binding = _combo_binding(comment, row)
            if binding is None:
                continue
            key, _reason, exit_at = binding
            state = self._leg(key)
            if state.get("exited") or state.get("status") in ("done", "skipped", "cancelled"):
                continue
            if key in self._overdue_track:
                continue
            if (state.get("status") in ("filled", "submitted") and state.get("position_id") == row.ticket
                    and state.get("exit_at")):
                continue
            state["status"] = "filled"
            state["exited"] = False
            state["client_id"] = comment
            state["position_id"] = row.ticket
            if getattr(row, "symbol", None):
                state["symbol"] = row.symbol
            if getattr(row, "side", None) in ("LONG", "SHORT"):
                state["side"] = row.side
            if getattr(row, "volume", None) is not None:
                state["volume"] = format(row.volume, "f")
            opened = _opened_stamp(getattr(row, "opened_at", None)) or _opened_stamp(state.get("opened_at"))
            if opened is not None:
                state["opened_at"] = opened
            if str(comment).startswith("combo-fix-"):
                deadline = _fix_exit_at(comment, row, state)
                if deadline is not None:
                    state["exit_at"] = deadline
            elif exit_at is not None and state.get("exit_at") is None:
                state["exit_at"] = exit_at
            self._log_fix_entry(state)
            try:
                self._put(key, state)
            except Exception:  # noqa: BLE001
                _log("COMMIT_BOOKKEEPING", reason="flag_write_failed", symbol=state.get("symbol"))

    def _close_overdue_book(self, at, asked):
        """Past exit, close the combo ticket even when the flag is not filled or submitted.

        Does not open a trade and does not touch a position whose comment is not ``combo-fix-`` or
        ``combo-lon-``. A leg already ``done`` or exited is not closed again: one alert says the
        flag and the book disagree. A close that keeps failing waits, sends one CRITICAL after the
        third failure, and keeps trying every 5 minutes. That wait lives only in this process.
        """
        if not _aware(at):
            return
        try:
            trades = self._positions()
        except Exception:  # noqa: BLE001
            return
        for row in trades:
            comment = str(getattr(row, "comment", "") or "")
            combo = comment.startswith("combo-fix-") or comment.startswith("combo-lon-")
            if not combo:
                continue
            binding = _combo_binding(comment, row)
            key = binding[0] if binding is not None else None
            state = self._leg(key) if key is not None else None
            if binding is not None and state is not None and binding[1] == "fix_30m":
                binding = (binding[0], binding[1], _fix_exit_at(comment, row, state))
            if state is not None and (state.get("exited") or state.get("status") == "done"):
                self._alert_once(key, state, "EXNESS_COMBO_OVERDUE", "book_mismatch", getattr(row, "symbol", None))
                continue
            reason = binding[1] if binding is not None else None
            exit_at = binding[2] if binding is not None else None
            if reason == "london_1100":
                due = _london_exit_due(comment, at)
            elif _aware(exit_at):
                due = at >= exit_at
            else:
                due = None
            symbol = getattr(row, "symbol", None)
            if due is None:
                self._alert_exit_unknown(key, state, symbol, comment)
                continue
            if not due:
                continue
            ticket = getattr(row, "ticket", None)
            if not ticket or ticket in asked:
                continue
            if key is not None and self._overdue_waiting(key, at):
                continue
            if state is not None and reason in ("fix_30m", "london_1100") and state.get("close_requested") != "time":
                state["close_requested"] = "time"
            tracked = state is not None and state.get("status") in ("filled", "submitted") and not state.get("exited")
            if not tracked:
                self._high_alert("EXNESS_COMBO_OVERDUE", reason, symbol)
            if self._finish_close(ticket, reason, comment, symbol, asked):
                self._overdue_track.pop(key, None)
                if state is not None:
                    self._mark_overdue_done(key, state, comment, row, reason)
                continue
            if key is not None:
                self._overdue_failed(key, state, at, symbol)

    def _alert_exit_unknown(self, key, state, symbol, comment):
        """One ``exit_unknown`` per leg. A comment with no flag is remembered only in this process."""
        if key is not None and state is not None:
            self._alert_once(key, state, "EXNESS_COMBO_OVERDUE", "exit_unknown", symbol)
            return
        token = comment or symbol or "unknown"
        if token in self._exit_unknown_seen:
            return
        self._exit_unknown_seen.add(token)
        self._high_alert("EXNESS_COMBO_OVERDUE", "exit_unknown", symbol)

    def _overdue_waiting(self, key, at):
        track = self._overdue_track.get(key) or {}
        nxt = track.get("next_at")
        return _aware(nxt) and at < nxt

    def _overdue_failed(self, key, state, at, symbol):
        """60 s, then 120 s. After the third failure, one CRITICAL and a 5 min wait. Never gives up.

        The wait is not stored. A new process closes on the next tick. ``overdue_critical`` only
        stops a second CRITICAL.
        """
        track = self._overdue_track.setdefault(key, {"attempts": 0, "next_at": None})
        track["attempts"] = int(track["attempts"]) + 1
        if track["attempts"] >= 3:
            track["next_at"] = at + timedelta(minutes=5)
            if state is not None and not state.get("overdue_critical"):
                state["overdue_critical"] = True
                self._critical_alert("EXNESS_COMBO_OVERDUE", "close_exhausted", symbol)
                try:
                    self._put(key, state)
                except Exception:  # noqa: BLE001
                    pass
            return
        track["next_at"] = at + timedelta(seconds=60 * track["attempts"])

    def _critical_alert(self, kind, reason, symbol=None):
        """One operator alert. The broker sink delivers it when alerts are on."""
        _log(kind, severity="CRITICAL", reason=reason, symbol=symbol)
        alert = getattr(self._broker, "_alert", None)
        if not callable(alert):
            return
        detail = {"reason": reason, "severity": "CRITICAL"}
        if symbol:
            detail["symbol"] = symbol
        try:
            alert(kind, detail)
        except Exception:  # noqa: BLE001
            _log("ALERT_FAILED", reason=kind)

    def _mark_overdue_done(self, key, state, comment, row, reason):
        if str(comment).startswith("combo-lon-"):
            self._mark_london_done(comment, row.ticket)
            return
        if state.get("exited"):
            return
        state["exited"] = True
        state["status"] = "done"
        state["exit_reason"] = reason
        if not state.get("position_id"):
            state["position_id"] = row.ticket
        if not state.get("client_id"):
            state["client_id"] = comment
        if not state.get("symbol"):
            state["symbol"] = getattr(row, "symbol", None)
        if not state.get("side") and getattr(row, "side", None) in ("LONG", "SHORT"):
            state["side"] = row.side
        self._persist_exit(key, state, row.ticket)

    def _exit_reason(self, key, state, row):
        client = state.get("client_id") or getattr(row, "comment", None) or ""
        if str(client).startswith("combo-lon-") or str(key).startswith("combo_lon_"):
            return "london_1100"
        return "fix_30m"

    def _close_leg(self, key, state, ticket, row, asked, at):
        reason = self._exit_reason(key, state, row)
        if reason in ("fix_30m", "london_1100") and state.get("close_requested") != "time":
            state["close_requested"] = "time"
        if self._finish_close(ticket, reason, state.get("client_id"), state.get("symbol"), asked):
            state["exited"] = True
            state["status"] = "done"
            state["exit_reason"] = reason
            if not state.get("position_id"):
                state["position_id"] = ticket
            self._persist_exit(key, state, ticket)
            return
        if self._exit_failure_should_alert(state, at):
            self._high_alert("EXNESS_EXIT_FAILED", getattr(self, "_close_status", None) or "close_failed",
                             state.get("symbol"))

    def _exit_failure_should_alert(self, state, at):
        """No alert on the first UNKNOWN/202. Alert on REJECTED, an exception, or a later tick still open."""
        kind = getattr(self, "_close_kind", None)
        if kind in ("rejected", "exception"):
            return True
        if kind != "unknown":
            return False
        seen = bool(state.get("exit_unknown_seen"))
        state["exit_unknown_seen"] = True
        exit_at = state.get("exit_at")
        if not seen or not isinstance(at, datetime) or not isinstance(exit_at, datetime):
            return False
        return at >= exit_at + timedelta(minutes=2)

    def _finish_close(self, ticket, reason, client, symbol, asked):
        """Close ``ticket`` once this tick. True when a later read no longer shows it.

        HTTP 202 is ``UNKNOWN`` on the transport. That ack is not left as the log status: a re-read that
        no longer shows the ticket is logged ``closed`` (the 18 Nov London exit was a real close logged
        ``UNKNOWN`` because the 202 returned before the position disappeared).
        """
        if not ticket or ticket in asked:
            self._close_status = "already_asked"
            self._close_kind = "already_asked"
            return False
        asked.add(ticket)
        if symbol == LONDON_SYMBOL:
            self._asked_usdjpy.add(ticket)
        try:
            result = self._broker.close_market(ticket, reason=reason, client_id=f"{client}-exit")
        except Exception:  # noqa: BLE001
            self._close_status = "close_failed"
            self._close_kind = "exception"
            _log("TIME_EXIT", symbol=symbol, reason=reason, status="UNKNOWN")
            return False
        status = getattr(result, "status", None)
        self._close_status = getattr(result, "reason", None) or status or "close_failed"
        if status == "REJECTED":
            self._close_kind = "rejected"
            _log("TIME_EXIT", symbol=symbol, reason=reason, status="REJECTED")
            return False
        self._close_kind = "unknown"
        try:
            gone = not any(item.ticket == ticket for item in self._positions(fresh=True))
        except Exception:  # noqa: BLE001
            _log("TIME_EXIT", symbol=symbol, reason=reason, status=status or "UNKNOWN")
            return False
        if gone:
            _log("TIME_EXIT", symbol=symbol, reason=reason, status="closed")
            return True
        _log("TIME_EXIT", symbol=symbol, reason=reason, status=status or "UNKNOWN")
        return False

    def _close_london_without_flag(self, at, asked):
        """11:00 ET closes the live ``combo-lon-`` ticket even when the day flag has no position id."""
        try:
            trades = self._positions()
        except Exception:  # noqa: BLE001
            return
        for row in trades:
            if not _london_exit_due(getattr(row, "comment", None), at):
                continue
            if not self._finish_close(row.ticket, "london_1100", row.comment, row.symbol, asked):
                continue
            self._mark_london_done(row.comment, row.ticket)

    def _close_fix_by_book(self, at, asked):
        """Fix 30-minute fallback. Close nothing unless exactly one book row matches.

        Same idea as ``_close_london_by_book``: the snapshot comment is often empty, so the
        match is symbol, side, open window, flag time or a linked ``sltp``. Zero matches or
        more than one: a HIGH alert, and no close.
        """
        if not _aware(at):
            return
        local = at.astimezone(LONDON)
        if local.weekday() >= 5:
            return
        key = fix_key(local.date())
        state = self._leg(key)
        if state.get("exited") or state.get("status") == "done":
            return
        if state.get("status") not in ("filled", "submitted"):
            return
        exit_at = state.get("exit_at")
        if not isinstance(exit_at, datetime):
            opened = state.get("opened_at")
            if isinstance(opened, datetime):
                exit_at = opened + FIX_HOLD
        if not isinstance(exit_at, datetime) or at < exit_at:
            return
        if state.get("side") not in ("LONG", "SHORT") or state.get("symbol") not in FIX_SYMBOLS:
            self._alert_once(key, state, "EXNESS_FIX_BOOK", "fix_book_count")
            return
        try:
            book = self._broker._read()
        except Exception:  # noqa: BLE001
            self._high_alert("EXNESS_FIX_BOOK", "book_unread")
            return
        symbol = state.get("symbol")
        open_ids = {row.ticket for row in book.positions if row.symbol == symbol}
        stored = state.get("position_id")
        if stored and stored not in open_ids:
            return
        if stored and stored in open_ids and stored in asked:
            return
        if stored and stored in open_ids:
            return
        linked = set()
        for item in getattr(book, "sltp_ids", ()) or ():
            if isinstance(item, (tuple, list)) and len(item) >= 2:
                linked.add(str(item[1]))
        matches = fix_book_count(state, book.positions, linked, at, asked)
        if len(matches) != 1:
            self._alert_once(key, state, "EXNESS_FIX_BOOK", "fix_book_count", symbol)
            return
        row = matches[0]
        client = state.get("client_id") or f"combo-fix-{local.date().isoformat()}-{symbol}"
        if not self._finish_close(row.ticket, "fix_30m", client, row.symbol, asked):
            return
        state["exited"] = True
        state["status"] = "done"
        state["exit_reason"] = "fix_30m"
        state["position_id"] = row.ticket
        self._persist_exit(key, state, row.ticket)

    def _close_london_by_book(self, at, asked):
        """11:00 ET fallback. Close nothing when the day is already done.

        Otherwise close the one USDJPY whose side matches the flag, whose open time is inside
        02:00-05:00 ET, and which is within two minutes of the flag or linked by an ``sltp`` order.
        Zero matches or more than one: a HIGH alert, and no close. If the stored ticket, or a
        USDJPY ticket already asked this tick, is still open, do not close another one. If that
        ticket is already gone, return with no alert and no close.
        """
        if not _aware(at):
            return
        local = _ny(at)
        if local.weekday() >= 5 or local.time() < time(11, 0):
            return
        key = london_key(local.date())
        state = self._leg(key)
        if state.get("exited") or state.get("status") == "done":
            return
        if state.get("status") not in ("filled", "submitted"):
            return
        if state.get("side") not in ("LONG", "SHORT"):
            self._alert_once(key, state, "EXNESS_LONDON_BOOK", "london_book_count")
            return
        try:
            book = self._broker._read()
        except Exception:  # noqa: BLE001
            self._high_alert("EXNESS_LONDON_BOOK", "book_unread")
            return
        # USDJPY tickets only. A Fix-leg ticket in ``asked`` does not block London.
        # Still open: do not close a different position. Already gone: no alert and no close;
        # the next tick marks the day done.
        usdjpy_open = {row.ticket for row in book.positions if row.symbol == LONDON_SYMBOL}
        watched = set(getattr(self, "_asked_usdjpy", ()))
        stored = state.get("position_id")
        if stored:
            watched.add(stored)
        if any(ticket not in usdjpy_open for ticket in watched):
            return
        if any(ticket in usdjpy_open for ticket in watched):
            return
        same_side = [row for row in book.positions
                     if row.symbol == LONDON_SYMBOL and row.side == state.get("side")]
        if state.get("status") == "filled" and not same_side:
            self._retire_flat_london(key, state, book.positions)
            return
        linked = set()
        for item in getattr(book, "sltp_ids", ()) or ():
            if isinstance(item, (tuple, list)) and len(item) >= 2:
                linked.add(str(item[1]))
        matches = london_book_count(state, book.positions, linked, at, asked)
        if len(matches) != 1:
            self._alert_once(key, state, "EXNESS_LONDON_BOOK", "london_book_count")
            return
        row = matches[0]
        client = state.get("client_id") or f"combo-lon-{local.date().isoformat()}"
        if not self._finish_close(row.ticket, "london_1100", client, row.symbol, asked):
            return
        state["exited"] = True
        state["status"] = "done"
        state["exit_reason"] = "london_1100"
        state["position_id"] = row.ticket
        self._persist_exit(key, state, row.ticket)

    def _mark_london_done(self, comment, ticket):
        try:
            day = datetime.strptime(str(comment)[len("combo-lon-"):len("combo-lon-") + 10], "%Y-%m-%d").date()
        except ValueError:
            return
        key = london_key(day)
        state = self._leg(key)
        if state.get("exited"):
            return
        state["exited"] = True
        state["status"] = "done"
        state["exit_reason"] = "london_1100"
        if not state.get("position_id"):
            state["position_id"] = ticket
        self._persist_exit(key, state, ticket)
