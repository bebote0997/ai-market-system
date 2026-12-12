"""Operator-only clear of an unreconciled balance notice.

This script is for an operator, and only with explicit CEO approval. An agent
must never run it. Back up the state database first, ideally outside an active
cycle or with the service stopped. After a real clear, write the same fact in
LIBRO_AJUSTES, outside the database.

The script does not close a position and does not change a stop or a target.
It deletes only the row ``exness_brake_notice``.

    python scripts/clear_unreconciled_balance.py --db PATH --dry-run
    python scripts/clear_unreconciled_balance.py --db PATH --confirm

``--dry-run`` opens the database read-only and prints whether the notice is
there. It does not create a directory or a table, and it does not change or
chmod the file. ``--confirm`` deletes that one row. Without one of those two
flags the script writes nothing and exits non-zero.
"""
from pathlib import Path
import argparse
import sqlite3
import sys

NOTICE_KEY = "exness_brake_notice"
EPILOG = (
    "Operator only, with explicit CEO approval. Never run this from an agent. "
    "Back up the database first, ideally outside an active cycle or with the "
    "service stopped, then record the clear in LIBRO_AJUSTES outside the database."
)


def _connect_readonly(path):
    return sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)


def _notice_value(path):
    """Return the stored notice, or None when the file has no such row.

    Read-only. A missing table is an absent notice, not a reason to create one.
    """
    con = _connect_readonly(path)
    try:
        found = con.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'flags'").fetchone()
        if found is None:
            return None
        row = con.execute("SELECT value FROM flags WHERE key = ?", (NOTICE_KEY,)).fetchone()
    finally:
        con.close()
    return None if row is None else row[0]


def main(argv):
    parser = argparse.ArgumentParser(
        description="Clear an unreconciled balance notice. Operator only, with explicit CEO approval. "
                    "An agent must never run this.",
        epilog=EPILOG)
    parser.add_argument("--db", required=True, help="Path of the existing state database. The file must already exist.")
    parser.add_argument("--dry-run", action="store_true",
                        help="Read-only. Print whether exness_brake_notice is present. Do not create or change anything.")
    parser.add_argument("--confirm", action="store_true",
                        help="Delete only the exness_brake_notice row. Requires this flag; there is no default write.")
    args = parser.parse_args(argv)
    path = Path(args.db)
    if not path.is_file():
        print("state database not found", file=sys.stderr)
        return 2
    if not args.dry_run and not args.confirm:
        print("refusing to write: pass --dry-run to inspect or --confirm to delete exness_brake_notice",
              file=sys.stderr)
        return 1
    if args.dry_run:
        value = _notice_value(path)
        if value is None:
            print("exness_brake_notice absent")
        else:
            print(f"exness_brake_notice present: {value}")
            print("dry-run: would clear that row only")
        return 0
    value = _notice_value(path)
    if value is None:
        print("exness_brake_notice absent")
        return 0
    con = sqlite3.connect(path)
    try:
        con.execute("DELETE FROM flags WHERE key = ?", (NOTICE_KEY,))
        con.commit()
    finally:
        con.close()
    print("cleared exness_brake_notice")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
