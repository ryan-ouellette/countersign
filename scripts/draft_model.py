"""AI drafts of Power BI descriptions, for a person to review and sign (Connectors C6, commit 2).

For each configured Power BI model (model_source.folders in governance/organization.yml), this picks the tables, columns
and measures whose description fails the checks (scan_model.py --checks), gathers what is already defined about them,
asks an AI model for descriptions through the AI gateway (scripts/ai_gateway.py), checks each one, and saves it unsigned
in the git-ignored drafts/powerbi/. Nothing is written to the model, and this script can't sign anything.

What may be sent depends on each model's level and is explained in docs/model_drafting.md. People, M text, connections,
parameters, row-level security, entered data and data values are never built into a request.

Usage (from the project root, with the virtual environment active):
    python scripts/draft_model.py draft --where FEC --provider gemini --dry-run    counts only: nothing is sent
    python scripts/draft_model.py draft --where FEC --provider gemini --limit 5    at most 5 items
    python scripts/draft_model.py draft --where FEC --table "Independent Expenditures" --kind column
    python scripts/draft_model.py list --where FEC                                 saved drafts and their state
        --include-passing    draft items whose description already passes too
        --redraft            draft items again that have a current or hand-edited draft (the old one is kept in replaced/)
        --if-configured      for the pipeline, with --dry-run: exit 0 when drafting is off or no model is configured

When the provider is busy (HTTP 503) or doesn't answer in time, the gateway tries again after 15, 30 and 60 seconds, then
the run stops. A rate limit (HTTP 429) stops it at once.

Running the same command again skips every item that has a current draft, so a run that stopped (a rate limit, a lost
connection) carries on where it left off. The provider is --provider, else COUNTERSIGN_PROVIDER, else gemini, and must be
in adapters.ai_providers. A dry run never reads .env, so there COUNTERSIGN_PROVIDER counts only if it is set in the
environment.

Exit code 0 when every item asked for has a draft that passes its checks (or nothing needed one); 1 otherwise.
The picking, evidence, checks, saving and logging live in scripts/countersign_core/model_drafting.py (no AI there).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from ai_gateway import PROVIDERS, Gateway, GatewayBlocked, Item, ProviderRefused, RateLimited, load_env  # noqa: E402
from draft_metric import choose_provider, group_withheld, refusal_message  # noqa: E402
from countersign_core import model_drafting as md, runtime  # noqa: E402
from countersign_core.fingerprint import sha256_text  # noqa: E402
from countersign_core.model_levels import NEVER_SENT, ceiling, may_receive  # noqa: E402
from countersign_core.project import Project  # noqa: E402
from countersign_core.settings import SettingsError  # noqa: E402

PURPOSE = "draft_model"
KINDS = ("table", "column", "measure")
STAND_IN = "stand-in"                      # the model name recorded when the answer didn't come from a real model


def quoted(key: str) -> str:
    return json.dumps(key, ensure_ascii=False)


def n(count: int, word: str) -> str:
    return f"{count} {word}{'' if count == 1 else 's'}"


def policy_sha(gateway: Gateway) -> str:
    """The same 16 characters the gateway writes on each audit line."""
    return sha256_text(json.dumps(gateway.policy, sort_keys=True)).removeprefix("sha256:")[:16]


# ---------------------------------------------------------------- one request through the gateway's filter

class Prepared:
    """A request with only the items that can be drafted, as the gateway's pieces, and why the others can't be."""

    def __init__(self, gateway: Gateway, provider: str, ctx: md.Context, targets: list[md.Target]):
        self.not_drafted: list[tuple[str, str]] = []
        while True:
            self.request = md.build_request(ctx, targets, gateway.policy["expression_text"]) if targets else None
            if self.request is None:
                self.items, self.sent, self.withheld, self.released = [], [], [], set()
                return
            self.items = [Item(p.kind, p.text, p.source, p.sensitivity, p.label) for p in self.request.pieces]
            self.sent, self.withheld = gateway.prepare(provider, self.items)
            self.released = {i.source for i in self.sent if i.kind == md.EVIDENCE and not gateway.detect(i.text)}
            named = {i.source for i in self.sent if i.kind == md.MODEL_METADATA}
            why = {w["source"]: w["reason"] for w in self.withheld}
            dropped = {t.key: f"its name and type can't be sent: {why.get(t.key, 'withheld')}"
                       for t in targets if t.key not in named}
            if not ctx.draft_rules.best_guess_instead:
                dropped |= {t.key: "no released evidence, and best guesses are off (rubric.yml power_bi_drafts)"
                            for t in targets if t.key not in dropped
                            and md.may_cite(self.request, t, self.released) == "none"}
            if not dropped:
                return
            self.not_drafted += list(dropped.items())
            targets = [t for t in targets if t.key not in dropped]


def show_held_back(prepared: list[Prepared], words: str) -> None:
    """The evidence a public model's requests leave out, by source and level. Never its text."""
    found = list(dict.fromkeys(pair for p in prepared for pair in p.request.held_back))
    if found:
        print(f"  {words} {len(found)} (evidence that isn't public; this model is, so its drafts use public evidence only)")
        for source, level in found:
            print(f"    {source}  {level}")


