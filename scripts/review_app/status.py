"""The Status screen: governance results, the ledger, the dbt build, signers, the Power BI Service scan, the tenant
capture, the Service rules and the AI safety checks.

Every rubric and safety result is passed, failed or not checked; not checked is shown with its reason and
never counted as passed.

Read only. It lays out countersign_core.status.build_status() and has one control, Refresh, which just
reads everything again. It never signs, rejects, applies, runs anything or changes a file; the safety
check "the Status screen only reads" fails if it starts to.
"""

from __future__ import annotations

import streamlit as st

from countersign_core import ledger, rules
from countersign_core.status import build_status, generated_at


def _yes(value: bool) -> str:
    return "yes" if value else "no"


def _governance(status) -> None:
    st.subheader("Governance")
    if status.governance_problem:
        st.warning(f"Governance can't be checked: {status.governance_problem}. "
                   "Every model and metric shows as not checked, which never counts as passing.")
    counts = status.rubric_counts
    st.caption(f"{status.models_signed_and_passing} of {len(status.models)} models signed and passing the rubric; "
               f"{status.usable_metrics} of {len(status.metrics)} metrics usable by the AI")
    st.caption(f"Rubric: {counts[rules.PASSED]} passed, {counts[rules.FAILED]} failed, "
               f"{counts[rules.NOT_CHECKED]} not checked. Checks this machine can run: {status.access}")
    st.dataframe([{
        "model": m["model"], "rubric": m["rubric_status"],
        "signed": "signed" if m["certified"] else f"not signed ({m['ledger_status']})",
        "parts not signed": ", ".join(m["unsigned_parts"]) or "",
        "problems": "; ".join(m["problems"]),
        "not checked because": "; ".join(m["not_checked"]),
    } for m in status.models], hide_index=True, width="stretch")
    st.dataframe([{
        "metric": m["metric"], "rubric": m["rubric_status"],
        "signed": "signed" if m["certified"] else f"not signed ({m['ledger_status']})",
        "usable by the AI": _yes(m["usable_by_ai"]),
        "waiting on": ", ".join(m["waiting_on_models"] + m["waiting_on_items"]),
        "not checked because": "; ".join(m["not_checked"]),
    } for m in status.metrics], hide_index=True, width="stretch")


def _ledger(status) -> None:
    section = status.ledger
    st.subheader("Sign-off ledger")
    if section.ok:
        st.success(f"Chain intact: {section.entries} entries, {section.snapshots} snapshots")
    for p in section.chain_problems:
        st.error(f"Chain broken: {p}")
    for p in section.entry_problems:
        st.error(f"Invalid entry: {p}")
    for p in section.snapshot_problems:
        st.error(f"Snapshot problem: {p}")
    st.write(", ".join(f"{section.counts[s]} {s}" for s in ledger.STATUSES))
    st.caption(f"{section.with_role} entries record the signer's role; "
               f"{section.without_role} were signed before roles (role not recorded)")
    if section.batches:
        st.caption(section.batches)
    st.markdown("**Power BI items**")
    for line in status.pbi_signing:
        (st.warning if "ot checked: " in line else st.write)(line)
    for line in status.pbi_evidence:
        st.write(line)
    (st.warning if "not checked: " in status.last_model_write else st.write)(status.last_model_write)
    st.caption("\"Signed, not yet in the model\" doesn't count as signed: the model file doesn't hold the signed text yet. "
               "\"Description changed in the model since signing\" doesn't either: someone wrote another text there.")
    st.markdown("**Metric links**")
    for line in status.metric_links:
        (st.warning if "ot checked: " in line else st.write)(line)
    st.caption("Which catalog metric each measure is, or that it is a supporting measure. Only \"signed and in the model\" counts.")
    st.markdown("**Catalog entries**")
    for line in [*status.catalog_entries, status.last_catalog_write]:
        (st.warning if "ot checked: " in line or "not checked" in line else st.write)(line)
    st.caption("What a person signed for the catalog's own fields. Only \"signed and in the catalog\" counts, and Countersign never sets a "
               "status there.")


