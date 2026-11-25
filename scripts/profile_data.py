"""Step 1: profile a table so a person (and later the AI drafting step) can see what is in it.

Writes profiles/<schema>.<table>.json with each column's type, null share, distinct count,
min/max and most common values. This file is what the AI drafter will read in build step 4,
so it only ever contains public FEC data.

Profile the typed fact table (the default): raw tables are all text, so their min/max are
alphabetical and would mislead both you and the AI.

Usage (from the project root):
    python scripts/profile_data.py                          # main.fct_independent_expenditures
    python scripts/profile_data.py --table raw.independent_expenditures
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
from pathlib import Path

import duckdb

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DB = PROJECT_ROOT / "data" / "fec.duckdb"
OUT_DIR = PROJECT_ROOT / "profiles"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--table", default="main.fct_independent_expenditures")
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    parser.add_argument("--top", type=int, default=5, help="How many common values to keep per column")
    args = parser.parse_args()

    con = duckdb.connect(str(args.db), read_only=True)
    row_count = con.execute(f"select count(*) from {args.table}").fetchone()[0]
    summary = con.execute(f"summarize {args.table}").fetchall()
    summary_cols = [d[0] for d in con.description]

    columns = []
    for row in summary:
        s = dict(zip(summary_cols, row))
        name = s["column_name"]
        top = con.execute(
            f'select "{name}" as value, count(*) as n from {args.table} '
            f'where "{name}" is not null group by 1 order by n desc limit {args.top}'
        ).fetchall()
        columns.append({
            "name": name,
            "type": s["column_type"],
            "null_percent": float(s["null_percentage"]) if s["null_percentage"] is not None else None,
            "approx_distinct": s["approx_unique"],
            "min": None if s["min"] is None else str(s["min"]),
            "max": None if s["max"] is None else str(s["max"]),
            "top_values": [{"value": str(v), "rows": n} for v, n in top],
        })
    con.close()

    OUT_DIR.mkdir(exist_ok=True)
    out = OUT_DIR / f"{args.table}.json"
    out.write_text(json.dumps({
        "table": args.table,
        "row_count": row_count,
        "profiled_at": dt.datetime.now().isoformat(timespec="seconds"),
        "columns": columns,
    }, indent=2), encoding="utf-8")
    print(f"Profiled {len(columns)} columns, {row_count:,} rows -> {out.relative_to(PROJECT_ROOT)}")


if __name__ == "__main__":
    main()
