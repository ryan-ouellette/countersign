"""The sign-off ledger: governance/signoffs.jsonl, committed to git, append-only and chained.

One JSON object per line. Each entry stores `prev`, the hash of the line before it (the first entry
stores GENESIS), so editing, deleting or reordering any past line breaks the chain from that point
on, and verify_chain() reports where.

An item's status comes from its latest entry:
    signed                        latest entry is a sign whose fingerprint matches the item today
    signed under an older rubric  as above, but signed when the rubric had a lower version
    edited since signing          latest entry is a sign, but the item's fingerprint has changed
    revoked                       latest entry is a revoke
    unsigned                      no entry
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from .fingerprint import sha256_text

GENESIS = "sha256:" + "0" * 64
REQUIRED_FIELDS = ("item", "action", "fingerprint", "signer", "git_name", "git_email",
                   "signed_on", "signed_at", "rubric_version", "rubric_hash", "prev")

SIGNED = "signed"
OLDER_RUBRIC = "signed under an older rubric"
EDITED = "edited since signing"
REVOKED = "revoked"
UNSIGNED = "unsigned"
STATUSES = (SIGNED, OLDER_RUBRIC, EDITED, REVOKED, UNSIGNED)
COUNTS_AS_SIGNED = (SIGNED, OLDER_RUBRIC)


class LedgerError(RuntimeError):
    pass


@dataclass
class Line:
    number: int          # 1-based line number in the file
    raw: str             # the line exactly as stored, without its line ending
    entry: dict | None   # None when the line is not valid JSON
    error: str | None = None


def line_hash(raw: str) -> str:
    return sha256_text(raw)


def serialize(entry: dict) -> str:
    return json.dumps(entry, sort_keys=True, ensure_ascii=False, separators=(", ", ": "))


def read_lines(path: Path) -> list[Line]:
    if not path.exists():
        return []
    lines = []
    text = path.read_bytes().decode("utf-8")
    for number, raw in enumerate(text.split("\n"), start=1):
        raw = raw.rstrip("\r")       # git may check the file out with Windows line endings
        if not raw.strip():
            continue
        try:
            entry = json.loads(raw)
            lines.append(Line(number, raw, entry if isinstance(entry, dict) else None,
                              None if isinstance(entry, dict) else "not a JSON object"))
        except json.JSONDecodeError as e:
            lines.append(Line(number, raw, None, f"not valid JSON ({e.msg})"))
    return lines


def entries(path: Path) -> list[dict]:
    return [line.entry for line in read_lines(path) if line.entry is not None]


def verify_chain(path: Path) -> list[str]:
    """Every break in the chain, as plain-language problems. Empty means the chain is intact."""
    problems = []
    expected = GENESIS
    for line in read_lines(path):
        if line.entry is None:
            problems.append(f"line {line.number}: {line.error}")
        else:
            missing = [f for f in REQUIRED_FIELDS if f not in line.entry]
            if missing:
                problems.append(f"line {line.number}: missing {', '.join(missing)}")
            if line.entry.get("prev") != expected:
                problems.append(f"line {line.number}: chain broken (prev does not match the hash of the line "
                                f"before it; a past entry was edited, removed or reordered)")
        expected = line_hash(line.raw)
    return problems


def append(path: Path, new_entries: list[dict]) -> list[dict]:
    """Chain and append entries. Refuses to write onto a broken chain."""
    problems = verify_chain(path)
    if problems:
        raise LedgerError("The ledger chain is broken, so nothing was written: " + "; ".join(problems))
    lines = read_lines(path)
    prev = line_hash(lines[-1].raw) if lines else GENESIS
    written, out = [], []
    for entry in new_entries:
        chained = {**{k: v for k, v in entry.items() if k != "prev"}, "prev": prev}
        raw = serialize(chained)
        out.append(raw)
        written.append(chained)
        prev = line_hash(raw)
    path.parent.mkdir(parents=True, exist_ok=True)
    existing = path.read_bytes().decode("utf-8") if path.exists() else ""
    if existing and not existing.endswith("\n"):
        existing += "\n"
    with path.open("w", encoding="utf-8", newline="\n") as f:
        f.write(existing + "".join(r + "\n" for r in out))
    return written


def latest_by_item(all_entries: list[dict]) -> dict[str, dict]:
    latest = {}
    for entry in all_entries:
        if "item" in entry:
            latest[entry["item"]] = entry
    return latest


def status_of(current_fingerprint: str, latest: dict | None, rubric_version: int) -> str:
    if latest is None:
        return UNSIGNED
    if latest.get("action") == "revoke":
        return REVOKED
    if latest.get("fingerprint") != current_fingerprint:
        return EDITED
    if int(latest.get("rubric_version") or 0) < int(rubric_version or 0):
        return OLDER_RUBRIC
    return SIGNED