def _build(status) -> None:
    section = status.build
    st.subheader("dbt build")
    if section.problem:
        st.warning(section.problem)
        return
    st.write(f"Last build: {section.built_at}")
    if section.stale:
        shown = ", ".join(section.stale[:5]) + (f" and {len(section.stale) - 5} more" if len(section.stale) > 5 else "")
        st.warning(f"Changed since the last build (run dbt build before signing): {shown}")
    else:
        st.caption("No governed file has changed since the last build.")


def _signers(status) -> None:
    st.subheader("Signers")
    for p in status.signing_problems:
        st.error(f"Signing is off: {p}")
    st.write(f"Identity source: {status.identity_source_name or 'none (see the problem above)'}")
    st.write(f"Allowed roles ({status.allowed_roles_from}): "
             + (", ".join(status.allowed_roles) or "none (nobody can sign)"))
    st.write(f"Business Owner signing: {'on' if status.business_owner_signing else 'off'}")
    st.dataframe([{"signer": s.signer_id, "name": s.name, "role": s.role or "(none)",
                   "role allowed": _yes(s.allowed)} for s in status.signers], hide_index=True, width="stretch")


def _service_scan(status) -> None:
    section = status.service_scan
    st.subheader("Power BI Service scan")
    if section.problem:
        st.error(f"Can't be read: {section.problem}")
        return
    (st.write if section.complete or section.run_id is None else st.warning)(section.headline)
    if section.run_id:
        st.caption(section.kind_line)
        if section.changes_line:
            st.caption(section.changes_line)
        for line in section.stale_lines:
            st.warning(line)
        st.write(f"Scanned {section.counts_line}")
        st.caption(f"People found: {section.people}, classified restricted and never sent to AI")
        st.caption(section.text_identities_line)
        for line in section.parts:
            st.caption(line)


def _tenant_capture(status) -> None:
    section = status.tenant_capture
    if section.problem:
        st.error(f"Tenant capture can't be read: {section.problem}")
        return
    (st.write if section.complete or section.run_id is None else st.warning)(section.headline)
    if section.run_id:
        st.caption(f"Captured: {section.counts_line}")
        st.caption(section.people_line)
        for line in section.parts:
            st.caption(line)


def _catalog(status) -> None:
    section = status.catalog
    st.subheader("Catalog")
    if section.problem:
        st.error(f"Catalog can't be read: {section.problem}")
        return
    (st.write if (section.complete and not section.stale) or section.run_id is None else st.warning)(section.headline)
    if section.stale:
        st.warning(f"The catalog checks can't use it: {section.stale}")
    for line in section.lines:
        st.caption(line)
    st.subheader("Catalog checks")
    if section.check_problem:
        st.warning(f"Not checked: {section.check_problem}")
        return
    (st.error if section.check_overall == "failed" else st.warning if section.check_overall == "not checked"
     else st.success)(section.check_rollup)
    for line in section.check_lines:
        st.caption(line)
    if section.check_failed or section.check_not_checked:
        with st.expander(f"Failed ({len(section.check_failed)}) and not checked ({len(section.check_not_checked)})"):
            for line in section.check_failed + section.check_not_checked:
                st.text(line)


def _service_rules(status) -> None:
    section = status.service_rules
    st.subheader("Service rules")
    if section.problem:
        st.error(f"Not run: {section.problem}")
        return
    st.caption(section.header)
    for title, lines in section.rule_groups:
        st.markdown(f"**{title}**")
        for line in lines:
            st.write(line)
    if section.endorsed_line:
        st.caption(section.endorsed_line)
    for line in section.count_lines:
        st.caption(line)
    (st.success if section.overall == "passed" else st.error if section.overall == "failed" else st.warning)(
        section.rollup_line or f"Tenant: {section.overall}")
    for line in section.failed:
        st.error(line)
    for line in section.not_checked:
        st.warning(f"{line} (never counts as passed)")
    for line in section.not_built:
        st.caption(f"Not built (reserved; not counted in the roll-up): {line}")
    for line in section.notes:
        st.caption(f"Note: {line}")
    if section.rows:
        with st.expander("Every result"):
            st.dataframe(section.rows, hide_index=True, width="stretch")
    st.caption("Worked out from the saved scan and tenant capture each time this screen is read. Findings never name a "
               "person, are never sent to AI and are never written to the ledger.")


