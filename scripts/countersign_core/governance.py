"""The governance evaluation: rubric results, sign-off status and AI usability for every governed item.

scripts/check_governance.py prints this; the review app's Status screen will show it. Item IDs come
from rubric.governed_objects, the same IDs items.py gives the ledger.

A metric is usable by the AI only when all of these hold:
    the metric is signed and passes the rubric
    every model behind it is signed (with all its dimensions and entities) and passes the rubric,
    including models reached through joins
    every dimension and entity its filters use is signed (named in the result, so an edited
    committee__committee_category shows up as the reason)
    every metric it is built from (ratio and derived inputs) is signed and passes the rubric
"""

from __future__ import annotations

import datetime as dt
import re

from .ledger import UNSIGNED
from .project import Project
from .rubric import (apply, build_ctx, entity_to_semantic_model, get_field, governed_objects, load_rubric,
                     meta_of, model_node, models_behind, filters_of)
from .signing import ItemStatus, item_statuses, model_is_signed

FILTER_REF = re.compile(r"""(Dimension|TimeDimension|Entity)\(\s*['"]([a-z0-9_]+)['"]""")
GRAINS = {"day", "week", "month", "quarter", "year"}


def ledger_note(yaml_certified: bool, signed: bool) -> str | None:
    if yaml_certified and not signed:
        return "YAML says certified, but the ledger has no current signature (the ledger wins)"
    if signed and not yaml_certified:
        return "signed in the ledger; the YAML certified field is out of date"
    return None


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


def evaluate(project: Project, manifest: dict, statuses: dict[str, ItemStatus] | None = None) -> dict:
    rubric = load_rubric(project)
    statuses = statuses if statuses is not None else item_statuses(project)
    ctx = build_ctx(manifest)
    entity_to_sm = entity_to_semantic_model(manifest)

    def status(item_id: str) -> str:
        return statuses[item_id].status if item_id in statuses else UNSIGNED

    def signed(item_id: str) -> bool:
        return item_id in statuses and statuses[item_id].counts_as_signed

    # every governed object, with its ID and the model it belongs to
    children: dict[str, list[tuple[str, str, dict]]] = {}
    for item_id, section, obj, model in governed_objects(manifest):
        if section in ("dimensions", "entities"):
            children.setdefault(model, []).append((item_id, section, obj))

    models = {}
    for sm in sorted(manifest["semantic_models"].values(), key=lambda s: s["name"]):
        node = model_node(manifest, sm)
        name = node["name"]
        yaml_certified = meta_of(node).get("certified") is True
        is_signed = model_is_signed(statuses, name)
        problems = apply(rubric.get("models", {}), node, ctx, yaml_certified)
        unsigned_parts = []
        for item_id, section, obj in children.get(name, []):
            for p in apply(rubric.get(section, {}), obj, ctx, False):
                problems.append(f"{item_id}: {p}")
            if not signed(item_id):
                unsigned_parts.append(f"{item_id} ({status(item_id)})")
        models[name] = {
            "model": name,
            "item": f"model:{name}",
            "certified": is_signed,
            "ledger_status": status(f"model:{name}"),
            "unsigned_parts": unsigned_parts,
            "yaml_certified": yaml_certified,
            "ledger_note": ledger_note(yaml_certified, is_signed),
            "drafted_by": meta_of(node).get("drafted_by"),
            "dimensions": len(sm["dimensions"]),
            "entities": len(sm["entities"]),
            "passes_rubric": not problems,
            "problems": problems,
        }

    metrics_by_name = {m["name"]: (uid, m) for uid, m in manifest.get("metrics", {}).items()}
    metric_problems = {name: apply(rubric.get("metrics", {}), m, ctx, get_field(m, "meta.certified") is True)
                       for name, (_, m) in metrics_by_name.items()}

    metrics = []
    for name in sorted(metrics_by_name):
        uid, metric = metrics_by_name[name]
        item_id = f"metric:{name}"
        yaml_certified = get_field(metric, "meta.certified") is True
        is_signed = signed(item_id)
        problems = list(metric_problems[name])
        depends_on = sorted(models_behind(uid, manifest, entity_to_sm))
        filtered, unresolved = filter_items(manifest, metric, entity_to_sm)
        inputs = input_metrics(metric)
        problems += [f"filter refers to {u!r}, which is not in the semantic layer" for u in unresolved]

        waiting_on_models = [m for m in depends_on
                             if not (models.get(m, {}).get("certified") and models[m]["passes_rubric"])]
        waiting_on_items = [f"{i} ({status(i)})" for i in sorted(filtered) if not signed(i)]
        waiting_on_items += [f"metric:{i} ({status('metric:' + i)})" for i in inputs
                             if not signed(f"metric:{i}") or metric_problems.get(i)]
        metrics.append({
            "metric": name,
            "item": item_id,
            "certified": is_signed,
            "ledger_status": status(item_id),
            "yaml_certified": yaml_certified,
            "ledger_note": ledger_note(yaml_certified, is_signed),
            "drafted_by": get_field(metric, "meta.drafted_by"),
            "depends_on_models": depends_on,
            "filters_on": sorted(filtered),
            "input_metrics": [f"metric:{i}" for i in inputs],
            "passes_rubric": not problems,
            "problems": problems,
            "usable_by_ai": is_signed and not problems and not waiting_on_models and not waiting_on_items,
            "waiting_on_models": waiting_on_models,
            "waiting_on_items": waiting_on_items,
        })

    return {
        "checked_at": dt.datetime.now().isoformat(timespec="seconds"),
        "signatures_from": project.rel(project.ledger),
        "models": list(models.values()),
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
