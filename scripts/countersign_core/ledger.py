"""The sign-off ledger's rules: append-only and chained, the same for every ledger store.

Where the lines are kept is the ledger store's job (ledger_store.py: governance/signoffs.jsonl today, picked
by adapters.ledger_store in governance/organization.yml). This module never opens a file and never imports
a store: every function here takes the store it is given, so all stores share one set of rules and write
the same bytes. A store can only read lines and append them; nothing can edit or delete one.

One JSON object per line. Each entry stores `prev`, the hash of the line before it (the first entry
stores GENESIS), so editing, deleting or reordering any past line breaks the chain from that point
on, and verify_chain() reports where. The hash covers the whole line as stored, so every field in an
entry, signer_role and section included, is protected by the entry after it.

Known limit: the newest entry has no entry after it, so an edit to the last line is not caught by
the chain. For the jsonl store, git history is the anchor for that line: `sign.py check-append` checks that
every committed version of the ledger, and the working file, only added lines to the one before. A
database store will record its head() in an outside anchor instead (not built).

Entry formats (verify_entries() checks them). Older entries are never rewritten:
    schema 1   no "schema" key: the 55 entries written before signer roles. No signer_role, no section;
               counts as section metadata.
    schema 2   "schema": 2 and "signer_role", one of ROLES. No section; counts as section metadata.
    schema 3   every new entry (L3): "section" too, one of SECTIONS. Only fields from SCHEMA_3_FIELDS.
               metadata: action and method sign or revoke, a signer_role from ROLES, a revoke has a reason.
               service_governance and waivers: no approved entry format yet, so any such entry fails.
               Bulk sign-off (R-093): every entry of a batch also has batch_id and batch_size, and batch_exception: true
               when the signer added the item back on purpose. batch_problems() has the rules. A single sign-off has none
               of the three. Only signing.commit_batch writes them (docs/plans/bulk_signoff.md).
Schema numbers never go down from one entry to the next, so a later entry can't drop its role or section.
Only people's decisions go in the ledger (sign-offs and revokes today; waivers and attestations later).
Rule results, scans and findings never do: the closed field list leaves nowhere to put them.

An item's status comes from its latest entry in its section (metadata for everything signed today):
    signed                        latest entry is a sign whose fingerprint matches the item today
    signed under an older rubric  as above, but signed when the rubric had a lower version
    edited since signing          latest entry is a sign, but the item's fingerprint has changed
    revoked                       latest entry is a revoke
    unsigned                      no entry
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import TYPE_CHECKING

from .fingerprint import sha256_text

if TYPE_CHECKING:                     # only for type hints: this module never imports a store at run time
    from .ledger_store import LedgerStore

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

SCHEMA = 3                       # written on every new entry
SCHEMAS = (1, 2, 3)
METADATA = "metadata"
SECTIONS = (METADATA, "service_governance", "waivers")   # one ledger, separated by section
WRITABLE_SECTIONS = (METADATA,)                          # the others wait for an approved entry format
SECTION_ACTIONS = {METADATA: ("sign", "revoke")}         # what a person can decide in each section
SCHEMA_3_FIELDS = REQUIRED_FIELDS + ("kind", "schema", "section", "method", "signer_role",
                                     "tests_passed", "tests_warned", "reason", "note")
BATCH_FIELDS = ("batch_id", "batch_size", "batch_exception")   # only on the entries of a bulk sign-off (R-093)
BATCH_ID = re.compile(r"batch:[0-9a-f]{16}")
BATCH_SHARED = ("signer", "signer_role", "git_name", "git_email", "signed_on", "signed_at", "rubric_version", "rubric_hash")
ROLES = ("Business Analyst", "Business Owner", "Product Owner")   # the only roles that can ever sign


class LedgerError(RuntimeError):
    pass


class LedgerConflict(LedgerError):
    """The ledger's head moved between planning and appending: someone else wrote an entry. Plan again."""