# ---------------------------------------------------------------- drafting

class Drafter:
    """One run over the models. clock and sleep are replaced in tests."""

    def __init__(self, project: Project, gateway: Gateway, provider: str, *, sleep=time.sleep, clock=time.monotonic):
        self.project, self.gateway, self.provider = project, gateway, provider
        self.sleep, self.clock = sleep, clock
        self.last_request: float | None = None
        self.requests = self.drafted = self.failed_check = self.not_drafted = self.skipped = self.left = 0
        self.stopped: str | None = None

    def pace(self, per_minute: int) -> None:
        if self.last_request is not None:
            wait = 60 / per_minute - (self.clock() - self.last_request)
            if wait > 0:
                self.sleep(wait)
        self.last_request = self.clock()

    def refuse(self, run: md.ModelRun, pairs: list[tuple[str, str]]) -> None:
        """Items that can't be drafted: printed one by one, logged by reason with a count."""
        for key, why in pairs:
            print(f"[NOT DRAFTED] {quoted(key)}: {why}")
        self.not_drafted += len(pairs)
        for why in dict.fromkeys(w for _, w in pairs):
            keys = [k for k, w in pairs if w == why and k != md.HIDDEN_ITEM]
            md.log_line(self.project, "not_drafted", run.key, run.level, md.dt.datetime.now(), drafted_by=self.provider,
                        items=sum(1 for _, w in pairs if w == why), item_keys=keys, reason=why)

    def model(self, run: md.ModelRun, pending: list[md.Target]) -> None:
        ctx, settings = run.context, run.context.settings
        todo = md.chunks(pending, settings["max_items_per_request"])
        for i, targets in enumerate(todo):
            if self.requests >= settings["max_requests_per_run"]:
                self.stopped = f"this run reached model_drafting.max_requests_per_run ({settings['max_requests_per_run']})"
            if self.stopped:
                self.left += sum(len(c) for c in todo[i:])
                return
            self.request(run, targets)

    def request(self, run: md.ModelRun, targets: list[md.Target]) -> None:
        ctx = run.context
        ready = Prepared(self.gateway, self.provider, ctx, targets)
        if ready.not_drafted:
            self.refuse(run, ready.not_drafted)
        if ready.request is None:
            return
        asked = ready.request.targets
        print(f"\n{run.name}, table {asked[0].table.name}: asking {self.provider} for {n(len(asked), 'item')}; releasing "
              f"{n(len(ready.sent), 'piece')}, withholding {len(ready.withheld) + len(ready.request.held_back)}")
        for reason, sources in group_withheld(ready.withheld).items():
            print(f"  withheld {len(sources)} ({reason})")
        show_held_back([ready], "withheld")
        self.pace(ctx.settings["requests_per_minute"])
        self.requests += 1
        try:
            text, model = self.gateway.send(self.provider, md.SYSTEM_INSTRUCTIONS, ready.items, PURPOSE,
                                            model_levels={run.key: run.level})
        except RateLimited:
            self.stop(run, asked, "rate_limited", "the provider's rate limit was reached (HTTP 429)")
            return
        except GatewayBlocked as blocked:
            if not blocked.findings:                                   # refused or offline: every request would be
                self.stop(run, asked, "stopped", str(blocked))
                return
            found = ", ".join(sorted({f"{f['detector']} in {f.get('found_in', 'the answer')}" for f in blocked.findings}))
            self.refuse(run, [(t.key, f"{blocked} ({found})") for t in asked])
            return
        except SystemExit as e:                                        # no key, a refused key, no connection, no answer
            self.stop(run, asked, "stopped", f"the provider couldn't be used: {' '.join(str(e).split())}",
                      logged="the provider couldn't be used")
            return
        if self.gateway.responder is not None:
            model = STAND_IN
        outcomes, unasked = md.process_answer(ctx, ready.request, text, ready.released, self.provider, model,
                                              policy_sha(self.gateway))
        if unasked:
            print(f"  ignored {unasked} in the answer about items that weren't asked for")
        for o in outcomes:
            self.show(o)

    def stop(self, run: md.ModelRun, asked: list[md.Target], event: str, why: str, logged: str | None = None) -> None:
        self.stopped = why
        self.left += len(asked)
        md.log_line(self.project, event, run.key, run.level, md.dt.datetime.now(), drafted_by=self.provider,
                    items=len(asked), item_keys=[t.key for t in asked], reason=logged or why)

    def show(self, o: md.Outcome) -> None:
        if not o.drafted:
            self.not_drafted += 1
            print(f"[NOT DRAFTED] {quoted(o.key)}: {o.reason}")
            return
        if o.problems:
            self.failed_check += 1
        else:
            self.drafted += 1
        mark = "DRAFTED, BEST GUESS" if o.basis == "best_guess" else "DRAFTED"
        mark += "" if not o.problems else ", FAILS ITS CHECK"
        rests_on = "no evidence cited" if not o.cited else f"cited: {', '.join(o.cited)}"
        print(f"[{mark}] {quoted(o.key)}  ({rests_on})\n  {o.description}")
        for p in o.problems:
            print(f"  ERROR: {p.text}")
        for w in o.warnings:
            print(f"  WARNING: {w.text}")
        for c in o.conflicts:
            print(f"  CONFLICT for the owner to resolve: {c}")


