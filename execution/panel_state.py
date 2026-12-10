"""One shared panel snapshot. Pure. No network, no account id, no host.

Off unless ``AI_FLOOR_PANEL_STATE`` is exactly ``1``. Unset leaves the panel
on the paths it already has. Publishing uses the book already in memory.
"""
from datetime import datetime, timezone
from decimal import Decimal
import json
import os

from execution.daily_loss_limit import trading_pnl
from execution.exness_brakes import (
    ANOMALY_FLAG, DAY_EQUITY_FLAG, DAY_TRANSFERS_FLAG, DAY_UNRECONCILED_FLAG,
    START_FLAG, START_TRANSFERS_FLAG, START_UNRECONCILED_FLAG,
    USC_DAILY, USC_DRAWDOWN, _money)
from execution.exness_sizing import InstrumentSpec, floating_pnl


PANEL_STATE_ENV = "AI_FLOOR_PANEL_STATE"
FLAG = "panel_state"
QUOTE_FRESH_SECONDS = 12
BOOK_FRESH_SECONDS = 60
AMBER_SECONDS = 15
RED_SECONDS = 60


def enabled(env=None):
    """Exact ``1`` turns the shared snapshot on. Anything else, including unset, is off."""
    try:
        raw = (os.environ if env is None else env).get(PANEL_STATE_ENV)
    except Exception:  # noqa: BLE001 - a broken mapping stays off
        return False
    return raw == "1"


def _iso(value):
    if isinstance(value, datetime) and value.tzinfo is not None and value.utcoffset() is not None:
        return value.astimezone(timezone.utc).isoformat()
    return None


def _aware(value):
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str) and value.strip():
        text = value.strip()
        if text.endswith(("Z", "z")):
            text = text[:-1] + "+00:00"
        try:
            parsed = datetime.fromisoformat(text)
        except ValueError:
            return None
    else:
        return None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return None
    return parsed.astimezone(timezone.utc)


def _text(amount):
    if not isinstance(amount, Decimal) or not amount.is_finite():
        return None
    return format(amount, "f")


def _spec(contract, rate):
    if not isinstance(contract, Decimal) or not isinstance(rate, Decimal):
        return None
    if contract <= 0 or rate <= 0:
        return None
    try:
        return InstrumentSpec(Decimal("0.01"), Decimal("0.01"), 5, contract, rate)
    except ValueError:
        return None


def _quote_age(tick_at, now):
    stamp = _aware(tick_at)
    if stamp is None:
        return None
    return (now - stamp).total_seconds()


def _row_live(item, now, connected):
    """Price and P/L from the same mark. A stale tick keeps the book pair."""
    side = item.get("side") if item.get("side") in ("LONG", "SHORT") else None
    age = _quote_age(item.get("tick_at"), now)
    fresh = (connected and side is not None and age is not None and -2 <= age <= QUOTE_FRESH_SECONDS
             and isinstance(item.get("bid"), Decimal) and isinstance(item.get("ask"), Decimal)
             and item["ask"] >= item["bid"])
    spec = _spec(item.get("contract_size"), item.get("profit_rate"))
    entry, lots = item.get("entry"), item.get("lots")
    if fresh and spec is not None and isinstance(entry, Decimal) and isinstance(lots, Decimal):
        mark = item["bid"] if side == "LONG" else item["ask"]
        profit = floating_pnl(side, entry, mark, lots, spec)
        if profit is not None:
            return {
                "mark": mark, "mark_side": "bid" if side == "LONG" else "ask",
                "floating": profit, "bid": item["bid"], "ask": item["ask"],
                "tick_at": _aware(item.get("tick_at")), "live": True,
            }
    book = item.get("profit_book") if isinstance(item.get("profit_book"), Decimal) else None
    return {"mark": None, "mark_side": None, "floating": book, "bid": None, "ask": None,
            "tick_at": None, "live": False}


