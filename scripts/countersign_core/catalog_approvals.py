"""Who approved a signed metric in the catalog (R-019, R-020; Connectors C8d, commit 3; docs/catalog_checks.md). A person's side.

    parse(answers)                 finished approval steps -> {metric: Approval}, the newest per metric; people only as hashed refs
    report(signed, approvals, m)   how many metrics were approved by the person who signed them. m: catalog.approvals.signers
    lines(project, saved)          the same for this project, as the Status screen shows it
    ref_for(typed)                 the hash of a catalog user's ID, for catalog.approvals.signers. Saves nothing

Separation of duties is off: this counts, and blocks nothing. Counts only: never a name, never in the ledger (decision N11).
What can't be read is not checked, never "0". A status isn't an approval, and neither is who last changed a metric: only a finished
step that names a person is.

No live catalog is asked yet: the call that lists finished approvals isn't approved, so no saved read holds any, and every signed
metric is "no approval by a person". The parser is proved on made-up answers only.
"""

from __future__ import annotations

import datetime as dt
import re
from collections import Counter
from dataclasses import dataclass
from typing import Any, Mapping

from . import catalog_entries, catalog_entry
from .catalog import person_ref
from .project import Project
from .settings import load_setting

TITLE = "Signed and approved by the same person"
OFF = "separation of duties is off"
SAME, ANOTHER, WORKFLOW, NONE, EARLIER, UNKNOWN_SIGNER = "same", "another", "workflow", "none", "earlier", "unknown signer"
WHY = {NONE: "The catalog records no approval by a person for {n}",
       WORKFLOW: "Approved by the catalog's workflow, no person recorded: {n}",
       EARLIER: "Approved before the text was signed, not since: {n}",
       UNKNOWN_SIGNER: "The signer isn't in catalog.approvals.signers for {n}"}


@dataclass(frozen=True)
class Approval:
    by: str | None                               # a hashed ref (restricted), or None: the workflow, and no person
    at: dt.datetime | None


def _at(value: Any) -> dt.datetime | None:
    try:
        found = dt.datetime.fromisoformat(value) if isinstance(value, str) else None
    except ValueError:
        return None
    return found if found is not None and found.tzinfo is not None else None


def ref_for(typed: str) -> str:
    """Raises ValueError; the message never repeats what was typed."""
    typed = typed.strip()
    if not re.fullmatch(r"[0-9a-fA-F]{8}(-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}", typed):
        raise ValueError("that isn't a catalog user's ID: it has 32 letters and digits with four dashes, and it isn't a name or an address")
    return person_ref("user", typed.lower())


def parse(answers: list[Mapping[str, Any]]) -> dict[str, Approval]:
    """answers: [{"metric", "finished", "outcome", "by": {"id", "type"} or null, "at"}]. Only finished steps that approved."""
    found: dict[str, Approval] = {}
    for step in answers:
        if step.get("finished") is not True or step.get("outcome") != "Approved" or not isinstance(step.get("metric"), str):
            continue
        by = step.get("by")
        person = isinstance(by, Mapping) and by.get("type") == "user" and isinstance(by.get("id"), str) and by["id"]
        approval = Approval(person_ref("user", by["id"].lower()) if person else None, _at(step.get("at")))
        before = found.get(step["metric"])
        if before is None or before.at is None or (approval.at is not None and approval.at > before.at):
            found[step["metric"]] = approval
    return found


def _n(count: int) -> str:
    return f"{count} signed metric{'' if count == 1 else 's'}"


def _case(signer: str, signed_at: dt.datetime | None, approval: Approval | None, signers: Mapping[str, str]) -> str:
    if approval is None:
        return NONE
    if approval.at is None or signed_at is None or approval.at < signed_at:
        return EARLIER
    if approval.by is None:
        return WORKFLOW
    if signer not in signers:
        return UNKNOWN_SIGNER
    return SAME if signers[signer] == approval.by else ANOTHER


def report(signed: Mapping[str, tuple[str, dt.datetime | None]], approvals: Mapping[str, Approval], signers: Mapping[str, str]) -> list[str]:
    """signed: metric -> (the signer's ID, when it was signed). Counts only."""
    if not signed:
        return []
    if not signers:
        return [f"{TITLE}: not checked: catalog.approvals.signers isn't set"]
    cases = Counter(_case(who, on, approvals.get(uid), signers) for uid, (who, on) in signed.items())
    known = cases[SAME] + cases[ANOTHER]
    unread = [WHY[c].format(n=_n(cases[c])) for c in WHY if cases[c]]
    if cases[SAME] or not unread:
        lines = [f"{TITLE}: {cases[SAME]} ({OFF})"]
    else:
        lines = [f"{TITLE}: not checked" + (f" for {len(signed) - known} of {_n(len(signed))}" if known else "")]
    if cases[ANOTHER]:
        lines.append(f"Approved by another person: {cases[ANOTHER]}")
    return lines + ([f"Not checked: {w}" for w in unread] if cases[SAME] else unread)


def lines(project: Project, saved: Mapping[str, Any] | None) -> list[str]:
    """Raises SettingsError on a broken setting."""
    signed = {}
    for item, entry in catalog_entries.latest_entries(project).items():
        parsed = catalog_entry.parse_id(item)
        if parsed and saved and parsed[0] == saved.get("catalog_key") and entry.get("action") == "sign":
            signed[parsed[1]] = (entry["signer"], _at(entry.get("signed_at")))
    return report(signed, parse((saved or {}).get("approvals") or []), load_setting(project, "catalog.approvals.signers"))