def above_ceiling(gateway: Gateway, provider: str, run: md.ModelRun) -> str | None:
    if run.refused or may_receive(gateway.policy, provider, run.context.level):
        return run.refused
    return (f"the model's level {run.level} is above what may be sent to {provider} "
            f"({ceiling(gateway.policy, provider)})")


def pending_of(run: md.ModelRun, redraft: bool) -> tuple[list[md.Target], dict[str, int]]:
    """(the items that need a draft, how many saved drafts are in each state)."""
    pending, states = [], {}
    for t in run.targets:
        state = md.item_state(run.context, t.item)
        if state:
            states[state] = states.get(state, 0) + 1
        if md.needs_draft(state, redraft):
            pending.append(t)
    return pending, states


def draft(project: Project, gateway: Gateway, provider: str, runs: list[md.ModelRun], *, limit: int | None = None,
          redraft: bool = False, sleep=time.sleep, clock=time.monotonic) -> int:
    """Draft what the runs picked. The provider has been checked. Returns the exit code."""
    drafter = Drafter(project, gateway, provider, sleep=sleep, clock=clock)
    room = limit
    refused_models = 0
    for run in runs:
        why = above_ceiling(gateway, provider, run)
        if why:
            print(f"\n{run.name}: nothing drafted: {why}")
            md.log_line(project, "not_drafted", run.key, run.level, md.dt.datetime.now(), drafted_by=provider,
                        items=len(run.targets) + len(run.refused_items), reason=why)
            refused_models += 1
            continue
        if run.refused_items:
            drafter.refuse(run, run.refused_items)
        pending, states = pending_of(run, redraft)
        drafter.skipped += len(run.targets) - len(pending)
        if states.get(md.EDITED) and not redraft:
            print(f"{run.name}: {n(states[md.EDITED], 'draft')} edited by hand kept as is (--redraft drafts again)")
        if states.get(md.UNREADABLE) and not redraft:
            print(f"{run.name}: {n(states[md.UNREADABLE], 'draft file')} can't be read, so left alone: fix the file, or "
                  "use --redraft")
        if room is not None:
            pending, room = pending[:room], max(0, room - len(pending))
        if drafter.stopped:
            drafter.left += len(pending)
            continue
        drafter.model(run, pending)
    d = drafter
    print(f"\n{d.drafted} drafted and passing, {d.failed_check} drafted but failing their check, {d.not_drafted} not "
          f"drafted, {d.skipped} skipped (a draft is already saved), in {n(d.requests, 'request')}.")
    if d.stopped:
        print(f"Stopped: {d.stopped.rstrip('.')}. {n(d.left, 'item')} left; every finished draft is saved.\nRun the same command again "
              "later: items with a current draft are skipped.")
    if d.drafted or d.failed_check:
        print("Drafts are in drafts/powerbi/ (git-ignored), unsigned. See them with: python scripts/draft_model.py list")
    return 1 if d.stopped or d.not_drafted or d.failed_check or refused_models else 0