def build_panel_state(*, at, seq, balance, equity_book, currency, day_base, brake_start,
                      day_transfers, cycle_transfers, daily_limit, drawdown_limit,
                      positions, book_at, cycle_at, connected, market_closed,
                      halt=False, halt_reason="none", market_quotes=(), reconcile="none"):
    """One ``at`` for every figure. Positions are keyed by ticket. Deterministic."""
    if not isinstance(at, datetime) or at.tzinfo is None or at.utcoffset() is None:
        raise ValueError("at must be a timezone-aware datetime")
    if isinstance(seq, bool) or not isinstance(seq, int) or seq < 0:
        raise ValueError("seq must be a non-negative int")
    code = currency if currency in ("USC", "USD") else "USC"
    connected = connected is True
    market_closed = market_closed is True
    rows_in = positions if isinstance(positions, (list, tuple)) else ()
    built = []
    quote_ages = []
    quote_problem = False
    float_now = []
    float_book = []
    for item in rows_in:
        if not isinstance(item, dict):
            continue
        ticket = str(item.get("ticket") or "").strip()
        if not ticket or any(ch.isspace() for ch in ticket):
            continue
        live = _row_live(item, at, connected)
        if not live["live"]:
            quote_problem = True
        age = _quote_age(item.get("tick_at"), at)
        if age is not None:
            quote_ages.append(age)
        book_profit = item.get("profit_book") if isinstance(item.get("profit_book"), Decimal) else None
        if book_profit is not None:
            float_book.append(book_profit)
        if live["floating"] is not None:
            float_now.append(live["floating"])
        built.append({
            "ticket": ticket,
            "symbol": item.get("symbol") if isinstance(item.get("symbol"), str) else "",
            "side": item.get("side") if item.get("side") in ("LONG", "SHORT") else None,
            "lots": _text(item.get("lots")) if isinstance(item.get("lots"), Decimal) else None,
            "entry": _text(item.get("entry")) if isinstance(item.get("entry"), Decimal) else None,
            "sl": _text(item.get("sl")) if isinstance(item.get("sl"), Decimal) else None,
            "tp": _text(item.get("tp")) if isinstance(item.get("tp"), Decimal) else None,
            "mark": _text(live["mark"]) if live["mark"] is not None else None,
            "mark_side": live["mark_side"],
            "bid": _text(live["bid"]) if live["bid"] is not None else None,
            "ask": _text(live["ask"]) if live["ask"] is not None else None,
            "tick_at": _iso(live["tick_at"]),
            "floating": _text(live["floating"]) if live["floating"] is not None else None,
            "_floating": live["floating"],
        })
    book_age = None
    book_stamp = _aware(book_at)
    if book_stamp is not None:
        book_age = (at - book_stamp).total_seconds()
    if equity_book is None and book_stamp is None and not built:
        reason, stale = "no_service", True
    elif market_closed:
        reason, stale = "closed", True
    elif built and (not connected or quote_problem):
        reason, stale = "quotes", True
    elif book_age is None or book_age > BOOK_FRESH_SECONDS:
        reason, stale = "book", True
    else:
        reason, stale = None, False
    equity_live = equity_book if isinstance(equity_book, Decimal) else None
    basis = "book"
    book_fresh = book_stamp is not None and book_age is not None and 0 <= book_age <= BOOK_FRESH_SECONDS
    if (book_fresh and isinstance(equity_book, Decimal) and built and len(float_now) == len(built)
            and len(float_book) == len(built) and not quote_problem and connected):
        equity_live = equity_book + (sum(float_now, Decimal(0)) - sum(float_book, Decimal(0)))
        basis = "book+delta"
    check = None
    if isinstance(equity_book, Decimal) and isinstance(balance, Decimal) and len(float_book) == len(built):
        check = abs(equity_book - (balance + sum(float_book, Decimal(0))))
    day_pnl = trading_pnl(equity_live, day_base, day_transfers or 0)
    cycle_pnl = trading_pnl(equity_live, brake_start, cycle_transfers or 0)
    used_daily = None if day_pnl is None else (Decimal(0) if day_pnl >= 0 else -day_pnl)
    used_total = None if cycle_pnl is None else (Decimal(0) if cycle_pnl >= 0 else -cycle_pnl)
    floating_total = sum((row["_floating"] for row in built if row["_floating"] is not None), Decimal(0)) if built else Decimal(0)
    if built and any(row["_floating"] is None for row in built):
        floating_total = None
    quote_age = max(quote_ages) if quote_ages else None
    newest = None
    for item in rows_in:
        if isinstance(item, dict):
            stamp = _aware(item.get("tick_at"))
            if stamp is not None and (newest is None or stamp > newest):
                newest = stamp
    public = []
    for row in built:
        public.append({key: row[key] for key in (
            "ticket", "symbol", "side", "lots", "entry", "sl", "tp", "mark", "mark_side",
            "bid", "ask", "tick_at", "floating")})
    return {
        "v": 1,
        "seq": seq,
        "at": _iso(at),
        "sources": {"book_at": _iso(book_stamp), "quote_at": _iso(newest), "cycle_at": _iso(_aware(cycle_at))},
        "state": {
            "stale": stale,
            "stale_reason": reason,
            "quote_age_s": None if quote_age is None else format(Decimal(str(quote_age)).quantize(Decimal("0.1")), "f"),
            "book_age_s": None if book_age is None else format(Decimal(str(book_age)).quantize(Decimal("0.1")), "f"),
            "market_closed": market_closed,
            "halt": halt is True,
            "halt_reason": halt_reason if isinstance(halt_reason, str) and halt_reason else "none",
            "reconcile": reconcile if reconcile in ("sin conciliar", "anomalia") else "none",
        },
        "account": {
            "currency": code,
            "balance": _text(balance) if isinstance(balance, Decimal) else None,
            "equity_book": _text(equity_book) if isinstance(equity_book, Decimal) else None,
            "equity_live": _text(equity_live) if equity_live is not None else None,
            "equity_basis": basis,
            "equity_check_delta": _text(check) if check is not None else None,
            "day_base": _text(day_base) if isinstance(day_base, Decimal) else None,
            "brake_start": _text(brake_start) if isinstance(brake_start, Decimal) else None,
            "today_pl": _text(day_pnl) if day_pnl is not None else None,
            "cycle_pl": _text(cycle_pnl) if cycle_pnl is not None else None,
            "daily_limit": _text(daily_limit) if isinstance(daily_limit, Decimal) else None,
            "drawdown_limit": _text(drawdown_limit) if isinstance(drawdown_limit, Decimal) else None,
            "used_daily": _text(used_daily) if used_daily is not None else None,
            "used_total": _text(used_total) if used_total is not None else None,
        },
        "positions": public,
        "floating_total": _text(floating_total) if floating_total is not None else None,
        "quotes": _quotes(rows_in, market_quotes),
    }


