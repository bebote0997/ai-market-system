"""Manual close mailbox for cuenta 2. Cuenta 1 is never opened.

The stored reason for the button is exactly ``manual``. A shutdown flatten is
``shutdown`` and is not counted as a manual close.
"""
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import hashlib
import json
import os
import re
import sqlite3
import stat
from pathlib import Path

from execution.account_env import ROLE, account2_state_path, flatten_disabled
from execution.live_book import (OPEN_BOOK_FLAG, live_open_positions, position_ticket,
                                 tickets_from_published)


_TICKET = re.compile(r"^[0-9]{1,20}$")
CUENTA1_CLOSE_FLAG = "AI_FLOOR_CUENTA1_MANUAL_CLOSE"
_OPEN = ("filled", "submitted")
_IN_FLIGHT = ("queued", "sent", "unknown")
_RATE_LIMIT = 5


_REASON_OK = frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_")


def motivo_code(reason):
    """One of ``sl``, ``tp``, ``time``, ``manual``, or empty when it is not one of those."""
    text = str(reason or "").strip()
    if text in ("sl", "tp", "time", "manual"):
        return text
    if text in ("london_1100", "fix_30m"):
        return "time"
    return ""


def program_target_price(quote, fallback=None):
    """The program's own exit. A known manual close is not this price.

    An explicit program exit wins. Otherwise SL or TP is used when that is the
    plan. The stored program price is the remaining target.
    """
    if isinstance(quote, dict):
        explicit = quote.get("program_exit")
        if explicit not in (None, ""):
            return explicit
        kind = str(quote.get("program_kind") or "").strip().lower()
        if kind == "sl" and quote.get("stop") not in (None, ""):
            return quote.get("stop")
        if kind == "tp" and quote.get("target") not in (None, ""):
            return quote.get("target")
        planned = quote.get("program_price")
        if planned not in (None, ""):
            return planned
        if quote.get("target") not in (None, ""):
            return quote.get("target")
    return fallback


def hypothetical_pnl(side, entry, exit_price, known_pnl, take_profit=None, *, program_price=None):
    """Scale the manual fill to the program's own exit. Never copies the manual P/L.

    ``exit_price`` is the distance already taken. ``take_profit`` is the program
    target only when ``program_price`` was not given. A known manual exit does
    not become the program exit.
    """
    target = program_price if program_price not in (None, "") else take_profit
    if exit_price in (None, ""):
        return None
    return program_pnl(side, entry, exit_price, known_pnl, target)


def program_pnl(side, entry, manual_price, manual_pnl, program_price):
    """Scale the known manual P/L by the two price moves. None when a price is missing."""
    try:
        entry = Decimal(str(entry))
        manual_price = Decimal(str(manual_price))
        program_price = Decimal(str(program_price))
        manual_pnl = Decimal(str(manual_pnl))
    except (ArithmeticError, ValueError, TypeError):
        return None
    if side == "LONG":
        done, planned = manual_price - entry, program_price - entry
    elif side == "SHORT":
        done, planned = entry - manual_price, entry - program_price
    else:
        return None
    if done == 0 or not all(item.is_finite() for item in (done, planned, manual_pnl)):
        return None
    return manual_pnl * planned / done


def summarize_manual(rows):
    """Count and P/L of reason ``manual`` only, plus the program P/L when every row has one."""
    manuals = [row for row in rows or () if row.get("reason") == "manual" and row.get("status") == "closed"]
    manual_sum = Decimal(0)
    program = []
    for row in manuals:
        try:
            manual_sum += Decimal(str(row["pnl"]))
        except (ArithmeticError, ValueError, TypeError, KeyError):
            return {"count": len(manuals), "manual_pnl": None, "program_pnl": None}
        planned = row.get("program_pnl")
        if planned is None:
            program.append(None)
        else:
            try:
                program.append(Decimal(str(planned)))
            except (ArithmeticError, ValueError, TypeError):
                program.append(None)
    planned_sum = None if any(item is None for item in program) else sum(program, Decimal(0))
    return {"count": len(manuals), "manual_pnl": manual_sum, "program_pnl": planned_sum}


