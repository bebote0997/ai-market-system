"""Open positions on the Exness book.

The book is the source of truth. Combo flags and order comments are not.
``live_open_positions`` is the only reader the session reconciler and the
manual-close list share. The runner publishes the open ticket ids into the
account flag store; the HTTP panel reads that copy and does not call the broker.
"""
from decimal import Decimal
import json
import re


OPEN_BOOK_FLAG = "exness_open_tickets"
LOT_STEP = Decimal("0.01")
_TICKET = re.compile(r"^[0-9]{1,20}$")
_COMBO_IDS = ("combo-fix-", "combo-lon-")


def row_field(row, name):
    """One field from a position row or a plain dict. Missing stays ``None``."""
    if isinstance(row, dict):
        return row.get(name)
    return getattr(row, name, None)


def position_ticket(row):
    """Broker position id as text. Empty when the row has none."""
    raw = row_field(row, "ticket")
    if raw is None:
        raw = row_field(row, "position_id")
    if raw is None:
        return ""
    return str(raw).strip()


def combo_comment(text):
    """True for a combo client id, including one truncated to ``combo-f`` or ``combo-fi``.

    A blank comment is not a combo id. ``desk-note`` is not one either.
    """
    text = str(text or "").strip()
    if not text.startswith("combo-"):
        return False
    for full in _COMBO_IDS:
        if text.startswith(full) or full.startswith(text):
            return True
    return False


def explicit_non_combo(row, env=None, swing_tickets=()):
    """True when the comment names something other than a combo client id.

    A blank comment is not this exclusion: the 10 Dec fill had none.
    A truncated ``combo-f`` / ``combo-fi`` stays eligible for a symbol, side,
    volume and time match. ``desk-note``, ``manual`` and ``other-desk`` stay out.
    CADJPY is never a combo orphan: the combo symbols are USDJPY, GBPUSD and EURUSD.
    A tracked swing ticket stays out even when the snapshot comment is empty.
    """
    ticket = position_ticket(row)
    tracked = {str(item) for item in swing_tickets or () if item}
    if ticket and ticket in tracked:
        return True
    symbol = str(row_field(row, "symbol") or "").upper()
    if symbol == "CADJPY":
        return True
    if env is not None:
        from execution.account2_controls import swing_enabled
        if swing_enabled(env) and symbol == "CADJPY":
            return True
    text = str(row_field(row, "comment") or "").strip()
    if not text:
        return False
    if text.startswith("swing-"):
        return True
    return not combo_comment(text)


def volumes_match(wanted, have, step=None):
    """Same lot size, allowing at most half a volume step of rounding.

    ``0.96`` does not match ``0.10``. The default step is one FX lot step.
    """
    if not isinstance(wanted, Decimal) or not isinstance(have, Decimal):
        return False
    if not wanted.is_finite() or not have.is_finite():
        return False
    size = step if isinstance(step, Decimal) and step.is_finite() and step > 0 else LOT_STEP
    return abs(wanted - have) <= size / 2


def publish_open_tickets(store, rows):
    """Store the open ticket ids. No write when the set is unchanged.

    Returns True only when the flag value changed. A failed store is False.
    """
    if store is None:
        return False
    found = []
    for row in rows or ():
        ticket = position_ticket(row)
        if _TICKET.fullmatch(ticket):
            found.append(ticket)
    payload = json.dumps(sorted(set(found)), separators=(",", ":"))
    try:
        prior = store.get_flag(OPEN_BOOK_FLAG)
    except Exception:  # noqa: BLE001
        return False
    if prior == payload:
        return False
    try:
        store.set_flag(OPEN_BOOK_FLAG, payload)
    except Exception:  # noqa: BLE001
        return False
    return True


def tickets_from_published(raw):
    """Ticket ids previously published by ``publish_open_tickets``. Digits only."""
    if not isinstance(raw, str) or not raw.startswith("["):
        return []
    try:
        parsed = json.loads(raw)
    except ValueError:
        return []
    if not isinstance(parsed, list):
        return []
    return [str(item) for item in parsed if _TICKET.fullmatch(str(item or ""))]


def live_open_positions(source):
    """Rows on the live book. ``None`` when the book was not read.

    ``source`` is a broker (``_read`` / ``open_trades``), a book with
    ``positions``, or a sequence of position rows. An empty sequence means
    the book was read and is flat. Comment and ``combo_*`` flags are not read.
    """
    if source is None:
        return None
    if isinstance(source, (list, tuple)):
        return list(source)
    positions = getattr(source, "positions", None)
    if isinstance(positions, (list, tuple)):
        return list(positions)
    read = getattr(source, "_read", None)
    if callable(read):
        book = _read_book(read)
        if book is None:
            return None
        rows = getattr(book, "positions", None)
        if isinstance(rows, (list, tuple)):
            return list(rows)
        return None
    trades = getattr(source, "open_trades", None)
    if callable(trades):
        try:
            return list(trades())
        except Exception:  # noqa: BLE001 - a failed read is not an empty book
            return None
    return None


def _read_book(read):
    """Use the broker's current book. A manage cycle already cached that read.

    Forcing ``fresh=True`` here would take another snapshot on every tick.
    After an order the cache is empty, so this call still hits the transport.
    """
    try:
        return read()
    except TypeError:
        try:
            return read(fresh=False)
        except Exception:  # noqa: BLE001
            return None
    except Exception:  # noqa: BLE001
        return None
