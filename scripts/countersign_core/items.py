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
               upstream model reached through ref() and every project macro used (lineage.py),
               plus the contents of every content-signed seed upstream of it (see below)
    dimension  the column block, entity: the column block, metric: the metric block
    review     the CSV row
Every item's definition also holds the tests that cover it, with their severity and, for singular
tests, their SQL (testdefs.py), so weakening a test voids the signatures of the items it covers.

Seeds a model depends on (through its full ref() chain) are covered one of two ways:
    row-signed      filing_reviews: each row is its own review item, signed on its own. A model that
                    depends on it lists every review in `reviews`, and counts as signed only when
                    every review is signed too (signing.model_is_signed).
    content-signed  every other seed: its columns, its rows (parsed and sorted, so quoting, line
                    endings and row order don't count) and its seed config go into the model's
                    definition, so adding or changing a row voids the model's signature.

Signatures live only in the sign-off ledger. The old in-file signature fields (certified,
certified_by, certified_on in YAML; reviewed_by, reviewed_on in the reviews CSV) never count toward a
fingerprint, and old_signature_fields() reports any that reappear.
"""

from __future__ import annotations

import copy
import csv
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from .fingerprint import _normalize, canonical, fingerprint
from .lineage import seed_files, upstream_code, upstream_seeds
from .project import Project
from .testdefs import load_test_index, tests_section

SIGNATURE_FIELDS = ("certified", "certified_by", "certified_on")
REVIEW_SIGNATURE_COLUMNS = ("reviewed_by", "reviewed_on")
KINDS = ("model", "dimension", "entity", "metric", "review")
ROW_SIGNED_SEEDS = ("filing_reviews",)   # each row is a review item; every other seed is content-signed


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
    children: list[str] = field(default_factory=list)   # models: their dimension and entity IDs
    reviews: list[str] = field(default_factory=list)    # models: review items upstream (row-signed seeds)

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


# ---------------------------------------------------------------- seeds

def _seed_entries(project: Project) -> dict[str, tuple[Path, dict]]:
    """Seed name -> (YAML file, its entry) for seeds described in YAML."""
    found = {}
    if project.seeds_dir.exists():
        for path in sorted(project.seeds_dir.rglob("*.yml")):
            doc = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
            for seed in doc.get("seeds") or []:
                found[seed["name"]] = (path, seed)
    return found


def _seed_project_config(project: Project, seed: str) -> dict:
    """The seed's own block in dbt_project.yml (for example +column_types), with the + dropped."""
    doc = yaml.safe_load(project.dbt_project_yml.read_text(encoding="utf-8")) or {}
    block = ((doc.get("seeds") or {}).get(doc.get("name", "")) or {}).get(seed) or {}
    return {str(k).lstrip("+"): v for k, v in block.items()}


def seed_definition(project: Project, seed: str) -> tuple[dict, list[Path]]:
    """A content-signed seed as it goes into a model's definition, and the files it comes from."""
    csv_path = seed_files(project)[seed]
    with csv_path.open(encoding="utf-8", newline="") as f:
        reader = csv.reader(f)
        header = [h.strip() for h in next(reader, [])]
        rows = [dict(zip(header, row)) for row in reader if any(cell.strip() for cell in row)]
    rows = sorted((_normalize(r) for r in rows), key=canonical)
    files = [csv_path, project.dbt_project_yml]
    config = {"project": _seed_project_config(project, seed)}
    entry = _seed_entries(project).get(seed)
    if entry:
        files.append(entry[0])
        config["yaml"] = entry[1].get("config") or {}
    return {"columns": header, "rows": rows, "config": config}, files


def old_signature_fields(project: Project | None = None) -> list[str]:
    """In-file signature fields that should no longer exist: the ledger is the only signature."""
    project = project or Project()
    found = []
    for path, model in _model_entries(project):
        objects = [(f"model {model['name']}", model)] + [(f"metric {m['name']}", m) for m in model.get("metrics") or []]
        for label, obj in objects:
            for holder in ((obj.get("config") or {}).get("meta"), obj.get("meta")):
                if isinstance(holder, dict):
                    found += [f"{project.rel(path)}: {label} has {key}" for key in SIGNATURE_FIELDS if key in holder]
    if project.reviews_csv.exists():
        with project.reviews_csv.open(encoding="utf-8", newline="") as f:
            header = [h.strip() for h in next(csv.reader(f), [])]
        found += [f"{project.rel(project.reviews_csv)}: column {c}" for c in REVIEW_SIGNATURE_COLUMNS if c in header]
    return found


# ---------------------------------------------------------------- every item

def load_items(project: Project | None = None) -> dict[str, Item]:
    project = project or Project()
    items: dict[str, Item] = {}
    tests = load_test_index(project)
    row_signed_models: list[str] = []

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
        upstream = upstream_seeds(project, name)
        content_seeds, seed_paths = {}, []
        for seed in upstream:
            if seed not in ROW_SIGNED_SEEDS:
                content_seeds[seed], files = seed_definition(project, seed)
                seed_paths += files
        if content_seeds:
            model_def["seeds"] = content_seeds
        plain_columns = {c["name"] for c in model_def["columns"]}
        section, test_files = tests_section(tests, project, "model", parent=name, columns=plain_columns)
        items[f"model:{name}"] = Item(
            id=f"model:{name}", kind="model", name=name, model=name, owner=owner,
            definition={"kind": "model", **model_def, **section},
            source_files=sorted({yml_path, *[project.root / rel for rel in code], *test_files, *seed_paths}),
            children=children,
        )
        if any(seed in ROW_SIGNED_SEEDS for seed in upstream):
            row_signed_models.append(f"model:{name}")

        for metric in model.get("metrics") or []:
            mmeta = _meta(metric)
            section, test_files = tests_section(tests, project, "metric", listed=mmeta.get("tests") or [])
            items[f"metric:{metric['name']}"] = Item(
                id=f"metric:{metric['name']}", kind="metric", name=metric["name"],
                model=mmeta.get("source_model") or name, owner=mmeta.get("owner"),
                definition={"kind": "metric", **_strip_signature(metric), **section},
                source_files=sorted({yml_path, *test_files}),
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
                definition = {k: v for k, v in row.items() if k not in REVIEW_SIGNATURE_COLUMNS}
                items[item_id] = Item(
                    id=item_id, kind="review", name=item_id.removeprefix("review:"), model=None, owner=None,
                    definition={"kind": "review", "row": definition, **review_tests},
                    source_files=sorted({project.reviews_csv, *review_test_files}),
                )
        reviews = sorted(i for i, it in items.items() if it.kind == "review")
        for model_id in row_signed_models:
            items[model_id].reviews = reviews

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