def _safe_reason(value):
    text = str(value or "")
    if not text or any(ch not in _REASON_OK for ch in text) or len(text) > 40:
        return "broker_rejected"
    return text


def _connect(path):
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(target, timeout=2)
    con.execute("CREATE TABLE IF NOT EXISTS flags (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
    con.execute(
        "CREATE TABLE IF NOT EXISTS close_mailbox ("
        "request_id TEXT PRIMARY KEY, ticket TEXT NOT NULL, enqueued_at TEXT NOT NULL, actor TEXT NOT NULL)")
    con.execute(
        "CREATE TABLE IF NOT EXISTS manual_closes ("
        "request_id TEXT PRIMARY KEY, ticket TEXT NOT NULL, symbol TEXT, side TEXT, "
        "requested_at TEXT NOT NULL, closed_at TEXT, price TEXT, pnl TEXT, program_pnl TEXT, "
        "reason TEXT NOT NULL, status TEXT NOT NULL, actor TEXT NOT NULL, detail TEXT)")
    try:
        os.chmod(target, 0o600)
    except OSError:
        pass
    return con


def cuenta1_manual_close_enabled(env):
    """Exact ``1`` lets Account 1 drain a manual close. Anything else is off."""
    if env is None or not hasattr(env, "get"):
        return False
    return env.get(CUENTA1_CLOSE_FLAG) == "1"


def drain_cuenta1_on_cycle(env, session, *, now=None):
    """One Account 1 mailbox row, only when the flag is exactly ``1``.

    Off returns ``None`` and does not call the broker. A close is only the ticket
    that was queued.
    """
    if not cuenta1_manual_close_enabled(env):
        return None
    broker = getattr(session, "broker", None)
    if broker is None:
        return None
    return drain_one(env, broker, now=now, cuenta="cuenta1",
                     price_of=lambda ticket: quote_from_broker(broker, ticket))


def ticket_ok(ticket):
    """Digits only. A path, a slash or a query never reaches the broker DELETE."""
    return isinstance(ticket, str) and _TICKET.fullmatch(ticket) is not None


def close_state_path(env, cuenta=None):
    """State file for this account. Cuenta 1 is the unsuffixed path, not ``None``.

    Cuenta 2 keeps its own file. A parent with both paths does not mix them.
    ``os.environ`` is a mapping, not a ``dict``.
    """
    if env is None or not hasattr(env, "get"):
        return None
    if cuenta == "cuenta1":
        path = env.get("AI_FLOOR_EXNESS_STATE_DB_PATH")
        return path.strip() if isinstance(path, str) and path.strip() else None
    if cuenta == "cuenta2" or env.get(ROLE) == "cuenta2":
        return account2_state_path(env)
    path = account2_state_path(env)
    if path:
        return path
    main = env.get("AI_FLOOR_EXNESS_STATE_DB_PATH")
    return main.strip() if isinstance(main, str) and main.strip() else None


def open_tickets(env, source=None, cuenta=None):
    """Tickets the panel may close.

    Combo flags still count. The runner's published book
    (``exness_open_tickets``) counts too, so the HTTP route does not need a
    broker. ``source`` remains for a test that already holds the book.
    """
    found = set()
    path = close_state_path(env, cuenta)
    if path is not None and Path(path).is_file():
        try:
            con = sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True, timeout=1)
            rows = con.execute("SELECT key, value FROM flags").fetchall()
            con.close()
        except (OSError, sqlite3.Error):
            rows = ()
        for key, raw in rows:
            if not isinstance(key, str) or not isinstance(raw, str):
                continue
            if key == OPEN_BOOK_FLAG:
                for ticket in tickets_from_published(raw):
                    found.add(ticket)
                continue
            if not key.startswith("combo_"):
                continue
            try:
                parsed = json.loads(raw)
            except ValueError:
                continue
            if not isinstance(parsed, dict) or parsed.get("exited") is True:
                continue
            if parsed.get("status") not in _OPEN:
                continue
            ticket = parsed.get("position_id")
            if ticket_ok(ticket if isinstance(ticket, str) else str(ticket or "")):
                found.add(str(ticket))
    for row in live_open_positions(source) or ():
        ticket = position_ticket(row)
        if ticket_ok(ticket):
            found.add(ticket)
    return found


