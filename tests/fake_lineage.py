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


def add_formulas(root: Path, table: int, *lines: str, model: str = "Test") -> None:
    """Add measures or columns, as TMDL lines, to one table of a made-up model (its place in the order written)."""
    path = root / "models" / f"{model}.SemanticModel" / "definition" / "tables" / f"T{table}.tmdl"
    head, _, rest = path.read_text(encoding="utf-8").partition("\n\n")
    write(path, head + "\n\n" + "".join(f"\t{line}\n\n" for line in lines) + rest)


def fld(kind: str, table: str, name: str) -> dict:
    return {kind: {"Expression": {"SourceRef": {"Entity": table}}, "Property": name}}


def write_report(root: Path, name: str, pages: dict[str, list], model: str = "Test", extra: dict | None = None) -> str:
    """A PBIR report on a made-up model: {page name: [a visual's contents, ...]}. extra: more files, or None to leave one out.
    Returns the folder, relative to root."""
    folder = root / "models" / f"{name}.Report"
    files = {"definition.pbir": {"version": "4.0", "datasetReference": {"byPath": {"path": f"../{model}.SemanticModel"}}},
             "definition/report.json": {}, "definition/pages/pages.json": {"pageOrder": [f"p{i}" for i in range(len(pages))]}}
    for i, (page, visuals) in enumerate(pages.items()):
        files[f"definition/pages/p{i}/page.json"] = {"name": f"p{i}", "displayName": page}
        for j, visual in enumerate(visuals):
            files[f"definition/pages/p{i}/visuals/v{j}/visual.json"] = {"name": f"v{j}", "visual": visual}
    for rel, data in {**files, **(extra or {})}.items():
        if data is not None:
            write(folder / rel, data if isinstance(data, str) else json.dumps(data))
    return folder.relative_to(root).as_posix()


# ---- a made-up scan, tenant capture and activity capture, saved in a throwaway project's own scans/ folder

TENANT = "0a1b2c3d4e5f"


def guid(n: int) -> str:
    return f"00000000-0000-4000-8000-{n:012d}"


def scan_model(n: int, name: str, tables: dict[str, str], measures: dict[str, str] | None = None, **more) -> dict:
    """measures all sit on the first table."""
    out = [{"name": t, "columns": [{"name": "k"}], "measures": [], "source": [{"expression": m}]} for t, m in tables.items()]
    if out:
        out[0]["measures"] = [{"name": k, "expression": v} for k, v in (measures or {}).items()]
    return {"id": guid(n), "name": name, "tables": out, **more}


def scan_report(n: int, name: str, model: int | None, **more) -> dict:
    return {"id": guid(n), "name": name, "reportType": "PowerBIReport", **({"datasetId": guid(model)} if model else {}), **more}


def save_scan(project, workspaces: list[dict], started, freshness: dict | None = None, complete: bool = True) -> str:
    from countersign_core import scan_store, service_scan
    for w in workspaces:
        for key in ("reports", "dashboards", "datasets", "dataflows", "datamarts"):
            w.setdefault(key, [])
        w.setdefault("type", "Workspace")
        w.setdefault("state", "Active")
    at = started.strftime("%Y-%m-%dT%H:%M:%SZ")
    saved = {"scan_format": 2, "kind": "full", "adapter": "fixture", "stand_in": True, "tenant_key": TENANT, "started_at": at,
             "server_started_at": at, "finished_at": at, "complete": complete,
             "options": {o: True for o in service_scan.OPTIONS}, "freshness": freshness or {},
             "parts": {p: {"status": "present"} for p in service_scan.PARTS},
             "result": {"workspaces": workspaces, "datasourceInstances": []}}
    return scan_store.save(project, saved).stem


def save_activity(project, started, days: dict[int, list[tuple]]) -> None:
    """{days ago: [(kind, item, model, activity, n), ...]}."""
    import datetime as dt
    from countersign_core import activity_capture as ac
    records = []
    for back, counts in days.items():
        rows = [{"kind": k, "item": guid(i), "model": guid(m) if m else None, "app": None, "activity": a, "n": n}
                for k, i, m, a, n in counts]
        records.append({"day": (started.date() - dt.timedelta(days=back)).isoformat(), "state": "present", "settled": True,
                        "complete": True, "counts": rows, "activities": {}})
    at = started.strftime("%Y-%m-%dT%H:%M:%SZ")
    ac.save(project, {"adapter": "fixture", "stand_in": True, "tenant_key": TENANT, "started_at": at, "finished_at": at,
                      "complete": True, "days": records})


def save_apps(project, started, apps: dict[int, str]) -> None:
    from countersign_core import tenant_capture as tc
    at = started.strftime("%Y-%m-%dT%H:%M:%SZ")
    tc.save(project, {"adapter": "fixture", "stand_in": True, "tenant_key": TENANT, "started_at": at, "finished_at": at,
                      "complete": True, "parts": {"apps": {"state": "present"}},
                      "data": {"apps": [{"id": guid(n), "name": name} for n, name in apps.items()]}})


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
              "labels": [], "owners": [], "report_folders": [], "same_model": [], "consumers": [], **lineage}
    set_value(project.settings, "model_source.folders", [folder])
    for name, value in values.items():
        set_value(project.settings, f"lineage.{name}", value)
