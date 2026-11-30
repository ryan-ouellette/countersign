"""What the last dbt build says: the manifest, test results, and whether they are current."""

from __future__ import annotations

import datetime as dt
import json
from dataclasses import dataclass

from . import runtime
from .items import Item
from .project import DEFAULT_ROOT, Project

# Set to true in the metadata of stand-in build results, which tests/support.py writes into temporary test
# projects in CI only (no data there, so no dbt build). load_state refuses them everywhere else, so
# signing, the rubric and the review app can never use results no build produced.
STAND_IN_LABEL = "countersign_stand_in"


@dataclass
class DbtState:
    manifest: dict
    run_results: dict
    built_at: dt.datetime            # when the run results were written (UTC)
    project_name: str

    @property
    def results_by_id(self) -> dict[str, str]:
        return {r["unique_id"]: r["status"] for r in self.run_results.get("results", [])}


class DbtStateError(RuntimeError):
    pass


def _parse_time(value: str) -> dt.datetime:
    parsed = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=dt.timezone.utc)


def load_state(project: Project) -> DbtState:
    if not project.manifest.exists() or not project.run_results.exists():
        raise DbtStateError("No dbt build results found. Run `dbt build` inside fec_semantic first.")
    manifest = json.loads(project.manifest.read_text(encoding="utf-8"))
    run_results = json.loads(project.run_results.read_text(encoding="utf-8"))
    if (run_results.get("metadata") or {}).get(STAND_IN_LABEL):
        if not runtime.stand_ins_allowed():
            raise DbtStateError("These dbt build results are stand-ins made for CI tests, not a real build. "
                                "They can't be used for signing, the rubric or the review app. "
                                "Run `dbt build` inside fec_semantic.")
        if project.root.resolve() == DEFAULT_ROOT.resolve():
            raise DbtStateError("Stand-in build results are only allowed in a temporary test project, "
                                "never in the repository's own fec_semantic/target.")
    built_at = min(_parse_time(run_results["metadata"]["generated_at"]),
                   _parse_time(manifest["metadata"]["generated_at"]))
    return DbtState(manifest, run_results, built_at, manifest["metadata"].get("project_name", "fec_semantic"))


def stale_files(item: Item, state: DbtState, project: Project) -> list[str]:
    """Source files changed after the last dbt build: its tests did not run on what is there now."""
    stale = []
    for path in item.source_files:
        if path.exists():
            changed = dt.datetime.fromtimestamp(path.stat().st_mtime, tz=dt.timezone.utc)
            if changed > state.built_at:
                stale.append(project.rel(path))
    return stale


def _node_id(state: DbtState, kind: str, name: str) -> str | None:
    for uid, node in state.manifest["nodes"].items():
        if node["resource_type"] == kind and node["name"] == name:
            return uid
    return None


def tests_for(item: Item, state: DbtState) -> tuple[list[tuple[str, str]], list[str]]:
    """(test name, unique id) pairs that must pass for this item, plus problems finding them.

    model      every test on the model or its columns, and singular tests that select from it
    dimension  tests on its column; entity: the same
    metric     the tests listed in its meta.tests
    review     every test on the filing_reviews seed
    """
    tests = [(uid, n) for uid, n in state.manifest["nodes"].items() if n["resource_type"] == "test"]
    if item.kind == "metric":
        wanted = (item.definition.get("config") or {}).get("meta", {}).get("tests") or []
        by_name = {n["name"]: uid for uid, n in tests}
        found = [(t, by_name[t]) for t in wanted if t in by_name]
        missing = [t for t in wanted if t not in by_name]
        return found, [f"listed test {t!r} does not exist in the dbt project" for t in missing]

    if item.kind == "review":
        parent = _node_id(state, "seed", "filing_reviews")
    else:
        parent = _node_id(state, "model", item.model)
    if parent is None:
        return [], [f"{item.model or 'filing_reviews'} is not in the dbt manifest; run dbt build"]

    if item.kind in ("model", "review"):
        found = [(n["name"], uid) for uid, n in tests if parent in n["depends_on"]["nodes"]]
    else:
        found = [(n["name"], uid) for uid, n in tests
                 if n.get("attached_node") == parent and n.get("column_name") == item.column]
    return sorted(found), []


def test_check(item: Item, state: DbtState) -> tuple[list[str], list[str], list[str]]:
    """(tests that passed, tests that warned, problems) from the last build.

    A test only reports "warn" when the project configured it with severity: warn, so a warning
    does not block a sign-off; it is recorded in the ledger entry so the signer has seen it.
    Anything else (fail, error, skipped, not run) blocks.
    """
    found, problems = tests_for(item, state)
    results = state.results_by_id
    passed, warned = [], []
    for name, uid in found:
        status = results.get(uid)
        if status == "pass":
            passed.append(name)
        elif status == "warn":
            warned.append(name)
        elif status is None:
            problems.append(f"test {name} did not run in the last dbt build")
        else:
            problems.append(f"test {name} did not pass in the last dbt build ({status})")
    return passed, warned, problems