def enqueue(env, *, ticket, request_id, actor="dashboard", now=None, source=None, cuenta=None):
    """Insert one mailbox row on that account's file. Does not call the broker.

    Cuenta 1 uses its own state file. The published book is enough; ``source``
    is optional.
    """
    path = close_state_path(env, cuenta)
    if path is None or not _request_ok(request_id):
        return {"ok": False, "error": "rejected"}
    if not ticket_ok(ticket):
        return {"ok": False, "error": "format"}
    if ticket not in open_tickets(env, source, cuenta):
        return {"ok": False, "error": "missing"}
    stamp_at = now or datetime.now(timezone.utc)
    stamp = stamp_at.isoformat()
    with _connect(path) as con:
        prior = con.execute("SELECT status FROM manual_closes WHERE request_id = ?", (request_id,)).fetchone()
        if prior is not None:
            return {"ok": False, "error": "duplicate", "status": prior[0]}
        marks = ",".join("?" for _ in _IN_FLIGHT)
        inflight = con.execute(
            f"SELECT 1 FROM manual_closes WHERE ticket = ? AND status IN ({marks})",
            (ticket, *_IN_FLIGHT)).fetchone()
        if inflight is not None:
            return {"ok": False, "error": "duplicate_ticket"}
        cutoff = (stamp_at - timedelta(minutes=1)).isoformat()
        recent = con.execute(
            "SELECT COUNT(*) FROM manual_closes WHERE requested_at >= ?", (cutoff,)).fetchone()[0]
        if recent >= _RATE_LIMIT:
            return {"ok": False, "error": "rate"}
        con.execute("INSERT INTO close_mailbox(request_id, ticket, enqueued_at, actor) VALUES(?, ?, ?, ?)",
                    (request_id, ticket, stamp, actor))
        con.execute(
            "INSERT INTO manual_closes(request_id, ticket, requested_at, reason, status, actor) "
            "VALUES(?, ?, ?, 'manual', 'queued', ?)",
            (request_id, ticket, stamp, actor))
    return {"ok": True, "status": "queued", "request_id": request_id}


def _request_ok(value):
    text = str(value or "")
    return 32 <= len(text) <= 64 and all(ch in "0123456789abcdef" for ch in text)


def list_closes(env, cuenta=None):
    path = close_state_path(env, cuenta)
    if path is None or not Path(path).is_file():
        return []
    try:
        con = sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True, timeout=1)
    except (OSError, sqlite3.Error):
        return []
    try:
        rows = con.execute(
            "SELECT request_id, ticket, symbol, side, requested_at, closed_at, price, pnl, program_pnl, "
            "reason, status, actor, detail FROM manual_closes ORDER BY requested_at").fetchall()
    except sqlite3.Error:
        return []
    finally:
        con.close()
    keys = ("request_id", "ticket", "symbol", "side", "requested_at", "closed_at", "price", "pnl",
            "program_pnl", "reason", "status", "actor", "detail")
    return [dict(zip(keys, row)) for row in rows]


