"""Reading the answers a warehouse's own admin exported (lineage step L2): CSV files, each checked before it is used.

    read(folder, entry, others, person, now)   every file of one warehouse's folder -> warehouse.WarehouseRead. Raises FileProblem

The admin runs the SQL that warehouse_sql.export_script printed. Each file is checked in this order, and the first problem stops the
whole import, so nothing is saved from a folder with a bad file in it:

    1. the file       a .csv directly in the folder, never a link, no larger than its rows could need
    2. the header     exactly the columns that were asked for. One more refuses the file before any row is read: a file with a query's
                      text in it should not be here at all
    3. the question   it answers a statement Countersign prints today, for this warehouse, and no other file answers it too
    4. the rows       as many as the file itself says there are, and never more than one past the limit
    5. each value     a flag, a count, a time, a kind or a name in the form and length it can have. No line breaks

A file that isn't there is no problem: that part is "not checked". A message says which step failed and the file's place in the list,
never what is in it, not even a column's name: a file without a header has data in its first line.

The date is the warehouse's own clock, as the SQL wrote it in every row. Never the file's date, and never the day of the import.

What this can't show: that nobody changed a file. So every read made here is marked (WarehouseRead.how), and the view says so.
No network, no .env, nothing from the AI side, nothing to the ledger.
"""

from __future__ import annotations

import contextlib
import csv
import datetime as dt
import os
import re
import unicodedata
from pathlib import Path
from typing import Any, Callable, Iterable, Iterator, Mapping

from . import warehouse_snowflake, warehouse_sqlserver
from .model_files import is_link
from .warehouse import EXPORTED, MISSING, OBJECTS, PRESENT, Part, WarehouseRead, moment
from .warehouse_sql import ABOUT, BUILDERS, COUNTS, EXPORTED_PARTS, FLAGS, TIMES, Export, exports_for

FILES_DIR = Path("scans") / "warehouse_files"
BYTES_FOR_A_ROW = 1024
APART = dt.timedelta(hours=24)                       # how far apart the files of one export may be
AHEAD = dt.timedelta(minutes=10)                     # how far the warehouse's clock may be ahead of this computer's
NO_FILE = "its file wasn't in the export"
NO_PROCEDURES = "an export doesn't include procedures"

KINDS = {"object_type", "table_type", "is_dynamic", "type", "referencing_object_domain", "referenced_object_domain", "target_domain",
         "source_domain"}
LONGER = {"base_object_name": 1035, "target_name": 1100, "source_name": 2048, "stage": 2048}      # several names in one, or an address
NAME_LENGTH = {"sqlserver": 128, "snowflake": 255}                                                # each platform's own limit
_KIND = re.compile(r"[A-Za-z][A-Za-z _]{0,39}")
_TIME = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ")
_COUNT = re.compile(r"[0-9]{1,15}")


class FileProblem(Exception):
    """Why the files can't be used. Safe to show: it never repeats what a file holds."""


def _value(column: str, raw: str, reader: str) -> Any:
    """One value in the form the parsers know. "" is what the SQL writes for nothing there."""
    if column in FLAGS:
        if raw not in ("0", "1"):
            raise FileProblem("a yes or no isn't 0 or 1")
        return int(raw)
    if column in COUNTS:
        if not _COUNT.fullmatch(raw):
            raise FileProblem("a count isn't a whole number")
        return int(raw)
    if not raw:
        return None
    if column in TIMES:
        if not _TIME.fullmatch(raw) or moment(raw) is None:
            raise FileProblem("a time isn't in the form the SQL writes. Was the file saved from Excel?")
        return raw
    if column in KINDS:
        if not _KIND.fullmatch(raw):
            raise FileProblem("a kind of object isn't a plain word")
        return raw
    if len(raw) > LONGER.get(column, NAME_LENGTH[reader]):
        raise FileProblem("a name is longer than a name can be")
    if any(unicodedata.category(c) in ("Cc", "Zl", "Zp") for c in raw):
        raise FileProblem("a name has a line break or a control character in it")
    return raw


def _lines(path: Path, most_bytes: int) -> Iterator[list[str]]:
    """The one place an exported file is opened: read only, line by line, as strict UTF-8 and strict CSV."""
    try:
        with open(path, "r", encoding="utf-8-sig", errors="strict", newline="") as f:
            if os.fstat(f.fileno()).st_size > most_bytes:
                raise FileProblem("it is larger than its rows could need")
            yield from csv.reader(f, strict=True)
    except UnicodeDecodeError:
        raise FileProblem("it isn't saved as UTF-8") from None
    except csv.Error:
        raise FileProblem("it isn't a CSV file Countersign can read") from None
    except OSError:
        raise FileProblem("it couldn't be opened") from None


def _whose(asked: str, others: Iterable[Mapping[str, Any]]) -> str:
    if any(asked == e.asked for other in others for e in exports_for(other).values()):
        return "it answers for another warehouse in settings"
    return "it doesn't answer the SQL Countersign prints now. If settings changed, print the SQL again and ask for a new export"


def _file(path: Path, entry: Mapping[str, Any], exports: Mapping[str, Export], others: Iterable[Mapping[str, Any]],
          taken: set[tuple[str, str]], seen: list[str]) -> tuple[str, str, dt.datetime, dict[str, Any]]:
    """(part, database, when it was exported, the answer in the form the parsers take). seen: gets the part once it is known."""
    settings = entry["read"]
    if path.suffix.lower() != ".csv" or is_link(path) or not path.is_file():
        raise FileProblem("it isn't a .csv file. Only the exported files belong in this folder")
    with contextlib.closing(_lines(path, BYTES_FOR_A_ROW * (settings["max_rows"] + 2))) as lines:      # closed when refused, too
        return _checked(lines, entry, exports, others, taken, seen)


