"""What the last dbt build says: the manifest, test results, and whether they are current.

    dbt_access(project)   what this run can read (a rules.AccessReport), never raising: the manifest and the
                          build results, each available or missing with the reason and what to do
    load_state(project)   the build itself, or DbtStateError (for callers that need a real build)
    tests_result(...)     the sign-off test check as a rules.Result: passed, failed or not checked

"Current" is measured by file dates, not content: build results count for an item only when all its source
files are older than the build (the earlier of the manifest's and the run results' generated_at), and the
rubric counts only when they are older than the manifest. After a git pull or a branch switch, git gives
every file it changed the current time, so those items show "not checked" until dbt runs again.
"""

from __future__ import annotations

import datetime as dt
import json
from dataclasses import dataclass

from . import rules, runtime
from .items import Item
from .project import DEFAULT_ROOT, Project
from .rules import Access, AccessReport, Result

# Set to true in the metadata of stand-in build results, which tests/support.py writes into temporary test
# projects in CI only (no data there, so no dbt build). They are refused everywhere else, so signing, the
# rubric and the review app can never use results no build produced.
STAND_IN_LABEL = "countersign_stand_in"

# Environment variables alone are never enough to accept stand-ins: anyone can set CI or TF_BUILD on their
# own machine. The program must also be a test run: tests/support.py turns this on, and a safety check makes
# sure no script under scripts/ does. sign.py, check_governance.py, the review app and the MCP server never import the test
# helpers, so on a person's machine stand-ins always show as "not checked", whatever is set.
_test_run = False

STAND_IN_REFUSED = ("These dbt build results are stand-ins made for CI tests, not a real build. "
                    "They can't be used for signing, the rubric or the review app. Run `dbt build` inside fec_semantic.")
STAND_IN_IN_REPO = ("Stand-in build results are only allowed in a temporary test project, "
                    "never in the repository's own fec_semantic/target.")


def allow_stand_ins_in_tests(on: bool = True) -> None:
    """Mark this program as a test run. Only test code calls this (and check_ai_safety.py, to test it)."""
    global _test_run
    _test_run = on


def stand_ins_accepted() -> bool:
    return _test_run and runtime.stand_ins_allowed()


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


def _stand_in_refusal(project: Project, run_results: dict) -> str | None:
    """Why these build results can't be used here, or None for a real build (or stand-ins in a test run)."""
    if not (run_results.get("metadata") or {}).get(STAND_IN_LABEL):
        return None
    if not stand_ins_accepted():
        return STAND_IN_REFUSED
    if project.root.resolve() == DEFAULT_ROOT.resolve():
        return STAND_IN_IN_REPO
    return None


def _state(manifest: dict, run_results: dict) -> DbtState:
    built_at = min(_parse_time(run_results["metadata"]["generated_at"]),
                   _parse_time(manifest["metadata"]["generated_at"]))
    return DbtState(manifest, run_results, built_at, manifest["metadata"].get("project_name", "fec_semantic"))


def load_state(project: Project) -> DbtState:
    if not project.manifest.exists() or not project.run_results.exists():
        raise DbtStateError("No dbt build results found. Run `dbt build` inside fec_semantic first.")
    manifest = json.loads(project.manifest.read_text(encoding="utf-8"))
    run_results = json.loads(project.run_results.read_text(encoding="utf-8"))
    refusal = _stand_in_refusal(project, run_results)
    if refusal:
        raise DbtStateError(refusal)
    return _state(manifest, run_results)


@dataclass
class DbtAccess:
    access: AccessReport
    manifest: dict | None                    # only when it can be trusted
    manifest_built_at: dt.datetime | None
    state: DbtState | None                   # only for a real build (or stand-ins in a test run)


def _read_json(path) -> dict | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def dbt_access(project: Project) -> DbtAccess:
    """What this run can read from the dbt project. Never raises: anything missing becomes a reason.

    Stand-in build results (outside a test run, or in the repository itself) make the whole target folder
    untrusted: the build results and the manifest beside them are both not available.
    """
    available, missing = {Access.PROJECT_FILES}, {}
    manifest = _read_json(project.manifest) if project.manifest.exists() else None
    if not project.manifest.exists():
        missing[Access.MANIFEST] = "no dbt manifest: run dbt parse inside fec_semantic"
    elif manifest is None:
        missing[Access.MANIFEST] = "the dbt manifest can't be read: run dbt parse inside fec_semantic"

    built = None
    if manifest is not None:
        try:
            built = _parse_time(manifest["metadata"]["generated_at"])
        except (KeyError, TypeError, ValueError, AttributeError):
            missing[Access.MANIFEST] = "the dbt manifest has no build time: run dbt parse inside fec_semantic"
            manifest = None

    state = None
    if not project.run_results.exists():
        missing[Access.BUILD_RESULTS] = "no dbt build results: run dbt build inside fec_semantic"
    else:
        run_results = _read_json(project.run_results)
        refusal = _stand_in_refusal(project, run_results) if run_results is not None else None
        if run_results is None:
            missing[Access.BUILD_RESULTS] = "the dbt build results can't be read: run dbt build inside fec_semantic"
        elif refusal:
            missing[Access.BUILD_RESULTS] = refusal
            if manifest is not None or Access.MANIFEST not in missing:
                missing[Access.MANIFEST] = ("the dbt manifest sits next to stand-in build results, so it isn't "
                                            "trusted: run dbt build inside fec_semantic")
            manifest, built = None, None
        elif manifest is None:
            missing[Access.BUILD_RESULTS] = "dbt build results without a usable manifest: run dbt build inside fec_semantic"
        else:
            try:
                state = _state(manifest, run_results)
                available.add(Access.BUILD_RESULTS)
            except (KeyError, TypeError, ValueError, AttributeError):
                missing[Access.BUILD_RESULTS] = "the dbt build results have no build time: run dbt build inside fec_semantic"

    if manifest is not None:
        available.add(Access.MANIFEST)
    return DbtAccess(AccessReport(frozenset(available), missing), manifest, built, state)


