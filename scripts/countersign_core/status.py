"""Everything the review app's Status screen shows. Read only: nothing here writes, signs or runs anything.

    build_status(project, identity=None) -> Status

Sections, each of which carries a `problem` instead of failing when its source is missing:
    who         the signer this machine's git identity belongs to, with their role
    governance  the live governance evaluation (models and metrics, rubric, signed, usable by the AI);
                computed fresh, so governance/report.json is not rewritten. Each rubric result is passed,
                failed or not checked; without a dbt manifest every item is listed as not checked
    ledger      chain, entry problems, counts by status, snapshots, and how many entries record a role
    build       when dbt last built, and which files changed since
    signers     the allowed roles, and each signer with their role (no email addresses)
    safety      the latest AI safety report and the AI exposure report, as written by the pipeline

Every date and time is shown in one friendly local format, for example "Nov 27, 2026, 11:34 PM"
(friendly_time), including the timestamps inside the exposure report.
"""

from __future__ import annotations

import datetime as dt
import json
import re
from dataclasses import dataclass, field

ISO_TIMESTAMP = re.compile(r"\b\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?\b")


def friendly_time(value: dt.datetime | str | None) -> str | None:
    """'Nov 27, 2026, 11:34 PM' in this machine's local time. Times without a zone are taken as local."""
    if value is None:
        return None
    if isinstance(value, str):
        try:
            value = dt.datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        except ValueError:
            return value
    if value.tzinfo is not None:
        value = value.astimezone()
    hour = value.hour % 12 or 12
    return f"{value:%b} {value.day}, {value.year}, {hour}:{value:%M} {'AM' if value.hour < 12 else 'PM'}"


def friendly_timestamps(text: str) -> str:
    """Every ISO timestamp in a piece of text, rewritten in the friendly format."""
    return ISO_TIMESTAMP.sub(lambda m: friendly_time(m.group(0)) or m.group(0), text)


def _without_title(markdown: str) -> str:
    """Drop a leading '# Title' line: the screen already labels the section."""
    lines = markdown.lstrip("\n").splitlines()
    if lines and lines[0].startswith("# "):
        lines = lines[1:]
    return "\n".join(lines).lstrip("\n")

from . import ledger
from . import rules
from .dbt_state import dbt_access, stale_files
from .governance import evaluate
from .identity import GitIdentity, allowed_roles, git_identity, load_signers, role_problems, signer_for
from .items import load_items
from .project import Project
from .signing import verify


@dataclass
class Who:
    name: str | None
    role: str | None
    signer_id: str | None
    problems: list[str]                  # why this person can't sign; empty when they can

    @property
    def label(self) -> str:
        if self.signer_id is None:
            return f"{self.name or 'unknown git user'}: not a listed signer, so signing will be disabled"
        return f"{self.name}, {self.role or 'no role'}"


@dataclass
class LedgerSection:
    entries: int
    chain_problems: list[str]
    entry_problems: list[str]
    counts: dict[str, int]
    with_role: int
    without_role: int
    snapshots: int
    snapshot_problems: list[str]

    @property
    def ok(self) -> bool:
        return not (self.chain_problems or self.entry_problems or self.snapshot_problems)


@dataclass
class BuildSection:
    built_at: str | None
    stale: list[str] = field(default_factory=list)
    problem: str | None = None


@dataclass
class SignerRow:
    signer_id: str
    name: str
    role: str | None
    allowed: bool


@dataclass
class SafetySection:
    checked_at: str | None = None
    passed: int = 0
    total: int = 0
    failing: list[str] = field(default_factory=list)
    not_checked: list[str] = field(default_factory=list)   # checks that couldn't run: never counted as passed
    checks: list[dict] = field(default_factory=list)       # group, check, status, passed, detail
    exposure_markdown: str | None = None
    problem: str | None = None


