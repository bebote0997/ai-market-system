"""Read-only candle cache for the Liquid Glass chart. It does not send orders.

The pairs are the session combo's, read from ``LONDON_SYMBOL`` and
``FIX_SYMBOLS`` (USDJPY, then GBPUSD, then EURUSD). This module does not
keep a second list.

Closed M5 bars come from one ``GET /v1/market-data/accounts/{id}/candles``
(``timeframe=M5``, ``price_type=bid``) at most every ``GAP_SECONDS``. The
request spans ``MAX_CANDLE_BARS`` (900 bars, 75 hours) so a Sunday read still
reaches Friday; only the latest ``CLOSED_BARS`` are kept. M15 and H1 are
built from those M5 bars, so they do not take a request. M1 is its own GET,
at most 900 one-minute bars, and only while the panel is showing M1 for that
pair. The on-screen pair takes every other GET; the ones in between walk the
other pairs' M5, so an open chart does not freeze them. The call goes
through the same ``ExnessClient`` as the cycle, so the 2/s candle window is
shared. If that window is already full, this refresh does not send. During
London ``[02:00, 05:00)`` America/New_York and the first five minutes of the
16:00 Europe/London fix, the combo owns that window and this cache does not
send.

The candle that is still open is built from ticks already on the quote book.
When the quote feed is down, ``last_update`` stays where it was and ``stale``
is true. Missing numbers stay null.

``AI_FLOOR_CHART_CACHE=0`` turns the GETs off. Any other value, including an
unset variable, leaves the cache on. Nothing here changes order size or the
entry windows.
"""
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import json
import logging
import os
from pathlib import Path
from threading import RLock
from urllib.parse import urlencode

from execution.exness_client import (TWO_PER_SECOND_WINDOW_MS, operation_limit, safe_detail)
from execution.exness_m5 import (BAR, MAX_CANDLE_BARS, candle_request_path, candles_path, floor_m5_utc,
                                 parse_candle_payload)
from execution.exness_m5 import _price, _stamp


LOG = logging.getLogger("ai_floor.chart_cache")
FLAG_ENV = "AI_FLOOR_CHART_CACHE"
FLAG = "chart_feed"
VIEW_FLAG = "chart_view"
CLOSED_BARS = 150
GAP_SECONDS = 30  # one candle GET per gap; the next pair waits its turn
VIEW_FRESH_SECONDS = 90  # on-screen pair takes every other GET; after this, every GET walks the roster
TIMEFRAMES = ("M1", "M5", "M15", "H1")
DEFAULT_TIMEFRAME = "M5"
_M5_PER_BAR = {"M15": 3, "H1": 12}
_CANDLE_KEYS = ("time", "open", "high", "low", "close")
_POSITION_KEYS = ("entry", "stop", "target", "side", "floating")


def chart_symbols():
    """London pair, then each fix pair, once. Read on each call so the combo stays the source."""
    from execution.session_combo import FIX_SYMBOLS, LONDON_SYMBOL
    ordered = []
    for symbol in (LONDON_SYMBOL, *tuple(FIX_SYMBOLS)):
        if isinstance(symbol, str) and symbol and symbol not in ordered:
            ordered.append(symbol)
    return tuple(ordered)


def chart_cache_enabled(env):
    """On unless the variable is exactly ``0``. Unset stays on and does not trade."""
    try:
        raw = env.get(FLAG_ENV)
    except Exception:  # noqa: BLE001 - a broken mapping does not turn the reads into orders
        return True
    return not (isinstance(raw, str) and raw.strip() == "0")


def _aware(at):
    return at is not None and getattr(at, "tzinfo", None) is not None and at.utcoffset() is not None


def _as_time(now):
    if isinstance(now, datetime):
        return now if _aware(now) else None
    if isinstance(now, (int, float)) and not isinstance(now, bool):
        try:
            return datetime.fromtimestamp(now, timezone.utc)
        except (OverflowError, OSError, ValueError):
            return None
    return datetime.now(timezone.utc)


