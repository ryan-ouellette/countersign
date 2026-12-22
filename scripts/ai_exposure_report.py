"""Summarize what AI has been shown, from the gateway's audit log, as a report you can hand to a reviewer.

Reads governance/ai_gateway_log.jsonl (every request to a model and every answer to an MCP agent) and
writes governance/ai_exposure_report.md: who received content, what kinds and sensitivity levels, what was
withheld and why, and every block. Each request's full text stays on this machine in the log, with a
SHA-256 fingerprint so a reviewer can confirm the log entry matches what was sent.

Usage (from the project root):
    python scripts/ai_exposure_report.py
    python scripts/ai_exposure_report.py --since 2026-11-01
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from ai_gateway import LEVELS, Gateway  # noqa: E402

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SAFETY_REPORT = PROJECT_ROOT / "governance" / "ai_safety_report.json"
DEFAULT_OUT = PROJECT_ROOT / "governance" / "ai_exposure_report.md"


def load(log_path: Path, since: str | None) -> list[dict]:
    if not log_path.exists():
        return []
    entries = [json.loads(line) for line in log_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    return [e for e in entries if not since or e.get("at", "") >= since]


def table(headers: list[str], rows: list[list]) -> str:
    lines = ["| " + " | ".join(headers) + " |", "|" + "|".join("---" for _ in headers) + "|"]
    lines += ["| " + " | ".join(str(c) for c in row) + " |" for row in rows]
    return "\n".join(lines)


GENERATED = "Generated "                     # the line that changes on every run; left out when comparing
SCAN_SOURCES = ("powerbi", "service_scan")   # source types a Service scan's pieces would carry
RULE_SOURCES = ("service_rules",)            # source type Service rule findings would carry (C3); nothing sends any


def service_scan_section(entries: list[dict]) -> list[str]:
    """The Power BI Service scan: which adapter, the latest saved scan, and how much of any scan reached AI.
    Every number comes from the saved scan file or the audit log, by code."""
    from countersign_core import scan_store
    from countersign_core.service_scan import content_fingerprint, identity_patterns_for, text_identities
    from countersign_core.project import Project
    from countersign_core.settings import SettingsError, load_setting
    project = Project()
    out = ["", "## Power BI Service scan", ""]
    try:
        adapter = load_setting(project, "adapters.service_scanner")
    except SettingsError as e:
        return out + [f"The adapter can't be read ({e.problems[0] if e.problems else e}), so no scan runs."]
    out.append(f"Adapter (`organization.yml`, `adapters.service_scanner`): {adapter}.")
    out.append("Real tenant client (`scripts/powerbi_admin_api.py`): built; "
               + ("this adapter uses it, only when someone runs `scan_service.py --live` by hand"
                  if adapter == "powerbi_admin_api" else "not in use") + ". It never runs in CI or the pipeline.")
    latest = scan_store.latest(project) if adapter != "none" else None
    if latest:
        state = "complete" if latest.get("complete") is True else "incomplete"
        state += ", changed-only" if latest.get("kind") == "changed" else ", full scan"
        kind = ", a stand-in (the made-up fixture tenant)" if latest.get("stand_in") else ""
        # The content fingerprint, not the run ID: two scans of an unchanged tenant leave this report unchanged.
        # Run IDs stay in the scan store (python scripts/scan_service.py --list).
        try:
            inside = (f" and {len(text_identities(latest.get('result') or {}, identity_patterns_for(project)))} values "
                      "with a person inside text")
        except SettingsError as e:
            inside = f" (values with a person inside text not checked: {e.problems[0] if e.problems else e})"
        out.append(f"Latest saved scan: content fingerprint {content_fingerprint(latest)} ({state}{kind}): "
                   f"{latest['counts']['workspaces']} workspaces, {latest['counts']['people']} people{inside} "
                   "classified restricted, never sent to AI. Run IDs: `python scripts/scan_service.py --list`.")
    elif adapter != "none":
        out.append("No saved scan yet.")
    sent = sum(n for e in entries if e.get("direction") != "inbound"
               for source, n in (e.get("sent_by_source_type") or {}).items() if str(source).startswith(SCAN_SOURCES))
    out.append(f"Pieces from a Service scan delivered to AI: **{sent}** (counted from the audit log). "
               "Nothing in Countersign sends scan content to AI yet.")
    findings = sum(n for e in entries if e.get("direction") != "inbound"
                   for source, n in (e.get("sent_by_source_type") or {}).items() if str(source).startswith(RULE_SOURCES))
    out.append(f"Service rule findings delivered to AI: **{findings}** (counted from the audit log). Nothing in "
               "Countersign sends findings to AI.")
    return out


def model_writes_section(project=None) -> list[str]:
    """What Countersign wrote into Power BI model files (C7), counted from the committed write log. No AI is involved."""
    from countersign_core.model_write_log import counts, read_log
    from countersign_core.project import Project
    project = project or Project()
    out = ["", "## Writes to Power BI models", ""]
    entries, problem = read_log(project)
    if problem:
        return out + [f"Not checked: {problem}."]
    n = counts(entries)

    def others(endings: int, links: int) -> str:
        return f", {endings} metric endings, {links} metric links" if endings or links else ""

    written, undone = others(n["endings"], n["links"]), others(n["endings_put_back"], n["links_put_back"])
    signed = "descriptions and metric links a person signed, and the metric endings built from those links," if written or undone \
        else "descriptions a person signed"
    return out + [f"Writes: **{n['writes']}** ({n['descriptions']} descriptions{written}). Undos: **{n['undos']}** "
                  f"({n['put_back']} descriptions{undone}). Refusals: {n['refusals']}. Counted from `{project.rel(project.model_writes_log)}`. Only "
                  f"{signed} are written, by a person, and no AI takes part."]


def catalog_writes_section(project=None) -> list[str]:
    """What Countersign wrote into the catalog (C8d), counted from the committed write log. No AI is involved."""
    from countersign_core.catalog_write_log import counts, read_log
    from countersign_core.project import Project
    project = project or Project()
    out = ["", "## Writes to the catalog", ""]
    entries, problem = read_log(project)
    if problem:
        return out + [f"Not checked: {problem}."]
    n = counts(entries)
    return out + [f"Writes: **{n['writes']}** ({n['fields']} fields). Undos: **{n['undos']}** ({n['put_back']} fields). Not known: "
                  f"{n['not_known']}. Refusals: {n['refusals']}. Counted from `{project.rel(project.catalog_writes_log)}`. Only text "
                  "a person signed is written, by a person, and no AI takes part."]


def build(entries: list[dict], gateway: Gateway, log_path: Path, since: str | None) -> str:
    out = ["# AI exposure report", ""]
    out.append(f"{GENERATED}{dt.datetime.now().isoformat(timespec='seconds')} from "
               f"`{log_path.relative_to(PROJECT_ROOT).as_posix() if log_path.is_relative_to(PROJECT_ROOT) else log_path}`"
               + (f", entries since {since}." if since else "."))
    if not entries:
        out += ["", "No AI activity has been logged yet."] + service_scan_section(entries) + model_writes_section() + catalog_writes_section()
        return "\n".join(out) + "\n"
    out.append(f"Period covered: {entries[0]['at']} to {entries[-1]['at']} ({len(entries)} log entries).")
    if SAFETY_REPORT.exists():
        s = json.loads(SAFETY_REPORT.read_text(encoding="utf-8"))
        out.append(f"Latest leak tests (`scripts/check_ai_safety.py`): {s['passed']} of {s['total']} passed "
                   f"at {s['checked_at']}.")

    outbound = [e for e in entries if e.get("direction") != "inbound"]
    inbound = [e for e in entries if e.get("direction") == "inbound"]

    # who received what, and was it within the ceiling
    by_audience: dict[str, list[dict]] = defaultdict(list)
    for e in outbound:
        by_audience[e["provider"]].append(e)
    rows, breaches = [], []
    for audience, es in sorted(by_audience.items()):
        decisions = Counter(e["decision"] for e in es)
        levels = Counter()
        for e in es:
            if e["decision"] in ("sent", "released", "released_with_items_blocked"):
                levels.update(e.get("sent_by_sensitivity") or {})
        highest = max((lvl for lvl in levels if lvl in LEVELS), key=LEVELS.index, default="none")
        ceiling = gateway._ceiling(audience)
        within = highest == "none" or LEVELS.index(highest) <= LEVELS.index(ceiling)
        if not within:
            breaches.append(audience)
        rows.append([audience, len(es), decisions.get("sent", 0) + decisions.get("released", 0)
                     + decisions.get("released_with_items_blocked", 0),
                     decisions.get("blocked_request", 0), decisions.get("blocked_response", 0),
                     decisions.get("blocked_provider", 0), highest, ceiling, "yes" if within else "**NO**"])
    out += ["", "## Who received content", "",
            "Model providers receive requests from Countersign; `mcp_agent` is any agent calling Countersign's "
            "MCP server. The ceiling is the current policy's limit for that audience.", "",
            table(["Audience", "Calls", "Delivered", "Blocked before sending", "Answer discarded",
                   "Refused (provider not allowed)", "Highest level delivered", "Ceiling", "Within ceiling"], rows)]
    if breaches:
        out += ["", f"**Attention:** content above the current ceiling was delivered to {', '.join(breaches)}. "
                "The policy may have been tightened since; compare policy fingerprints below."]

    # requests that may have gone out but brought no answer back
    unanswered = Counter((e["provider"], e["decision"]) for e in outbound
                         if e["decision"] in ("rate_limited", "call_failed"))
    if unanswered:
        out += ["", "## Requests with no answer", "",
                "The provider's rate limit was reached (`rate_limited`) or the call failed (`call_failed`: no key, a "
                "refused key, no connection). The content may have reached the provider; it isn't counted as delivered.", "",
                table(["Audience", "Decision", "Times"], [[p, d, n] for (p, d), n in sorted(unanswered.items())])]

    # providers the gateway refused (adapters.ai_providers in organization.yml), by reason
    refusals = Counter((e["provider"], e.get("refused_because", "unknown reason"))
                       for e in outbound if e["decision"] == "blocked_provider")
    if refusals:
        out += ["", "## Provider refusals", "",
                "Calls the gateway refused before anything was sent, because the provider isn't built or isn't "
                "listed in `adapters.ai_providers` (`governance/organization.yml`). Reasons: `not_allowed` (not on "
                "the list), `none_allowed` (the list is empty), `unknown` (not a provider Countersign knows), "
                "`settings_invalid` (the setting couldn't be read).", "",
                table(["Provider", "Reason", "Times"],
                      [[prov, reason, n] for (prov, reason), n in sorted(refusals.items(), key=lambda kv: (-kv[1], kv[0]))])]

    # what kinds of content
    delivered = [e for e in outbound if e["decision"] in ("sent", "released", "released_with_items_blocked")]
    kinds, levels, sources = Counter(), Counter(), Counter()
    for e in delivered:
        kinds.update(e.get("sent_by_kind") or {})
        levels.update(e.get("sent_by_sensitivity") or {})
        sources.update(e.get("sent_by_source_type") or {})
    out += ["", "## What was delivered", "",
            table(["Kind of content", "Pieces"], sorted(kinds.items(), key=lambda kv: -kv[1])), "",
            table(["Sensitivity", "Pieces"], [[lvl, levels.get(lvl, 0)] for lvl in LEVELS]), "",
            table(["Source", "Pieces"], sorted(sources.items(), key=lambda kv: -kv[1]))]
    out.append("")
    out.append(f"Sample data values delivered: **{kinds.get('sample_values', 0)}**.")

    # what was held back
    withheld = Counter()
    for e in outbound:
        for w in e.get("withheld") or []:
            withheld[(w["kind"], w["sensitivity"], w["reason"])] += 1
    if withheld:
        out += ["", "## What was withheld", "",
                table(["Kind", "Sensitivity", "Reason", "Times"],
                      [[k, s, r, n] for (k, s, r), n in sorted(withheld.items(), key=lambda kv: -kv[1])])]

    # every block, individually
    blocks = [e for e in entries if str(e.get("decision", "")).startswith("blocked")
              or e.get("decision") == "released_with_items_blocked"]
    if blocks:
        rows = []
        for e in blocks:
            for f in e.get("findings") or [{}]:
                rows.append([e["at"], e["decision"], e["provider"], e.get("purpose", ""),
                             f.get("detector", ""), f.get("match", ""), f.get("found_in", "")])
        out += ["", "## Blocks", "", "Matches are masked; the log never stores the full value.", "",
                table(["When", "Decision", "Audience", "Purpose", "Detector", "Match", "Found in"], rows)]
    else:
        out += ["", "## Blocks", "", "No sensitive-looking content was detected in any request, answer or draft."]

    if inbound:
        accepted = sum(e["decision"] == "accepted" for e in inbound)
        out += ["", "## Content agents sent in", "",
                f"{len(inbound)} submissions scanned: {accepted} accepted, {len(inbound) - accepted} rejected."]

    out += service_scan_section(entries) + model_writes_section() + catalog_writes_section()

    policies = Counter(e.get("policy_sha256") for e in outbound if e.get("policy_sha256"))
    out += ["", "## Policy versions in effect", "",
            table(["Policy fingerprint", "Log entries"], policies.most_common()), "",
            "To verify a request: its `prompt_sha256` in the log is the SHA-256 of the system instructions "
            "followed by the prompt text stored with it."]
    return "\n".join(out) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--since", help="Only entries on or after this date (YYYY-MM-DD)")
    parser.add_argument("--out", default=str(DEFAULT_OUT), help="Where to write the report")
    args = parser.parse_args()
    gateway = Gateway(env={})
    entries = load(gateway.log_path, args.since)
    report = build(entries, gateway, gateway.log_path, args.since)
    from countersign_core.quiet_write import write_text_if_changed
    written = write_text_if_changed(Path(args.out), report, ignore_prefixes=(GENERATED,))
    print(f"{len(entries)} log entries summarized. Report {'written to' if written else 'unchanged (nothing but the time would change):'} "
          f"{Path(args.out).resolve().relative_to(PROJECT_ROOT).as_posix() if Path(args.out).resolve().is_relative_to(PROJECT_ROOT) else args.out}")


if __name__ == "__main__":
    main()