def button_view(closes, ticket):
    """What the panel shows for one ticket. In flight disables the button."""
    rows = [row for row in closes if str(row.get("ticket")) == str(ticket)]
    if not rows:
        return {"state": "idle", "label": "Cerrar ahora", "disabled": False}
    row = rows[-1]
    status = row.get("status")
    if status in ("queued", "sent", "unknown"):
        return {"state": "inflight", "label": "Cierre pedido", "disabled": True}
    if status == "closed":
        return {"state": "closed", "label": "Cerrado", "disabled": True,
                "price": row.get("price"), "pnl": row.get("pnl")}
    if status == "rejected":
        return {"state": "rejected", "label": "Cerrar ahora", "disabled": False,
                "error": row.get("detail") or "broker_rejected"}
    return {"state": "idle", "label": "Cerrar ahora", "disabled": False}


def quote_from_broker(broker, ticket):
    """Price and P/L from the open book, read before the close removes the ticket."""
    try:
        positions = list(broker.open_trades())
    except Exception:  # noqa: BLE001
        return {}
    for item in positions:
        if str(getattr(item, "ticket", "")) != str(ticket):
            continue
        price = getattr(item, "current", None)
        if price is None:
            price = getattr(item, "price", None)
        return {
            "price": None if price is None else str(price),
            "pnl": None if getattr(item, "profit", None) is None else str(item.profit),
            "entry": None if getattr(item, "entry", None) is None else str(item.entry),
            "side": getattr(item, "side", None),
            "symbol": getattr(item, "symbol", None),
            "program_price": None if getattr(item, "target", None) is None else str(item.target),
        }
    return {}


def drain_one(env, broker, *, now=None, price_of=None, program_price_of=None, cuenta=None):
    """One mailbox row. A rejected close stays on this account and is not retried here."""
    path = close_state_path(env, cuenta)
    if path is None or not Path(path).is_file():
        return None
    with _connect(path) as con:
        row = con.execute(
            "SELECT request_id, ticket FROM close_mailbox ORDER BY enqueued_at LIMIT 1").fetchone()
        if row is None:
            return None
        request_id, ticket = row
        con.execute("UPDATE manual_closes SET status = 'sent' WHERE request_id = ?", (request_id,))
    reader = price_of or (lambda item: quote_from_broker(broker, item))
    quote = {}
    if callable(reader):
        try:
            quote = reader(ticket) or {}
        except Exception:  # noqa: BLE001
            quote = {}
    try:
        result = broker.close_market(ticket, reason="manual", client_id=f"manual-{request_id}")
    except Exception:  # noqa: BLE001 - the row stays sent and the next loop can see it
        _finish(path, request_id, ticket, status="unknown", detail="close_failed", now=now)
        return {"request_id": request_id, "status": "unknown"}
    status = getattr(result, "status", None)
    if status == "REJECTED":
        _finish(path, request_id, ticket, status="rejected", detail=_safe_reason(getattr(result, "reason", None)),
                now=now)
        return {"request_id": request_id, "status": "rejected"}
    gone = True
    try:
        gone = not any(str(getattr(item, "ticket", "")) == str(ticket) for item in broker.open_trades())
    except Exception:  # noqa: BLE001
        gone = False
    if not gone:
        _finish(path, request_id, ticket, status="unknown", detail="still_open", now=now)
        return {"request_id": request_id, "status": "unknown"}
    price, pnl = quote.get("price"), quote.get("pnl")
    symbol, side = quote.get("symbol"), quote.get("side")
    planned = quote.get("program_price")
    if planned is None and callable(program_price_of):
        try:
            planned = program_price_of(ticket)
        except Exception:  # noqa: BLE001
            planned = None
    from execution.panel_polish import polish_enabled
    if polish_enabled(env):
        planned = program_target_price(quote, planned)
        program = hypothetical_pnl(side, quote.get("entry"), price, pnl, program_price=planned)
    else:
        program = program_pnl(side, quote.get("entry"), price, pnl, planned)
    _finish(path, request_id, ticket, status="closed", price=price, pnl=pnl, program_pnl=program,
            symbol=symbol, side=side, now=now)
    return {"request_id": request_id, "status": "closed", "price": price, "pnl": pnl, "program_pnl": program}


