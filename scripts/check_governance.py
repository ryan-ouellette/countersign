"""Check the semantic layer against governance/rubric.yml: models, their dimensions and entities, and metrics.

Reads fec_semantic/target/manifest.json, so run `dbt parse` (or `dbt build`) first. Without a manifest it
still runs: every model and metric is reported as NOT CHECKED, with what to do, and the exit code is 1.

What counts as governed: every dbt model with a semantic model (the layer people and AI query),
every dimension and entity on those models, and every metric.

Each result is PASS, FAIL or NOT CHECKED. Not checked means a rule couldn't run: no dbt manifest, stand-in
build results on a person's machine (the whole target folder is then untrusted), or files changed since
the manifest was made. It never counts as passing, so it never makes a metric usable by the AI.

Signed comes only from the sign-off ledger (governance/signoffs.jsonl, written by scripts/sign.py). A
model counts as signed only when it and every one of its dimensions and entities are signed and unedited
since, and, for a model that depends on filing_reviews, every filing review too (the report names any
review that isn't). Old in-file signature fields (certified, reviewed_by...) are reported if they
reappear; they never count.

A metric is usable by the AI only when the metric is signed; every model it depends on is signed
(including models it reaches through joins, such as dim_committees for a filter on
committee__committee_category); every dimension and entity its filters use is signed; every metric it
is built from is signed; and all of them passed the rubric. The logic lives in
scripts/countersign_core/governance.py; this script prints it.

Usage (from the project root):
    python scripts/check_governance.py                  # full report; exit code 1 unless everything passed
    python scripts/check_governance.py --certified-only # list metrics the AI may use
"""

from __future__ import annotations

import argparse
import json
import sys

from countersign_core import rules
from countersign_core.dbt_state import dbt_access
from countersign_core.governance import evaluate
from countersign_core.ledger import UNSIGNED
from countersign_core.project import Project
from countersign_core.quiet_write import write_json_if_changed

VERDICT = {rules.PASSED: "PASS", rules.FAILED: "FAIL", rules.NOT_CHECKED: "NOT CHECKED"}


def run(project: Project, certified_only: bool = False) -> int:
    report_path = project.governance_dir / "report.json"
    dbt = dbt_access(project)
    report = evaluate(project, dbt.manifest, access=dbt.access, manifest_built_at=dbt.manifest_built_at)
    model_results, metric_results = report["models"], report["metrics"]

    if certified_only:
        for r in metric_results:
            if r["usable_by_ai"] is True and r["rubric_status"] == rules.PASSED:
                print(r["metric"])
        return 0

    write_json_if_changed(report_path, report, ignore_keys=("checked_at",))   # unchanged content: file left alone
    print(f"Checks this machine can run: {dbt.access.describe()}\n")

    def details(r):
        for p in r["problems"]:
            print(f"        - {p}")
        for n in r["not_checked"]:
            print(f"        - not checked: {n}")

    print("MODELS (each model's dimensions and entities are checked with it)")
    for r in model_results:
        cert = "signed" if r["certified"] else f"not signed: {r['ledger_status']}"
        print(f"[{VERDICT[r['rubric_status']]}] {r['model']}  ({cert}; {r['dimensions']} dimensions, {r['entities']} entities)")
        details(r)
        if r["ledger_status"] != UNSIGNED and r["unsigned_parts"]:
            shown = r["unsigned_parts"][:5]
            more = f" and {len(r['unsigned_parts']) - 5} more" if len(r["unsigned_parts"]) > 5 else ""
            print(f"        - parts not signed: {', '.join(shown)}{more}")

    print("\nMETRICS")
    for r in metric_results:
        cert = "signed" if r["certified"] else f"not signed: {r['ledger_status']}"
        print(f"[{VERDICT[r['rubric_status']]}] {r['metric']}  ({cert}, drafted by {r['drafted_by']})")
        details(r)
        if r["certified"] and r["waiting_on_models"]:
            print(f"        - not usable by the AI until these models are signed: {', '.join(r['waiting_on_models'])}")
        if r["certified"] and r["waiting_on_items"]:
            print(f"        - not usable by the AI until these are signed: {', '.join(r['waiting_on_items'])}")

    everything = model_results + metric_results
    counts = report["rubric_counts"]
    usable = sum(1 for r in metric_results if r["usable_by_ai"] is True)
    print(f"\n{counts[rules.PASSED]}/{len(everything)} models and metrics pass the rubric "
          f"({counts[rules.FAILED]} failed, {counts[rules.NOT_CHECKED]} not checked); "
          f"{usable} of {len(metric_results)} metrics are usable by the AI.")
    if counts[rules.NOT_CHECKED]:
        print("Not checked never counts as passing. Fix what each line above says, then run this again.")
    if report["old_signature_fields"]:
        print("Old signature fields found. They don't count (the ledger is the only signature); remove them:")
        for f in report["old_signature_fields"]:
            print(f"    - {f}")
    print(f"Report written to {project.rel(report_path)}")
    return 0 if everything and counts[rules.PASSED] == len(everything) else 1


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--certified-only", action="store_true", help="List metrics the AI may use")
    args = parser.parse_args()
    sys.exit(run(Project(), args.certified_only))


if __name__ == "__main__":
    main()