def floor_bar(at, timeframe):
    """UTC open of the bar that contains ``at``. M5 matches ``floor_m5_utc``."""
    if timeframe == "M5":
        return floor_m5_utc(at)
    utc = at.astimezone(timezone.utc).replace(second=0, microsecond=0)
    if timeframe == "H1":
        return utc.replace(minute=0)
    if timeframe == "M15":
        return utc.replace(minute=(utc.minute // 15) * 15)
    return utc.replace(minute=0) if timeframe != "M1" else utc


def _number_text(value, *, positive=False):
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, float):
        if value != value or value in (float("inf"), float("-inf")):
            return None
        value = str(value)
    try:
        number = value if isinstance(value, Decimal) else Decimal(str(value).strip())
    except (ArithmeticError, ValueError):
        return None
    if not number.is_finite():
        return None
    if positive and number <= 0:
        return None
    return format(number, "f")


def _same_id(left, right):
    if isinstance(left, bool) or isinstance(right, bool) or left is None or right is None:
        return False
    text = str(left).strip()
    return bool(text) and text == str(right).strip()


def position_from_desk(symbol, desk):
    """Entry, side and floating P/L from the position. SL/TP only from its ``sltp`` order.

    A stop or target written on the position itself is the client entry and is ignored.
    """
    if not isinstance(desk, dict):
        return None
    orders = desk.get("orders") if isinstance(desk.get("orders"), list) else []
    for item in desk.get("positions") or []:
        if not isinstance(item, dict) or str(item.get("instrument") or "").strip() != symbol:
            continue
        stop = target = None
        for order in orders:
            if not isinstance(order, dict):
                continue
            if str(order.get("type") or "").strip().lower() != "sltp":
                continue
            if not _same_id(order.get("position_id"), item.get("position_id")):
                continue
            found_stop = _number_text(order.get("stop_loss_price"), positive=True)
            found_target = _number_text(order.get("take_profit_price"), positive=True)
            if found_stop is not None:
                stop = found_stop
            if found_target is not None:
                target = found_target
        side = item.get("side") if item.get("side") in ("LONG", "SHORT") else None
        return {
            "entry": _number_text(item.get("open_price"), positive=True),
            "stop": stop,
            "target": target,
            "side": side,
            "floating": _number_text(item.get("profit")),
        }
    return None


def positions_from_desk(symbol, desk):
    """Every open position on ``symbol``, each with its own ticket and floating P/L.

    ``position_from_desk`` still returns only the first one. Callers that match by ticket
    use this list so two positions on the same symbol do not share one P/L.
    """
    if not isinstance(desk, dict):
        return []
    orders = desk.get("orders") if isinstance(desk.get("orders"), list) else []
    found = []
    for item in desk.get("positions") or []:
        if not isinstance(item, dict) or str(item.get("instrument") or "").strip() != symbol:
            continue
        stop = target = None
        for order in orders:
            if not isinstance(order, dict):
                continue
            if str(order.get("type") or "").strip().lower() != "sltp":
                continue
            if not _same_id(order.get("position_id"), item.get("position_id")):
                continue
            found_stop = _number_text(order.get("stop_loss_price"), positive=True)
            found_target = _number_text(order.get("take_profit_price"), positive=True)
            if found_stop is not None:
                stop = found_stop
            if found_target is not None:
                target = found_target
        side = item.get("side") if item.get("side") in ("LONG", "SHORT") else None
        found.append({
            "entry": _number_text(item.get("open_price"), positive=True),
            "stop": stop,
            "target": target,
            "side": side,
            "floating": _number_text(item.get("profit")),
            "ticket": str(item.get("position_id") or "").strip(),
        })
    return found


def _candle_room(client):
    """False when this process already holds the 2/s candle window. Never sleeps."""
    recent = getattr(client, "_recent", None)
    mono = getattr(client, "_mono_ms", None)
    if not isinstance(recent, dict) or not callable(mono):
        return True
    found = operation_limit("GET", "/v1/market-data/accounts/0/candles")
    if found is None:
        return True
    name, limit = found
    stamps = recent.get(name)
    if not stamps or len(stamps) < limit:
        return True
    window = TWO_PER_SECOND_WINDOW_MS if limit <= 2 else 0
    try:
        return mono() - stamps[0] >= window
    except TypeError:
        return False


def _empty(symbol, timeframe=DEFAULT_TIMEFRAME):
    timeframe = timeframe if timeframe in TIMEFRAMES else DEFAULT_TIMEFRAME
    return {"symbol": symbol, "timeframe": timeframe, "candles": [], "bid": None, "ask": None,
            "position": None, "last_update": None, "stale": True}


def _ohlc(start, bucket):
    ordered = sorted(bucket, key=lambda row: row.get("time") or "")
    try:
        opens = [Decimal(row["open"]) for row in ordered]
        highs = [Decimal(row["high"]) for row in ordered]
        lows = [Decimal(row["low"]) for row in ordered]
        closes = [Decimal(row["close"]) for row in ordered]
    except (ArithmeticError, KeyError, TypeError, ValueError):
        return None
    if not opens:
        return None
    return {"time": start, "open": format(opens[0], "f"), "high": format(max(highs), "f"),
            "low": format(min(lows), "f"), "close": format(closes[-1], "f")}


def aggregate_m5(candles, timeframe):
    """M15 or H1 from M5 rows. A finished bucket needs every M5 bar. The latest bucket stays."""
    need = _M5_PER_BAR.get(timeframe)
    if need is None:
        return []
    groups = {}
    order = []
    for row in candles or []:
        if not isinstance(row, dict):
            continue
        stamp = row.get("time")
        if not isinstance(stamp, str) or not stamp.strip():
            continue
        try:
            opened = datetime.fromisoformat(stamp.strip())
        except ValueError:
            continue
        if not _aware(opened):
            continue
        start = floor_bar(opened, timeframe).isoformat()
        if start not in groups:
            order.append(start)
            groups[start] = []
        groups[start].append(row)
    if not order:
        return []
    last = order[-1]
    out = []
    for start in order:
        bucket = groups[start]
        if start != last and len(bucket) != need:
            continue
        merged = _ohlc(start, bucket)
        if merged is not None:
            out.append(merged)
    return out[-CLOSED_BARS:]


def _state_path(env):
    try:
        from execution.launch_reset import state_db_path
        path = state_db_path(env)
    except Exception:  # noqa: BLE001 - a missing path only skips the view hint
        return None
    return path if isinstance(path, Path) else None


def remember_chart_view(env, symbol, timeframe, now):
    """Remember the pair and timeframe on screen. Does not create the state file and sends nothing."""
    if symbol not in chart_symbols() or timeframe not in TIMEFRAMES:
        return
    path = _state_path(env if env is not None else os.environ)
    if path is None or not path.is_file():
        return
    at = _as_time(now)
    if at is None:
        return
    body = json.dumps(
        {"symbol": symbol, "timeframe": timeframe, "at": at.astimezone(timezone.utc).isoformat()},
        separators=(",", ":"), ensure_ascii=True)
    try:
        from execution.exness_brakes import SqliteFlags
        SqliteFlags(path).set_flag(VIEW_FLAG, body)
    except Exception:  # noqa: BLE001 - the chart still serves the bars it already has
        return


def _saved_view(at):
    path = _state_path(os.environ)
    if path is None or not path.is_file():
        return None
    try:
        from execution.exness_brakes import SqliteFlags
        raw = SqliteFlags(path).get_flag(VIEW_FLAG)
    except Exception:  # noqa: BLE001
        return None
    if not isinstance(raw, str) or not raw.startswith("{"):
        return None
    try:
        payload = json.loads(raw)
    except ValueError:
        return None
    if not isinstance(payload, dict):
        return None
    symbol, timeframe, stamp = payload.get("symbol"), payload.get("timeframe"), payload.get("at")
    if symbol not in chart_symbols() or timeframe not in TIMEFRAMES or not isinstance(stamp, str):
        return None
    try:
        seen = datetime.fromisoformat(stamp)
    except ValueError:
        return None
    if not _aware(seen):
        return None
    try:
        age = (at - seen).total_seconds()
    except TypeError:
        return None
    if age < -120 or age > VIEW_FRESH_SECONDS:
        return None
    return symbol, timeframe


def _request_path(account, symbol, start, end, timeframe):
    if timeframe == "M5":
        return candle_request_path(account, symbol, start, end)
    query = {"instrument": symbol, "timeframe": timeframe, "price_type": "bid",
             "from": start.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
             "to": end.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
    return candles_path(account) + "?" + urlencode(query)


def _closed_rows(payload, timeframe, end):
    """``(rows, reason)`` for a closed-bar GET. Bars that are still open are dropped."""
    if isinstance(payload, str):
        try:
            payload = json.loads(payload)
        except ValueError:
            return None, "schema_unknown"
    if isinstance(payload, list):
        payload = {"candles": payload}
    rows = payload.get("candles") if isinstance(payload, dict) else None
    if not isinstance(rows, list):
        return None, "schema_unknown"
    limit = end.isoformat()
    out = []
    for row in rows:
        if not isinstance(row, dict):
            return None, "schema_unknown"
        opened = _stamp(row.get("time") if row.get("time") is not None else row.get("open_time"))
        prices = [_price(row.get(name)) for name in ("open", "high", "low", "close")]
        if opened is None or any(price is None for price in prices):
            return None, "schema_unknown"
        open_, high, low, close = prices
        if high < max(open_, close, low) or low > min(open_, close, high):
            return None, "schema_unknown"
        stamp = floor_bar(opened, timeframe).isoformat()
        if stamp >= limit:
            continue
        out.append({"time": stamp, "open": format(open_, "f"), "high": format(high, "f"),
                    "low": format(low, "f"), "close": format(close, "f")})
    out.sort(key=lambda item: item["time"])
    return out, None


class ChartCache:
    def __init__(self, *, interval=GAP_SECONDS):
        if isinstance(interval, bool) or not isinstance(interval, (int, float)) or interval < 0:
            raise ValueError("interval")
        self.interval = float(interval)
        self._closed = {}
        self._m1 = {}
        self._forming = {}
        self._forming_m1 = {}
        self._bid = {}
        self._ask = {}
        self._position = {}
        self._positions = {}
        self._ticket_match = False
        self._last_update = {}
        self._stale = {}
        self._last_get = None
        self._turn = 0
        self._want = None
        self._served_want = None
        self._prefer_want = False
        self._lock = RLock()

    def note(self, symbol, timeframe, at):
        """The pair and timeframe the panel just served. Same process as ``refresh``."""
        if symbol not in chart_symbols() or timeframe not in TIMEFRAMES or not _aware(at):
            return
        with self._lock:
            self._want = {"symbol": symbol, "timeframe": timeframe, "at": at}

    def _series(self, symbol):
        candles = [dict(row) for row in self._closed.get(symbol, [])]
        forming = self._forming.get(symbol)
        if forming is not None and all(row["time"] != forming["time"] for row in candles):
            candles.append(dict(forming))
        return candles

    def view(self, symbol, timeframe=DEFAULT_TIMEFRAME):
        timeframe = timeframe if timeframe in TIMEFRAMES else DEFAULT_TIMEFRAME
        if symbol not in chart_symbols():
            return _empty(symbol, timeframe)
        with self._lock:
            if timeframe == "M1":
                candles = [dict(row) for row in self._m1.get(symbol, [])]
                forming = self._forming_m1.get(symbol)
                if forming is not None and all(row["time"] != forming["time"] for row in candles):
                    candles.append(dict(forming))
            elif timeframe == "M5":
                candles = self._series(symbol)
            else:
                candles = aggregate_m5(self._series(symbol), timeframe)
            position = self._position.get(symbol)
            body = {
                "symbol": symbol,
                "timeframe": timeframe,
                "candles": candles,
                "bid": self._bid.get(symbol),
                "ask": self._ask.get(symbol),
                "position": None if position is None else {key: position[key] for key in _POSITION_KEYS},
                "last_update": self._last_update.get(symbol),
                "stale": bool(self._stale.get(symbol, True)),
            }
            if self._ticket_match:
                listed = []
                for item in self._positions.get(symbol) or []:
                    if not isinstance(item, dict):
                        continue
                    row = {key: item.get(key) for key in _POSITION_KEYS}
                    row["ticket"] = item.get("ticket")
                    listed.append(row)
                body["positions"] = listed
            return body

    def publish(self, store):
        symbols = {}
        for symbol in chart_symbols():
            row = self.view(symbol, "M5")
            row["m1"] = self.view(symbol, "M1")["candles"]
            symbols[symbol] = row
        body = {"symbols": symbols}
        store.set_flag(FLAG, json.dumps(body, separators=(",", ":"), ensure_ascii=True))

    def refresh(self, at, *, client=None, quotes=None, desk=None, book=None, ticket_match=False):
        if not _aware(at):
            return
        with self._lock:
            self._ticket_match = ticket_match is True
            self._observe(at, quotes)
            if isinstance(desk, dict):
                for symbol in chart_symbols():
                    self._position[symbol] = position_from_desk(symbol, desk)
                    if self._ticket_match:
                        self._positions[symbol] = positions_from_desk(symbol, desk)
                    self._reprice(symbol, book)
            self._pull(at, client)

    def _reprice(self, symbol, book):
        """Mark an open position from the quote already in memory. No broker read.

        LONG uses the bid and SHORT the ask, the same way ``floating_pnl`` does.
        A stale or missing quote leaves the desk profit in place.
        """
        if self._ticket_match:
            self._reprice_each_ticket(symbol, book)
            return
        position = self._position.get(symbol)
        if position is None or book is None or self._stale.get(symbol, True):
            return
        bid, ask = self._bid.get(symbol), self._ask.get(symbol)
        if bid is None or ask is None:
            return
        row = next((item for item in getattr(book, "positions", ()) or ()
                    if str(getattr(item, "symbol", "") or "") == symbol), None)
        if row is None:
            return
        side = getattr(row, "side", None)
        try:
            mark = Decimal(bid) if side == "LONG" else Decimal(ask) if side == "SHORT" else None
        except (ArithmeticError, ValueError):
            return
        specs = getattr(book, "specs", None)
        spec = specs.get(symbol) if isinstance(specs, dict) else None
        from execution.exness_sizing import floating_pnl
        profit = floating_pnl(side, getattr(row, "price", None), mark, getattr(row, "volume", None), spec)
        if profit is None:
            return
        position["floating"] = format(profit, "f")

    def _reprice_each_ticket(self, symbol, book):
        """One floating P/L per ticket. The first row's mark is not copied onto the second."""
        positions = self._positions.get(symbol) or []
        if not positions or book is None or self._stale.get(symbol, True):
            return
        bid, ask = self._bid.get(symbol), self._ask.get(symbol)
        if bid is None or ask is None:
            return
        by_ticket = {}
        for item in getattr(book, "positions", ()) or ():
            ticket = str(getattr(item, "ticket", "") or "").strip()
            if ticket and ticket not in by_ticket:
                by_ticket[ticket] = item
        specs = getattr(book, "specs", None)
        spec = specs.get(symbol) if isinstance(specs, dict) else None
        from execution.exness_sizing import floating_pnl
        for held in positions:
            row = by_ticket.get(str(held.get("ticket") or "").strip())
            if row is None:
                continue
            side = getattr(row, "side", None)
            try:
                mark = Decimal(bid) if side == "LONG" else Decimal(ask) if side == "SHORT" else None
            except (ArithmeticError, ValueError):
                continue
            profit = floating_pnl(side, getattr(row, "price", None), mark,
                                  getattr(row, "volume", None), spec)
            if profit is None:
                continue
            held["floating"] = format(profit, "f")
        single = self._position.get(symbol)
        if isinstance(single, dict) and positions:
            single["floating"] = positions[0].get("floating")

    def _observe(self, at, quotes):
        boundary = floor_m5_utc(at)
        minute = floor_bar(at, "M1")
        connected = quotes is not None and getattr(quotes, "connected", False) is True
        for symbol in chart_symbols():
            self._close_forming(self._forming, self._closed, symbol, boundary)
            self._close_forming(self._forming_m1, self._m1, symbol, minute)
            slot = quotes.quote(symbol) if connected else None
            if slot is None or slot.tick_at is None or slot.bid is None or slot.ask is None or slot.ask < slot.bid:
                self._stale[symbol] = True
                continue
            bid, ask = _number_text(slot.bid, positive=True), _number_text(slot.ask, positive=True)
            if bid is None or ask is None:
                self._stale[symbol] = True
                continue
            self._bid[symbol] = bid
            self._ask[symbol] = ask
            self._stale[symbol] = False
            self._last_update[symbol] = at.astimezone(timezone.utc).isoformat()
            if _aware(slot.tick_at):
                self._on_tick(symbol, bid, slot.tick_at)
            self._close_forming(self._forming, self._closed, symbol, boundary)
            self._close_forming(self._forming_m1, self._m1, symbol, minute)

    def _on_tick(self, symbol, bid, tick_at):
        self._bump(self._forming, symbol, floor_m5_utc(tick_at).isoformat(), bid)
        self._bump(self._forming_m1, symbol, floor_bar(tick_at, "M1").isoformat(), bid)

    def _bump(self, forming, symbol, key, bid):
        current = forming.get(symbol)
        if current is None or current["time"] != key:
            forming[symbol] = {"time": key, "open": bid, "high": bid, "low": bid, "close": bid}
            return
        current["high"] = format(max(Decimal(current["high"]), Decimal(bid)), "f")
        current["low"] = format(min(Decimal(current["low"]), Decimal(bid)), "f")
        current["close"] = bid

    def _close_forming(self, forming, closed, symbol, boundary):
        current = forming.get(symbol)
        if current is None or not current["time"] < boundary.isoformat():
            return
        self._push(closed, symbol, current)
        forming.pop(symbol, None)

    def _push(self, closed, symbol, row):
        rows = [item for item in closed.get(symbol, []) if item["time"] != row["time"]]
        rows.append({key: row[key] for key in _CANDLE_KEYS})
        rows.sort(key=lambda item: item["time"])
        closed[symbol] = rows[-CLOSED_BARS:]

    def _due(self, at):
        last = self._last_get
        if last is None:
            return True
        try:
            gap = (at - last).total_seconds()
        except TypeError:
            return False
        return gap >= self.interval

    def _fresh_want(self, at):
        want = self._want
        if isinstance(want, dict) and want.get("symbol") in chart_symbols() and want.get("timeframe") in TIMEFRAMES:
            if _aware(want.get("at")):
                try:
                    age = (at - want["at"]).total_seconds()
                except TypeError:
                    age = None
                if age is not None and -120 <= age <= VIEW_FRESH_SECONDS:
                    return want["symbol"], want["timeframe"]
        return _saved_view(at)

    def _pull(self, at, client):
        if client is None or not self._due(at) or not _candle_room(client):
            return
        from execution.session_combo import entry_window
        if entry_window(at):
            return
        symbols = chart_symbols()
        if not symbols:
            return
        want = self._fresh_want(at)
        # The open chart polls every 5 s, so its view never ages out. It still gets
        # every other GET (M1 only while that is on screen). The GETs in between
        # walk the other pairs' M5. One request per interval, same as before.
        if want is None:
            self._served_want = None
        serve_on_screen = want is not None and (want != self._served_want or self._prefer_want)
        if serve_on_screen:
            symbol, shown = want
            timeframe = "M1" if shown == "M1" else "M5"
            self._served_want = want
            self._prefer_want = False
        else:
            if want is None:
                live = [symbol for symbol in symbols if not self._stale.get(symbol, True)]
                roster = live or list(symbols)
            else:
                roster = [symbol for symbol in symbols if symbol != want[0]] or list(symbols)
            symbol = roster[self._turn % len(roster)]
            timeframe = "M5"
            self._turn += 1
            if want is not None:
                self._prefer_want = True
        account = getattr(client, "account_id", None)
        if not isinstance(account, str) or not account.isdigit():
            return
        if timeframe == "M1":
            end = floor_bar(at, "M1")
            start = end - timedelta(minutes=MAX_CANDLE_BARS)
        else:
            end = floor_m5_utc(at)
            start = end - BAR * MAX_CANDLE_BARS
            timeframe = "M5"
        path = _request_path(account, symbol, start, end, timeframe)
        self._last_get = at
        try:
            payload = client.get_json(path)
        except Exception as exc:  # noqa: BLE001 - the host stays out of the log; candles stay as they were
            LOG.warning("component=chart_cache event=CHART_GAP symbol=%s timeframe=%s detail=%s",
                        symbol, timeframe, safe_detail(exc))
            return
        if timeframe == "M1":
            rows, reason = _closed_rows(payload, "M1", end)
            if reason or rows is None:
                LOG.info("component=chart_cache event=CHART_GAP symbol=%s timeframe=M1 reason=%s", symbol, reason)
                return
            self._merge_rows(self._m1, symbol, rows, end)
        else:
            bars, reason = parse_candle_payload(payload, symbol)
            if reason:
                LOG.info("component=chart_cache event=CHART_GAP symbol=%s timeframe=M5 reason=%s", symbol, reason)
                return
            self._merge(symbol, bars, end)
        if not self._last_update.get(symbol):
            self._last_update[symbol] = at.astimezone(timezone.utc).isoformat()
        held = self._m1 if timeframe == "M1" else self._closed
        shown = self._position.get(symbol) or {}
        LOG.info("component=chart_cache event=CHART_CACHE symbol=%s timeframe=%s candles=%s stale=%s floating=%s",
                 symbol, timeframe, len(held.get(symbol, [])), self._stale.get(symbol, True),
                 "yes" if shown.get("floating") else "no")

    def _merge_rows(self, store, symbol, rows, end):
        limit = end.isoformat()
        have = {row["time"]: row for row in store.get(symbol, [])}
        for row in rows:
            if row["time"] >= limit:
                continue
            have[row["time"]] = {key: row[key] for key in _CANDLE_KEYS}
        store[symbol] = [have[key] for key in sorted(have) if key < limit][-CLOSED_BARS:]

    def _merge(self, symbol, bars, boundary):
        limit = boundary.isoformat()
        have = {row["time"]: row for row in self._closed.get(symbol, [])}
        for bar in bars:
            if bar.open_time >= boundary:
                continue
            stamp = bar.open_time.isoformat()
            have[stamp] = {"time": stamp, "open": format(bar.open, "f"), "high": format(bar.high, "f"),
                           "low": format(bar.low, "f"), "close": format(bar.close, "f")}
        ordered = [have[key] for key in sorted(have) if key < limit]
        self._closed[symbol] = ordered[-CLOSED_BARS:]
