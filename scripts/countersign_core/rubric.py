"""Rubric as code: checks objects in the dbt manifest against governance/rubric.yml.

Shared by scripts/check_governance.py (the full report) and signing.py (the check at sign-off).
"""

from __future__ import annotations

import datetime as dt
import re

import yaml

from .fingerprint import fingerprint
from .project import Project

DIMENSION_REF = re.compile(r"""(?:Dimension|TimeDimension|Entity)\(\s*['"]([a-z0-9_]+?)__""")


def load_rubric(project: Project) -> dict:
    return yaml.safe_load(project.rubric.read_text(encoding="utf-8")) or {}


def rubric_version(rubric: dict) -> int:
    return int(rubric.get("version") or 0)


def rubric_hash(rubric: dict) -> str:
    return fingerprint(rubric)


def meta_of(obj: dict) -> dict:
    return (obj.get("config") or {}).get("meta") or obj.get("meta") or {}


def get_field(obj: dict, path: str):
    if path.startswith("meta."):
        return meta_of(obj).get(path.removeprefix("meta."))
    return obj.get(path)


def check_rule(path: str, rule: dict, value, ctx: dict) -> list[str]:
    problems = []
    empty = value is None or (isinstance(value, (str, list)) and len(value) == 0)
    if rule.get("required") and empty:
        return [f"{path} is missing"]
    if empty:
        return []
    if "not_allowed" in rule and value in rule["not_allowed"]:
        problems.append(f"{path} is still the placeholder {value!r}")
    if "min_length" in rule and len(str(value).strip()) < rule["min_length"]:
        problems.append(f"{path} is shorter than {rule['min_length']} characters")
    if "allowed" in rule and value not in rule["allowed"]:
        problems.append(f"{path} must be one of {rule['allowed']} (got {value!r})")
    if "min_items" in rule and (not isinstance(value, list) or len(value) < rule["min_items"]):
        problems.append(f"{path} needs at least {rule['min_items']} item(s)")
    if rule.get("must_exist_in_project") and isinstance(value, list):
        missing = [t for t in value if t not in ctx["test_names"]]
        if missing:
            problems.append(f"{path} lists tests that do not exist: {missing}")
    if rule.get("must_be_dbt_model") and value not in ctx["model_names"]:
        problems.append(f"{path} {value!r} is not a model in this project")
    if "date_format" in rule:
        try:
            dt.datetime.strptime(str(value), rule["date_format"])
        except ValueError:
            problems.append(f"{path} must be a date like {dt.date.today():{rule['date_format']}}")
    return problems


def applies(rule: dict, obj: dict) -> bool:
    """A rule with required_when_present only applies when that other field is filled in."""
    other = rule.get("required_when_present")
    if not other:
        return True
    return get_field(obj, other) not in (None, "", [])


def apply(section: dict, obj: dict, ctx: dict, certified: bool) -> list[str]:
    problems = []
    for path, rule in (section.get("rules") or {}).items():
        if applies(rule, obj):
            problems += check_rule(path, rule, get_field(obj, path), ctx)
    if certified:
        for path, rule in (section.get("when_certified") or {}).items():
            if applies(rule, obj):
                problems += check_rule(path, rule, get_field(obj, path), ctx)
    return problems


def build_ctx(manifest: dict) -> dict:
    nodes = manifest["nodes"].values()
    return {
        "test_names": {n["name"] for n in nodes if n["resource_type"] == "test"},
        "model_names": {n["name"] for n in nodes if n["resource_type"] == "model"},
    }


def model_node(manifest: dict, semantic_model: dict) -> dict:
    model_id = next(n for n in semantic_model["depends_on"]["nodes"] if n.startswith("model."))
    return manifest["nodes"][model_id]


def governed_objects(manifest: dict):
    """(item_id, kind, manifest object, model name) for every governed item the rubric covers."""
    for sm in sorted(manifest["semantic_models"].values(), key=lambda s: s["name"]):
        node = model_node(manifest, sm)
        yield f"model:{node['name']}", "models", node, node["name"]
        for d in sm["dimensions"]:
            yield f"dimension:{node['name']}.{d['name']}", "dimensions", d, node["name"]
        for e in sm["entities"]:
            yield f"entity:{node['name']}.{e['name']}", "entities", e, node["name"]
    for metric in sorted(manifest.get("metrics", {}).values(), key=lambda m: m["name"]):
        yield f"metric:{metric['name']}", "metrics", metric, None


def rules_problems(manifest: dict, rubric: dict) -> dict[str, list[str]]:
    """Problems against the rubric's rules (not its when_certified rules), per item ID.

    when_certified rules cover the old in-file signature fields; the ledger now carries signatures.
    """
    ctx = build_ctx(manifest)
    return {item_id: apply(rubric.get(section, {}), obj, ctx, False)
            for item_id, section, obj, _ in governed_objects(manifest)}


def filters_of(metric: dict) -> list[str]:
    """Every where-filter template on a metric, including on ratio and derived inputs."""
    templates = []

    def collect(f):
        for w in (f or {}).get("where_filters", []) or []:
            templates.append(w.get("where_sql_template", ""))

    collect(metric.get("filter"))
    params = metric.get("type_params") or {}
    for key in ("numerator", "denominator"):
        if isinstance(params.get(key), dict):
            collect(params[key].get("filter"))
    for m in params.get("metrics") or []:
        collect(m.get("filter"))
    return templates


def entity_to_semantic_model(manifest: dict) -> dict[str, str]:
    found = {}
    for sm_id, sm in manifest["semantic_models"].items():
        for e in sm["entities"]:
            if e.get("type") in ("primary", "unique", "natural"):
                found[e["name"]] = sm_id
    return found


def models_behind(metric_id: str, manifest: dict, entity_to_sm: dict, seen=None) -> set[str]:
    """Model names a metric depends on, directly or through joined dimensions and input metrics."""
    seen = seen if seen is not None else set()
    if metric_id in seen:
        return set()
    seen.add(metric_id)
    metric = manifest["metrics"][metric_id]
    semantic_models, found = set(), set()
    for node in metric["depends_on"]["nodes"]:
        if node.startswith("semantic_model."):
            semantic_models.add(node)
        elif node.startswith("metric."):
            found |= models_behind(node, manifest, entity_to_sm, seen)
    for template in filters_of(metric):
        for entity in DIMENSION_REF.findall(template):
            if entity in entity_to_sm:
                semantic_models.add(entity_to_sm[entity])
    for sm in semantic_models:
        for node in manifest["semantic_models"][sm]["depends_on"]["nodes"]:
            if node.startswith("model."):
                found.add(manifest["nodes"][node]["name"])
    return found
