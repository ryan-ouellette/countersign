"""Rules and their results: passed, failed or not checked (R-072, ready for R-071's three rule kinds).

The one place the rubric, the sign-off checks and, later, the Service governance rules get a result from.
Nothing here knows about dbt: each platform says what access it has (dbt_state.dbt_access for the dbt
project; a Service adapter later adds its own), and a rule only runs when everything it needs is there.

    Access        what a rule needs: project files, the dbt manifest, dbt build results; the rest reserved
    Kind          automatic (built), AI-assisted judgment and attestation (reserved: always not checked)
    Result        passed, failed or not checked, with the reasons. It is not true or false: compare .status
                  or use .passed, so "if result:" can never quietly count something as passed
    run(rule, access, subject)   missing access -> not checked, naming the access and what to do
    combine(results)             failed beats not checked beats passed; every reason is kept; combining
                                 nothing is not checked, so nothing passes on nothing

"Not checked" never counts as passed: not for signing, not for AI use, not in the pipeline (decision N7).
Rule results are never written to the ledger; only decisions people make are (decision N11).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Callable, Iterable

PASSED = "passed"
FAILED = "failed"
NOT_CHECKED = "not checked"
STATUSES = (PASSED, FAILED, NOT_CHECKED)


class Access(Enum):
    PROJECT_FILES = "project files"                      # YAML, SQL, seeds
    MANIFEST = "dbt manifest"                            # dbt parse
    BUILD_RESULTS = "dbt build results"                  # dbt build, newer than the files
    WAREHOUSE_METADATA = "warehouse metadata"            # later: read-only comments, never rows
    CATALOG_READ = "catalog (read)"                      # later
    SERVICE_ADMIN_SCAN = "Power BI admin scan (read)"    # R-073: a complete Service scan (service_scan.py)
    SERVICE_SCAN_USERS = "Service scan: users"           # who has access, role members (restricted)
    SERVICE_SCAN_SCHEMA = "Service scan: model schema"   # tables, columns, measures, roles
    SERVICE_SCAN_EXPRESSIONS = "Service scan: DAX and Power Query"
    SERVICE_SCAN_LINEAGE = "Service scan: lineage"
    SERVICE_SCAN_DATASOURCES = "Service scan: data sources"
    MODEL_FILES = "Power BI model files"                 # C5: a PBIP model read from disk (pbip_model.py)
    DEEP_MODEL_READ = "deep model checks (opt-in)"       # later, R-074
    PERSON = "a person's attestation"                    # later, R-087


# What to do when an access is missing and nobody gave a more specific reason.
WHAT_TO_DO = {
    Access.PROJECT_FILES: "needs the project files",
    Access.MANIFEST: "needs the dbt manifest: run dbt parse inside fec_semantic",
    Access.BUILD_RESULTS: "needs dbt build results: run dbt build inside fec_semantic",
}
# The Service scan's accesses come from service_scan.service_access(), which always says why one is missing;
# any other report (the dbt project's, for example) doesn't have them.
for _access in (Access.SERVICE_ADMIN_SCAN, Access.SERVICE_SCAN_USERS, Access.SERVICE_SCAN_SCHEMA,
                Access.SERVICE_SCAN_EXPRESSIONS, Access.SERVICE_SCAN_LINEAGE, Access.SERVICE_SCAN_DATASOURCES):
    WHAT_TO_DO[_access] = f"needs {_access.value}: run python scripts/scan_service.py"
WHAT_TO_DO[Access.MODEL_FILES] = "needs Power BI model files: set adapters.model_source and model_source.folders"
NOT_BUILT_YET = frozenset({Access.WAREHOUSE_METADATA, Access.CATALOG_READ, Access.DEEP_MODEL_READ, Access.PERSON})


class Kind(Enum):
    AUTOMATIC = "automatic"
    AI_ASSISTED = "AI-assisted judgment"
    ATTESTATION = "attestation"


@dataclass(frozen=True)
class Result:
    status: str
    problems: tuple[str, ...] = ()        # why it failed
    not_checked: tuple[str, ...] = ()     # why something wasn't checked, and what to do

    def __post_init__(self):
        if self.status not in STATUSES:
            raise ValueError(f"unknown rule status {self.status!r}")
        if self.status == PASSED and (self.problems or self.not_checked):
            raise ValueError("a passed result can't carry problems or things not checked")
        if self.status == FAILED and not self.problems:
            raise ValueError("a failed result needs at least one problem")
        if self.status == NOT_CHECKED and (self.problems or not self.not_checked):
            raise ValueError("a not checked result needs a reason and no problems")

    def __bool__(self):
        raise TypeError("A rule result is not true or false: compare .status, or use .passed")

    @property
    def passed(self) -> bool:
        return self.status == PASSED

    @property
    def reasons(self) -> list[str]:
        """Everything that keeps it from passing: problems first, then what wasn't checked."""
        return list(self.problems) + [f"not checked: {r}" for r in self.not_checked]