# ---------------------------------------------------------------- the dry run

def dry_run(gateway: Gateway, provider: str, runs: list[md.ModelRun], *, limit: int | None = None,
            redraft: bool = False) -> None:
    """What a real run would send, as counts. Prints no text from a model, sends nothing, saves nothing, logs nothing."""
    print(f"AI drafting for {provider} (dry run: nothing is sent, no model is called)")
    room = limit
    for run in runs:
        print(f"Model: {run.name}  level {run.level}" + (f" ({run.level_note})" if run.level_note else ""))
        why = above_ceiling(gateway, provider, run)
        if why:
            print(f"  Nothing would be drafted: {why}")
            continue
        kinds = {k: sum(1 for t in run.targets if t.kind == k) for k in KINDS}
        print(f"  Items to describe: {len(run.targets)} ({', '.join(n(c, k) for k, c in kinds.items())})")
        pending, states = pending_of(run, redraft)
        if states:
            print("  Saved drafts: " + ", ".join(f"{c} {s}" for s, c in sorted(states.items())))
        if run.refused_items:
            print(f"  Can't be drafted: {len(run.refused_items)} (a person is inside the name)")
        if room is not None:
            pending, room = pending[:room], max(0, room - len(pending))
        settings = run.context.settings
        ready = [Prepared(gateway, provider, run.context, c) for c in md.chunks(pending, settings["max_items_per_request"])]
        asked = [p for p in ready if p.request]
        per_table: dict[str, int] = {}
        for p in asked:
            name = p.request.table.name
            per_table[name] = per_table.get(name, 0) + len(p.request.targets)
        tables = ", ".join(f"{t} {n(c, 'item')}" for t, c in per_table.items())
        print(f"  Requests: {len(asked)}"
              + (f" ({tables}), at most {settings['requests_per_minute']} a minute" if asked else ""))
        if len(asked) > settings["max_requests_per_run"]:
            print(f"  One run stops after {settings['max_requests_per_run']} requests (max_requests_per_run)")
        sent: dict[str, int] = {}
        for p in asked:
            for i in p.sent:
                sent[i.kind] = sent.get(i.kind, 0) + 1
        print("  Would send: " + (", ".join(f"{k} {c}" for k, c in sent.items()) or "nothing"))
        for reason, sources in group_withheld([w for p in asked for w in p.withheld]).items():
            print(f"  Would withhold: {len(sources)} ({reason})")
        show_held_back(asked, "Would withhold:")
        dropped = [why for p in ready for _, why in p.not_drafted]
        for why in dict.fromkeys(dropped):
            print(f"  Would not draft: {dropped.count(why)} ({why})")
        basis = [md.may_cite(p.request, t, p.released) for p in asked for t in p.request.targets]
        print(f"  Evidence: {basis.count('own')} with their own dbt or catalog definition, {basis.count('related')} that share a word "
              f"with other evidence, {basis.count('none')} with none (best guesses)")
        for line in md.catalog_lines(run.context, [t for p in asked for t in p.request.targets]):
            print(f"  Catalog evidence: {line}")
    print(f"  {NEVER_SENT}, data values")


# ---------------------------------------------------------------- commands

