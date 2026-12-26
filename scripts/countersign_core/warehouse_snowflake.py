"""Snowflake's answers (lineage step L2, commit 2), as pure functions: the answers to warehouse_sql.SNOWFLAKE in, the common form out.

    parse(answers, databases, read_at, max_rows, history_days, person) -> warehouse.WarehouseRead

answers: {part: {"columns": [...], "rows": [[...]]} or {"error": number}}, one for the whole account. person: whether a text has a
person inside it (the identity patterns).

    Views, dynamic tables   what each reads is recorded, so it can be followed
    Tables                  what each write read, and which stage each load came from, for as far back as the history was read
    Shares                  a database from another account. What fills it can't be seen from here

A user's own stage or database is named after the person: only the fact is kept, never the name, a path or a hash of one. Of an
outside address the scheme and host are kept, and a hash of the folder; never a file's name. dbt's own temporary tables are
folded into the table they build. A kind of object this doesn't know is a problem for that branch, never a guess. Only the columns a
statement asks for are read, and from an error only its number.
"""

from __future__ import annotations

import re
from typing import Any, Callable, Mapping

from .fingerprint import sha256_text
from .warehouse import (DYNAMIC, EXTERNAL, MISSING, OTHER, OWN, PERSONAL_DATABASE, SHARE, TABLE, VIEW, Name, Part, Source, Stage,
                        WarehouseRead, Write, moment, split_name)
from .warehouse_answers import Unreadable, maybe, text, whole
from .warehouse_sql import DATABASES, DEPENDENCIES, LOADS, OBJECTS, SNOWFLAKE, USER_STAGE, WRITES

KINDS = {"BASE TABLE": TABLE, "TEMPORARY TABLE": TABLE, "VIEW": VIEW, "MATERIALIZED VIEW": VIEW, "EXTERNAL TABLE": EXTERNAL}
ORIGINS = {"STANDARD": OWN, "IMPORTED DATABASE": SHARE, "PERSONAL DATABASE": PERSONAL_DATABASE}
FOLLOWED = ("TABLE", "VIEW", "MATERIALIZED VIEW", "DYNAMIC TABLE", "EXTERNAL TABLE")
NAMED = {"FUNCTION": "a function", "EXTERNAL FUNCTION": "a function", "PROCEDURE": "a procedure", "SEQUENCE": "a sequence",
         "STREAM": "a stream"}
UNKNOWN_FORM = "an answer in a form Countersign doesn't know"
_DBT_TEMPORARY = re.compile(r"^(.+?)__dbt_(?:tmp|backup)\w*$", re.IGNORECASE)
_BEFORE_PATH = re.compile(r'(?:"(?:[^"]|"")*"|[^"/])*')
_ADDRESS = re.compile(r"([A-Za-z][A-Za-z0-9+.\-]*)://(?:[^/?#]*@)?([^/?#:@]+)(?::\d+)?([^?#]*)")     # scheme, host, path; a sign-in is dropped


def _count(value: Any) -> int:
    if type(value) is int or isinstance(value, str) and value.isdigit():
        return int(value)
    raise Unreadable(UNKNOWN_FORM)


def _time(value: Any) -> str:
    """A time in one form; "" when it can't be read, which never helps a table."""
    at = moment(value) if value is not None else None
    return f"{at:%Y-%m-%dT%H:%M:%SZ}" if at else ""


def _folded(name: str) -> str:
    """dbt's temporary table of a model -> the model's own."""
    m = _DBT_TEMPORARY.match(name)
    return m.group(1) if m else name


def _object(database: str | None, schema: str | None, name: str, domain: str) -> Source:
    if (database or "").upper().startswith("USER$"):                     # a person's own database, named after them
        return Source(None, None, "(not kept)", personal=True)
    if domain in FOLLOWED and database and schema:
        return Source(database, schema, _folded(name))
    what = NAMED.get(domain)
    return Source(None, None, "(not followed)", problem=f"it uses {what}, and what one reads isn't recorded" if what else
                  "it reads an object without its database or schema" if domain in FOLLOWED else
                  "it reads an object of a kind Countersign doesn't know")


def stage_of(raw: str, main: str, person: Callable[[str], Any]) -> Stage | None:
    """The stage a text names; None when it can't be read. A person's own is only that: personal."""
    raw = raw.strip().lstrip("@")
    if raw == USER_STAGE or "~" in raw or "(user stage)" in raw.lower() or person(raw):
        return Stage(personal=True)
    if "://" in raw:
        parts = _ADDRESS.match(raw)
        if not parts:
            return None
        scheme, host, path = parts.groups()
        folder = [p for p in path.split("/") if p]
        folder = folder[:-1] if folder and "." in folder[-1] and not path.endswith("/") else folder      # a file's name isn't kept
        label = f"{scheme.lower()}://{host.lower()}"
        return Stage(label, label + (f"#{sha256_text('/'.join(folder).lower())[len('sha256:'):][:12]}" if folder else ""))
    pieces = split_name(_BEFORE_PATH.match(raw).group(0))
    if not pieces or len(pieces) > 3:
        return None
    shown = pieces[1:] if len(pieces) == 3 and pieces[0].lower() == main.lower() else pieces
    return Stage(".".join(shown), ".".join(shown), of_table=pieces[-1].startswith("%"))


