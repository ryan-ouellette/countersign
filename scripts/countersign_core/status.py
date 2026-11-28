"""Everything the review app's Status screen shows. Read only: nothing here writes, signs or runs anything.

    build_status(project, identity=None) -> Status

Sections, each of which carries a `problem` instead of failing when its source is missing:
    who         the signer this machine's git identity belongs to, with their role
    governance  the live governance evaluation (models and metrics, rubric, signed, usable by the AI);
                computed fresh, so governance/report.json is not rewritten
    ledger      chain, entry problems, counts by status, snapshots, and how many entries record a role
    build       when dbt last built, and which files changed since
    signers     the allowed roles, and each signer with their role (no email addresses)
    safety      the latest AI safety report and the AI exposure report, as written by the pipeline
"""

from __future__ import annotations

import datetime as dt
import json
from dataclasses import dataclass, field

from . import ledger
from .dbt_state import DbtStateError, load_state, stale_files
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
    checks: list[dict] = field(default_factory=list)       # group, check, passed, detail
    exposure_markdown: str | None = None
    problem: str | None = None


@dataclass
class Status:
    who: Who
    models: list[dict]
    metrics: list[dict]
    governance_problem: str | None
    ledger: LedgerSection
    build: BuildSection
    allowed_roles: list[str]
    signers: list[SignerRow]
    safety: SafetySection

    @property
    def usable_metrics(self) -> int:
        return sum(1 for m in self.metrics if m.get("usable_by_ai"))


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
        section.checked_at = data.get("checked_at")
        section.passed, section.total = int(data.get("passed", 0)), int(data.get("total", 0))
        section.checks = data.get("results") or []
        section.failing = [r["check"] for r in section.checks if not r.get("passed")]
    else:
        section.problem = "No AI safety report yet: run the pipeline (scripts/check_ai_safety.py)."
    exposure = project.governance_dir / "ai_exposure_report.md"
    if exposure.exists():
        section.exposure_markdown = exposure.read_text(encoding="utf-8")
    return section


def build_status(project: Project | None = None, identity: GitIdentity | None = None) -> Status:
    project = project or Project()
    models, metrics, governance_problem = [], [], None
    build = BuildSection(None)
    try:
        state = load_state(project)
    except DbtStateError as e:
        governance_problem = build.problem = str(e)
    else:
        report = evaluate(project, state.manifest)
        models, metrics = report["models"], report["metrics"]
        built = state.built_at.astimezone().replace(microsecond=0)
        build.built_at = built.isoformat(sep=" ")
        build.stale = sorted({f for it in load_items(project).values() for f in stale_files(it, state, project)})

    allowed = allowed_roles(project)
    signers = [SignerRow(sid, str(entry.get("name", "")), entry.get("role"),
                         not role_problems(project, sid))
               for sid, entry in load_signers(project).items()]
    return Status(_who(project, identity), models, metrics, governance_problem, _ledger(project), build,
                  allowed, signers, _safety(project))


def generated_at() -> str:
    return dt.datetime.now().astimezone().replace(microsecond=0).isoformat(sep=" ")
