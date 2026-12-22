"""AI drafts of a catalog metric's empty fields, for a person to review and sign (Connectors C8d, commit 3).

For one metric in the newest saved catalog read, this asks an AI model for the fields that are still empty (exclusions, data source,
and a ratio's numerator and denominator) through the AI gateway (scripts/ai_gateway.py), checks each one, and puts it, unsigned, in the
metric's entry file in the git-ignored drafts/catalog/. It calls no catalog, writes nothing to one, and can't sign anything.

Usage (from the project root, with the virtual environment active):
    python scripts/draft_catalog.py draft --where MET-0006 --provider gemini --dry-run     counts only: nothing is sent
    python scripts/draft_catalog.py draft --where MET-0006 --provider gemini
        --field description    only this field, also when the catalog holds a text already (repeatable)
        --redraft              draft again what an AI drafted and nobody edited

The metric needs a measure linked to it in a public Power BI model, because the drafts rest on the measure. Review the result with
scripts/review_catalog.py review MET-0006; a text you change becomes yours: set its from to typed. Sign with scripts/sign.py.
The provider is --provider, else COUNTERSIGN_PROVIDER, else gemini, and must be in adapters.ai_providers. A dry run never reads .env.

Exit code 0 when every field asked for has a draft (or none needed one); 1 otherwise. The picking, evidence, checks, saving and
logging live in scripts/countersign_core/catalog_drafting.py (no AI there).
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from ai_gateway import PROVIDERS, Gateway, GatewayBlocked, Item, ProviderRefused, RateLimited, load_env  # noqa: E402
from draft_metric import choose_provider, group_withheld, refusal_message  # noqa: E402
from draft_model import STAND_IN, n, policy_sha  # noqa: E402
from countersign_core import catalog_drafting as cd, runtime  # noqa: E402
from countersign_core.catalog_entry import BEST_GUESS, FIELDS  # noqa: E402
from countersign_core.catalog_entry_file import EntryError  # noqa: E402
from countersign_core.model_levels import NEVER_SENT  # noqa: E402
from countersign_core.project import Project  # noqa: E402
from countersign_core.settings import SettingsError  # noqa: E402

PURPOSE = "draft_catalog"


def prepare(gateway: Gateway, provider: str, job: cd.Job):
    """(the request, its items, those the gateway would send, those it withholds, the evidence IDs a draft may cite)."""
    request = cd.build_request(job, gateway.policy["expression_text"])
    items = [Item(p.kind, p.text, p.source, p.sensitivity, p.label) for p in request.pieces]
    sent, withheld = gateway.prepare(provider, items)
    released = {i.source for i in sent if i.kind == cd.md.EVIDENCE and not gateway.detect(i.text)}
    return request, items, sent, withheld, released


def show_job(job: cd.Job) -> None:
    print(f"{job.label}: {n(len(job.fields), 'field')} to draft: {', '.join(job.fields) or 'none'}")
    for attribute, why in job.skipped:
        print(f"  not {attribute}: {why}")


def show_counts(sent, withheld, request, words: str) -> None:
    kinds: dict[str, int] = {}
    for i in sent:
        kinds[i.kind] = kinds.get(i.kind, 0) + 1
    print(f"  {words}: " + ", ".join(f"{k} {c}" for k, c in kinds.items()))
    for reason, sources in group_withheld(withheld).items():
        print(f"  Withheld: {len(sources)} ({reason})")
    if request.held_back:
        print(f"  Withheld: {len(request.held_back)} (evidence that isn't public)")


def draft(gateway: Gateway, provider: str, job: cd.Job) -> int:
    """The provider has been checked. Returns the exit code."""
    request, items, sent, withheld, released = prepare(gateway, provider, job)
    print(f"Asking {provider}, from {n(len(job.targets), 'linked measure')}")
    show_counts(sent, withheld, request, "Sending")

    def stopped(event: str, why: str, logged: str | None = None) -> int:
        cd.log(job, event, drafted_by=provider, fields=job.fields, reason=logged or why)
        print(f"Nothing drafted: {why}")
        return 1
    try:
        text, model = gateway.send(provider, cd.SYSTEM_INSTRUCTIONS, items, PURPOSE, model_levels={job.run.key: job.run.level})
    except RateLimited:
        return stopped("rate_limited", "the provider's rate limit was reached (HTTP 429). Run it again later")
    except GatewayBlocked as blocked:
        return stopped("stopped" if not blocked.findings else "not_drafted", str(blocked))
    except SystemExit as e:                                            # no key, a refused key, no connection, no answer
        return stopped("stopped", f"the provider couldn't be used: {' '.join(str(e).split())}", "the provider couldn't be used")
    outcomes = cd.process_answer(job, request, text, released, provider, STAND_IN if gateway.responder is not None else model,
                                 policy_sha(gateway))
    for o in outcomes:
        if not o.saved:
            print(f"[NOT DRAFTED] {o.attribute}")
            for p in o.problems:
                print(f"  ERROR: {p}")
            continue
        cited = "no evidence cited" if o.basis == BEST_GUESS else f"cited: {', '.join(e['id'] for e in o.evidence)}"
        print(f"[DRAFTED{', BEST GUESS' if o.basis == BEST_GUESS else ''}] {o.attribute}  ({cited})\n  {o.text}")
        for c in o.conflicts:
            print(f"  CONFLICT for the owner to resolve: {c}")
    good = sum(o.saved for o in outcomes)
    print(f"\n{good} drafted, {len(outcomes) - good} not drafted. Nothing is signed, and nothing was written to the catalog.")
    if good:
        print(f"File: {job.project.rel(job.path)}\nNext: python scripts/review_catalog.py review {job.metric.get('display_id') or job.uid}")
    return 0 if good == len(outcomes) else 1


def cmd_draft(args, project: Project, gateway: Gateway | None = None) -> int:
    responder = None
    if args.response_file:
        if not runtime.stand_ins_allowed():
            sys.exit("--response-file is for automated tests only (CI with COUNTERSIGN_OFFLINE=1). Nothing was drafted.")
        saved = Path(args.response_file).read_text(encoding="utf-8")
        responder = lambda system, prompt, model: saved  # noqa: E731
    env = {k: v for k, v in os.environ.items() if k == "COUNTERSIGN_PROVIDER"} if args.dry_run else load_env()
    provider, source = choose_provider(args, env)
    try:
        gateway = gateway or Gateway(env=env, responder=responder)
        if args.dry_run:
            allowed = gateway.allowed_providers()
            if provider not in allowed:
                print(f"Nothing would be drafted: {provider if provider in PROVIDERS else 'that provider'} ({source}) isn't in "
                      f"adapters.ai_providers (allowed: {', '.join(allowed) or 'none'})")
                return 1
        else:
            gateway.check_provider(provider, PURPOSE)                  # before any evidence is gathered; send() checks again
        job = cd.load_job(project, args.where, args.field, args.redraft)
        show_job(job)
        if not job.fields:
            print("Nothing to draft.")
            return 0
        if not args.dry_run:
            return draft(gateway, provider, job)
        request, _, sent, withheld, released = prepare(gateway, provider, job)
        print(f"Dry run for {provider}: nothing is sent, no model is called")
        show_counts(sent, withheld, request, "Would send")
        print(f"  Evidence a draft could cite: {len(released)}, from {n(len(job.targets), 'linked measure')}\n  {NEVER_SENT}, data values")
        return 0
    except ProviderRefused as refused:
        sys.exit(refusal_message(refused, source))
    except (EntryError, SettingsError) as e:
        print(f"Nothing drafted: {e}")
        return 1


def main(argv: list[str] | None = None, project: Project | None = None, gateway: Gateway | None = None) -> int:
    """project and gateway: tests only."""
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("draft", help="Ask an AI model for a metric's empty fields, through the gateway")
    p.add_argument("--where", metavar="METRIC", required=True, help="the metric's ID in the catalog, for example MET-0006")
    p.add_argument("--field", action="append", choices=FIELDS, help="only this field, also when the catalog holds a text (repeatable)")
    p.add_argument("--redraft", action="store_true", help="also fields with an AI draft that nobody edited")
    p.add_argument("--provider", help=f"one of {', '.join(sorted(PROVIDERS))}; must be in adapters.ai_providers")
    p.add_argument("--dry-run", action="store_true", help="print counts only: nothing is sent, saved or logged")
    p.add_argument("--response-file", help="automated tests only: a saved answer instead of a model")
    args = parser.parse_args(argv)
    return cmd_draft(args, project or Project(), gateway)


if __name__ == "__main__":
    sys.exit(main())