@dataclass
class Line:
    number: int          # 1-based line number in the store
    raw: str             # the line exactly as stored, without its line ending
    entry: dict | None   # None when the line is not valid JSON
    error: str | None = None


def line_hash(raw: str) -> str:
    return sha256_text(raw)


def serialize(entry: dict) -> str:
    return json.dumps(entry, sort_keys=True, ensure_ascii=False, separators=(", ", ": "))


def parse_line(number: int, raw: str) -> Line:
    """One stored line as a Line. Every store reports a bad line the same way."""
    try:
        entry = json.loads(raw)
    except json.JSONDecodeError as e:
        return Line(number, raw, None, f"not valid JSON ({e.msg})")
    if not isinstance(entry, dict):
        return Line(number, raw, None, "not a JSON object")
    return Line(number, raw, entry)


def head_of(lines: list[Line]) -> str:
    """The hash of the newest line, or GENESIS for an empty ledger: what the next entry's prev must be."""
    return line_hash(lines[-1].raw) if lines else GENESIS


def entries(store: "LedgerStore") -> list[dict]:
    return [line.entry for line in store.read_lines() if line.entry is not None]


def chain_problems(lines: list[Line]) -> list[str]:
    """Every break in the chain, as plain-language problems. Empty means the chain is intact."""
    problems = []
    expected = GENESIS
    for line in lines:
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


def verify_chain(store: "LedgerStore") -> list[str]:
    return chain_problems(store.read_lines())


def section_of(entry: dict) -> str:
    """The section an entry belongs to. Entries before schema 3 have none and count as metadata."""
    return entry.get("section", METADATA) if entry.get("schema", 1) >= 3 else METADATA


def _schema_3_problems(number: int, entry: dict) -> list[str]:
    problems = []
    section = entry.get("section")
    if section is None:
        return [f"line {number}: schema 3 entry without a section"]
    if section not in SECTIONS:
        return [f"line {number}: unknown section {section!r} (known: {', '.join(SECTIONS)})"]
    if section not in WRITABLE_SECTIONS:
        return [f"line {number}: section {section} has no approved entry format yet"]
    problems += _batch_field_problems(number, entry)
    unknown = sorted(f for f in entry if f not in SCHEMA_3_FIELDS and f not in BATCH_FIELDS)
    if unknown:
        problems.append(f"line {number}: {', '.join(unknown)} not allowed in a schema 3 entry; the ledger records "
                        f"people's decisions only, never rule results or findings")
    actions = SECTION_ACTIONS[section]
    if entry.get("action") not in actions:
        problems.append(f"line {number}: action {entry.get('action')!r} is not allowed in section {section} "
                        f"(allowed: {', '.join(actions)})")
    if entry.get("method") not in actions:
        problems.append(f"line {number}: method {entry.get('method')!r} is not allowed in a schema 3 {section} "
                        f"entry (allowed: {', '.join(actions)})")
    if not entry.get("signer_role"):
        problems.append(f"line {number}: schema 3 entry without a signer_role")
    if entry.get("action") == "revoke" and not str(entry.get("reason") or "").strip():
        problems.append(f"line {number}: a revoke without a reason")
    return problems


def batch_id(head: str, batch: list[dict]) -> str:
    """A batch's ID, worked out from the ledger's head before it and its items and fingerprints in order, so the same ID can
    never stand for another batch."""
    return "batch:" + sha256_text(json.dumps([head, [[e.get("item"), e.get("fingerprint")] for e in batch]],
                                             ensure_ascii=False)).removeprefix("sha256:")[:16]


def batch_note(entry: dict | None) -> str:
    """", in batch:..." for an item signed in a batch, else nothing."""
    return f", in {entry['batch_id']}" if entry and entry.get("batch_id") else ""


