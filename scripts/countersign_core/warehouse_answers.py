"""Reading one answer of a warehouse (lineage step L2), whatever the platform: {"columns": [...], "rows": [[...]]} or {"error": number}.

    rows_of(statement, answer)   each row, with only the columns the statement asks for. Anything else is ignored, whatever it holds
    whole(...)                   every row of one part, and whether it is all there: present, partial (cut off) or missing, with why

From an error only its number is kept, never its message. A value in a form Countersign doesn't know is never guessed at.
"""

from __future__ import annotations

from typing import Any, Iterator, Mapping

from .warehouse import MISSING, PARTIAL, PRESENT, Part
from .warehouse_sql import Statement


class Unreadable(Exception):
    pass


def rows_of(statement: Statement, answer: Any) -> Iterator[dict[str, Any]]:
    """Each row as {column: value}, for the columns the statement asks for. Raises Unreadable with words that are safe to show."""
    if answer is None:
        raise Unreadable("no answer")
    if isinstance(answer, dict) and "error" in answer:
        number = answer["error"]
        raise Unreadable(f"refused or failed (error {number})" if type(number) is int else "refused or failed")
    columns, rows = (answer.get("columns"), answer.get("rows")) if isinstance(answer, dict) else (None, None)
    wanted = statement.columns
    if not isinstance(columns, list) or not isinstance(rows, list) or not set(wanted) <= {c for c in columns if isinstance(c, str)} \
            or not all(isinstance(r, list) and len(r) == len(columns) for r in rows):
        raise Unreadable("an answer in a form Countersign doesn't know")
    places = [(c, columns.index(c)) for c in wanted]
    for row in rows:
        yield {c: row[i] for c, i in places}


def text(value: Any) -> str:
    if not isinstance(value, str) or not value:
        raise Unreadable("an answer in a form Countersign doesn't know")
    return value


def maybe(value: Any) -> str | None:
    return value if isinstance(value, str) and value else None


def yes(value: Any) -> bool:
    """A flag. One that is neither yes nor no can't be read, so it is never taken for a no."""
    if value in (0, 1):
        return bool(value)
    raise Unreadable("an answer in a form Countersign doesn't know")


def whole(statements: Mapping[str, Statement], part: str, answer: Any, max_rows: int) -> tuple[list[dict[str, Any]], Part]:
    try:
        rows = list(rows_of(statements[part], answer))
    except Unreadable as e:
        return [], Part(MISSING, str(e))
    if len(rows) > max_rows:
        return rows[:max_rows], Part(PARTIAL, f"cut off at {max_rows} rows (max_rows)")
    return rows, Part(PRESENT)