def _dependencies(rows: list[dict[str, Any]]) -> dict[Name, list[Source]]:
    reads: dict[Name, set[Source]] = {}
    for r in rows:
        if text(r["referencing_object_domain"]).upper() not in FOLLOWED:
            continue                                                     # a function or a policy: nothing here is built from one
        name = Name(text(r["referencing_database"]), text(r["referencing_schema"]), text(r["referencing_object_name"]))
        reads.setdefault(name, set()).add(_object(maybe(r["referenced_database"]), maybe(r["referenced_schema"]),
                                                  text(r["referenced_object_name"]), text(r["referenced_object_domain"]).upper()))
    return {n: sorted(s, key=str) for n, s in sorted(reads.items())}


def _read_from(name: str | None, domain: str, main: str, person: Callable[[str], Any]) -> tuple[Source | None, Stage | None]:
    """What one line of the history of writes names as its source: an object, a stage, or neither."""
    if name is None:
        return None, None
    if domain == "STAGE" or name == USER_STAGE or "://" in name:
        stage = stage_of(name, main, person)
        return (None, stage) if stage else (Source(None, None, "(not readable)", problem="it was loaded from a stage whose name "
                                                                                         "Countersign can't read"), None)
    pieces = split_name(name) or []
    database, schema, own = pieces if len(pieces) == 3 else (None, None, "(not readable)")
    return _object(database, schema, own, domain), None


def _writes(out: WarehouseRead, rows: list[dict[str, Any]], person: Callable[[str], Any]) -> dict[Name, list[Write]]:
    found: dict[Name, list[Write]] = {}
    for r in rows:
        domain = (maybe(r["target_domain"]) or "").upper()
        if domain == "STAGE":
            continue                                                     # files written out: no table was filled
        pieces = split_name(maybe(r["target_name"]) or "") or []
        times, last = _count(r["writes"]), _time(r["last_written"])
        if len(pieces) != 3:
            out.unplaced += 1
            continue
        target = Name(pieces[0], pieces[1], _folded(pieces[2]))
        if not out.covers(target.database):
            continue
        source, stage = _read_from(maybe(r["source_name"]), (maybe(r["source_domain"]) or "").upper(), out.databases[0], person)
        if domain not in FOLLOWED:
            source, stage = Source(None, None, "(not followed)", problem="something of a kind Countersign doesn't know wrote it"), None
        found.setdefault(target, []).append(Write(WRITES, times, last, source, stage))
    return found


def _loads(out: WarehouseRead, rows: list[dict[str, Any]], person: Callable[[str], Any]) -> dict[Name, list[Write]]:
    found: dict[Name, list[Write]] = {}
    for r in rows:
        target = Name(text(r["table_catalog_name"]), text(r["table_schema_name"]), _folded(text(r["table_name"])))
        times, last = _count(r["files"]), _time(r["last_loaded"])
        if out.covers(target.database):
            raw = maybe(r["stage"])
            stage = stage_of(raw, out.databases[0], person) if raw else None
            source = None if stage else Source(None, None, "(not readable)", problem="it was loaded from a stage whose name Countersign "
                                                                                    "can't read")
            found.setdefault(target, []).append(Write(LOADS, times, last, source, stage))
    return found


def parse(answers: Mapping[str, Any], databases: list[str], read_at: str, max_rows: int, history_days: int,
          person: Callable[[str], Any]) -> WarehouseRead:
    out = WarehouseRead("snowflake", list(databases), read_at, history_days=history_days)
    rows, parts = {}, {}
    for part in SNOWFLAKE:
        rows[part], parts[part] = whole(SNOWFLAKE, part, answers.get(part), max_rows)

    def read(part: str, how: Callable[[], Any], empty: Any) -> Any:
        try:
            return how()
        except Unreadable as e:
            parts[part] = Part(MISSING, str(e))
            return empty
    listed = read(OBJECTS, lambda: [(Name(text(r["table_catalog"]), text(r["table_schema"]), text(r["table_name"])),
                                     DYNAMIC if maybe(r["is_dynamic"]) == "YES" else KINDS.get(text(r["table_type"]).upper(), OTHER),
                                     (_time(r["created"]), _time(r["last_altered"]))) for r in rows[OBJECTS]], [])
    out.objects = {n: kind for n, kind, _ in listed if out.covers(n.database)}
    out.dates = {n: dates for n, _, dates in listed if n in out.objects}
    kinds = read(DATABASES, lambda: {text(r["database_name"]): ORIGINS.get(text(r["type"]).upper(), "other") for r in rows[DATABASES]}, {})
    out.origins = {d.lower(): kind for d, kind in sorted(kinds.items()) if out.covers(d)}
    out.reads = read(DEPENDENCIES, lambda: _dependencies(rows[DEPENDENCIES]), {})
    for part, how in ((WRITES, _writes), (LOADS, _loads)):
        for name, lines in read(part, lambda: how(out, rows[part], person), {}).items():
            out.filled.setdefault(name, []).extend(lines)
    out.filled = {n: sorted(lines, key=str) for n, lines in sorted(out.filled.items())}
    out.parts = {d: dict(parts) for d in databases}
    out.index()
    return out