def _checked(lines: Iterator[list[str]], entry: Mapping[str, Any], exports: Mapping[str, Export], others: Iterable[Mapping[str, Any]],
             taken: set[tuple[str, str]], seen: list[str]) -> tuple[str, str, dt.datetime, dict[str, Any]]:
    reader, settings = entry["reader"], entry["read"]
    header = tuple(c.strip().lower() for c in next(lines, []))           # Snowflake writes its columns in capitals
    export = next((e for e in exports.values() if e.columns == header), None)
    if export is None:
        raise FileProblem("its columns aren't exactly the ones that were asked for. Was the header left out, or a column added?")
    seen.append(export.part)
    about, rows, database, total = None, [], "", 0
    for line in lines:
        if not line:
            continue
        if len(line) != len(header):
            raise FileProblem("a row has more or fewer values than there are columns. Was a comma inside a name saved without quotes?")
        if about is None:
            about = line[:len(ABOUT)]
            asked, database, _, said = about
            if asked != export.asked:
                raise FileProblem(_whose(asked, others))
            known = {d.lower(): d for d in settings["databases"]} if reader == "sqlserver" else {"": ""}
            if database.lower() not in known:
                raise FileProblem("it was run in a database that isn't in settings for this warehouse")
            database = known[database.lower()]
            if (export.part, database) in taken:
                raise FileProblem("another file answers the same question. Keep one of them")
            if not _COUNT.fullmatch(said):
                raise FileProblem("it doesn't say how many rows it should have")
            total = int(said)
        elif line[:len(ABOUT)] != about:
            raise FileProblem("its rows don't belong together: they give different dates, totals or questions")
        if len(rows) >= max(1, min(total, settings["max_rows"] + 1)):
            raise FileProblem(f"it has more rows than the {total} it says it has")
        rows.append([_value(c, v, reader) for c, v in zip(header[len(ABOUT):], line[len(ABOUT):])])
    if about is None:
        raise FileProblem("it has no rows. Even an empty answer has one, which says so")
    if total == 0:
        if any(v not in (None, 0) for v in rows[0]):
            raise FileProblem("it says it has 0 rows, and holds one")
        rows = []
    elif len(rows) != min(total, settings["max_rows"] + 1):
        raise FileProblem(f"it has {len(rows)} rows and says there should be {total}: the tool that saved it cut it off")
    when = moment(about[2]) if _TIME.fullmatch(about[2]) else None
    if when is None:
        raise FileProblem("its date isn't in the form the SQL writes. Was the file saved from Excel?")
    return export.part, database, when, {"columns": list(header[len(ABOUT):]), "rows": rows}


def read(folder: Path, entry: Mapping[str, Any], others: Iterable[Mapping[str, Any]], person: Callable[[str], Any],
         now: dt.datetime | None = None) -> tuple[WarehouseRead, int]:
    """(the read, how many files it was made from). others: the other warehouses in settings that have a reader."""
    if not folder.is_dir():
        raise FileProblem("the folder isn't there yet. Make it, and put the exported CSV files in it")
    if any(is_link(p) for p in (folder, folder.parent, folder.parent.parent)):
        raise FileProblem("the folder is a link, which isn't followed")
    paths = sorted(folder.iterdir(), key=lambda p: (p.name.lower(), p.name))
    if not paths:
        raise FileProblem("the folder is empty")
    reader, settings, others = entry["reader"], entry["read"], list(others)
    exports, taken = exports_for(entry), {}
    place: dict[tuple[str, str], str] = {}
    times: list[dt.datetime] = []
    for i, path in enumerate(paths, 1):
        seen: list[str] = []
        try:
            part, database, when, answer = _file(path, entry, exports, others, set(taken), seen)
        except FileProblem as e:
            raise FileProblem(f"file {i} of {len(paths)}, in order of name ({seen[0] if seen else 'part not known'}): {e}") from None
        taken[part, database] = answer
        place[part, database] = f"file {i} of {len(paths)}, in order of name ({part})"
        times.append(when)
    oldest, newest = min(times), max(times)
    if newest > (now or dt.datetime.now(dt.timezone.utc)) + AHEAD:
        raise FileProblem("the files are dated in the future. Check this computer's clock, and the warehouse's")
    if newest - oldest > APART:
        raise FileProblem("the files were exported more than 24 hours apart, so they may not fit together. Ask for all of them again")
    at = f"{oldest:%Y-%m-%dT%H:%M:%SZ}"
    if reader == "sqlserver":
        answers = {d: {p: taken[p, d] for p in EXPORTED_PARTS[reader] if (p, d) in taken} for d in settings["databases"]}
        out = warehouse_sqlserver.parse(answers, settings["databases"], at, settings["max_rows"], settings["max_procedures"])
    else:
        out = warehouse_snowflake.parse({p: a for (p, _), a in taken.items()}, settings["databases"], at, settings["max_rows"],
                                        settings["history_days"], person)
    out.how, out.newest = EXPORTED, f"{newest:%Y-%m-%dT%H:%M:%SZ}"
    for (part, database), where in place.items():                        # in the right form, and still nothing a parser can use
        if any(out.part(d, part).state == MISSING for d in ([database] if database else settings["databases"])):
            raise FileProblem(f"{where}: an answer in a form Countersign doesn't know")
    for database, parts in out.parts.items():
        for part in EXPORTED_PARTS[reader]:
            if (part, database if reader == "sqlserver" else "") not in taken:
                parts[part] = Part(MISSING, NO_FILE)
        if BUILDERS in parts and parts[OBJECTS].state == PRESENT and parts[BUILDERS].state != PRESENT:
            parts[BUILDERS] = Part(MISSING, NO_PROCEDURES)
    return out, len(paths)
