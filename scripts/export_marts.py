"""Copy the dbt marts from DuckDB to Parquet files, for Power BI Desktop to read (Connectors step C5).

Power BI Desktop can't read a DuckDB file without an ODBC driver, and while Desktop held the file open dbt couldn't
build. Desktop reads Parquet with its own connector, so the three marts are copied to data/powerbi/ (git-ignored),
with DuckDB's own COPY. The FEC model in powerbi/ reads them through its DataFolder parameter
(docs/setup/powerbi-desktop-fec.md).

It also writes data/export_record.json: which mart each file holds, so lineage (scripts/scan_lineage.py) can follow a Power BI
table back through the file. That record is committed and has no times and no row counts, so it changes only when the exports
do.

This is the one C5 script that touches data. It reads the local DuckDB file only (read only), writes only into
data/powerbi/ (and that record), and shares no code with the model reader (scripts/scan_model.py), which never opens a data file. Row
counts printed come from queries.

Usage (from the project root):
    python scripts/export_marts.py            data/fec.duckdb -> data/powerbi/*.parquet
    python scripts/export_marts.py --db PATH  another DuckDB file (FEC_DUCKDB_PATH also works, as for dbt)
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DB = PROJECT_ROOT / "data" / "fec.duckdb"
OUT_DIR = PROJECT_ROOT / "data" / "powerbi"
MARTS = ("dim_candidates", "dim_committees", "fct_independent_expenditures")
SCHEMA = "main"
RECORD = PROJECT_ROOT / "data" / "export_record.json"


def export(db_path: Path, out_dir: Path, marts: tuple[str, ...] = MARTS) -> list[tuple[str, int]]:
    """Copy each mart to out_dir/<mart>.parquet; returns (file name, rows) from queries. Writes a new file next to the
    old one, then replaces it, so a failed run never leaves half a file."""
    import duckdb

    if not db_path.is_file():
        raise FileNotFoundError(f"{db_path.name} not found: run the pipeline (dbt build) first")
    out_dir.mkdir(parents=True, exist_ok=True)
    written = []
    con = duckdb.connect(str(db_path), read_only=True)
    try:
        for mart in marts:
            if not mart.isidentifier():
                raise ValueError(f"not a model name: {mart}")
            target = out_dir / f"{mart}.parquet"
            temp = out_dir / f"{mart}.parquet.part"
            con.execute(f"COPY (SELECT * FROM {SCHEMA}.{mart}) TO '{temp.as_posix()}' (FORMAT parquet)")
            rows = con.execute(f"SELECT count(*) FROM read_parquet('{temp.as_posix()}')").fetchone()[0]
            try:
                os.replace(temp, target)
            except PermissionError:
                temp.unlink(missing_ok=True)
                raise PermissionError(f"{target.name} is open in another program (Power BI Desktop?): close it and "
                                      "run this again") from None
            written.append((target.name, int(rows)))
    finally:
        con.close()
    return written


def write_record(written: list[tuple[str, int]], folder: str, path: Path) -> bool:
    """Say which mart each exported file holds. Written only when it changes; returns whether it did."""
    rows = [{"file": f"{folder}/{name}", "schema": SCHEMA, "mart": name.removesuffix(".parquet")} for name, _ in sorted(written)]
    text = (json.dumps({"exports": rows}, indent=2) + "\n").encode("utf-8")
    if path.is_file() and path.read_bytes().replace(b"\r\n", b"\n") == text:
        return False
    temp = path.with_name(path.name + ".part")
    temp.write_bytes(text)
    os.replace(temp, path)
    return True


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--db", type=Path, default=Path(os.environ.get("FEC_DUCKDB_PATH", str(DEFAULT_DB))))
    args = parser.parse_args()
    try:
        written = export(args.db, OUT_DIR)
    except (FileNotFoundError, PermissionError, ValueError) as e:
        print(f"Export stopped: {e}")
        sys.exit(1)
    print(f"Marts copied for Power BI Desktop to {OUT_DIR.relative_to(PROJECT_ROOT).as_posix()}/ (git-ignored):")
    for name, rows in written:
        print(f"    {name}: {rows:,} rows")
    changed = write_record(written, OUT_DIR.relative_to(PROJECT_ROOT).as_posix(), RECORD)
    print(f"Export record {RECORD.relative_to(PROJECT_ROOT).as_posix()}: {'updated' if changed else 'unchanged'}")


if __name__ == "__main__":
    main()
