"""Made-up warehouse answers for the lineage tests and safety checks (lineage step L2). Nothing here connects to anything."""

from __future__ import annotations

import json
from pathlib import Path

from tests import fake_lineage as fl
from tests import support  # noqa: F401  puts scripts/ on the path

from countersign_core.warehouse_sql import SQLSERVER  # noqa: E402

READ = {"from": "recorded", "recorded": "records/warehouse", "address": None, "databases": ["DW"], "secret": None, "max_rows": 1000,
        "max_procedures": 50, "max_age_hours": 24}
WAREHOUSE = {**fl.WAREHOUSE, "reader": "sqlserver", "read": READ}
AT = "2026-01-02T00:00:00Z"
PLANTED = ("planted-code-5521", "planted-literal-5522", "planted-message-5523", "planted.person")


def rows(part: str, found: list[list], planted: bool = False) -> dict:
    """An answer with exactly the columns the statement asks for; planted: and three more that nobody asked for."""
    columns = list(SQLSERVER[part].columns)
    if planted:
        columns = ["definition", *columns, "query_text", "modified_by"]
        found = [[PLANTED[0], *r, PLANTED[1], PLANTED[3]] for r in found]
    return {"columns": columns, "rows": found}


def dep(view: str, target: str, server=None, caller=False, ambiguous=False, found=1) -> list:
    """dbo.View reads [database.]schema.name; ".name" has no schema."""
    schema, name = view.split(".")
    parts = target.split(".")
    database = parts.pop(0) if len(parts) == 3 else None
    return [schema, name, server, database, parts[0] or None, parts[1], caller, ambiguous, found]


def database(tables=(), views: dict[str, list] | None = None, procedures: dict[str, list[str] | dict] | None = None,
             synonyms: dict[str, str] | None = None, others=(), planted: bool = False) -> dict:
    """views: {"dbo.V": ["dbo.T", or a row from dep()]}. procedures: {"dbo.p": the tables its code changes, or a whole answer}."""
    views, procedures, synonyms = views or {}, procedures or {}, synonyms or {}
    objects = [[*n.split("."), "U"] for n in tables] + [[*n.split("."), "V"] for n in views] + \
        [[*n.split("."), "P"] for n in procedures] + [[*n.split("."), "SN"] for n in synonyms] + [list(o) for o in others]
    builders = {}
    for name, changed in procedures.items():
        schema, own = name.split(".")
        builders[f"[{schema}].[{own}]"] = changed if isinstance(changed, dict) else rows("possible_builders", [
            [t.split(".")[0] if t.count(".") == 2 else None, t.split(".")[-2] or None, t.split(".")[-1], False, True] for t in changed],
            planted)
    return {"objects": rows("objects", objects, planted),
            "dependencies": rows("dependencies", [r if isinstance(r, list) else dep(v, r) for v, found in views.items() for r in found],
                                 planted),
            "synonyms": rows("synonyms", [[*n.split("."), base] for n, base in synonyms.items()], planted),
            "possible_builders": builders}


def write(root: Path, databases: dict[str, dict], folder: str = "records/warehouse", read_at: str = AT, reader: str = "sqlserver") -> None:
    fl.write(root / folder / "answers.json", json.dumps({"reader": reader, "read_at": read_at, "databases": databases}))
