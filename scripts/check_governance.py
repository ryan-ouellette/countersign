"""Check the semantic layer against governance/rubric.yml: models, their dimensions and entities, and metrics.

Reads fec_semantic/target/manifest.json, so run `dbt parse` (or `dbt build`) first.

What counts as governed: every dbt model with a semantic model (the layer people and AI query),
every dimension and entity on those models, and every metric.

A metric is usable by the AI only when the metric is certified, every model it depends on is
certified (including models it reaches through joins, such as dim_committees for a filter on
committee__committee_category), and all of them pass the rubric.

Usage (from the project root):
    python scripts/check_governance.py                  # full report; exit code 1 if anything fails
    python scripts/check_governance.py --certified-only # list metrics the AI may use
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import sys
from pathlib import Path

import yaml

PROJECT_ROOT = Path(__file__).resolve().parents[1]
MANIFEST = PROJECT_ROOT / "fec_semantic" / "target" / "manifest.json"
RUBRIC = PROJECT_ROOT / "governance" / "rubric.yml"
REPORT = PROJECT_ROOT / "governance" / "report.json"
DIMENSION_REF = re.compile(r"""(?:Dimension|TimeDimension|Entity)\(\s*['"]([a-z0-9_]+?)__""")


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


def apply(section: dict, obj: dict, ctx: dict, certified: bool) -> list[str]:
    problems = []
    for path, rule in (section.get("rules") or {}).items():
        problems += check_rule(path, rule, get_field(obj, path), ctx)
    if certified:
        for path, rule in (section.get("when_certified") or {}).items():
            problems += check_rule(path, rule, get_field(obj, path), ctx)
    return problems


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


def models_behind(metric_id: str, manifest: dict, entity_to_sm: dict, seen=None) -> set[str]:
    """Model names a metric depends on, directly or through joined dimensions and input metrics."""
    seen = seen if seen is not None else set()
    if metric_id in seen:
        return set()
    seen.add(metric_id)
    metric = manifest["metrics"][metric_id]
    semantic_models = set()
    found = set()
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


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--certified-only", action="store_true", help="List metrics the AI may use")
    args = parser.parse_args()

    if not MANIFEST.exists():
        sys.exit("No manifest found. Run `dbt parse` inside fec_semantic first.")
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    rubric = yaml.safe_load(RUBRIC.read_text(encoding="utf-8"))

    nodes = manifest["nodes"].values()
    ctx = {
        "test_names": {n["name"] for n in nodes if n["resource_type"] == "test"},
        "model_names": {n["name"] for n in nodes if n["resource_type"] == "model"},
    }
    entity_to_sm = {}
    for sm_id, sm in manifest["semantic_models"].items():
        for e in sm["entities"]:
            if e.get("type") in ("primary", "unique", "natural"):
                entity_to_sm[e["name"]] = sm_id

    # ---- models, with their dimensions and entities ----
    model_results = {}
    for sm in sorted(manifest["semantic_models"].values(), key=lambda s: s["name"]):
        model_id = next(n for n in sm["depends_on"]["nodes"] if n.startswith("model."))
        model = manifest["nodes"][model_id]
        certified = meta_of(model).get("certified") is True
        problems = apply(rubric.get("models", {}), model, ctx, certified)
        for kind, items in (("dimensions", sm["dimensions"]), ("entities", sm["entities"])):
            for item in items:
                for p in apply(rubric.get(kind, {}), item, ctx, False):
                    problems.append(f"{kind[:-1]} {item['name']}: {p}")
        model_results[model["name"]] = {
            "model": model["name"],
            "certified": certified,
            "drafted_by": meta_of(model).get("drafted_by"),
            "dimensions": len(sm["dimensions"]),
            "entities": len(sm["entities"]),
            "passes_rubric": not problems,
            "problems": problems,
        }

    # ---- metrics ----
    metric_results = []
    for metric_id, metric in sorted(manifest.get("metrics", {}).items(), key=lambda kv: kv[1]["name"]):
        certified = get_field(metric, "meta.certified") is True
        problems = apply(rubric.get("metrics", {}), metric, ctx, certified)
        depends_on = sorted(models_behind(metric_id, manifest, entity_to_sm))
        blocking = [m for m in depends_on
                    if not (model_results.get(m, {}).get("certified") and model_results[m]["passes_rubric"])]
        metric_results.append({
            "metric": metric["name"],
            "certified": certified,
            "drafted_by": get_field(metric, "meta.drafted_by"),
            "depends_on_models": depends_on,
            "passes_rubric": not problems,
            "problems": problems,
            "usable_by_ai": certified and not problems and not blocking,
            "waiting_on_models": blocking,
        })

    if args.certified_only:
        for r in metric_results:
            if r["usable_by_ai"]:
                print(r["metric"])
        return

    REPORT.write_text(json.dumps({
        "checked_at": dt.datetime.now().isoformat(timespec="seconds"),
        "models": list(model_results.values()),
        "metrics": metric_results,
    }, indent=2), encoding="utf-8")

    def status(r):
        return "PASS" if r["passes_rubric"] else "FAIL"

    print("MODELS (each model's dimensions and entities are checked with it)")
    for r in model_results.values():
        cert = "certified" if r["certified"] else "not certified"
        print(f"[{status(r)}] {r['model']}  ({cert}; {r['dimensions']} dimensions, {r['entities']} entities)")
        for p in r["problems"]:
            print(f"        - {p}")

    print("\nMETRICS")
    for r in metric_results:
        cert = "certified" if r["certified"] else "not certified"
        print(f"[{status(r)}] {r['metric']}  ({cert}, drafted by {r['drafted_by']})")
        for p in r["problems"]:
            print(f"        - {p}")
        if r["certified"] and r["waiting_on_models"]:
            print(f"        - not usable by the AI until these models are certified: {', '.join(r['waiting_on_models'])}")

    everything = list(model_results.values()) + metric_results
    passed = sum(r["passes_rubric"] for r in everything)
    usable = sum(r["usable_by_ai"] for r in metric_results)
    print(f"\n{passed}/{len(everything)} models and metrics pass the rubric; "
          f"{usable} of {len(metric_results)} metrics are usable by the AI.")
    print(f"Report written to {REPORT.relative_to(PROJECT_ROOT)}")
    sys.exit(0 if passed == len(everything) else 1)


if __name__ == "__main__":
    main()
