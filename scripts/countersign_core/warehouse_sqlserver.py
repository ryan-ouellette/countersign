"""SQL Server's answers (lineage step L2, commit 1), as pure functions: the answers to warehouse_sql.SQLSERVER in, the common form out.

    parse(answers, databases, read_at, max_rows, max_procedures) -> warehouse.WarehouseRead

answers: {database: {part: {"columns": [...], "rows": [[...]]} or {"error": number}}}. possible_builders holds one such answer for
each procedure, by "[schema].[name]".

    Views, functions   what each reads is recorded, so it can be followed
    Synonyms           another name for an object
    Procedures         which tables a procedure's code changes. That it could run isn't proof that it ran, so it is a note only
    Tables             SQL Server doesn't record what filled one

Only the columns a statement asks for are read; anything else in an answer is ignored, whatever it holds. From an error only its
number is kept, never its message. A reference that can't be pinned to one object is a problem, never a guess.
"""

from __future__ import annotations

from typing import Any, Iterator, Mapping

from .warehouse import (FUNCTION, MISSING, PARTIAL, PRESENT, PROCEDURE, SYNONYM, TABLE, VIEW, Name, Part, Source, WarehouseRead,
                        split_name)
from .warehouse_sql import BUILDERS, DEPENDENCIES, OBJECTS, SQLSERVER, SYNONYMS

KINDS = {"U": TABLE, "V": VIEW, "P": PROCEDURE, "FN": FUNCTION, "IF": FUNCTION, "TF": FUNCTION, "SN": SYNONYM}


class Unreadable(Exception):
    pass


def _rows(part: str, answer: Any) -> Iterator[dict[str, Any]]:
    """Each row as {column: value}, for the columns the statement asks for. Raises Unreadable with words that are safe to show."""
    if answer is None:
        raise Unreadable("no answer")
    if isinstance(answer, dict) and "error" in answer:
        number = answer["error"]
        raise Unreadable(f"refused or failed (error {number})" if type(number) is int else "refused or failed")
    columns, rows = (answer.get("columns"), answer.get("rows")) if isinstance(answer, dict) else (None, None)
    wanted = SQLSERVER[part].columns
    if not isinstance(columns, list) or not isinstance(rows, list) or not set(wanted) <= {c for c in columns if isinstance(c, str)} \
            or not all(isinstance(r, list) and len(r) == len(columns) for r in rows):
        raise Unreadable("an answer in a form Countersign doesn't know")
    places = [(c, columns.index(c)) for c in wanted]
    for row in rows:
        yield {c: row[i] for c, i in places}


def _text(value: Any) -> str:
    if not isinstance(value, str) or not value:
        raise Unreadable("an answer in a form Countersign doesn't know")
    return value


def _maybe(value: Any) -> str | None:
    return value if isinstance(value, str) and value else None


def _yes(value: Any) -> bool:
    """A flag. One that is neither yes nor no can't be read, so it is never taken for a no."""
    if value in (0, 1):
        return bool(value)
    raise Unreadable("an answer in a form Countersign doesn't know")


def _whole(part: str, answer: Any, max_rows: int) -> tuple[list[dict[str, Any]], Part]:
    try:
        rows = list(_rows(part, answer))
    except Unreadable as e:
        return [], Part(MISSING, str(e))
    if len(rows) > max_rows:
        return rows[:max_rows], Part(PARTIAL, f"cut off at {max_rows} rows (max_rows)")
    return rows, Part(PRESENT)


def _source(row: Mapping[str, Any], database: str) -> Source:
    name, schema = _text(row["referenced_entity_name"]), _maybe(row["referenced_schema_name"])
    server, other = _maybe(row["referenced_server_name"]), _maybe(row["referenced_database_name"])
    here = server is None and (other is None or other.lower() == database.lower())
    problem = None
    if schema is None:
        problem = "it names an object without its schema"
    elif _yes(row["is_caller_dependent"]) or _yes(row["is_ambiguous"]):
        problem = "which object it reads depends on how it is run"
    elif here and not _yes(row["found"]):
        problem = "it names an object the warehouse couldn't find"
    return Source(database if here else other, schema, name, server, problem)