def _finish(path, request_id, ticket, *, status, detail=None, price=None, pnl=None, program_pnl=None,
            symbol=None, side=None, now=None):
    stamp = (now or datetime.now(timezone.utc)).isoformat()
    with _connect(path) as con:
        con.execute(
            "UPDATE manual_closes SET status = ?, closed_at = ?, price = ?, pnl = ?, program_pnl = ?, "
            "symbol = COALESCE(?, symbol), side = COALESCE(?, side), detail = ? WHERE request_id = ?",
            (status, stamp if status in ("closed", "rejected") else None,
             None if price is None else str(price), None if pnl is None else str(pnl),
             None if program_pnl is None else format(program_pnl, "f"),
             symbol, side, detail, request_id))
        con.execute("DELETE FROM close_mailbox WHERE request_id = ?", (request_id,))


def stop_request_path(env):
    """Persistent stop marker, next to the cuenta 2 state database. Only a human removes it."""
    state = account2_state_path(env)
    if not state:
        return None
    return Path(state).with_name("cuenta2_stop.request")


def _marker_stat(path):
    """lstat of the marker. A symlink is refused and never followed."""
    try:
        st = os.lstat(path)
    except OSError:
        return None
    if stat.S_ISLNK(st.st_mode):
        return None
    return st


def stop_requested(env):
    path = stop_request_path(env)
    if path is None:
        return False
    st = _marker_stat(path)
    return st is not None and stat.S_ISREG(st.st_mode)


def write_stop_request(env):
    """Create the marker at mode 0600. A symlink is rejected and its target is not written."""
    path = stop_request_path(env)
    if path is None:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    existing = _marker_stat(path)
    if existing is not None:
        return stat.S_ISREG(existing.st_mode)
    try:
        if os.lstat(path):
            return False
    except FileNotFoundError:
        pass
    except OSError:
        return False
    flags = os.O_CREAT | os.O_WRONLY | os.O_EXCL
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    try:
        fd = os.open(path, flags, 0o600)
    except OSError:
        return False
    try:
        os.write(fd, b"stop\n")
        os.fchmod(fd, 0o600)
    finally:
        os.close(fd)
    return True


def clear_stop_request(env):
    """Human removal of a regular marker. A symlink is left in place so its target is not deleted."""
    path = stop_request_path(env)
    if path is None:
        return False
    st = _marker_stat(path)
    if st is None or not stat.S_ISREG(st.st_mode):
        return False
    os.unlink(path)
    return True


def clear_operator_stop(env):
    """Drop a leftover mark. A normal start calls this and does not flatten."""
    path = account2_state_path(env)
    if path is None or not Path(path).is_file():
        return False
    with _connect(path) as con:
        con.execute("DELETE FROM flags WHERE key = 'cuenta2_operator_stop'")
    return True


_RUN_MODE = "cuenta2_run_mode"


def publish_operator_mode(env):
    """Store the live flag (full, exits, off) where the cuenta 2 process can read it."""
    from execution.account_env import account2_mode
    path = account2_state_path(env)
    if path is None:
        return False
    mode = account2_mode(env)
    if mode not in ("full", "exits", "off"):
        mode = "off"
    with _connect(path) as con:
        con.execute(
            "INSERT INTO flags(key, value) VALUES(?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (_RUN_MODE, mode))
    return True


def watch_operator_mode(env, seen):
    """First value is the baseline and never flattens. A later off or exits does.

    ``seen`` is a dict the running process keeps. A normal start passes a new dict.
    """
    path = account2_state_path(env)
    mode = "full"
    if path is not None and Path(path).is_file():
        try:
            con = sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True, timeout=1)
            row = con.execute("SELECT value FROM flags WHERE key = ?", (_RUN_MODE,)).fetchone()
            con.close()
        except (OSError, sqlite3.Error):
            row = None
        if row is not None and row[0] in ("full", "exits", "off"):
            mode = row[0]
    if not isinstance(seen, dict):
        return "run"
    if "mode" not in seen:
        seen["mode"] = mode
        return "run"
    if mode == seen["mode"]:
        return "idle" if mode != "full" else "run"
    seen["mode"] = mode
    if mode == "full":
        return "run"
    return "flatten"