def batch_line(all_entries: list[dict]) -> str | None:
    """"Batches: 1 (34 items, 1 added back on purpose)", or None when nothing was signed in bulk."""
    batched = [e for e in all_entries if e.get("batch_id")]
    if not batched:
        return None
    added = sum(1 for e in batched if e.get("batch_exception"))
    return (f"Batches: {len({e['batch_id'] for e in batched})} ({len(batched)} items"
            + (f", {added} added back on purpose" if added else "") + ")")


def _batch_field_problems(number: int, entry: dict) -> list[str]:
    """What one entry's batch fields must look like on their own."""
    found = [f for f in BATCH_FIELDS if f in entry]
    if not found:
        return []
    if "batch_id" not in entry or "batch_size" not in entry:
        return [f"line {number}: {', '.join(found)} without {'batch_id' if 'batch_id' not in entry else 'batch_size'}; "
                f"every entry of a batch has both"]
    problems = []
    if entry.get("action") != "sign":
        problems.append(f"line {number}: batch fields on a {entry.get('action')}; only sign-offs are made in a batch")
    if not isinstance(entry["batch_id"], str) or not BATCH_ID.fullmatch(entry["batch_id"]):
        problems.append(f"line {number}: batch_id isn't a batch ID")
    size = entry["batch_size"]
    if not isinstance(size, int) or isinstance(size, bool) or size < 1:
        problems.append(f"line {number}: batch_size must be a whole number of at least 1")
    if "batch_exception" in entry and entry["batch_exception"] is not True:
        problems.append(f"line {number}: batch_exception is either true or left out")
    return problems


def batch_problems(numbered: list[tuple[int, dict]]) -> list[str]:
    """Rules across the entries of each batch: consecutive, as many as batch_size says, one signer, time and rubric, no item
    twice, and the ID that belongs to exactly these entries. Entries need their prev."""
    runs: list[list[tuple[int, dict]]] = []
    last = None
    for number, entry in numbered:
        name = entry.get("batch_id")
        if name is not None and name == last:
            runs[-1].append((number, entry))
        elif name is not None:
            runs.append([(number, entry)])
        last = name
    problems, seen = [], []
    for run in runs:
        first, entries_ = run[0][0], [e for _, e in run]
        name, size = entries_[0]["batch_id"], entries_[0].get("batch_size")
        if name in seen:
            problems.append(f"line {first}: {name} is used again; a batch's entries are consecutive, and its ID is used once")
            continue
        seen.append(name)
        if any(e.get("batch_size") != len(run) for e in entries_):
            problems.append(f"line {first}: {name} has {len(run)} entries, but batch_size says {size}")
        mixed = [f for f in BATCH_SHARED if any(e.get(f) != entries_[0].get(f) for e in entries_)]
        if mixed:
            problems.append(f"line {first}: {name} mixes {', '.join(mixed)}; one person signs a batch at one moment")
        items = [e.get("item") for e in entries_]
        if any(items.count(i) > 1 for i in items):
            problems.append(f"line {first}: {name} signs an item twice")
        if name != batch_id(entries_[0].get("prev"), entries_):
            problems.append(f"line {first}: {name} doesn't belong to these entries (its ID is worked out from the ledger before "
                            f"it and its items and fingerprints)")
    return problems


