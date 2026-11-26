"""Check the semantic layer against governance/rubric.yml: models, their dimensions and entities, and metrics.

Reads fec_semantic/target/manifest.json, so run `dbt parse` (or `dbt build`) first.

What counts as governed: every dbt model with a semantic model (the layer people and AI query),
every dimension and entity on those models, and every metric.

Signed comes from the sign-off ledger (governance/signoffs.jsonl, written by scripts/sign.py), not from
the certified fields in the YAML. A model counts as signed only when it and every one of its dimensions
and entities are signed and unedited since. Where the YAML's certified field and the ledger disagree,
the ledger wins and the report says so.

A metric is usable by the AI only when the metric is signed; every model it depends on is signed
(including models it reaches through joins, such as dim_committees for a filter on
committee__committee_category); every dimension and entity its filters use is signed; every metric it
is built from is signed; and all of them pass the rubric. The logic lives in
scripts/countersign_core/governance.py; this script prints it.

Usage (from the project root):
    python scripts/check_governance.py                  # full report; exit code 1 if anything fails
    python scripts/check_governance.py --certified-only # list metrics the AI may use
"""

from __future__ import annotations

import argparse
import json
import sys

from countersign_core.governance import evaluate
from countersign_core.ledger import UNSIGNED
from countersign_core.project import Project

PROJECT = Project()
PROJECT_ROOT = PROJECT.root
MANIFEST = PROJECT.manifest
REPORT = PROJECT.governance_dir / "report.json"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--certified-only", action="store_true", help="List metrics the AI may use")
    args = parser.parse_args()

    if not MANIFEST.exists():
        sys.exit("No manifest found. Run `dbt parse` inside fec_semantic first.")
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    report = evaluate(PROJECT, manifest)
    model_results, metric_results = report["models"], report["metrics"]

    if args.certified_only:
        for r in metric_results:
            if r["usable_by_ai"]:
                print(r["metric"])
        return

    REPORT.write_text(json.dumps(report, indent=2), encoding="utf-8")

    def verdict(r):
        return "PASS" if r["passes_rubric"] else "FAIL"

    print("MODELS (each model's dimensions and entities are checked with it)")
    for r in model_results:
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
        if r["certified"] and r["waiting_on_items"]:
            print(f"        - not usable by the AI until these are signed: {', '.join(r['waiting_on_items'])}")
        if r["ledger_note"]:
            print(f"        - {r['ledger_note']}")

    everything = model_results + metric_results
    passed = sum(r["passes_rubric"] for r in everything)
    usable = sum(r["usable_by_ai"] for r in metric_results)
    print(f"\n{passed}/{len(everything)} models and metrics pass the rubric; "
          f"{usable} of {len(metric_results)} metrics are usable by the AI.")
    if any(r["yaml_certified"] and r["ledger_status"] == UNSIGNED for r in everything):
        print("Signatures come from the ledger. To bring in the existing YAML signatures once, run:\n"
              "    python scripts/sign.py import-yaml --signer <you>")
    print(f"Report written to {REPORT.relative_to(PROJECT_ROOT)}")
    sys.exit(0 if passed == len(everything) else 1)


if __name__ == "__main__":
    main()
