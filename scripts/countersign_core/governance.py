"""The governance evaluation: rubric results, sign-off status and AI usability for every governed item.

scripts/check_governance.py prints this; the review app's Status screen shows it. Item IDs come
from rubric.governed_objects, the same IDs items.py gives the ledger.

Each model and metric gets a rubric result: passed, failed or not checked (countersign_core.rules).
"Not checked" means a rule couldn't run (no dbt manifest, stand-in build results on a person's machine, or
files changed since the manifest was made); it never counts as passing. Without a manifest every model and
metric is still listed, from the project files, as not checked.

A metric is usable by the AI only when all of these hold:
    the metric is signed and its rubric result is "passed"
    every model behind it is signed (with all its dimensions and entities, and every filing review
    when it depends on filing_reviews) and passed the rubric, including models reached through joins
    every dimension and entity its filters use is signed (named in the result, so an edited
    committee__committee_category shows up as the reason)
    every metric it is built from (ratio and derived inputs) is signed and passed the rubric
"""

from __future__ import annotations

import datetime as dt
import re

from . import rules
from .dbt_state import _parse_time
from .items import Item, load_items, old_signature_fields
from .ledger import UNSIGNED
from .ledger_store import ledger_store
from .project import Project
from .rubric import (entity_to_semantic_model, get_field, governed_objects, load_rubric, meta_of, model_node,
                     models_behind, filters_of, rubric_results)
from .rules import Access, AccessReport, Result
from .signing import ItemStatus, item_statuses, unsigned_parts

FILTER_REF = re.compile(r"""(Dimension|TimeDimension|Entity)\(\s*['"]([a-z0-9_]+)['"]""")
GRAINS = {"day", "week", "month", "quarter", "year"}


def _model_of_entity(manifest: dict, entity: str, entity_to_sm: dict) -> str | None:
    sm = entity_to_sm.get(entity)
    return model_node(manifest, manifest["semantic_models"][sm])["name"] if sm else None


def filter_items(manifest: dict, metric: dict, entity_to_sm: dict) -> tuple[set[str], list[str]]:
    """Item IDs of the dimensions and entities a metric's filters use, plus references not resolved."""
    found, unresolved = set(), []
    for template in filters_of(metric):
        for kind, name in FILTER_REF.findall(template):
            parts = name.split("__")
            if len(parts) > 1 and parts[-1] in GRAINS:       # committee__first_seen__month: drop the grain
                parts = parts[:-1]
            if parts == ["metric_time"]:                      # MetricFlow's own time axis, not an item
                continue
            if kind == "Entity":
                entity, model = parts[-1], _model_of_entity(manifest, parts[-1], entity_to_sm)
                if model:
                    found.add(f"entity:{model}.{entity}")
                else:
                    unresolved.append(name)
                continue
            if len(parts) < 2:
                unresolved.append(name)
                continue
            dimension = parts[-1]
            model = _model_of_entity(manifest, parts[-2], entity_to_sm)
            if model:
                found.add(f"dimension:{model}.{dimension}")
                found.add(f"entity:{model}.{parts[-2]}")
            else:
                unresolved.append(name)
    return found, unresolved


def input_metrics(metric: dict) -> list[str]:
    return sorted(n.split(".")[-1] for n in metric["depends_on"]["nodes"] if n.startswith("metric."))


def _result_fields(result: Result) -> dict:
    return {
        "rubric_status": result.status,
        "passes_rubric": result.passed,
        "problems": list(result.problems),
        "not_checked": list(result.not_checked),
    }


def _default_access(manifest: dict | None) -> AccessReport:
    if manifest is None:
        return rules.project_files_only()
    return AccessReport(frozenset({Access.PROJECT_FILES, Access.MANIFEST}))


def _manifest_time(manifest: dict | None) -> dt.datetime | None:
    try:
        return _parse_time(manifest["metadata"]["generated_at"]) if manifest else None
    except (KeyError, TypeError, ValueError, AttributeError):
        return None


