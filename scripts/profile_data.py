"""Step 1: profile a table so a person (and later the AI drafting step) can see what is in it.

Writes profiles/<schema>.<table>.json with each column's type, null share, distinct count,
min/max and most common values. This file is what the AI drafter will read in build step 4,
so it only ever contains public FEC data.

Profile the typed fact table (the default): raw tables are all text, so their min/max are
alphabetical and would mislead both you and the AI.

The file is committed (the drafter cites it as evidence and the tests copy it), so it is only rewritten when
the profile itself changed: common values with equal counts are ordered by value, and profiled_at keeps its old
time when nothing else differs. Running the pipeline twice leaves no change in git.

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


def build_profile(con, table: str, top: int) -> dict:
    """The profile of one table, without profiled_at. Ties in the common values are ordered by value, so the
    same data always gives the same file."""
    row_count = con.execute(f"select count(*) from {table}").fetchone()[0]
    summary = con.execute(f"summarize {table}").fetchall()
    summary_cols = [d[0] for d in con.description]
    columns = []
    for row in summary:
        s = dict(zip(summary_cols, row))
        name = s["column_name"]
        common = con.execute(
            f'select "{name}" as value, count(*) as n from {table} '
            f'where "{name}" is not null group by 1 order by n desc, value limit {top}'
        ).fetchall()
        columns.append({
            "name": name,
            "type": s["column_type"],
            "null_percent": float(s["null_percentage"]) if s["null_percentage"] is not None else None,
            "approx_distinct": s["approx_unique"],
            "min": None if s["min"] is None else str(s["min"]),
            "max": None if s["max"] is None else str(s["max"]),
            "top_values": [{"value": str(v), "rows": n} for v, n in common],
        })
    return {"table": table, "row_count": row_count, "columns": columns}


def write_if_changed(path: Path, profile: dict, now: str | None = None) -> bool:
    """Write the profile unless only profiled_at would change. Returns True when the file was written."""
    previous = None
    if path.exists():
        try:
            previous = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            previous = None
    same = previous is not None and {k: v for k, v in previous.items() if k != "profiled_at"} == profile
    if same:
        return False
    stamped = {"table": profile["table"], "row_count": profile["row_count"],
               "profiled_at": now or dt.datetime.now().isoformat(timespec="seconds"), "columns": profile["columns"]}
    path.parent.mkdir(exist_ok=True)
    path.write_bytes(json.dumps(stamped, indent=2).encode("utf-8"))
    return True


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--table", default="main.fct_independent_expenditures")
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    parser.add_argument("--top", type=int, default=5, help="How many common values to keep per column")
    args = parser.parse_args()

    con = duckdb.connect(str(args.db), read_only=True)
    try:
        profile = build_profile(con, args.table, args.top)
    finally:
        con.close()
    out = OUT_DIR / f"{args.table}.json"
    written = write_if_changed(out, profile)
    print(f"Profiled {len(profile['columns'])} columns, {profile['row_count']:,} rows -> {out.relative_to(PROJECT_ROOT)}"
          + ("" if written else " (unchanged, not rewritten)"))


if __name__ == "__main__":
    main()