def changed_since(item: Item, when: dt.datetime, project: Project) -> list[str]:
    """Source files whose modified time is after `when` (file dates, not content)."""
    stale = []
    for path in item.source_files:
        if path.exists():
            changed = dt.datetime.fromtimestamp(path.stat().st_mtime, tz=dt.timezone.utc)
            if changed > when:
                stale.append(project.rel(path))
    return stale


def stale_files(item: Item, state: DbtState, project: Project) -> list[str]:
    """Source files changed after the last dbt build: its tests did not run on what is there now."""
    return changed_since(item, state.built_at, project)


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
    found, problems, skipped = _tests_for(item, state)
    return found, problems + skipped


def _tests_for(item: Item, state: DbtState) -> tuple[list[tuple[str, str]], list[str], list[str]]:
    """tests_for, with problems (a listed test that doesn't exist) apart from things not checked (an item
    the manifest doesn't have yet)."""
    tests = [(uid, n) for uid, n in state.manifest["nodes"].items() if n["resource_type"] == "test"]
    if item.kind == "metric":
        wanted = (item.definition.get("config") or {}).get("meta", {}).get("tests") or []
        by_name = {n["name"]: uid for uid, n in tests}
        found = [(t, by_name[t]) for t in wanted if t in by_name]
        missing = [t for t in wanted if t not in by_name]
        return found, [f"listed test {t!r} does not exist in the dbt project" for t in missing], []

    if item.kind == "review":
        parent = _node_id(state, "seed", "filing_reviews")
    else:
        parent = _node_id(state, "model", item.model)
    if parent is None:
        return [], [], [f"{item.model or 'filing_reviews'} is not in the dbt manifest: run dbt build inside fec_semantic"]

    if item.kind in ("model", "review"):
        found = [(n["name"], uid) for uid, n in tests if parent in n["depends_on"]["nodes"]]
    else:
        found = [(n["name"], uid) for uid, n in tests
                 if n.get("attached_node") == parent and n.get("column_name") == item.column]
    return sorted(found), [], []


def test_check(item: Item, state: DbtState) -> tuple[list[str], list[str], list[str], list[str]]:
    """(tests that passed, tests that warned, problems, not checked) from the last build.

    A test only reports "warn" when the project configured it with severity: warn, so a warning
    does not block a sign-off; it is recorded in the ledger entry so the signer has seen it.
    fail and error are problems; a test that did not run or was skipped is not checked. Both block.
    """
    found, problems, skipped = _tests_for(item, state)
    results = state.results_by_id
    passed, warned = [], []
    for name, uid in found:
        status = results.get(uid)
        if status == "pass":
            passed.append(name)
        elif status == "warn":
            warned.append(name)
        elif status is None:
            skipped.append(f"test {name} did not run in the last dbt build: run dbt build inside fec_semantic")
        elif status == "skipped":
            skipped.append(f"test {name} was skipped in the last dbt build: run dbt build inside fec_semantic")
        else:
            problems.append(f"test {name} did not pass in the last dbt build ({status})")
    return passed, warned, problems, skipped


TESTS_RULE_ID = "signoff.tests"


def tests_result(item: Item, dbt: DbtAccess, project: Project) -> tuple[Result, list[str], list[str]]:
    """The sign-off test check: (result, tests passed, tests warned).

    Needs the manifest and real build results newer than the item's files. Files changed since the build
    make it not checked (the tests never ran on what is there now), never failed or passed.
    """
    found: dict[str, list[str]] = {"passed": [], "warned": []}

    def check(_):
        stale = stale_files(item, dbt.state, project)
        if stale:
            return rules.not_checked(f"changed since the last dbt build ({', '.join(stale)}): "
                                     f"run dbt build inside fec_semantic")
        passed, warned, problems, skipped = test_check(item, dbt.state)
        found["passed"], found["warned"] = passed, warned
        if problems:
            return rules.combine([rules.failed(*problems)] + ([rules.not_checked(*skipped)] if skipped else []))
        return rules.not_checked(*skipped) if skipped else rules.passed()

    rule = rules.Rule(TESTS_RULE_ID, frozenset({Access.MANIFEST, Access.BUILD_RESULTS}), check)
    return rules.run(rule, dbt.access), found["passed"], found["warned"]