def evaluate(project: Project, manifest: dict | None = None, statuses: dict[str, ItemStatus] | None = None, *,
             access: AccessReport | None = None, manifest_built_at: dt.datetime | None = None) -> dict:
    """The full evaluation. manifest None (or access without the manifest) lists every model and metric
    from the project files as not checked. manifest_built_at defaults to the manifest's own build time."""
    rubric = load_rubric(project)
    statuses = statuses if statuses is not None else item_statuses(project)
    items = load_items(project)
    access = access or _default_access(manifest)
    if manifest is not None and not access.has(Access.MANIFEST):
        manifest = None
    manifest_built_at = manifest_built_at or _manifest_time(manifest)

    def status(item_id: str) -> str:
        return statuses[item_id].status if item_id in statuses else UNSIGNED

    def signed(item_id: str) -> bool:
        return item_id in statuses and statuses[item_id].counts_as_signed

    def model_row(name: str, result: Result, drafted_by, dimensions: int, entities: int) -> dict:
        parts = unsigned_parts(statuses, name)            # dimensions, entities and filing reviews
        return {
            "model": name,
            "item": f"model:{name}",
            "certified": signed(f"model:{name}") and not parts,
            "ledger_status": status(f"model:{name}"),
            "unsigned_parts": parts,
            "drafted_by": drafted_by,
            "dimensions": dimensions,
            "entities": entities,
            **_result_fields(result),
        }

    def unlisted_metric_row(item: Item, result: Result) -> dict:
        return {
            "metric": item.name, "item": item.id, "certified": signed(item.id), "ledger_status": status(item.id),
            "drafted_by": meta_of(item.definition).get("drafted_by"),
            "depends_on_models": [], "filters_on": [], "input_metrics": [],
            **_result_fields(result),
            "usable_by_ai": False, "waiting_on_models": [], "waiting_on_items": [],
        }

    def children_counts(item: Item) -> tuple[int, int]:
        return (sum(c.startswith("dimension:") for c in item.children),
                sum(c.startswith("entity:") for c in item.children))

    models: dict[str, dict] = {}
    metrics: list[dict] = []

    if manifest is None:
        reason = rules.not_checked(access.why_missing(Access.MANIFEST))
        for item in sorted(items.values(), key=lambda i: i.id):
            if item.kind == "model":
                models[item.name] = model_row(item.name, reason, meta_of(item.definition).get("drafted_by"),
                                              *children_counts(item))
            elif item.kind == "metric":
                metrics.append(unlisted_metric_row(item, reason))
        return _report(project, access, list(models.values()), metrics)

    by_item = rubric_results(manifest, rubric, access, items=items, project=project,
                             manifest_built_at=manifest_built_at)
    entity_to_sm = entity_to_semantic_model(manifest)

    # every governed object, with its ID and the model it belongs to
    children: dict[str, list[str]] = {}
    for item_id, section, _, model in governed_objects(manifest):
        if section in ("dimensions", "entities"):
            children.setdefault(model, []).append(item_id)

    for sm in sorted(manifest["semantic_models"].values(), key=lambda s: s["name"]):
        node = model_node(manifest, sm)
        name = node["name"]
        result = rules.combine([by_item[f"model:{name}"]] + [rules.with_prefix(f"{c}: ", by_item[c]) for c in children.get(name, [])])
        models[name] = model_row(name, result, meta_of(node).get("drafted_by"), len(sm["dimensions"]), len(sm["entities"]))

    not_in_manifest = rules.not_checked("not in the dbt manifest: run dbt parse inside fec_semantic")
    for item in sorted(items.values(), key=lambda i: i.id):
        if item.kind == "model" and item.name not in models:
            models[item.name] = model_row(item.name, not_in_manifest, meta_of(item.definition).get("drafted_by"),
                                          *children_counts(item))

    metrics_by_name = {m["name"]: (uid, m) for uid, m in manifest.get("metrics", {}).items()}
    metric_results: dict[str, Result] = {}
    found_filters: dict[str, tuple[set[str], list[str]]] = {}
    for name, (_, metric) in metrics_by_name.items():
        filtered, unresolved = filter_items(manifest, metric, entity_to_sm)
        found_filters[name] = (filtered, unresolved)
        result = by_item[f"metric:{name}"]
        if unresolved:
            result = rules.combine([result, rules.failed(
                *[f"filter refers to {u!r}, which is not in the semantic layer" for u in unresolved])])
        metric_results[name] = result

    for name in sorted(metrics_by_name):
        uid, metric = metrics_by_name[name]
        item_id = f"metric:{name}"
        is_signed = signed(item_id)
        result = metric_results[name]
        depends_on = sorted(models_behind(uid, manifest, entity_to_sm))
        filtered, _ = found_filters[name]
        inputs = input_metrics(metric)

        waiting_on_models = [m for m in depends_on
                             if not (models.get(m, {}).get("certified") and models[m]["passes_rubric"])]
        waiting_on_items = [f"{i} ({status(i)})" for i in sorted(filtered) if not signed(i)]
        waiting_on_items += [f"metric:{i} ({status('metric:' + i)})" for i in inputs
                             if not signed(f"metric:{i}") or i not in metric_results or not metric_results[i].passed]
        metrics.append({
            "metric": name,
            "item": item_id,
            "certified": is_signed,
            "ledger_status": status(item_id),
            "drafted_by": get_field(metric, "meta.drafted_by"),
            "depends_on_models": depends_on,
            "filters_on": sorted(filtered),
            "input_metrics": [f"metric:{i}" for i in inputs],
            **_result_fields(result),
            "usable_by_ai": is_signed and result.passed and not waiting_on_models and not waiting_on_items,
            "waiting_on_models": waiting_on_models,
            "waiting_on_items": waiting_on_items,
        })

    listed = {m["item"] for m in metrics}
    for item in sorted(items.values(), key=lambda i: i.id):
        if item.kind == "metric" and item.id not in listed:
            metrics.append(unlisted_metric_row(item, not_in_manifest))

    return _report(project, access, list(models.values()), metrics)


def _report(project: Project, access: AccessReport, models: list[dict], metrics: list[dict]) -> dict:
    everything = models + metrics
    return {
        "checked_at": dt.datetime.now().isoformat(timespec="seconds"),
        "signatures_from": ledger_store(project).location(),
        "access": access.as_dict(),
        "rubric_counts": {s: sum(1 for r in everything if r["rubric_status"] == s) for s in rules.STATUSES},
        "old_signature_fields": old_signature_fields(project),
        "models": models,
        "metrics": metrics,
    }


def item_ids_named(report: dict) -> set[str]:
    """Every item ID the evaluation names anywhere, so tests can check each one is a ledger item."""
    named = set()
    for r in report["models"]:
        named.add(r["item"])
        named |= {p.split(" ")[0] for p in r["unsigned_parts"]}
        named |= {p.split(":", 2)[0] + ":" + p.split(":", 2)[1] for p in r["problems"] if p.startswith(("dimension:", "entity:"))}
    for r in report["metrics"]:
        named.add(r["item"])
        named |= set(r["filters_on"]) | set(r["input_metrics"])
        named |= {p.split(" ")[0] for p in r["waiting_on_items"]}
        named |= {f"model:{m}" for m in r["depends_on_models"] + r["waiting_on_models"]}
    return named
