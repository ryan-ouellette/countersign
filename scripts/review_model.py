"""Review AI drafts of Power BI descriptions: read one beside its evidence, check it after an edit, or reject it
(Connectors C6, commit 3). A person's tool: it never loads the AI gateway, calls nothing, and can't sign.

Usage (from the project root, with the virtual environment active; quote the item, its name may hold spaces):
    python scripts/review_model.py review "pbi:fec:column:Candidates:party"
    python scripts/review_model.py check "pbi:fec:column:Candidates:party"
    python scripts/review_model.py reject "pbi:fec:column:Candidates:party" --reason "why"

To change a draft, edit description: in its file (review prints where it is), then run check. Evidence can't be edited: a
citation that isn't what the AI cited, or whose source changed, fails. The item IDs: python scripts/draft_model.py list.
A rejected draft is kept in rejected/ next to the drafts, and the next draft run drafts the item again.
Sign with scripts/sign.py, which runs every check once more. docs/model_drafting.md explains all of it.

Exit code 0 when the draft passes its checks (or was rejected); 1 otherwise.
"""

from __future__ import annotations

import argparse
import sys

from countersign_core import pbi_items, pbi_review
from countersign_core.drafts import DraftError
from countersign_core.project import Project
from countersign_core.settings import SettingsError

MARK_AT = 200                      # Copilot reads only the first 200 characters of a description


def marked(text: str) -> str:
    return text if len(text) <= MARK_AT else f"{text[:MARK_AT]} [200] {text[MARK_AT:]}"


def print_check(check) -> None:
    print(f"Check: {'PASS' if check.ok else 'FAIL'}")
    for p in check.problems:
        print(f"  ERROR: {p}")
    for n in check.not_checked:
        print(f"  NOT CHECKED: {n} (never counts as passed)")
    for w in check.warnings:
        print(f"  WARNING: {w}")
    if check.cant_sign:
        print(f"  CAN'T BE SIGNED: {check.cant_sign}")


def cmd_review(args) -> int:
    project = Project()
    r = pbi_review.review(project, args.item)
    print(f"{r.key}\n  {'; '.join(r.facts)}")
    print(f"  Status: {pbi_items.WORDS.get(r.status.status, r.status.status)}" + (f" ({r.status.reason})" if r.status.reason else ""))
    print(f"\nIn the model now: {r.current or '(no description)'}")
    if r.status.definition and r.status.definition["description"] != r.description:
        print(f"Signed earlier:   {r.status.definition['description']}")
    if r.evidence_changed:
        print(f"  Note: the earlier signature cites evidence that changed since: {', '.join(r.evidence_changed)}")
    print(f"\nDraft ({r.basis}; {r.drafted}{'; edited by a person' if r.edited else ''}):\n  {marked(r.description)}")
    if not r.sources:
        print("\nBEST GUESS: no evidence was cited. Check it against what you know.")
    for s in r.sources:
        print(f"\nEvidence {s.id}" + (f"  [{s.signed}]" if s.signed else "")
              + f"\n  supports: {s.used_for}\n  says:     {s.excerpt}" + (f"\n  from:     {s.location}" if s.location else ""))
    for c in r.conflicts:
        print(f"\nCONFLICT for you to resolve: {c}")
    print()
    print_check(r.check)
    print(f"\nFile: {project.rel(r.check.path)}")
    if r.cant_sign:
        print(f"Can't be signed: {r.cant_sign}.")
    elif r.check.ok:
        print(f"To sign: {r.sign_command}")
    return 0 if r.check.ok else 1


def cmd_check(args) -> int:
    check = pbi_review.recheck(Project(), args.item)
    print_check(check)
    return 0 if check.ok else 1


def cmd_reject(args) -> int:
    moved = pbi_review.reject_powerbi_draft(Project(), args.item, args.reason)
    print(f"Rejected. The draft is kept in {moved}; the next draft run drafts the item again.")
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    for name, func, text in (("review", cmd_review, "Show a draft beside its evidence (reads only)"),
                             ("check", cmd_check, "Check a draft again, after editing its description"),
                             ("reject", cmd_reject, "Reject a draft, with a reason")):
        p = sub.add_parser(name, help=text)
        p.add_argument("item", help='the item ID in quotes, for example "pbi:fec:column:Candidates:party"')
        if name == "reject":
            p.add_argument("--reason", required=True)
        p.set_defaults(func=func)
    args = parser.parse_args()
    try:
        sys.exit(args.func(args))
    except (DraftError, SettingsError) as e:
        sys.exit(str(e))


if __name__ == "__main__":
    main()