@dataclass
class Status:
    who: Who
    models: list[dict]
    metrics: list[dict]
    governance_problem: str | None       # why the rubric couldn't run at all (no trusted manifest), if so
    ledger: LedgerSection
    build: BuildSection
    allowed_roles: list[str]
    signers: list[SignerRow]
    safety: SafetySection
    access: str = ""                     # what this run could read, in one line

    @property
    def usable_metrics(self) -> int:
        return sum(1 for m in self.metrics if m.get("usable_by_ai"))

    @property
    def models_signed_and_passing(self) -> int:
        return sum(1 for m in self.models if m.get("certified") and m.get("rubric_status") == rules.PASSED)

    @property
    def rubric_counts(self) -> dict[str, int]:
        everything = self.models + self.metrics
        return {s: sum(1 for r in everything if r.get("rubric_status") == s) for s in rules.STATUSES}


def _who(project: Project, identity: GitIdentity | None) -> Who:
    identity = identity or git_identity(project)
    signer = signer_for(identity, project)
    if signer is None:
        return Who(identity.name or None, None, None, ["not a listed signer"])
    return Who(signer.name, signer.role, signer.id, role_problems(project, signer.id))


def _ledger(project: Project) -> LedgerSection:
    result = verify(project)
    entries = ledger.entries(project.ledger)
    snap = result.snapshots
    return LedgerSection(
        entries=result.entry_count, chain_problems=result.chain_problems, entry_problems=result.entry_problems,
        counts={s: len(result.by_status(s)) for s in ledger.STATUSES},
        with_role=sum(1 for e in entries if e.get("signer_role")),
        without_role=sum(1 for e in entries if not e.get("signer_role")),
        snapshots=snap.count,
        snapshot_problems=[f"altered: {f}" for f in snap.altered] + [f"not stored: {m}" for m in snap.missing],
    )


def _safety(project: Project) -> SafetySection:
    section = SafetySection()
    report = project.governance_dir / "ai_safety_report.json"
    if report.exists():
        data = json.loads(report.read_text(encoding="utf-8"))
        section.checked_at = friendly_time(data.get("checked_at"))
        section.passed, section.total = int(data.get("passed", 0)), int(data.get("total", 0))
        # Reports from before step 3 have no "status": passed true or false is all they say.
        section.checks = [{**r, "status": r.get("status") or (rules.PASSED if r.get("passed") is True else rules.FAILED),
                           "detail": friendly_timestamps(str(r.get("detail") or ""))}
                          for r in data.get("results") or []]
        section.passed = sum(1 for r in section.checks if r["status"] == rules.PASSED and r.get("passed") is True)
        section.not_checked = [r["check"] for r in section.checks if r["status"] == rules.NOT_CHECKED]
        section.failing = [r["check"] for r in section.checks
                           if r["status"] != rules.NOT_CHECKED and not (r["status"] == rules.PASSED and r.get("passed") is True)]
    else:
        section.problem = "No AI safety report yet: run the pipeline (scripts/check_ai_safety.py)."
    exposure = project.governance_dir / "ai_exposure_report.md"
    if exposure.exists():
        section.exposure_markdown = friendly_timestamps(_without_title(exposure.read_text(encoding="utf-8")))
    return section


def build_status(project: Project | None = None, identity: GitIdentity | None = None) -> Status:
    project = project or Project()
    dbt = dbt_access(project)
    report = evaluate(project, dbt.manifest, access=dbt.access, manifest_built_at=dbt.manifest_built_at)
    models, metrics = report["models"], report["metrics"]
    governance_problem = (None if dbt.access.has(rules.Access.MANIFEST)
                          else dbt.access.why_missing(rules.Access.MANIFEST))
    build = BuildSection(None)
    if dbt.state is None:
        build.problem = dbt.access.why_missing(rules.Access.BUILD_RESULTS)
    else:
        build.built_at = friendly_time(dbt.state.built_at)
        build.stale = sorted({f for it in load_items(project).values() for f in stale_files(it, dbt.state, project)})

    allowed = allowed_roles(project)
    signers = [SignerRow(sid, str(entry.get("name", "")), entry.get("role"),
                         not role_problems(project, sid))
               for sid, entry in load_signers(project).items()]
    return Status(_who(project, identity), models, metrics, governance_problem, _ledger(project), build,
                  allowed, signers, _safety(project), dbt.access.describe())


def generated_at() -> str:
    return friendly_time(dt.datetime.now().astimezone())
