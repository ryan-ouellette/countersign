"""The sign-off ledger: governance/signoffs.jsonl, committed to git, append-only and chained.

One JSON object per line. Each entry stores `prev`, the hash of the line before it (the first entry
stores GENESIS), so editing, deleting or reordering any past line breaks the chain from that point
on, and verify_chain() reports where. The hash covers the whole line as stored, so every field in an
entry, signer_role included, is protected by the entry after it.

Known limit: the newest entry has no entry after it, so an edit to the last line is not caught by
the chain. Git history is the anchor for that line (the ledger is committed after each sign-off);
an external anchor such as a signed tag would close the gap and is not built yet.

Entry formats (verify_entries() checks them):
    schema 1   no "schema" key: the 55 entries written before signer roles. No signer_role.
    schema 2   "schema": 2 and "signer_role", one of ROLES. Every entry from the first schema 2
               entry on must be schema 2, so a role can't be dropped later.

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

SCHEMA = 2                       # written on every new entry
SCHEMAS = (1, 2)
ROLES = ("Business Analyst", "Business Owner", "Product Owner")   # the only roles that can ever sign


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


def entry_problems(numbered: list[tuple[int, dict]]) -> list[str]:
    """Format problems in (line number, entry) pairs, in ledger order. See the module docstring."""
    problems = []
    seen_schema_2 = None
    for number, entry in numbered:
        schema = entry.get("schema", 1)
        role = entry.get("signer_role")
        if schema not in SCHEMAS:
            problems.append(f"line {number}: unknown schema {schema!r} (known: {', '.join(map(str, SCHEMAS))})")
            continue
        if schema == 1:
            if seen_schema_2 is not None:
                problems.append(f"line {number}: an entry without a schema (no signer role) after the schema 2 "
                                f"entry on line {seen_schema_2}; every entry from then on must record a role")
            if "signer_role" in entry:
                problems.append(f"line {number}: signer_role on an entry without a schema")
        else:
            seen_schema_2 = seen_schema_2 or number
            if not role:
                problems.append(f"line {number}: schema 2 entry without a signer_role")
        if role and role not in ROLES:
            problems.append(f"line {number}: signer_role {role!r} is not one of {', '.join(ROLES)}")
    return problems


def verify_entries(path: Path) -> list[str]:
    """Every entry-format problem in the ledger (schema and signer role). Empty means all entries are valid.
    Roles are checked against the fixed list of roles, never against today's signers.yml."""
    return entry_problems([(line.number, line.entry) for line in read_lines(path) if line.entry is not None])


def append(path: Path, new_entries: list[dict]) -> list[dict]:
    """Chain and append entries. Refuses to write onto a broken chain or an invalid entry, old or new."""
    problems = verify_chain(path)
    if problems:
        raise LedgerError("The ledger chain is broken, so nothing was written: " + "; ".join(problems))
    lines = read_lines(path)
    numbered = [(line.number, line.entry) for line in lines if line.entry is not None]
    last = lines[-1].number if lines else 0
    numbered += [(last + i, e) for i, e in enumerate(new_entries, start=1)]
    problems = entry_problems(numbered)
    if problems:
        raise LedgerError("Invalid ledger entries, so nothing was written: " + "; ".join(problems))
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