def mark_operator_stop(env):
    """The only mark that allows a flatten. A deploy SIGTERM does not write it."""
    path = account2_state_path(env)
    if path is None:
        return False
    with _connect(path) as con:
        con.execute(
            "INSERT INTO flags(key, value) VALUES('cuenta2_operator_stop', '1') "
            "ON CONFLICT(key) DO UPDATE SET value = '1'")
    return True


def operator_stop_marked(env):
    path = account2_state_path(env)
    if path is None or not Path(path).is_file():
        return False
    try:
        con = sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True, timeout=1)
        row = con.execute("SELECT value FROM flags WHERE key = 'cuenta2_operator_stop'").fetchone()
        con.close()
    except (OSError, sqlite3.Error):
        return False
    return row is not None and row[0] == "1"


def should_flatten(env):
    """Operator mark, and not disabled. SIGTERM alone is not a reason."""
    if flatten_disabled(env):
        return False
    return operator_stop_marked(env)


def flatten_open(env, broker, *, now=None, attempts=3, alert=None):
    """Close every open ticket. A reject is alerted and retried, then left open."""
    path = account2_state_path(env)
    if path is None or not should_flatten(env):
        return []
    try:
        positions = list(broker.open_trades())
    except Exception:  # noqa: BLE001
        return []
    done = []
    stamp = (now or datetime.now(timezone.utc)).isoformat()
    tries = attempts if isinstance(attempts, int) and attempts > 0 else 3
    for item in positions:
        ticket = str(getattr(item, "ticket", "") or "")
        if not ticket_ok(ticket):
            continue
        request_id = hashlib.sha256(f"shutdown:{ticket}".encode("utf-8")).hexdigest()
        status, detail = "rejected", "broker_rejected"
        for _attempt in range(tries):
            try:
                result = broker.close_market(ticket, reason="shutdown", client_id=f"shutdown-{ticket}")
            except Exception:  # noqa: BLE001
                detail = "close_failed"
                _alert(alert, ticket, detail)
                continue
            if getattr(result, "status", None) == "REJECTED":
                detail = _safe_reason(getattr(result, "reason", None))
                _alert(alert, ticket, detail)
                continue
            status, detail = "closed", None
            break
        with _connect(path) as con:
            con.execute(
                "INSERT OR REPLACE INTO manual_closes(request_id, ticket, symbol, side, requested_at, closed_at, "
                "reason, status, actor, detail) VALUES(?, ?, ?, ?, ?, ?, 'shutdown', ?, 'shutdown', ?)",
                (request_id, ticket, getattr(item, "symbol", None), getattr(item, "side", None), stamp,
                 stamp if status == "closed" else None, status, detail))
        if status == "closed":
            done.append(ticket)
    return done


def _alert(alert, ticket, detail):
    if not callable(alert):
        return
    try:
        alert("EXNESS_EXIT_FAILED", {"reason": detail, "ticket": ticket, "cuenta": "cuenta2"})
    except Exception:  # noqa: BLE001
        return


def record_signal(env, signal_id):
    path = account2_state_path(env)
    if path is None or not signal_id:
        return
    with _connect(path) as con:
        con.execute(
            "INSERT INTO flags(key, value) VALUES('cuenta2_signal', ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (json.dumps({"signal_id": signal_id}),))


def signal_taken(env, signal_id):
    path = account2_state_path(env)
    if path is None or not Path(path).is_file():
        return False
    try:
        con = sqlite3.connect(path, timeout=2)
        row = con.execute("SELECT value FROM flags WHERE key = 'cuenta2_signal'").fetchone()
        con.close()
    except sqlite3.Error:
        return False
    if row is None:
        return False
    try:
        return json.loads(row[0]).get("signal_id") == signal_id
    except (TypeError, ValueError):
        return False
