"""Everything the review app's Status screen shows. Read only: nothing here writes, signs or runs anything.

    build_status(project, identity=None) -> Status

Sections, each of which carries a `problem` instead of failing when its source is missing:
    who         the signer the identity source (identity.py) says is at the keyboard, with their role; a
                name that doesn't match a listed signer is never shown
    governance  the live governance evaluation (models and metrics, rubric, signed, usable by the AI);
                computed fresh, so governance/report.json is not rewritten. Each rubric result is passed,
                failed or not checked; without a dbt manifest every item is listed as not checked
    ledger      chain, entry problems, counts by status, snapshots, and how many entries record a role
    build       when dbt last built, and which files changed since
    signers     the identity source, the allowed roles (from organization.yml), Business Owner signing on or
                off, and each signer with their role (no email addresses)
    service_scan  the Power BI Service scan: adapter, latest saved run, complete or not, counts (from the saved
                file), and parts missing or partial. Counts only: never a person's name or address
    tenant_capture the newest saved tenant capture (C4b) of the configured adapter: when, complete or not, counts,
                people and groups (counted, never named), parts missing or partial
    service_rules the Service rules (C3, C4a) on the newest saved scan of the configured adapter and the rules on the
                newest tenant capture (C4b): one line of counts per rule, grouped (RLS, data sources, workspaces,
                reports, tenant settings, connections and gateways, capacities, pipelines and apps; reserved lines say
                "not built"), the tenant result (reserved rules left out, and it says how many), then failed and not
                checked findings and notes. Worked out on read, never stored; findings name workspaces, models, roles,
                reports, data sources, settings, connections, gateways, capacities, pipelines and apps, never a person
    model_checks  the checks on Power BI model files (C5): each configured model, one line of counts per check, then
                failed and not checked findings. Worked out from the model files each time the screen is read (nothing
                saved from here); findings name tables, columns and measures, never a description, expression or path
    lineage     where each Power BI table comes from (L1): the counts for the model files and, apart, for the scanned models,
                the R-051 line, and the path of the newest view (scan_lineage.py --view). Worked out from files on disk each
                time the screen is read; nothing is saved from here, and tables are counted, not named. One line for each
                warehouse with a reader (L2): when it was read, and how many of its tables are built outside dbt
    catalog     the governance catalog (C8a): adapter, the newest saved read of it (when, complete or not, too old
                or not), counts, people counted (never named), and what changed since the read before it; then the
                catalog checks (catalog_rules), worked out on read: one line per check and group, failed and not
                checked findings, the reserved check and the roll-up. Never a person, a description or an expression
    safety      the latest AI safety report and the AI exposure report, as written by the pipeline, and the
                AI providers allowed in organization.yml (adapters.ai_providers). That list covers the models
                Countersign calls itself, never agents that connect over MCP, and the screen says so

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

from . import ledger, lineage_outside, lineage_rules, lineage_store
from . import rules
from . import scan_changed
from . import scan_store
from . import catalog_approvals, catalog_entries, catalog_shells, catalog_write_log, model_levels, model_rules, model_write_log, pbi_items, pbi_links, service_rules
from . import service_scan as scan
from . import tenant_capture
from .dbt_state import dbt_access, stale_files
from .governance import evaluate
from .identity import Identity, IdentityError, acting, allowed_roles, identity_source, leftover_problems, role_allowed
from .items import load_items
from .ledger_store import ledger_store
from .project import Project
from .settings import SettingsError, load_setting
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
            return "this machine's identity: not a listed signer, so signing will be disabled"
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
    batches: str | None = None           # one line about bulk sign-offs, when there are any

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
    ai_providers: list[str] | None = None        # adapters.ai_providers; None when it can't be read
    ai_providers_problem: str | None = None
    ai_providers_from: str = ""

    @property
    def ai_providers_line(self) -> str:
        where = f"AI providers allowed ({self.ai_providers_from})"
        if self.ai_providers is None:
            return f"{where}: can't be read, so no AI provider can be used ({self.ai_providers_problem})"
        if not self.ai_providers:
            return f"{where}: none. Countersign calls no AI model until an admin adds one"
        return f"{where}: {', '.join(self.ai_providers)}"

    MCP_NOTE = ("This list covers only the AI models Countersign calls itself (draft_metric.py). It does not cover "
                "agents that connect over MCP (Claude Desktop, Copilot, ...): they can still read definitions and "
                "submit drafts, under the mcp_agent ceiling in organization.yml. An empty list does not mean all AI is off.")


@dataclass
class ServiceScanSection:
    adapter: str | None = None
    problem: str | None = None            # why the adapter or the latest scan can't be read
    run_id: str | None = None
    finished_at: str | None = None
    complete: bool = False
    stand_in: bool = False
    counts_line: str = ""
    people: int = 0
    text_identities_line: str = ""      # values with a person inside their text (C1c), worked out with today's patterns
    parts: list[str] = field(default_factory=list)   # "Missing parts: ..." and "Partial parts: ..."
    missing_workspaces: int = 0           # workspaces an incomplete scan didn't cover
    kind_line: str = ""                   # full or changed-only, and what it was built from (C2)
    changes_line: str | None = None       # a changed-only run's counts: listed, changed, new, rescanned, dropped, kept
    stale_lines: list[str] = field(default_factory=list)   # workspaces kept from an older run because a rescan failed

    @property
    def headline(self) -> str:
        if self.adapter == "none":
            return "No Power BI Service scan is configured (adapters.service_scanner is none): every Service rule shows not checked"
        if self.run_id is None:
            return f"Adapter {self.adapter}: no saved scan yet. Run python scripts/scan_service.py"
        state = "complete" if self.complete else (
            f"incomplete ({self.missing_workspaces} workspaces missing; later rules get no Service access from it)")
        kind = (", stand-in: the made-up fixture tenant" if self.stand_in
                else ", real tenant (read only)" if self.adapter == "powerbi_admin_api" else "")
        return f"Adapter {self.adapter}: latest scan {self.run_id}, {self.finished_at}, {state}{kind}"


@dataclass
class TenantCaptureSection:
    adapter: str | None = None
    problem: str | None = None            # why the adapter or the newest capture can't be read
    run_id: str | None = None
    taken: str | None = None
    complete: bool = False
    stand_in: bool = False
    counts_line: str = ""
    people_line: str = ""
    parts: list[str] = field(default_factory=list)

    @property
    def headline(self) -> str:
        if self.adapter == "none":
            return "Tenant capture: none (adapters.service_scanner is none): every rule on it shows not checked"
        if self.run_id is None:
            live = " --live" if self.adapter == "powerbi_admin_api" else ""
            return (f"Tenant capture: none saved yet for adapter {self.adapter}. Run python scripts/scan_service.py "
                    f"--tenant{live}")
        kind = (", stand-in: the made-up fixture tenant" if self.stand_in
                else ", real tenant (read only)" if self.adapter == "powerbi_admin_api" else "")
        state = "complete" if self.complete else "incomplete (rules needing a missing part show not checked)"
        return f"Tenant capture: {self.run_id}, {self.taken}, {state}{kind}"


@dataclass
class CatalogSection:
    adapter: str | None = None
    problem: str | None = None            # why the settings or the newest read can't be read
    run_id: str | None = None
    taken: str | None = None
    complete: bool = False
    stand_in: bool = False
    stale: str | None = None              # catalog_store.freshness: why the checks can't use the newest read
    lines: list[str] = field(default_factory=list)   # counts, people, changes: catalog_store.summary_lines
    check_problem: str | None = None      # why the catalog checks couldn't run at all
    check_lines: list[str] = field(default_factory=list)     # one per check and group, then the links and the notes
    check_rollup: str = ""
    check_overall: str = rules.NOT_CHECKED
    check_failed: list[str] = field(default_factory=list)
    check_not_checked: list[str] = field(default_factory=list)

    @property
    def headline(self) -> str:
        if self.adapter == "none":
            return "Catalog: none (adapters.governance_catalog is none): every catalog check shows not checked"
        if self.run_id is None:
            return f"Catalog: no read saved yet for adapter {self.adapter}. Run python scripts/scan_catalog.py --read"
        kind = ", stand-in: the made-up catalog" if self.stand_in else ""
        state = "complete" if self.complete else "incomplete (checks needing a missing part show not checked)"
        return f"Catalog: {self.adapter}, newest read {self.run_id}, {self.taken}, {state}{kind}"


@dataclass
class ServiceRulesSection:
    problem: str | None = None            # why the rules couldn't run at all (the rulebook or the scan can't be read)
    header: str = ""
    rule_lines: list[str] = field(default_factory=list)
    rule_groups: list[tuple[str, list[str]]] = field(default_factory=list)   # the same lines, under RLS, data
                                                                             # sources, workspaces and reports
    endorsed_line: str = ""
    count_lines: list[str] = field(default_factory=list)   # app copies; the capture's scan and its two counts
    overall: str = rules.NOT_CHECKED
    rollup_line: str = ""                 # "Tenant: failed (2 reserved checks not built: not counted)"
    not_built: list[str] = field(default_factory=list)     # reserved rules: always not checked, out of the roll-up
    failed: list[str] = field(default_factory=list)
    not_checked: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    rows: list[dict] = field(default_factory=list)   # every result, for the expander


@dataclass
class LineageSection:
    problem: str | None = None            # why nothing was traced
    models: list[str] = field(default_factory=list)          # one line of counts per model on disk
    overall: str = rules.NOT_CHECKED
    rollup_line: str = ""
    scan_line: str = ""                   # the scanned models, counted apart
    warehouses: list[str] = field(default_factory=list)      # each warehouse with a reader: when it was read, and its counts
    view: str | None = None               # the newest view's path and when it was made


@dataclass
class ModelChecksSection:
    problem: str | None = None            # why no model was checked (adapter none, settings, no folders)
    adapter: str = ""
    models: list[str] = field(default_factory=list)          # "Contoso Sales.SemanticModel: 28 passed, ..."
    rule_lines: list[str] = field(default_factory=list)      # one per check, all models together
    overall: str = rules.NOT_CHECKED
    rollup_line: str = ""
    failed: list[str] = field(default_factory=list)
    not_checked: list[str] = field(default_factory=list)
    rows: list[dict] = field(default_factory=list)
    drafting: list[str] = field(default_factory=list)       # AI drafting (C6): each model's level and who may draft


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
    identity_source_name: str | None = None   # adapters.identity, e.g. git_signers
    allowed_roles_from: str = ""         # the file allowed_roles is read from
    signing_problems: list[str] = field(default_factory=list)   # settings or leftover problems: signing is off
    service_scan: ServiceScanSection = field(default_factory=ServiceScanSection)
    service_rules: ServiceRulesSection = field(default_factory=ServiceRulesSection)
    tenant_capture: TenantCaptureSection = field(default_factory=TenantCaptureSection)
    model_checks: ModelChecksSection = field(default_factory=ModelChecksSection)
    pbi_signing: list[str] = field(default_factory=list)      # Power BI items: sign-off counts per model (C6)
    pbi_evidence: list[str] = field(default_factory=list)     # per model with signed items: evidence changed since signing
    last_model_write: str = ""                                # the newest write to a model file, or undo (C7)
    catalog: CatalogSection = field(default_factory=CatalogSection)    # the governance catalog (C8a)
    metric_links: list[str] = field(default_factory=list)     # which catalog metric each measure is: counts per model (C8c)
    catalog_entries: list[str] = field(default_factory=list)  # what is signed for the catalog, and whether it holds it (C8d)
    last_catalog_write: str = ""
    lineage: LineageSection = field(default_factory=LineageSection)

    @property
    def business_owner_signing(self) -> bool:
        """On when Business Owner is in signing.allowed_roles (there is no separate toggle)."""
        return "Business Owner" in self.allowed_roles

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


def _who(project: Project, identity: Identity | None) -> Who:
    who = acting(project, identity=identity)
    if who.signer is None:
        return Who(None, None, None, who.problems or ["not a listed signer"])
    return Who(who.signer.name, who.signer.role, who.signer.id, who.problems)


def _ledger(project: Project) -> LedgerSection:
    result = verify(project)
    entries = ledger.entries(ledger_store(project))
    snap = result.snapshots
    return LedgerSection(
        entries=result.entry_count, chain_problems=result.chain_problems, entry_problems=result.entry_problems,
        counts={s: len(result.by_status(s)) for s in ledger.STATUSES},
        with_role=sum(1 for e in entries if e.get("signer_role")),
        without_role=sum(1 for e in entries if not e.get("signer_role")),
        snapshots=snap.count,
        snapshot_problems=[f"altered: {f}" for f in snap.altered] + [f"not stored: {m}" for m in snap.missing],
        batches=ledger.batch_line(entries),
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
    section.ai_providers_from = f"{project.rel(project.settings)}, adapters.ai_providers"
    try:
        section.ai_providers = list(load_setting(project, "adapters.ai_providers"))
    except SettingsError as e:
        section.ai_providers_problem = e.problems[0] if e.problems else str(e)
    exposure = project.governance_dir / "ai_exposure_report.md"
    if exposure.exists():
        section.exposure_markdown = friendly_timestamps(_without_title(exposure.read_text(encoding="utf-8")))
    return section


def _service_scan(project: Project) -> ServiceScanSection:
    section = ServiceScanSection()
    try:
        section.adapter = load_setting(project, "adapters.service_scanner")
    except SettingsError as e:
        section.problem = e.problems[0] if e.problems else str(e)
        return section
    if section.adapter == "none":
        return section
    try:
        saved = scan_store.latest(project)
    except scan_store.ScanStoreError as e:
        section.problem = str(e)
        return section
    if saved is None:
        return section
    section.run_id, section.finished_at = saved.get("run_id"), friendly_time(saved.get("finished_at"))
    section.complete, section.stand_in = saved.get("complete") is True, bool(saved.get("stand_in"))
    section.counts_line = scan.counts_line(saved["counts"])
    section.people = int(saved["counts"].get("people", 0))
    try:
        found = scan.text_identities(saved.get("result") or {}, scan.identity_patterns_for(project))
        section.text_identities_line = (f"Values with a person inside text: {len(found)}, classified restricted and "
                                        "never sent to AI")
    except SettingsError as e:
        section.text_identities_line = ("Values with a person inside text: not checked ("
                                        + (e.problems[0] if e.problems else str(e)) + ")")
    section.parts = scan.parts_lines(saved.get("parts") or {})
    section.missing_workspaces = int(saved.get("missing_workspaces") or 0)
    section.kind_line = scan_changed.kind_line(saved)
    section.changes_line = scan_changed.changes_line(saved)
    section.stale_lines = scan_changed.stale_lines(saved)
    return section


def _tenant_capture(project: Project) -> TenantCaptureSection:
    section = TenantCaptureSection()
    try:
        section.adapter = load_setting(project, "adapters.service_scanner")
    except SettingsError as e:
        section.problem = e.problems[0] if e.problems else str(e)
        return section
    if section.adapter == "none":
        return section
    try:
        saved = tenant_capture.latest_for(project, section.adapter)
    except scan_store.ScanStoreError as e:
        section.problem = str(e)
        return section
    if saved is None:
        return section
    section.run_id = saved.get("run_id")
    section.taken = friendly_time(saved.get("server_started_at") or saved.get("started_at"))
    section.complete, section.stand_in = saved.get("complete") is True, bool(saved.get("stand_in"))
    section.counts_line = tenant_capture.counts_line(saved.get("counts") or {}, saved.get("parts"))
    people, groups = tenant_capture.people_and_groups(saved.get("data") or {})
    section.people_line = (f"People found: {people}, groups found: {groups}; classified restricted, never named and "
                           "never sent to AI")
    section.parts = tenant_capture.parts_lines(saved.get("parts") or {})
    return section


def _service_rules(project: Project, now: dt.datetime | None = None) -> ServiceRulesSection:
    section = ServiceRulesSection()
    try:
        report = service_rules.run(project, now=now)
    except SettingsError as e:
        section.problem = "the rulebook can't be read: " + (e.problems[0] if e.problems else str(e))
        return section
    except scan_store.ScanStoreError as e:
        section.problem = str(e)
        return section
    section.header = service_rules.header(report)
    section.rule_lines = [service_rules.rule_line(report, r) for r in service_rules.RULE_ORDER]
    section.rule_groups = [(title, [service_rules.rule_line(report, r) for r in group])
                           for title, group in service_rules.RULE_GROUPS]
    if not report.gate:
        section.endorsed_line = ("Endorsed items seen in this scan (promoted or certified models and reports): "
                                 f"{report.endorsed}")
        section.count_lines.append(service_rules.app_copies_line(report))
    if report.capture is not None and report.tenant is not None and report.tenant.run_id is not None:
        section.count_lines += service_rules.capture_rules.count_lines(report.capture)
    section.overall = report.overall.status
    section.rollup_line = report.rollup_line()
    for f in report.findings:
        if f.rule_id in service_rules.RESERVED:
            section.not_built += [f"{f.rule_id}  {line}" for line in f.lines()]
            section.rows.append({"rule": f.rule_id, "requirement": f.requirement, "subject": f.subject,
                                 "result": "not built", "reasons": "; ".join(f.result.reasons) if f.result is not None else ""})
            continue
        for line in f.lines():
            if f.status == rules.FAILED and ": not checked: " not in line:
                section.failed.append(f"{f.rule_id}  {line}")
            elif f.status != rules.PASSED and ": not checked: " in line:
                section.not_checked.append(f"{f.rule_id}  {line}")
        section.notes += [f"{f.rule_id}  {f.subject}: {n}" for n in f.notes]
        section.rows.append({"rule": f.rule_id, "requirement": f.requirement, "subject": f.subject, "result": f.status,
                             "reasons": "; ".join(f.result.reasons) if f.result is not None else ""})
    return section


def _model_checks(project: Project) -> ModelChecksSection:
    section = ModelChecksSection()
    try:
        report = model_rules.run(project, choices=pbi_items.signed_choices(project))
    except SettingsError as e:
        section.problem = "the settings can't be read: " + (e.problems[0] if e.problems else str(e))
        return section
    section.adapter = report.adapter
    section.overall = report.overall
    section.rollup_line = report.rollup_line()
    if report.problem:
        section.problem = report.problem
        return section
    for m in report.models:
        c = m.counts()
        section.models.append(f"{m.name}: {c['passed']} passed, {c['failed']} failed, {c['not checked']} not checked, "
                              f"{c[model_rules.NOTHING]} nothing to check" + (f" ({m.problem})" if m.problem else ""))
        for f in m.findings:
            shown = f"{m.name}  {f.line()}" if len(report.models) > 1 else f.line()
            if f.status == rules.FAILED:
                section.failed.append(shown)
            elif f.status == rules.NOT_CHECKED:
                section.not_checked.append(shown)
            section.rows.append({"model": m.name, "check": f.rule_id, "requirement": f.requirement,
                                 "item": f.subject, "result": f.status, "why": "; ".join(f.reasons),
                                 "notes": "; ".join(f.notes)})
    try:
        section.drafting = model_levels.status_lines(project)
    except SettingsError as e:
        section.drafting = ["Not checked: the settings can't be read: " + (e.problems[0] if e.problems else str(e))]
    findings = [f for m in report.models for f in m.findings]
    for rule_id in model_rules.RULE_ORDER:
        mine = [f for f in findings if f.rule_id == rule_id]
        if mine:
            n = {s: sum(1 for f in mine if f.status == s) for s in model_rules.STATUSES}
            section.rule_lines.append(f"{rule_id} ({model_rules.REQUIREMENT[rule_id]}): {n['passed']} passed, "
                                      f"{n['failed']} failed, {n['not checked']} not checked")
    return section


def _lineage(project: Project) -> LineageSection:
    section = LineageSection()
    try:
        report = lineage_rules.run(project)
    except SettingsError as e:
        section.problem = "the settings can't be read: " + (e.problems[0] if e.problems else str(e))
        return section
    made = lineage_store.view_made(project)
    section.view = f"{project.rel(lineage_store.view_file(project))}, made {friendly_time(made)}" if made else None
    if report.problem:
        section.problem = report.problem
        return section
    section.models = [lineage_rules.model_line(name, automatic, report.rows) for name, automatic in report.models]
    section.warehouses = [f"{c.title()}. {c.short()}" for c in lineage_outside.count(report.built, report.scanned) if c.reader != "none"]
    section.rollup_line = report.rollup_line()
    counts = report.counts(report.rows)
    section.overall = next((s for s in (rules.FAILED, rules.NOT_CHECKED) if counts[s]), rules.PASSED if report.rows else rules.NOT_CHECKED)
    if report.scanned.problem:
        section.scan_line = f"Service models: not checked: {report.scanned.problem}"
    else:
        made_up = " (made up)" if report.scanned.stand_in else ""
        section.scan_line = f"Service scan of {friendly_time(report.scanned.as_of)}{made_up}: {report.rollup_line(scan=True)}"
    return section


def _pbi_signing(project: Project) -> tuple[list[str], list[str]]:
    try:
        found = pbi_items.report(project)
    except SettingsError as e:
        return ["Not checked: the settings can't be read: " + (e.problems[0] if e.problems else str(e))], []
    return found.lines, [line for m in found.models if (line := m.evidence_line())]


def _link_signing(project: Project) -> list[str]:
    try:
        return pbi_links.report(project).lines
    except SettingsError as e:
        return ["Not checked: the settings can't be read: " + (e.problems[0] if e.problems else str(e))]


def _entry_signing(project: Project) -> list[str]:
    try:
        return [*catalog_entries.report(project).lines, *catalog_shells.report(project).lines]
    except SettingsError as e:
        return ["Not checked: the settings can't be read: " + (e.problems[0] if e.problems else str(e))]


def _catalog(project: Project, now: dt.datetime | None = None) -> CatalogSection:
    from . import catalog_store
    section = CatalogSection()
    try:
        section.adapter = load_setting(project, "adapters.governance_catalog")
        max_age = int(load_setting(project, "catalog.max_age_hours"))
    except SettingsError as e:
        section.problem = e.problems[0] if e.problems else str(e)
        return section
    if section.adapter == "none":
        return section
    try:
        saved = catalog_store.latest_for(project, section.adapter)
    except scan_store.ScanStoreError as e:
        section.problem = str(e)
        return section
    if saved is None:
        return section
    section.run_id = saved.get("run_id")
    section.taken = friendly_time(saved.get("finished_at"))
    section.complete, section.stand_in = saved.get("complete") is True, bool(saved.get("stand_in"))
    section.stale = catalog_store.freshness(saved, max_age, now)
    section.lines = [line.strip() for line in catalog_store.summary_lines(saved)[2:]
                     if not line.strip().startswith("Models:")]
    try:
        section.lines += catalog_approvals.lines(project, saved)
    except SettingsError as e:
        section.lines.append(f"{catalog_approvals.TITLE}: not checked: {e.problems[0] if e.problems else e}")
    _catalog_checks(project, section, now)
    return section


def _catalog_checks(project: Project, section: CatalogSection, now: dt.datetime | None) -> None:
    from . import catalog_rules
    try:
        report = catalog_rules.run(project, now, links=pbi_links.facts(project, now),
                                   entries=catalog_shells.signed_facts(project, now))
    except SettingsError as e:
        section.check_problem = e.problems[0] if e.problems else str(e)
        return
    section.check_overall, section.check_rollup = report.overall, report.rollup_line()
    if report.problem:
        section.check_problem = report.problem
        return
    for group in report.groups():
        for rule_id in catalog_rules.RULE_ORDER:
            if any(f.group == group and f.rule_id == rule_id for f in report.findings):
                section.check_lines.append(f"{group}: {report.rule_line(rule_id, group)}")
    section.check_lines += report.not_built + report.link_lines + [line.strip() for line in report.change_lines]
    section.check_failed = [f"{f.group}: {f.line()}" for f in report.findings if f.status == rules.FAILED]
    section.check_not_checked = [f"{f.group}: {f.line()}" for f in report.findings if f.status == rules.NOT_CHECKED]


def build_status(project: Project | None = None, identity: Identity | None = None) -> Status:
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

    allowed, signers, source_name, signing_problems = [], [], None, leftover_problems(project)
    try:
        source = identity_source(project)
        allowed = allowed_roles(project)
        source_name = source.name
        signers = [SignerRow(p.id, p.name, p.role, role_allowed(p.role, allowed)) for p in source.people().values()]
    except (SettingsError, IdentityError) as e:
        signing_problems.insert(0, str(e))
    return Status(_who(project, identity), models, metrics, governance_problem, _ledger(project), build,
                  allowed, signers, _safety(project), dbt.access.describe(), source_name,
                  project.rel(project.settings), signing_problems, _service_scan(project), _service_rules(project),
                  _tenant_capture(project), _model_checks(project), *_pbi_signing(project), model_write_log.last_write(project),
                  _catalog(project), _link_signing(project), _entry_signing(project), catalog_write_log.last_write(project),
                  _lineage(project))


def generated_at() -> str:
    return friendly_time(dt.datetime.now().astimezone())
