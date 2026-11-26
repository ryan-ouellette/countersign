"""Every governed item, read straight from the source files, with the definition its fingerprint covers.

Item IDs:
    model:fct_independent_expenditures
    dimension:fct_independent_expenditures.support_oppose
    entity:fct_independent_expenditures.committee
    metric:total_independent_expenditures
    review:1778759                     (a whole filing)
    review:1778759/<transaction_id>    (one row of a filing)

What each fingerprint covers:
    model      its YAML (minus metrics, dimensions and entities, which are items of their own),
               its columns that are not dimensions or entities, and the code of its SQL, every
               upstream model reached through ref() and every project macro used (lineage.py)
    dimension  the column block, entity: the column block, metric: the metric block
    review     the CSV row
Every item's definition also holds the tests that cover it, with their severity and, for singular
tests, their SQL (testdefs.py), so weakening a test voids the signatures of the items it covers.
Signature fields (certified, certified_by, certified_on, reviewed_by, reviewed_on) never count.
"""

from __future__ import annotations

import copy
import csv
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from .fingerprint import fingerprint
from .lineage import upstream_code
from .project import Project
from .testdefs import load_test_index, tests_section

SIGNATURE_FIELDS = ("certified", "certified_by", "certified_on")
REVIEW_SIGNATURE_COLUMNS = ("reviewed_by", "reviewed_on")
KINDS = ("model", "dimension", "entity", "metric", "review")


@dataclass
class Item:
    id: str
    kind: str
    name: str
    model: str | None            # the model this item belongs to (itself, for a model)
    owner: str | None
    definition: dict
    source_files: list[Path]     # files whose content feeds the definition (for freshness checks)
    column: str | None = None    # dimensions and entities: the column they come from
    yaml_signature: dict | None = None   # the old in-file signature: {"signer", "signed_on"}
    children: list[str] = field(default_factory=list)   # models: their dimension and entity IDs

    @property
    def fingerprint(self) -> str:
        return fingerprint(self.definition)


def _meta(obj: dict) -> dict:
    return (obj.get("config") or {}).get("meta") or obj.get("meta") or {}


def _strip_signature(obj: dict) -> dict:
    clean = copy.deepcopy(obj)
    for holder in ((clean.get("config") or {}).get("meta"), clean.get("meta")):
        if isinstance(holder, dict):
            for key in SIGNATURE_FIELDS:
                holder.pop(key, None)
    return clean


def _yaml_signature(meta: dict) -> dict | None:
    if meta.get("certified") is True and meta.get("certified_by") and meta.get("certified_on"):
        return {"signer": str(meta["certified_by"]), "signed_on": str(meta["certified_on"])}
    return None


def _model_entries(project: Project):
    for path in sorted(project.models_dir.rglob("*.yml")):
        doc = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        for model in doc.get("models") or []:
            if (model.get("semantic_model") or {}).get("enabled"):
                yield path, model


def dimension_name(column: dict) -> str:
    return (column.get("dimension") or {}).get("name") or column["name"]


def entity_name(column: dict) -> str:
    return (column.get("entity") or {}).get("name") or column["name"]


def load_items(project: Project | None = None) -> dict[str, Item]:
    project = project or Project()
    items: dict[str, Item] = {}
    tests = load_test_index(project)

    for yml_path, model in _model_entries(project):
        name = model["name"]
        meta = _meta(model)
        owner = meta.get("owner")
        columns = model.get("columns") or []
        children = []
        for col in columns:
            kinds = [k for k in ("dimension", "entity") if col.get(k) is not None]
            for kind in kinds:
                item_name = dimension_name(col) if kind == "dimension" else entity_name(col)
                item_id = f"{kind}:{name}.{item_name}"
                section, test_files = tests_section(tests, project, kind, parent=name, columns={col["name"]})
                items[item_id] = Item(
                    id=item_id, kind=kind, name=item_name, model=name, owner=owner,
                    definition={"kind": kind, "model": name, "column": col, **section},
                    source_files=sorted({yml_path, *test_files}), column=col["name"],
                )
                children.append(item_id)

        code = upstream_code(project, name)
        model_def = _strip_signature({k: v for k, v in model.items() if k not in ("columns", "metrics")})
        model_def["columns"] = [c for c in columns if c.get("dimension") is None and c.get("entity") is None]
        model_def["code"] = code
        plain_columns = {c["name"] for c in model_def["columns"]}
        section, test_files = tests_section(tests, project, "model", parent=name, columns=plain_columns)
        items[f"model:{name}"] = Item(
            id=f"model:{name}", kind="model", name=name, model=name, owner=owner,
            definition={"kind": "model", **model_def, **section},
            source_files=sorted({yml_path, *[project.root / rel for rel in code], *test_files}),
            yaml_signature=_yaml_signature(meta), children=children,
        )
        # inherit the model's old in-file signature: dimensions and entities were signed with it
        for child in children:
            items[child].yaml_signature = items[f"model:{name}"].yaml_signature

        for metric in model.get("metrics") or []:
            mmeta = _meta(metric)
            section, test_files = tests_section(tests, project, "metric", listed=mmeta.get("tests") or [])
            items[f"metric:{metric['name']}"] = Item(
                id=f"metric:{metric['name']}", kind="metric", name=metric["name"],
                model=mmeta.get("source_model") or name, owner=mmeta.get("owner"),
                definition={"kind": "metric", **_strip_signature(metric), **section},
                source_files=sorted({yml_path, *test_files}), yaml_signature=_yaml_signature(mmeta),
            )

    if project.reviews_csv.exists():
        seed = project.reviews_csv.stem
        seed_columns = {t.column for t in tests.generic if t.parent == seed and t.column}
        review_tests, review_test_files = tests_section(tests, project, "review", parent=seed, columns=seed_columns)
        with project.reviews_csv.open(encoding="utf-8", newline="") as f:
            for row in csv.DictReader(f):
                base = f"review:{row['file_num'].strip()}"
                if (row.get("transaction_id") or "").strip():
                    base += f"/{row['transaction_id'].strip()}"
                item_id, n = base, 1
                while item_id in items:      # the same filing listed twice: keep both, numbered
                    n += 1
                    item_id = f"{base}#{n}"
                signature = None
                if (row.get("reviewed_by") or "").strip() and (row.get("reviewed_on") or "").strip():
                    signature = {"signer": row["reviewed_by"].strip(), "signed_on": row["reviewed_on"].strip()}
                definition = {k: v for k, v in row.items() if k not in REVIEW_SIGNATURE_COLUMNS}
                items[item_id] = Item(
                    id=item_id, kind="review", name=item_id.removeprefix("review:"), model=None, owner=None,
                    definition={"kind": "review", "row": definition, **review_tests},
                    source_files=sorted({project.reviews_csv, *review_test_files}), yaml_signature=signature,
                )

    return dict(sorted(items.items(), key=lambda kv: (KINDS.index(kv[1].kind), kv[0])))


def resolve(items: dict[str, Item], ref: str) -> str:
    """Accept a full item ID, or a bare name when exactly one item has it."""
    if ref in items:
        return ref
    matches = [i for i, it in items.items() if it.name == ref or i.split(":", 1)[1] == ref]
    if len(matches) == 1:
        return matches[0]
    if not matches:
        raise KeyError(f"No governed item called {ref!r}.")
    raise KeyError(f"{ref!r} matches several items: {', '.join(matches)}. Use the full ID.")
