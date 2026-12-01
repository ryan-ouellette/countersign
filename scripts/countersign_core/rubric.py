"""Rubric as code: checks objects in the dbt manifest against governance/rubric.yml.

Shared by scripts/check_governance.py (the full report) and signing.py (the check at sign-off). Every
rubric line runs through countersign_core.rules: each check type declares the access it needs (all of
today's need the dbt manifest), so without that access the result is "not checked", never "passed".
"""

from __future__ import annotations

import datetime as dt
import re

import yaml

from . import rules
from .dbt_state import changed_since
from .fingerprint import fingerprint
from .project import Project
from .rules import Access, AccessReport, Result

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


def apply(section: dict, obj: dict, ctx: dict) -> list[str]:
    problems = []
    for path, rule in (section.get("rules") or {}).items():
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


# ---------------------------------------------------------------- the rubric through the rules runner

# The access each rubric check type needs (rubric.yml itself is never edited for this, so its hash and
# version stay the same). A check type not listed here gives "not checked", never a silent pass.
_MANIFEST = frozenset({Access.MANIFEST})
CHECK_ACCESS = {name: _MANIFEST for name in (
    "required", "min_length", "allowed", "not_allowed", "min_items", "must_exist_in_project",
    "must_be_dbt_model", "date_format", "required_when_present")}


def rubric_rule(section_name: str, path: str, spec: dict) -> rules.Rule:
    """One rubric line (a field path and its checks) as a rule. Its subject is (manifest object, ctx)."""
    unknown = sorted(str(k) for k in spec if k not in CHECK_ACCESS)
    needs = frozenset().union(*(CHECK_ACCESS[k] for k in spec if k in CHECK_ACCESS)) or _MANIFEST

    def check(subject):
        obj, ctx = subject
        if unknown:
            return rules.not_checked(f"{path}: the rubric check type {', '.join(unknown)} is unknown to this "
                                     f"version of Countersign")
        if not applies(spec, obj):
            return rules.passed()
        return check_rule(path, spec, get_field(obj, path), ctx)

    return rules.Rule(f"rubric.{section_name}.{path}", needs, check)


def object_result(section_name: str, rubric: dict, obj: dict, ctx: dict, access: AccessReport) -> Result:
    """Every rubric rule of a section against one manifest object. No rules at all is not checked."""
    section = rubric.get(section_name) or {}
    specs = (section.get("rules") or {}) if isinstance(section, dict) else {}
    if not specs:
        return rules.not_checked(f"the rubric has no rules for {section_name}")
    return rules.combine(rules.run(rubric_rule(section_name, path, spec if isinstance(spec, dict) else {}),
                                   access, (obj, ctx))
                         for path, spec in specs.items())


def rubric_results(manifest: dict, rubric: dict, access: AccessReport, *, items: dict | None = None,
                   project: Project | None = None, manifest_built_at: dt.datetime | None = None) -> dict[str, Result]:
    """The rubric result per item ID. With items, project and the manifest's build time, an item whose files
    changed after the manifest was made is not checked: the manifest describes an older version of it."""
    ctx = build_ctx(manifest)
    results = {}
    for item_id, section, obj, _ in governed_objects(manifest):
        item = (items or {}).get(item_id)
        if item is not None and project is not None and manifest_built_at is not None:
            stale = changed_since(item, manifest_built_at, project)
            if stale:
                results[item_id] = rules.not_checked(f"changed since the dbt manifest was made ({', '.join(stale)}): "
                                                     f"run dbt parse inside fec_semantic")
                continue
        results[item_id] = object_result(section, rubric, obj, ctx, access)
    return results


def rules_problems(manifest: dict, rubric: dict) -> dict[str, list[str]]:
    """Problems against the rubric's rules, per item ID, for a manifest the caller already has (anything
    not checked is listed too, as 'not checked: ...'). Signatures are not part of the rubric: they live
    in the sign-off ledger."""
    access = AccessReport(frozenset({Access.PROJECT_FILES, Access.MANIFEST}))
    return {item_id: r.reasons for item_id, r in rubric_results(manifest, rubric, access).items()}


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