def _database(out: WarehouseRead, database: str, answers: Mapping[str, Any], max_rows: int, max_procedures: int) -> None:
    parts = out.parts.setdefault(database, {})
    rows, parts[OBJECTS] = _whole(OBJECTS, answers.get(OBJECTS), max_rows)
    try:
        listed = {Name(database, _text(r["schema_name"]), _text(r["object_name"])): KINDS[_text(r["object_type"]).strip()] for r in rows}
    except (Unreadable, KeyError):
        listed, parts[OBJECTS] = {}, Part(MISSING, "an answer in a form Countersign doesn't know")
    out.objects.update(listed)

    rows, parts[DEPENDENCIES] = _whole(DEPENDENCIES, answers.get(DEPENDENCIES), max_rows)
    reads: dict[Name, list[Source]] = {}
    try:
        for r in rows:
            reads.setdefault(Name(database, _text(r["schema_name"]), _text(r["object_name"])), []).append(_source(r, database))
    except Unreadable as e:
        reads, parts[DEPENDENCIES] = {}, Part(MISSING, str(e))

    rows, parts[SYNONYMS] = _whole(SYNONYMS, answers.get(SYNONYMS), max_rows)
    synonyms: dict[Name, list[Source]] = {}
    try:
        for r in rows:
            pieces = split_name(_text(r["base_object_name"])) or [""]
            server, other, schema, name = [None] * (4 - len(pieces)) + [p or None for p in pieces]
            synonyms[Name(database, _text(r["schema_name"]), _text(r["synonym_name"]))] = [
                Source(other or (None if server else database), schema, name or "(not readable)", server,
                       None if name and schema else "it names an object without its schema")]
    except Unreadable as e:
        synonyms, parts[SYNONYMS] = {}, Part(MISSING, str(e))
    for name, sources in {**reads, **synonyms}.items():
        out.reads[name] = sorted(set(sources), key=lambda s: tuple(str(v or "") for v in vars(s).values()))
    _procedures(out, database, sorted(n for n, k in listed.items() if k == PROCEDURE), answers.get(BUILDERS), max_procedures)


def _procedures(out: WarehouseRead, database: str, listed: list[Name], answers: Any, most: int) -> None:
    """Which tables each procedure's code changes. A procedure counts as read only when all of its answer could be used."""
    answers, done = answers if isinstance(answers, dict) else {}, 0
    for procedure in listed[:most]:
        def quoted(text: str) -> str:
            return "[" + text.replace("]", "]]") + "]"
        whole = True
        try:
            for r in _rows(BUILDERS, answers.get(f"{quoted(procedure.schema)}.{quoted(procedure.name)}")):
                if not _yes(r["is_updated"]):
                    continue
                schema = _maybe(r["referenced_schema_name"])
                if schema is None:
                    whole = False                                        # which table it changes can't be told
                    continue
                table = Name(_maybe(r["referenced_database_name"]) or database, schema, _text(r["referenced_entity_name"]))
                out.builders.setdefault(table, []).append(procedure)
        except Unreadable:
            whole = False
        done += whole
    out.procedures[database] = (len(listed), done)
    if out.parts[database][OBJECTS].state != PRESENT:
        out.parts[database][BUILDERS] = Part(MISSING, "which procedures there are isn't known")
    else:
        out.parts[database][BUILDERS] = Part(PRESENT) if done == len(listed) else Part(
            PARTIAL if done else MISSING, f"read {done} of {len(listed)} procedures")


def parse(answers: Mapping[str, Any], databases: list[str], read_at: str, max_rows: int, max_procedures: int) -> WarehouseRead:
    out = WarehouseRead("sqlserver", list(databases), read_at)
    given = {str(k).lower(): v for k, v in answers.items()}
    for database in databases:
        held = given.get(database.lower())
        _database(out, database, held if isinstance(held, dict) else {}, max_rows, max_procedures)
    # A table is kept by the warehouse's own spelling, whatever spelling the procedure used. One it doesn't list is left out.
    out.index()
    builders: dict[Name, set[Name]] = {}
    for table, procedures in out.builders.items():
        found = out.find(table.database, table.schema, table.name)
        if found.name is not None:
            builders.setdefault(found.name, set()).update(procedures)
    out.builders = {t: sorted(p) for t, p in sorted(builders.items())}
    return out
