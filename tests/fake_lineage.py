"""Made-up models, dbt manifests and load records for the lineage tests and safety checks. Text files only."""

from __future__ import annotations

import json
from pathlib import Path

SERVER = "sql.contoso.example"
WAREHOUSE = {"name": "test-dw", "label": "Test warehouse", "reader": "none",
             "sources": [{"type": "Sql", "server": SERVER, "database": "DW"}], "dbt_manifest": "records/manifest.json",
             "load_records": [{"file": "records/loads.jsonl", "fields": {"table": "table", "file": "file", "at": "at"}}],
             "export_records": ["records/exports.json"]}


def db(item: str, schema: str = "dbo", database: str = "DW", server: str = SERVER) -> str:
    return f'Sql.Database("{server}", "{database}"){{[Schema="{schema}",Item="{item}"]}}[Data]'


def dbt_node(uid: str, schema: str, name: str, *above: str) -> dict:
    kind = uid.split(".", 1)[0]
    return {"unique_id": uid, "resource_type": kind, "schema": schema, "name": name, "identifier" if kind == "source" else "alias":
            name, "depends_on": {"nodes": list(above)}, "checksum": {"name": "sha256", "checksum": uid}}


def write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode("utf-8"))
    return path


def write_model(root: Path, name: str, tables: dict[str, str], queries: dict[str, str] | None = None) -> str:
    """A PBIP model whose tables hold this M text. "dax:..." makes a calculated table, "raw:..." a partition as written.
    Returns the folder, relative to root."""
    folder = root / "models" / f"{name}.SemanticModel"
    write(folder / "definition.pbism", '{"version": "4.2", "settings": {}}\n')
    write(folder / "definition" / "model.tmdl", "model Model\n" + "".join(f"ref table '{t}'\n" for t in tables))
    if queries:
        write(folder / "definition" / "expressions.tmdl", "".join(f"expression {k} = {v}\n\n" for k, v in queries.items()))
    for i, (table, text) in enumerate(tables.items()):
        if text.startswith("raw:"):
            part = text[4:]
        elif text.startswith("dax:"):
            part = f"\tpartition '{table}' = calculated\n\t\tmode: import\n\t\tsource = {text[4:]}\n"
        else:
            body = "\n".join("\t\t\t\t" + line for line in text.split("\n"))
            part = f"\tpartition '{table}' = m\n\t\tmode: import\n\t\tsource =\n{body}\n"
        write(folder / "definition" / "tables" / f"T{i}.tmdl", f"table '{table}'\n\n{part}")
    return folder.relative_to(root).as_posix()


def write_records(root: Path, nodes: list[dict] = (), loads: list[dict] = (), exports: list[dict] = ()) -> None:
    items = {n["unique_id"]: n for n in nodes}
    write(root / "records" / "manifest.json", json.dumps({
        "metadata": {"generated_at": "2026-01-01T00:00:00Z"},
        "nodes": {k: v for k, v in items.items() if v["resource_type"] != "source"},
        "sources": {k: v for k, v in items.items() if v["resource_type"] == "source"}}))
    write(root / "records" / "loads.jsonl", "".join(json.dumps(line) + "\n" for line in loads))
    write(root / "records" / "exports.json", json.dumps({"exports": list(exports)}))


# dbo.Good is built by dbt from a loaded table; dbo.Loaded is filled by a load record alone.
GOOD_NODES = [dbt_node("model.p.good", "dbo", "Good", "source.p.raw.good"), dbt_node("source.p.raw.good", "raw", "good")]
GOOD_LOADS = [{"table": "raw.good", "file": "good.csv", "at": "2026-01-01T00:00:00Z"},
              {"table": "DW.dbo.Loaded", "file": "loaded.csv", "at": "2026-01-01T00:00:00Z"}]


def set_up(project, set_value, tables: dict[str, str], queries: dict[str, str] | None = None, nodes=None, loads=None,
           exports=(), warehouses=None, **lineage) -> None:
    """Point a throwaway project's settings at one made-up model and the records above. set_value: settings_edit.set_value."""
    folder = write_model(project.root, "Test", tables, queries)
    write_records(project.root, GOOD_NODES if nodes is None else nodes, GOOD_LOADS if loads is None else loads, exports)
    values = {"extra_folders": [], "warehouses": [WAREHOUSE] if warehouses is None else warehouses, "declared_sources": [],
              "labels": [], "owners": [], **lineage}
    set_value(project.settings, "model_source.folders", [folder])
    for name, value in values.items():
        set_value(project.settings, f"lineage.{name}", value)
