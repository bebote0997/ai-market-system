"""Open positions on the Exness book.

The book is the source of truth. Combo flags and order comments are not.
``live_open_positions`` is the only reader the session reconciler and the
manual-close list share.
"""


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


def explicit_non_combo(row):
    """True when the comment names something other than a combo client id.

    A blank comment is not this exclusion: the 10 Dec fill had none.
    ``desk-note``, ``manual`` and ``other-desk`` are. Those positions stay.
    """
    text = str(row_field(row, "comment") or "").strip()
    if not text:
        return False
    return not (text.startswith("combo-fix-") or text.startswith("combo-lon-"))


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
