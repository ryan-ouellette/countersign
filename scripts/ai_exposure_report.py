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


def build(entries: list[dict], gateway: Gateway, log_path: Path, since: str | None) -> str:
    out = ["# AI exposure report", ""]
    out.append(f"Generated {dt.datetime.now().isoformat(timespec='seconds')} from "
               f"`{log_path.relative_to(PROJECT_ROOT).as_posix() if log_path.is_relative_to(PROJECT_ROOT) else log_path}`"
               + (f", entries since {since}." if since else "."))
    if not entries:
        out += ["", "No AI activity has been logged yet."]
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
    Path(args.out).write_text(report, encoding="utf-8")
    print(f"{len(entries)} log entries summarized. Report written to "
          f"{Path(args.out).resolve().relative_to(PROJECT_ROOT).as_posix() if Path(args.out).resolve().is_relative_to(PROJECT_ROOT) else args.out}")


if __name__ == "__main__":
    main()
