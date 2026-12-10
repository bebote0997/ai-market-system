"""Clear an unreconciled balance notice so new entries can be sent again.

Cash deals are the only automatic reconciliation. When the cash deal never
arrives, the operator runs this script and writes the same fact in
LIBRO_AJUSTES, outside the database. The script does not close a position
and does not change a stop or a target.

    python scripts/clear_unreconciled_balance.py --db PATH
"""
from pathlib import Path
import argparse
import sys


def main(argv):
    parser = argparse.ArgumentParser(description="Clear an unreconciled balance notice.")
    parser.add_argument("--db", required=True, help="Path of the existing state database.")
    args = parser.parse_args(argv)
    path = Path(args.db)
    if not path.is_file():
        print("state database not found", file=sys.stderr)
        return 2
    root = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(root))
    from execution.exness_brakes import ExnessBrakes, SqliteFlags
    brakes = ExnessBrakes(SqliteFlags(path))
    brakes.clear_unreconciled()
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