def passed() -> Result:
    return Result(PASSED)


def failed(*problems: str) -> Result:
    return Result(FAILED, tuple(problems))


def not_checked(*reasons: str) -> Result:
    return Result(NOT_CHECKED, (), tuple(reasons))


def from_problems(problems: Iterable[str]) -> Result:
    """The result of a check that ran: failed with these problems, or passed when there are none."""
    problems = tuple(problems)
    return failed(*problems) if problems else passed()


def combine(results: Iterable[Result]) -> Result:
    results = list(results)
    if not results:
        return not_checked("nothing was checked")
    problems = tuple(p for r in results for p in r.problems)
    skipped = tuple(dict.fromkeys(n for r in results for n in r.not_checked))   # once each, in order
    if problems:
        return Result(FAILED, problems, skipped)
    if skipped:
        return not_checked(*skipped)
    return passed()


def with_prefix(prefix: str, result: Result) -> Result:
    """The same result with each problem prefixed (for example by the part of a model it is about). Reasons
    not checked stay as they are, so the same reason from several parts shows once when combined."""
    if result.status != FAILED:
        return result
    return Result(FAILED, tuple(f"{prefix}{p}" for p in result.problems), result.not_checked)


def counts(results: Iterable[Result]) -> dict[str, int]:
    found = {s: 0 for s in STATUSES}
    for r in results:
        found[r.status] += 1
    return found


# ---------------------------------------------------------------- access

@dataclass(frozen=True)
class AccessReport:
    """What this run can read. An access is either available, or missing with the reason and what to do."""
    available: frozenset[Access]
    missing: dict[Access, str] = field(default_factory=dict)     # access -> why, and what to do
    notes: dict[Access, str] = field(default_factory=dict)       # e.g. when the build ran

    def has(self, access: Access) -> bool:
        return access in self.available

    def why_missing(self, access: Access) -> str:
        if access in self.missing:
            return self.missing[access]
        if access in NOT_BUILT_YET:
            return f"needs {access.value}, which Countersign can't read yet"
        return WHAT_TO_DO.get(access, f"needs {access.value}")

    def lacking(self, needs: Iterable[Access]) -> list[str]:
        wanted = set(needs)
        return [self.why_missing(a) for a in Access if a in wanted and not self.has(a)]

    def describe(self, shown: Iterable[Access] = (Access.PROJECT_FILES, Access.MANIFEST, Access.BUILD_RESULTS)) -> str:
        """One line for the console: 'project files yes; dbt manifest yes; dbt build results no (...)'."""
        parts = []
        for a in shown:
            if self.has(a):
                note = f" ({self.notes[a]})" if a in self.notes else ""
                parts.append(f"{a.value} yes{note}")
            else:
                parts.append(f"{a.value} no ({self.why_missing(a)})")
        return "; ".join(parts)

    def as_dict(self) -> dict[str, str]:
        return {a.value: ("available" if self.has(a) else self.why_missing(a))
                for a in (Access.PROJECT_FILES, Access.MANIFEST, Access.BUILD_RESULTS)}


def project_files_only() -> AccessReport:
    return AccessReport(frozenset({Access.PROJECT_FILES}))


# ---------------------------------------------------------------- rules

@dataclass(frozen=True)
class Rule:
    id: str                                  # e.g. "rubric.metrics.description", "signoff.tests"
    needs: frozenset[Access]
    check: Callable[..., Result | list[str]] | None = None   # gets the subject; returns problems or a Result
    kind: Kind = Kind.AUTOMATIC
    description: str = ""


def run(rule: Rule, access: AccessReport, subject=None) -> Result:
    if rule.kind is Kind.AI_ASSISTED:
        return not_checked(f"{rule.id}: AI-assisted rules aren't built yet; when they are, they only raise "
                           f"findings for a person and never pass anything by themselves")
    if rule.kind is Kind.ATTESTATION:
        return not_checked(f"{rule.id}: needs a person's attestation, which isn't built yet")
    lacking = access.lacking(rule.needs)
    if lacking:
        return not_checked(*lacking)
    if rule.check is None:
        return not_checked(f"{rule.id}: has no check")
    try:
        outcome = rule.check(subject)
    except Exception as e:  # noqa: BLE001 - a broken check must never pass
        return failed(f"{rule.id} could not run: {e.__class__.__name__}: {e}")
    if isinstance(outcome, Result):
        return outcome
    return from_problems(outcome)