def entry_problems(numbered: list[tuple[int, dict]]) -> list[str]:
    """Format problems in (line number, entry) pairs, in ledger order. See the module docstring."""
    problems = []
    highest, highest_line = 1, None
    for number, entry in numbered:
        schema = entry.get("schema", 1)
        role = entry.get("signer_role")
        if schema not in SCHEMAS or isinstance(schema, bool):
            problems.append(f"line {number}: unknown schema {schema!r} (known: {', '.join(map(str, SCHEMAS))})")
            continue
        if schema < highest:
            problems.append(f"line {number}: a schema {schema} entry after the schema {highest} entry on line "
                            f"{highest_line}; schema numbers never go down, so a later entry can't drop its "
                            f"role or section")
        elif schema > highest:
            highest, highest_line = schema, number
        if schema < 3 and "section" in entry:
            problems.append(f"line {number}: section on a schema {schema} entry (sections start at schema 3)")
        if schema < 3 and any(f in entry for f in BATCH_FIELDS):
            problems.append(f"line {number}: batch fields on a schema {schema} entry (batches start at schema 3)")
        if schema == 1:
            if "signer_role" in entry:
                problems.append(f"line {number}: signer_role on an entry without a schema")
        elif schema == 2:
            if not role:
                problems.append(f"line {number}: schema 2 entry without a signer_role")
        else:
            problems += _schema_3_problems(number, entry)
        if role and role not in ROLES:
            problems.append(f"line {number}: signer_role {role!r} is not one of {', '.join(ROLES)}")
    return problems + batch_problems(numbered)


def new_entry_problems(new_entries: list[dict]) -> list[str]:
    """New entries are always written in today's format (schema 3); older formats are only ever read."""
    return [f"new entry {i}: schema {e.get('schema', 1)!r}; new entries are written as schema {SCHEMA}"
            for i, e in enumerate(new_entries, start=1) if e.get("schema", 1) != SCHEMA]


def lines_problems(lines: list[Line]) -> list[str]:
    """Chain and entry-format problems together: what a store checks before it appends anything."""
    return chain_problems(lines) + entry_problems([(line.number, line.entry) for line in lines
                                                   if line.entry is not None])


def verify_entries(store: "LedgerStore") -> list[str]:
    """Every entry-format problem in the ledger (schema and signer role). Empty means all entries are valid.
    Roles are checked against the fixed list of roles, never against today's signers.yml."""
    return entry_problems([(line.number, line.entry) for line in store.read_lines() if line.entry is not None])


def digest(store: "LedgerStore") -> str:
    """SHA-256 of every stored line, in order: changes when anything in the ledger changes."""
    return sha256_text("\n".join(line.raw for line in store.read_lines()))


def chained_lines(head: str, new_entries: list[dict]) -> tuple[list[str], list[dict]]:
    """The new entries as finished lines, chained from head. Every store stores exactly these bytes."""
    prev, raws, written = head, [], []
    for entry in new_entries:
        chained = {**{k: v for k, v in entry.items() if k != "prev"}, "prev": prev}
        raw = serialize(chained)
        raws.append(raw)
        written.append(chained)
        prev = line_hash(raw)
    return raws, written


def append(store: "LedgerStore", new_entries: list[dict], expected_head: str) -> list[dict]:
    """Chain and append entries through the store. Refuses (writes nothing) when the ledger's head is no
    longer expected_head (the head the caller planned against), when the chain is broken, or when any
    entry, old or new, is invalid. The store checks all of this again before it writes."""
    lines = store.read_lines()
    if head_of(lines) != expected_head:
        raise LedgerConflict("The ledger changed since this was planned (another entry was written). "
                             "Plan again. Nothing was written.")
    problems = chain_problems(lines)
    if problems:
        raise LedgerError("The ledger chain is broken, so nothing was written: " + "; ".join(problems))
    numbered = [(line.number, line.entry) for line in lines if line.entry is not None]
    last = lines[-1].number if lines else 0
    raws, written = chained_lines(expected_head, new_entries)
    numbered += [(last + i, e) for i, e in enumerate(written, start=1)]
    problems = new_entry_problems(new_entries) + entry_problems(numbered)
    if problems:
        raise LedgerError("Invalid ledger entries, so nothing was written: " + "; ".join(problems))
    store.append(raws, expected_head)
    return written


def latest_by_item(all_entries: list[dict], section: str = METADATA) -> dict[str, dict]:
    """The latest entry for each item in one section, so an entry in another section (a waiver, later) can
    never change an item's signed status."""
    latest = {}
    for entry in all_entries:
        if "item" in entry and section_of(entry) == section:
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