def _model_checks(status) -> None:
    section = status.model_checks
    st.subheader("Power BI model checks")
    if section.problem:
        st.warning(f"Not checked: {section.problem}")
        return
    st.caption(f"Adapter {section.adapter}: Power BI model files read from disk (PBIP/TMDL), read only.")
    for line in section.models:
        st.write(line)
    for line in section.rule_lines:
        st.write(line)
    (st.success if section.overall == "passed" else st.error if section.overall == "failed" else st.warning)(
        section.rollup_line)
    for line in section.failed:
        st.error(line)
    for line in section.not_checked:
        st.warning(f"{line} (never counts as passed)")
    if section.drafting:
        st.markdown("**AI drafting** (descriptions are drafted through the gateway; a person signs)")
        for line in section.drafting:
            (st.warning if "Not checked" in line else st.write)(line)
    if section.rows:
        with st.expander("Every result"):
            st.dataframe(section.rows, hide_index=True, width="stretch")
    st.caption("Worked out from the model files each time this screen is read. Findings name tables, columns and "
               "measures, never a description, expression or path, and are never sent to AI or written to the ledger.")


def _lineage(status) -> None:
    section = status.lineage
    st.subheader("Lineage")
    if section.problem:
        st.warning(f"Not checked: {section.problem}")
    else:
        for line in section.models:
            st.write(line)
        (st.success if section.overall == "passed" else st.error if section.overall == "failed" else st.warning)(
            section.rollup_line)
        st.write(section.scan_line)
        for line in section.warehouses:
            st.write(line)
    st.write(f"Newest view: {section.view}. Open it in a browser" if section.view else
             "No view yet: python scripts/scan_lineage.py --view")
    st.caption("Worked out from files on disk each time this screen is read. A view shows what was true when it was made. "
               "Nothing is sent to AI or written to the ledger.")


def _safety(status) -> None:
    section = status.safety
    st.subheader("AI safety")
    if section.problem:
        st.warning(section.problem)
    else:
        message = (f"{section.passed} of {section.total} AI safety checks passed at {section.checked_at} "
                   f"({len(section.failing)} failed, {len(section.not_checked)} not checked)")
        (st.success if not section.failing and not section.not_checked else st.error)(message)
        for name in section.failing:
            st.error(f"Failing: {name}")
        for name in section.not_checked:
            st.error(f"Not checked (never counts as passed): {name}")
        with st.expander("Every check"):
            st.dataframe([{"group": c.get("group"), "check": c.get("check"), "result": c.get("status"),
                           "detail": c.get("detail")} for c in section.checks],
                         hide_index=True, width="stretch")
    (st.write if section.ai_providers is not None else st.error)(section.ai_providers_line)
    st.caption(section.MCP_NOTE)
    if section.exposure_markdown:
        with st.expander("AI exposure report"):
            st.markdown(section.exposure_markdown)


def render() -> None:
    st.title("Countersign status")
    st.button("Refresh", help="Read everything again. Changes nothing.")   # any click reruns the page
    status = build_status()
    st.caption(f"Signing as: {status.who.label}")
    for p in status.who.problems:
        st.caption(f"Can't sign: {p}")
    _governance(status)
    _ledger(status)
    _build(status)
    _signers(status)
    _service_scan(status)
    _tenant_capture(status)
    _service_rules(status)
    _model_checks(status)
    _lineage(status)
    _catalog(status)
    _safety(status)
    st.caption(f"Read at {generated_at()}. This screen only displays information; nothing here changes a file.")
