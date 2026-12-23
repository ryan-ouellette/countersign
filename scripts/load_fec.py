"""Download FEC bulk files for one election cycle and load them into DuckDB, unchanged.

Loads three files into the raw schema, every column as text (dbt does the typing):
    ie          independent expenditures  -> raw.independent_expenditures
    candidates  candidate master (cn)     -> raw.candidates
    committees  committee master (cm)     -> raw.committees

Each load appends a line to data/raw/load_log.jsonl (the table filled, file hash, row count, time, and whether
the file was downloaded in that run) so any published number can be traced to the exact FEC file it came from.

Usage (from the project root, with the virtual environment active):
    python scripts/load_fec.py                         # all three files, 2024 cycle
    python scripts/load_fec.py --cycle 2026
    python scripts/load_fec.py --only candidates committees
    python scripts/load_fec.py --file ie=C:\\path\\to\\independent_expenditure_2024.csv
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import sys
import urllib.request
import zipfile
from pathlib import Path

import duckdb

PROJECT_ROOT = Path(__file__).resolve().parents[1]
RAW_DIR = PROJECT_ROOT / "data" / "raw"
DEFAULT_DB = PROJECT_ROOT / "data" / "fec.duckdb"
BASE_URL = "https://www.fec.gov/files/bulk-downloads/{cycle}/"

# Column layouts from the FEC file descriptions:
#   https://www.fec.gov/campaign-finance-data/independent-expenditures-file-description/
#   https://www.fec.gov/campaign-finance-data/candidate-master-file-description/
#   https://www.fec.gov/campaign-finance-data/committee-master-file-description/
SOURCES = {
    "ie": {
        "file": "independent_expenditure_{cycle}.csv",
        "table": "raw.independent_expenditures",
        "format": "csv_with_header",
        "columns": [
            "cand_id", "cand_name", "spe_id", "spe_nam", "ele_type", "can_office_state",
            "can_office_dis", "can_office", "cand_pty_aff", "exp_amo", "exp_date", "agg_amo",
            "sup_opp", "pur", "pay", "file_num", "amndt_ind", "tran_id", "image_num",
            "receipt_dat", "fec_election_yr", "prev_file_num", "dissem_dt",
        ],
    },
    "candidates": {
        "file": "cn{yy}.zip",
        "table": "raw.candidates",
        "format": "pipe_no_header",
        "columns": [
            "cand_id", "cand_name", "cand_pty_affiliation", "cand_election_yr", "cand_office_st",
            "cand_office", "cand_office_district", "cand_ici", "cand_status", "cand_pcc",
            "cand_st1", "cand_st2", "cand_city", "cand_st", "cand_zip",
        ],
    },
    "committees": {
        "file": "cm{yy}.zip",
        "table": "raw.committees",
        "format": "pipe_no_header",
        "columns": [
            "cmte_id", "cmte_nm", "tres_nm", "cmte_st1", "cmte_st2", "cmte_city", "cmte_st",
            "cmte_zip", "cmte_dsgn", "cmte_tp", "cmte_pty_affiliation", "cmte_filing_freq",
            "org_tp", "connected_org_nm", "cand_id",
        ],
    },
}


def file_name(source: dict, cycle: int) -> str:
    return source["file"].format(cycle=cycle, yy=str(cycle)[-2:])


def download(url: str, dest: Path, force: bool) -> Path:
    if dest.exists() and not force:
        print(f"Using existing file {dest.name} (pass --force to download again)")
        return dest
    print(f"Downloading {url}")
    request = urllib.request.Request(url, headers={"User-Agent": "countersign (personal research)"})
    tmp = dest.with_suffix(dest.suffix + ".part")
    with urllib.request.urlopen(request, timeout=300) as response, open(tmp, "wb") as out:
        while chunk := response.read(1 << 20):
            out.write(chunk)
    tmp.replace(dest)
    print(f"Saved {dest.name} ({dest.stat().st_size / 1e6:.1f} MB)")
    return dest


def extract_single_txt(zip_path: Path) -> Path:
    """FEC zips hold one pipe-delimited .txt file. Extract it next to the zip."""
    with zipfile.ZipFile(zip_path) as z:
        members = [m for m in z.namelist() if m.lower().endswith(".txt")]
        if len(members) != 1:
            sys.exit(f"Stopped: expected one .txt file in {zip_path.name}, found {members}")
        target = zip_path.with_suffix(".txt")
        with z.open(members[0]) as src, open(target, "wb") as out:
            out.write(src.read())
    return target


def origin_of(url: str, downloaded: bool, given: bool) -> dict:
    """Where a loaded file came from, for the load log. Only a file downloaded in this run says the FEC's address: nothing here
    can tell where an older file, or one given with --file, came from. Never a local path."""
    return {"origin": url if downloaded else "given with --file" if given else "a file already in data/raw",
            "downloaded": downloaded}


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(1 << 20):
            digest.update(chunk)
    return digest.hexdigest()


def load_one(con, name: str, source: dict, path: Path, cycle: int, allow_rejects: bool, encoding: str) -> dict:
    loaded_at = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    data_path = extract_single_txt(path) if path.suffix.lower() == ".zip" else path
    rejects_table, rejects_scan = f"rejects_{name}", f"rejects_scan_{name}"

    if source["format"] == "csv_with_header":
        reader = (
            "read_csv(?, header = true, all_varchar = true, quote = '\"', escape = '\"', encoding = ?, "
            f"store_rejects = true, rejects_table = '{rejects_table}', rejects_scan = '{rejects_scan}')"
        )
        params = [str(data_path), encoding]
    else:
        # Pipe-delimited, no header row, no quoting: a stray " inside a name must not start a quote.
        columns = ", ".join(f"'{c}': 'VARCHAR'" for c in source["columns"])
        reader = (
            f"read_csv(?, delim = '|', header = false, quote = '', escape = '', columns = {{{columns}}}, "
            f"encoding = ?, store_rejects = true, rejects_table = '{rejects_table}', rejects_scan = '{rejects_scan}')"
        )
        params = [str(data_path), encoding]

    con.execute(
        f"create or replace table {source['table']} as "
        f"select *, ? as _source_file, cast(? as timestamptz) as _loaded_at from {reader}",
        [path.name, loaded_at, *params],
    )

    found = [r[0] for r in con.execute(f"describe {source['table']}").fetchall()]
    missing = [c for c in source["columns"] if c not in found]
    if missing:
        sys.exit(f"Stopped: {path.name} is missing expected columns {missing}. Found: {found}")

    rejects = con.execute(f"select count(*) from {rejects_table}").fetchone()[0]
    if rejects:
        rejects_path = RAW_DIR / f"rejects_{name}_{cycle}.csv"
        con.execute(f"copy (select * from {rejects_table}) to '{rejects_path.as_posix()}' (header)")
        print(f"WARNING: {rejects} rows in {path.name} could not be parsed. Details: {rejects_path.name}")
        bad_encoding = con.execute(
            f"select count(*) from {rejects_table} where error_type = 'INVALID ENCODING'"
        ).fetchone()[0]
        if bad_encoding:
            print(f"{bad_encoding} of them are text-encoding errors: rerun with --encoding latin-1")
        if not allow_rejects:
            sys.exit("Stopped so no rows go missing silently. Review the rejects, then rerun with --allow-rejects.")

    rows = con.execute(f"select count(*) from {source['table']}").fetchone()[0]
    print(f"Loaded {rows:,} rows into {source['table']}")
    return {
        "loaded_at": loaded_at,
        "cycle": cycle,
        "source": name,
        "table": source["table"],
        "file": path.name,
        "sha256": sha256(path),
        "rows_loaded": rows,
        "rows_rejected": rejects,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--cycle", type=int, default=2024, help="Two-year cycle, for example 2024 (default)")
    parser.add_argument("--only", nargs="+", choices=list(SOURCES), help="Load only these files")
    parser.add_argument("--file", action="append", default=[], metavar="NAME=PATH",
                        help="Use a file you already downloaded, for example ie=C:\\data\\ie.csv")
    parser.add_argument("--db", type=Path, default=DEFAULT_DB, help="DuckDB file (default data/fec.duckdb)")
    parser.add_argument("--force", action="store_true", help="Download again even if the file exists")
    parser.add_argument("--allow-rejects", action="store_true", help="Load even if some rows fail to parse")
    parser.add_argument("--encoding", default="utf-8", help="File text encoding: utf-8 (default) or latin-1")
    args = parser.parse_args()

    overrides = {}
    for item in args.file:
        name, _, path = item.partition("=")
        if name not in SOURCES or not path:
            sys.exit(f"--file must look like NAME=PATH with NAME one of {list(SOURCES)}")
        overrides[name] = Path(path)

    RAW_DIR.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect(str(args.db))
    con.execute("create schema if not exists raw")
    entries = []
    for name in args.only or SOURCES:
        source = SOURCES[name]
        fname = file_name(source, args.cycle)
        url = BASE_URL.format(cycle=args.cycle) + fname
        fetch = name not in overrides and (args.force or not (RAW_DIR / fname).exists())
        path = overrides.get(name) or download(url, RAW_DIR / fname, args.force)
        entry = load_one(con, name, source, path, args.cycle, args.allow_rejects, args.encoding)
        entries.append({**entry, **origin_of(url, fetch, name in overrides)})
    con.close()

    with open(RAW_DIR / "load_log.jsonl", "a", encoding="utf-8") as log:
        for entry in entries:
            log.write(json.dumps(entry) + "\n")


if __name__ == "__main__":
    main()
