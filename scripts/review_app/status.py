"""The Status screen: governance results, the ledger, the dbt build, signers and the AI safety checks.

Read only. It lays out countersign_core.status.build_status() and has one control, Refresh, which just
reads everything again. It never signs, rejects, applies, runs anything or changes a file; the safety
check "the Status screen only reads" fails if it starts to.
"""

from __future__ import annotations

import streamlit as st

from countersign_core import ledger
from countersign_core.status import build_status, generated_at


def _yes(value: bool) -> str:
    return "yes" if value else "no"


def _governance(status) -> None:
    st.subheader("Governance")
    if status.governance_problem:
        st.warning(f"Governance can't be checked: {status.governance_problem}")
        return
    st.caption(f"{status.models_signed_and_passing} of {len(status.models)} models signed and passing the rubric; "
               f"{status.usable_metrics} of {len(status.metrics)} metrics usable by the AI")
    st.dataframe([{
        "model": m["model"], "passes rubric": _yes(m["passes_rubric"]),
        "signed": "signed" if m["certified"] else f"not signed ({m['ledger_status']})",
        "parts not signed": ", ".join(m["unsigned_parts"]) or "",
        "problems": "; ".join(m["problems"]),
    } for m in status.models], hide_index=True, width="stretch")
    st.dataframe([{
        "metric": m["metric"], "passes rubric": _yes(m["passes_rubric"]),
        "signed": "signed" if m["certified"] else f"not signed ({m['ledger_status']})",
        "usable by the AI": _yes(m["usable_by_ai"]),
        "waiting on": ", ".join(m["waiting_on_models"] + m["waiting_on_items"]),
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
    st.write("Allowed roles: " + (", ".join(status.allowed_roles) or "none (nobody can sign)"))
    st.dataframe([{"signer": s.signer_id, "name": s.name, "role": s.role or "(none)",
                   "role allowed": _yes(s.allowed)} for s in status.signers], hide_index=True, width="stretch")


def _safety(status) -> None:
    section = status.safety
    st.subheader("AI safety")
    if section.problem:
        st.warning(section.problem)
    else:
        message = f"{section.passed} of {section.total} AI safety checks passed at {section.checked_at}"
        (st.success if not section.failing else st.error)(message)
        for name in section.failing:
            st.error(f"Failing: {name}")
        with st.expander("Every check"):
            st.dataframe([{"group": c.get("group"), "check": c.get("check"), "passed": _yes(c.get("passed")),
                           "detail": c.get("detail")} for c in section.checks],
                         hide_index=True, width="stretch")
    if section.exposure_markdown:
        with st.expander("AI exposure report"):
            st.markdown(section.exposure_markdown)


def render() -> None:
    st.title("Countersign status")
    st.button("Refresh", help="Read everything again. Changes nothing.")   # any click reruns the page
    status = build_status()
    st.caption(f"Signing as: {status.who.label}")
    _governance(status)
    _ledger(status)
    _build(status)
    _signers(status)
    _safety(status)
    st.caption(f"Read at {generated_at()}. This screen only displays information; nothing here changes a file.")