def _put_quote(found, item):
    if not isinstance(item, dict):
        return
    symbol = item.get("symbol") if isinstance(item.get("symbol"), str) else ""
    if len(symbol) != 6 or not symbol.isalpha() or symbol in found:
        return
    bid, ask = item.get("bid"), item.get("ask")
    if not isinstance(bid, Decimal) or not isinstance(ask, Decimal):
        return
    found[symbol] = {"bid": format(bid, "f"), "ask": format(ask, "f"), "tick_at": _iso(item.get("tick_at"))}


def _quotes(rows, market_quotes=()):
    """Position quotes first, then every other symbol already in the quote book."""
    found = {}
    for item in rows if isinstance(rows, (list, tuple)) else ():
        _put_quote(found, item)
    for item in market_quotes or ():
        _put_quote(found, item)
    return found


def empty_state(at, seq, *, market_closed=False):
    return build_panel_state(
        at=at, seq=seq, balance=None, equity_book=None, currency="USC",
        day_base=None, brake_start=None, day_transfers=0, cycle_transfers=0,
        daily_limit=None, drawdown_limit=None, positions=(), book_at=None, cycle_at=None,
        connected=False, market_closed=market_closed)


def present(snap, now):
    """Age and badge from the snapshot clock. ``overlay`` is false when the snapshot cannot be shown."""
    now = _aware(now)
    missing = {"overlay": False, "badge": "SIN DATOS VIVOS", "tone": "bad", "text": "sin servicio", "age_s": None}
    if now is None or not isinstance(snap, dict):
        return missing
    at = _aware(snap.get("at"))
    if at is None:
        return missing
    age = (now - at).total_seconds()
    if age < 0:
        age = 0
    state = snap.get("state") if isinstance(snap.get("state"), dict) else {}
    if age > RED_SECONDS:
        minutes = int(age // 60) or 1
        return {"overlay": False, "badge": f"DATOS VIEJOS · hace {minutes} min", "tone": "bad",
                "text": f"última lectura {_clock(at)}", "age_s": age}
    if state.get("market_closed") is True or state.get("stale_reason") == "closed":
        return {"overlay": True, "badge": "Mercado cerrado", "tone": "wait",
                "text": f"Mercado cerrado · {_clock(at)}", "age_s": age}
    if state.get("stale_reason") == "no_service":
        return missing
    if state.get("stale_reason") == "quotes":
        return {"overlay": True, "badge": "sin cotización", "tone": "wait",
                "text": f"sin cotización · hace {int(age)} s", "age_s": age}
    if age > AMBER_SECONDS or state.get("stale_reason") == "book":
        return {"overlay": True, "badge": f"retrasado hace {int(age)} s", "tone": "wait",
                "text": f"retrasado hace {int(age)} s", "age_s": age}
    return {"overlay": True, "badge": "", "tone": "",
            "text": f"Actualizado {_clock(at)} · hace {int(age)} s", "age_s": age}


def _clock(at):
    try:
        from ui.i18n_es import datetime_et
        return datetime_et(at)
    except Exception:  # noqa: BLE001 - the ISO instant is still honest
        return at.astimezone(timezone.utc).strftime("%H:%M:%S")


def _stored_money(store, key):
    try:
        raw = store.get_flag(key)
    except Exception:  # noqa: BLE001 - an unreadable flag is no base, not a guessed one
        return None
    return _money(raw)


def _book_quotes(book, quotes):
    """Bid/ask for every chart symbol, including pairs with no open position."""
    names = []
    try:
        from execution.chart_cache import chart_symbols
        names.extend(chart_symbols())
    except Exception:  # noqa: BLE001 - a missing roster still keeps the open symbols
        names = []
    for item in getattr(book, "positions", ()) or ():
        symbol = str(getattr(item, "symbol", "") or "")
        if symbol and symbol not in names:
            names.append(symbol)
    out = []
    for symbol in names:
        slot = quotes.quote(symbol) if quotes is not None and hasattr(quotes, "quote") else None
        if slot is None:
            continue
        out.append({
            "symbol": symbol,
            "bid": _money(getattr(slot, "bid", None)),
            "ask": _money(getattr(slot, "ask", None)),
            "tick_at": getattr(slot, "tick_at", None),
        })
    return out


def snapshot_from_book(book, *, at, seq, store, cycle_at=None, market_closed=False, book_at=None,
                        daily_limit=None, drawdown_limit=None):
    """Build from the book the session already holds. Does not call the broker."""
    money = getattr(book, "balance", None)
    balance = None if money is None else _money(getattr(money, "balance", None))
    equity = None if money is None else _money(getattr(money, "equity", None))
    currency = getattr(money, "currency", None) if money is not None else None
    code = currency.strip().upper() if isinstance(currency, str) else "USC"
    if code not in ("USC", "USD"):
        code = "USC"
    day_base = _stored_money(store, DAY_EQUITY_FLAG)
    brake_start = _stored_money(store, START_FLAG)
    day_transfers = _stored_money(store, DAY_TRANSFERS_FLAG) or Decimal(0)
    cycle_transfers = _stored_money(store, START_TRANSFERS_FLAG) or Decimal(0)
    day_unreconciled = _stored_money(store, DAY_UNRECONCILED_FLAG) or Decimal(0)
    cycle_unreconciled = _stored_money(store, START_UNRECONCILED_FLAG) or Decimal(0)
    anomaly = None
    try:
        anomaly = store.get_flag(ANOMALY_FLAG) if store is not None else None
    except Exception:  # noqa: BLE001
        anomaly = None
    reconcile = "sin conciliar" if (day_unreconciled or cycle_unreconciled) else (
        "anomalia" if isinstance(anomaly, str) and anomaly.startswith("{") else "none")
    day_transfers = day_transfers + day_unreconciled
    cycle_transfers = cycle_transfers + cycle_unreconciled
    daily = daily_limit if isinstance(daily_limit, Decimal) else (USC_DAILY if code == "USC" else Decimal("10"))
    drawdown = drawdown_limit if isinstance(drawdown_limit, Decimal) else (
        USC_DRAWDOWN if code == "USC" else Decimal("50"))
    quotes = getattr(book, "quotes", None)
    connected = bool(quotes is not None and getattr(quotes, "connected", False) is True)
    specs = getattr(book, "specs", None) if isinstance(getattr(book, "specs", None), dict) else {}
    rows = []
    for item in getattr(book, "positions", ()) or ():
        symbol = str(getattr(item, "symbol", "") or "")
        slot = quotes.quote(symbol) if quotes is not None and hasattr(quotes, "quote") else None
        spec = specs.get(symbol)
        rows.append({
            "ticket": str(getattr(item, "ticket", "") or ""),
            "symbol": symbol,
            "side": getattr(item, "side", None),
            "lots": _money(getattr(item, "volume", None)),
            "entry": _money(getattr(item, "price", None)),
            "sl": _money(getattr(item, "stop", None)),
            "tp": _money(getattr(item, "target", None)),
            "profit_book": _money(getattr(item, "profit", None)),
            "contract_size": None if spec is None else spec.contract_size,
            "profit_rate": None if spec is None else spec.profit_rate,
            "bid": None if slot is None else _money(getattr(slot, "bid", None)),
            "ask": None if slot is None else _money(getattr(slot, "ask", None)),
            "tick_at": None if slot is None else getattr(slot, "tick_at", None),
        })
    return build_panel_state(
        at=at, seq=seq, balance=balance, equity_book=equity, currency=code,
        day_base=day_base, brake_start=brake_start, day_transfers=day_transfers,
        cycle_transfers=cycle_transfers, daily_limit=daily, drawdown_limit=drawdown,
        positions=rows, book_at=book_at, cycle_at=cycle_at,
        connected=connected, market_closed=market_closed,
        market_quotes=_book_quotes(book, quotes), reconcile=reconcile)


def publish_panel_state(session, at):
    """Write ``panel_state`` when the flag is on. No broker call. Off → no write.

    Transfer detection runs only when ``AI_FLOOR_TRANSFER_DETECT`` is exactly ``1``.
    """
    if not isinstance(at, datetime) or at.tzinfo is None or at.utcoffset() is None:
        return False
    _observe_transfers(session, at)
    if not enabled(getattr(session, "_env", None)):
        return False
    broker = getattr(session, "broker", None)
    brakes = getattr(broker, "_brakes", None) if broker is not None else None
    store = getattr(brakes, "_store", None) if brakes is not None else None
    if store is None or not hasattr(store, "set_flag"):
        return False
    seq = getattr(session, "_panel_seq", 0)
    seq = seq + 1 if isinstance(seq, int) and not isinstance(seq, bool) else 1
    session._panel_seq = seq
    closed = False
    try:
        from execution.trade_duration import entries_blocked
        closed = entries_blocked(at) is True
    except Exception:  # noqa: BLE001 - a closed-market check must not stop the publish
        closed = False
    book = getattr(session, "_chart_book", None)
    book_at = getattr(session, "_desk_refresh_at", None)
    if book is None:
        snap = empty_state(at, seq, market_closed=closed)
    else:
        money = getattr(book, "balance", None)
        raw_code = getattr(money, "currency", None) if money is not None else None
        code = raw_code.strip().upper() if isinstance(raw_code, str) else "USC"
        pair = brakes._limits(code) if hasattr(brakes, "_limits") else None
        daily = None if pair is None else pair[0]
        drawdown = None if pair is None else pair[1]
        snap = snapshot_from_book(
            book, at=at, seq=seq, store=store, cycle_at=getattr(session, "_cycle_at", None),
            market_closed=closed, book_at=book_at, daily_limit=daily, drawdown_limit=drawdown)
    store.set_flag(FLAG, json.dumps(snap, separators=(",", ":"), ensure_ascii=True))
    return True


def _observe_transfers(session, at):
    """Live deals versus the balance change. The closed-deal cache is not a source.

    ``AI_FLOOR_TRANSFER_DETECT`` unset skips the call, so nothing is written.
    """
    import os
    from execution.exness_brakes import transfer_detect_enabled
    env = getattr(session, "_env", None)
    if not transfer_detect_enabled(env if env is not None else os.environ):
        return
    broker = getattr(session, "broker", None)
    brakes = getattr(broker, "_brakes", None) if broker is not None else None
    book = getattr(session, "_chart_book", None)
    money = getattr(book, "balance", None) if book is not None else None
    balance = _money(getattr(money, "balance", None)) if money is not None else None
    if brakes is None or not hasattr(brakes, "note_balance") or balance is None:
        return
    try:
        brakes.note_balance(balance, _live_deal_source(session, at), at)
    except Exception:  # noqa: BLE001 - a transfer note must not stop the poll
        return


def _live_deal_source(session, at):
    """One live history read. A missing client is not a fresh source."""
    from datetime import timedelta
    from execution.combo_history import fetch_transfer_deals
    from execution.exness_brakes import anchor_deal_source
    broker = getattr(session, "broker", None)
    transport = getattr(broker, "_transport", None) if broker is not None else None
    client = getattr(transport, "_client", None) if transport is not None else None
    if client is None or not callable(getattr(client, "get_json", None)):
        return None
    try:
        rows, complete = fetch_transfer_deals(client, at - timedelta(days=2), at)
    except Exception:  # noqa: BLE001 - a failed read is a stale source
        return None
    # Freshness is the response clock only. An old last deal does not age this read.
    return anchor_deal_source(rows, datetime.now(timezone.utc), complete=complete)
