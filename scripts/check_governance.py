"""Check the semantic layer against governance/rubric.yml: models, their dimensions and entities, and metrics.

Reads fec_semantic/target/manifest.json, so run `dbt parse` (or `dbt build`) first.

What counts as governed: every dbt model with a semantic model (the layer people and AI query),
every dimension and entity on those models, and every metric.

Signed comes from the sign-off ledger (governance/signoffs.jsonl, written by scripts/sign.py), not from
the certified fields in the YAML. A model counts as signed only when it and every one of its dimensions
and entities are signed and unedited since. Where the YAML's certified field and the ledger disagree,
the ledger wins and the report says so.

A metric is usable by the AI only when the metric is signed, every model it depends on is signed
(including models it reaches through joins, such as dim_committees for a filter on
committee__committee_category), and all of them pass the rubric.

Usage (from the project root):
    python scripts/check_governance.py                  # full report; exit code 1 if anything fails
    python scripts/check_governance.py --certified-only # list metrics the AI may use
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import sys

from countersign_core.ledger import UNSIGNED
from countersign_core.project import Project
from countersign_core.rubric import (apply, build_ctx, entity_to_semantic_model, get_field, load_rubric,
                                     meta_of, model_node, models_behind)
from countersign_core.signing import item_statuses, model_is_signed

PROJECT = Project()
PROJECT_ROOT = PROJECT.root
MANIFEST = PROJECT.manifest
REPORT = PROJECT.governance_dir / "report.json"


def ledger_note(yaml_certified: bool, signed: bool) -> str | None:
    if yaml_certified and not signed:
        return "YAML says certified, but the ledger has no current signature (the ledger wins)"
    if signed and not yaml_certified:
        return "signed in the ledger; the YAML certified field is out of date"
    return None


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--certified-only", action="store_true", help="List metrics the AI may use")
    args = parser.parse_args()

    if not MANIFEST.exists():
        sys.exit("No manifest found. Run `dbt parse` inside fec_semantic first.")
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    rubric = load_rubric(PROJECT)
    statuses = item_statuses(PROJECT)
    ctx = build_ctx(manifest)
    entity_to_sm = entity_to_semantic_model(manifest)

    def status(item_id: str) -> str:
        return statuses[item_id].status if item_id in statuses else UNSIGNED

    # ---- models, with their dimensions and entities ----
    model_results = {}
    for sm in sorted(manifest["semantic_models"].values(), key=lambda s: s["name"]):
        model = model_node(manifest, sm)
        name = model["name"]
        yaml_certified = meta_of(model).get("certified") is True
        signed = model_is_signed(statuses, name)
        problems = apply(rubric.get("models", {}), model, ctx, yaml_certified)
        unsigned_parts = []
        for kind, items in (("dimensions", sm["dimensions"]), ("entities", sm["entities"])):
            for item in items:
                for p in apply(rubric.get(kind, {}), item, ctx, False):
                    problems.append(f"{kind[:-1]} {item['name']}: {p}")
                item_id = f"{kind[:-1]}:{name}.{item['name']}"
                if not (statuses.get(item_id) and statuses[item_id].counts_as_signed):
                    unsigned_parts.append(f"{item_id} ({status(item_id)})")
        model_results[name] = {
            "model": name,
            "certified": signed,
            "ledger_status": status(f"model:{name}"),
            "unsigned_parts": unsigned_parts,
            "yaml_certified": yaml_certified,
            "ledger_note": ledger_note(yaml_certified, signed),
            "drafted_by": meta_of(model).get("drafted_by"),
            "dimensions": len(sm["dimensions"]),
            "entities": len(sm["entities"]),
            "passes_rubric": not problems,
            "problems": problems,
        }

    # ---- metrics ----
    metric_results = []
    for metric_id, metric in sorted(manifest.get("metrics", {}).items(), key=lambda kv: kv[1]["name"]):
        item_id = f"metric:{metric['name']}"
        yaml_certified = get_field(metric, "meta.certified") is True
        signed = bool(statuses.get(item_id) and statuses[item_id].counts_as_signed)
        problems = apply(rubric.get("metrics", {}), metric, ctx, yaml_certified)
        depends_on = sorted(models_behind(metric_id, manifest, entity_to_sm))
        blocking = [m for m in depends_on
                    if not (model_results.get(m, {}).get("certified") and model_results[m]["passes_rubric"])]
        metric_results.append({
            "metric": metric["name"],
            "certified": signed,
            "ledger_status": status(item_id),
            "yaml_certified": yaml_certified,
            "ledger_note": ledger_note(yaml_certified, signed),
            "drafted_by": get_field(metric, "meta.drafted_by"),
            "depends_on_models": depends_on,
            "passes_rubric": not problems,
            "problems": problems,
            "usable_by_ai": signed and not problems and not blocking,
            "waiting_on_models": blocking,
        })

    if args.certified_only:
        for r in metric_results:
            if r["usable_by_ai"]:
                print(r["metric"])
        return

    REPORT.write_text(json.dumps({
        "checked_at": dt.datetime.now().isoformat(timespec="seconds"),
        "signatures_from": PROJECT.rel(PROJECT.ledger),
        "models": list(model_results.values()),
        "metrics": metric_results,
    }, indent=2), encoding="utf-8")

    def verdict(r):
        return "PASS" if r["passes_rubric"] else "FAIL"

    print("MODELS (each model's dimensions and entities are checked with it)")
    for r in model_results.values():
        cert = "signed" if r["certified"] else f"not signed: {r['ledger_status']}"
        print(f"[{verdict(r)}] {r['model']}  ({cert}; {r['dimensions']} dimensions, {r['entities']} entities)")
        for p in r["problems"]:
            print(f"        - {p}")
        if r["ledger_status"] != UNSIGNED and r["unsigned_parts"]:
            shown = r["unsigned_parts"][:5]
            more = f" and {len(r['unsigned_parts']) - 5} more" if len(r["unsigned_parts"]) > 5 else ""
            print(f"        - parts not signed: {', '.join(shown)}{more}")
        if r["ledger_note"]:
            print(f"        - {r['ledger_note']}")

    print("\nMETRICS")
    for r in metric_results:
        cert = "signed" if r["certified"] else f"not signed: {r['ledger_status']}"
        print(f"[{verdict(r)}] {r['metric']}  ({cert}, drafted by {r['drafted_by']})")
        for p in r["problems"]:
            print(f"        - {p}")
        if r["certified"] and r["waiting_on_models"]:
            print(f"        - not usable by the AI until these models are signed: {', '.join(r['waiting_on_models'])}")
        if r["ledger_note"]:
            print(f"        - {r['ledger_note']}")

    everything = list(model_results.values()) + metric_results
    passed = sum(r["passes_rubric"] for r in everything)
    usable = sum(r["usable_by_ai"] for r in metric_results)
    print(f"\n{passed}/{len(everything)} models and metrics pass the rubric; "
          f"{usable} of {len(metric_results)} metrics are usable by the AI.")
    if any(r["ledger_note"] for r in everything):
        print("Signatures come from the ledger. To bring in the existing YAML signatures once, run:\n"
              "    python scripts/sign.py import-yaml --signer <you>")
    print(f"Report written to {REPORT.relative_to(PROJECT_ROOT)}")
    sys.exit(0 if passed == len(everything) else 1)


if __name__ == "__main__":
    main()