def cmd_draft(args) -> int:
    responder = None
    if args.response_file:
        if not runtime.stand_ins_allowed():
            sys.exit("--response-file is for automated tests only (CI with COUNTERSIGN_OFFLINE=1). Nothing was drafted.")
        saved = Path(args.response_file).read_text(encoding="utf-8")
        responder = lambda system, prompt, model: saved  # noqa: E731
    project = Project()
    env = {k: v for k, v in os.environ.items() if k == "COUNTERSIGN_PROVIDER"} if args.dry_run else load_env()
    provider, source = choose_provider(args, env)
    try:
        gateway = Gateway(env=env, responder=responder)
        runs, problem = md.load_run(project, args.where, args.table, args.kind, args.include_passing)
        allowed = gateway.allowed_providers() if args.dry_run else []
    except SettingsError as e:
        sys.exit(f"{e}\nNothing was sent.")
    if problem:
        print(f"Nothing drafted: {problem}")
        return 0 if args.if_configured else 1
    if args.dry_run:
        if provider not in allowed:
            print(f"Nothing would be drafted: {provider if provider in PROVIDERS else 'that provider'} ({source}) isn't in "
                  f"adapters.ai_providers (allowed: {', '.join(allowed) or 'none'})")
            return 0 if args.if_configured else 1
        dry_run(gateway, provider, runs, limit=args.limit, redraft=args.redraft)
        return 0
    try:                      # before any evidence is gathered; send() checks again
        gateway.check_provider(provider, PURPOSE, model_levels={r.key: r.level for r in runs})
    except ProviderRefused as refused:
        sys.exit(refusal_message(refused, source))
    return draft(project, gateway, provider, runs, limit=args.limit, redraft=args.redraft)


def stale_reason(run: md.ModelRun, key: str) -> str:
    here = {item.key for _, item in md.model_items(run.context.model)}
    return ("the item changed since it was drafted: draft it again" if key in here
            else "the item isn't in the model any more")


def cmd_list(args) -> int:
    try:
        runs, problem = md.load_run(Project(), args.where)
    except SettingsError as e:
        sys.exit(str(e))
    if problem:
        print(f"Can't list drafts: {problem}")
        return 1
    shown = 0
    for run in runs:
        if run.refused:
            print(f"{run.name}: not checked: {run.refused}")
            continue
        for key, state, saved, path in md.saved_drafts(run):
            if args.stale and state != md.STALE:
                continue
            shown += 1
            why = f": {stale_reason(run, key)}" if state == md.STALE else ""
            basis = "" if saved is None else " best guess," if saved.get("basis") == "best_guess" else " cited,"
            print(f"[{state.upper()}] {quoted(key)} {basis} {path.name}{why}".replace("  ", " "))
    print(f"{n(shown, 'draft')}{' stale' if args.stale else ''}. None is signed.")
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("draft", help="Ask an AI model for descriptions, through the gateway")
    p.add_argument("--where", metavar="MODEL", help="only the model whose folder is MODEL")
    p.add_argument("--table", metavar="NAME", help="only this table's items")
    p.add_argument("--kind", action="append", choices=KINDS, help="only this kind (may be given more than once)")
    p.add_argument("--include-passing", action="store_true", help="also items whose description already passes")
    p.add_argument("--limit", type=int, metavar="N", help="at most N items")
    p.add_argument("--redraft", action="store_true", help="also items that already have a draft")
    p.add_argument("--provider", help=f"one of {', '.join(sorted(PROVIDERS))}; must be in adapters.ai_providers")
    p.add_argument("--dry-run", action="store_true", help="print counts only: nothing is sent, saved or logged")
    p.add_argument("--if-configured", action="store_true", help="for the pipeline, with --dry-run")
    p.add_argument("--response-file", help="automated tests only: a saved answer instead of a model")
    p.set_defaults(func=cmd_draft)
    p = sub.add_parser("list", help="Saved drafts and their state")
    p.add_argument("--where", metavar="MODEL", help="only the model whose folder is MODEL")
    p.add_argument("--stale", action="store_true", help="only stale drafts")
    p.set_defaults(func=cmd_list)
    args = parser.parse_args()
    if args.command == "draft":
        if args.limit is not None and args.limit < 1:
            parser.error("--limit must be at least 1")
        if args.if_configured and not args.dry_run:
            parser.error("--if-configured goes with --dry-run: the pipeline never calls a model")
    sys.exit(args.func(args))


if __name__ == "__main__":
    main()
