"""Manual close mailbox for cuenta 2. Cuenta 1 is never opened.

The stored reason for the button is exactly ``manual``. A shutdown flatten is
``shutdown`` and is not counted as a manual close.
"""
from datetime import datetime, timezone
from decimal import Decimal
import hashlib
import json
import os
import sqlite3
from pathlib import Path

from execution.account_env import account2_state_path


_REASON_OK = frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_")


def motivo_code(reason):
    """One of ``sl``, ``tp``, ``time``, ``manual``, or empty when it is not one of those."""
    text = str(reason or "").strip()
    if text in ("sl", "tp", "time", "manual"):
        return text
    if text in ("london_1100", "fix_30m"):
        return "time"
    return ""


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


def enqueue(env, *, ticket, request_id, actor="dashboard", now=None):
    """Insert one mailbox row on the cuenta 2 file. Does not call the broker."""
    path = account2_state_path(env)
    if path is None or not _request_ok(request_id) or not str(ticket or "").strip():
        return {"ok": False, "error": "rejected"}
    stamp = (now or datetime.now(timezone.utc)).isoformat()
    with _connect(path) as con:
        prior = con.execute("SELECT status FROM manual_closes WHERE request_id = ?", (request_id,)).fetchone()
        if prior is not None:
            return {"ok": False, "error": "duplicate", "status": prior[0]}
        con.execute("INSERT INTO close_mailbox(request_id, ticket, enqueued_at, actor) VALUES(?, ?, ?, ?)",
                    (request_id, str(ticket).strip(), stamp, actor))
        con.execute(
            "INSERT INTO manual_closes(request_id, ticket, requested_at, reason, status, actor) "
            "VALUES(?, ?, ?, 'manual', 'queued', ?)",
            (request_id, str(ticket).strip(), stamp, actor))
    return {"ok": True, "status": "queued", "request_id": request_id}


def _request_ok(value):
    text = str(value or "")
    return 32 <= len(text) <= 64 and all(ch in "0123456789abcdef" for ch in text)


def list_closes(env):
    path = account2_state_path(env)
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


def drain_one(env, broker, *, now=None, price_of=None, program_price_of=None):
    """One mailbox row. A rejected close stays on this account and is not retried here."""
    path = account2_state_path(env)
    if path is None or not Path(path).is_file():
        return None
    with _connect(path) as con:
        row = con.execute(
            "SELECT request_id, ticket FROM close_mailbox ORDER BY enqueued_at LIMIT 1").fetchone()
        if row is None:
            return None
        request_id, ticket = row
        con.execute("UPDATE manual_closes SET status = 'sent' WHERE request_id = ?", (request_id,))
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
    price = pnl = program = symbol = side = None
    if callable(price_of):
        try:
            quote = price_of(ticket) or {}
        except Exception:  # noqa: BLE001
            quote = {}
        price, pnl = quote.get("price"), quote.get("pnl")
        symbol, side = quote.get("symbol"), quote.get("side")
        planned = quote.get("program_price")
        if planned is None and callable(program_price_of):
            try:
                planned = program_price_of(ticket)
            except Exception:  # noqa: BLE001
                planned = None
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


def flatten_open(env, broker, *, now=None):
    """Close every open ticket on this broker, then return. Used before cuenta 2 stops."""
    path = account2_state_path(env)
    if path is None:
        return []
    try:
        positions = list(broker.open_trades())
    except Exception:  # noqa: BLE001
        return []
    done = []
    stamp = (now or datetime.now(timezone.utc)).isoformat()
    for item in positions:
        ticket = str(getattr(item, "ticket", "") or "")
        if not ticket:
            continue
        request_id = hashlib.sha256(f"shutdown:{ticket}".encode("utf-8")).hexdigest()
        try:
            broker.close_market(ticket, reason="shutdown", client_id=f"shutdown-{ticket}")
        except Exception:  # noqa: BLE001
            continue
        with _connect(path) as con:
            con.execute(
                "INSERT OR REPLACE INTO manual_closes(request_id, ticket, symbol, side, requested_at, closed_at, "
                "reason, status, actor) VALUES(?, ?, ?, ?, ?, ?, 'shutdown', 'closed', 'shutdown')",
                (request_id, ticket, getattr(item, "symbol", None), getattr(item, "side", None), stamp, stamp))
        done.append(ticket)
    return done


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
