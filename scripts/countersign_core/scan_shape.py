"""The shape of a Service scan, never its values (Connectors step C2, Part A): check the fixture against reality.

The fixture tenant and the recorded responses were built from Microsoft's docs. This module compares their shape with
a real tenant's saved scan: field paths, types and counts only. It is the only way that comparison is made, and it is
built so that nothing from a tenant can be printed or saved by it:

    load_vocabulary()        the only words that may be printed as a field or header name
                             (fixtures/powerbi_service/field_names.json). Every word is checked to be a plain field name
    shape(node, vocabulary)  {path: PathShape}: each path is made of vocabulary words, "(unlisted key)" for any other
                             key, and "(item)" for a list's plain items; list positions never appear (items collapse
                             into the list's path). Types are seven fixed words. No value, length or sample is kept
    compare_lines(...)       one line per path: both, real only or fixture only, the types, and how often each occurs
    response_shape(...)      what a live run records about one answer: its status, its header names (vocabulary or
                             "(unlisted header)") and its body's shape. Never a header value or body value
    responses_lines(...)     a saved run's responses against the recorded responses (responses.json)

Printed: vocabulary words, the fixed labels below, type words and integers; plus the run ID and adapter, which
scan_service.py --list prints anyway. A safety check plants distinctive values everywhere and proves none appear.
No network, nothing from the AI side.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Mapping

ROOT = Path(__file__).resolve().parents[2]
VOCABULARY_FILE = Path("fixtures") / "powerbi_service" / "field_names.json"
RESPONSES_FILE = Path("fixtures") / "powerbi_service" / "contoso" / "api" / "responses.json"

UNLISTED = "(unlisted key)"
UNLISTED_HEADER = "(unlisted header)"
ITEM = "(item)"
TYPE_WORDS = ("text", "number", "true/false", "list", "object", "null")
NOT_JSON = "not JSON"
WORD = re.compile(r"(?:@odata\.)?[A-Za-z][A-Za-z0-9_.\-]{0,63}")   # an OData annotation (@odata.context) too (C4b)
SCAN_CALLS = ("token", "modified", "getInfo", "scanStatus", "scanResult")
TENANT_CALLS = ("token", "tenantSettings", "connections", "gateways", "capacities", "pipelines", "apps", "appUsers")
ACTIVITY_CALLS = ("token", "activityEvents")          # the activity capture (L1)
CALLS = SCAN_CALLS + TENANT_CALLS[1:] + ACTIVITY_CALLS[1:]
ANY_CALL, ANY_FABRIC_CALL = "any call", "any Fabric call"


class VocabularyError(Exception):
    """The vocabulary file is missing or holds something that isn't a plain field name. Nothing was compared."""


@dataclass(frozen=True)
class Vocabulary:
    fields: frozenset[str]
    headers: Mapping[str, str]          # lowercased header name -> the spelling printed

    def field(self, key: str) -> str:
        return key if key in self.fields else UNLISTED

    def header(self, name: str) -> str:
        return self.headers.get(str(name).lower(), UNLISTED_HEADER)


def load_vocabulary(root: Path | None = None, file: Path = VOCABULARY_FILE) -> Vocabulary:
    """The vocabulary in `file`: every list under a key ending in _fields, and header_names. The Service scan's is
    fixtures/powerbi_service/field_names.json; the catalog's (C8b) fixtures/catalog/field_names.json."""
    path = (root or ROOT) / file
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        lists = [v for k, v in data.items() if k.endswith("_fields")]
        if not lists or not all(isinstance(v, list) for v in lists):
            raise KeyError("_fields")
        fields, headers = [w for v in lists for w in v], data["header_names"]
    except (OSError, ValueError, KeyError, TypeError) as e:
        raise VocabularyError(f"{file.as_posix()} can't be read ({e.__class__.__name__}); nothing was "
                              "compared") from None
    words = list(fields) + list(headers)
    bad = [i for i, w in enumerate(words) if not (isinstance(w, str) and WORD.fullmatch(w))]
    if bad:
        raise VocabularyError(f"{file.as_posix()} holds {len(bad)} entries that aren't plain field or "
                              "header names; nothing was compared")
    return Vocabulary(frozenset(fields), {h.lower(): h for h in headers})


def type_word(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true/false"
    if isinstance(value, (int, float)):
        return "number"
    if isinstance(value, str):
        return "text"
    if isinstance(value, list):
        return "list"
    if isinstance(value, dict):
        return "object"
    return "object"


@dataclass
class PathShape:
    types: set[str] = field(default_factory=set)
    count: int = 0
    unlisted: set[str] = field(default_factory=set)   # distinct unlisted keys under this path: counted, never shown

    def to_record(self) -> str:
        return ", ".join(sorted(self.types))


def shape(node: Any, vocabulary: Vocabulary) -> dict[str, PathShape]:
    """Every path in node with its types and how often it occurs. The root itself isn't a path; a list at the root
    is walked as "(item)"."""
    out: dict[str, PathShape] = {}

    def record(path: str, value: Any) -> PathShape:
        entry = out.setdefault(path, PathShape())
        entry.types.add(type_word(value))
        entry.count += 1
        return entry

    def walk_dict(node: dict, path: str) -> None:
        for key, value in node.items():
            word = vocabulary.field(str(key))
            child = f"{path}/{word}" if path else word
            entry = record(child, value)
            if word == UNLISTED:
                entry.unlisted.add(str(key))            # in memory only, to count distinct keys; never printed
            walk_value(value, child)

    def walk_list(items: list, path: str) -> None:
        for item in items:
            if isinstance(item, dict):                  # objects in a list collapse into the list's path
                walk_dict(item, path or ITEM)
            else:
                child = f"{path}/{ITEM}" if path else ITEM
                record(child, item)
                walk_value(item, child)

    def walk_value(value: Any, path: str) -> None:
        if isinstance(value, dict):
            walk_dict(value, path)
        elif isinstance(value, list):
            walk_list(value, path)

    if isinstance(node, dict):
        walk_dict(node, "")
    elif isinstance(node, list):
        walk_list(node, "")
    return out


def _types(entry: PathShape | None) -> str:
    return entry.to_record() if entry else "-"


def compare_rows(real: Mapping[str, PathShape], fixture: Mapping[str, PathShape]) -> list[tuple]:
    """(path, where, types, real count, fixture count, note) for every path in either, sorted by path."""
    rows = []
    for path in sorted(set(real) | set(fixture)):
        r, f = real.get(path), fixture.get(path)
        where = "both" if r and f else "real only" if r else "fixture only"
        types = sorted((r.types if r else set()) | (f.types if f else set()))
        notes = []
        if r and f and r.types != f.types:
            notes.append(f"type differs (real {_types(r)}; fixture {_types(f)})")
        unlisted = len(r.unlisted) if r and path.endswith(UNLISTED) else 0
        if unlisted:
            notes.append(f"{unlisted} distinct key{'' if unlisted == 1 else 's'}")
        rows.append((path, where, ", ".join(types), r.count if r else 0, f.count if f else 0, "; ".join(notes)))
    return rows


def compare_lines(real: Mapping[str, PathShape], fixture: Mapping[str, PathShape]) -> list[str]:
    rows = compare_rows(real, fixture)
    width = max([len("path")] + [len(r[0]) for r in rows])
    lines = [f"{'path'.ljust(width)}  {'where':<12}  {'type':<18}  {'real':>6}  {'fixture':>7}"]
    for path, where, types, rc, fc, note in rows:
        lines.append(f"{path.ljust(width)}  {where:<12}  {types:<18}  {rc if rc else '-':>6}  {fc if fc else '-':>7}"
                     + (f"  {note}" if note else ""))
    both = sum(1 for r in rows if r[1] == "both")
    real_only = sum(1 for r in rows if r[1] == "real only")
    fixture_only = sum(1 for r in rows if r[1] == "fixture only")
    unlisted = sum(1 for r in rows if r[0].endswith(UNLISTED) and r[3])
    differs = sum(1 for r in rows if "type differs" in r[5])
    lines.append("")
    lines.append(f"Paths: {both} in both, {real_only} real only, {fixture_only} fixture only, {unlisted} unlisted. "
                 f"Types differ on {differs} path{'' if differs == 1 else 's'}.")
    return lines


# ---------------------------------------------------------------- responses

def response_shape(status: int, headers: Mapping[str, str], body: bytes | None, vocabulary: Vocabulary, *,
                   keep_body: bool = True) -> dict:
    """What a live run records about one answer. Header names only (never a value), the body's shape only (never a
    value); keep_body=False for the token answer (it holds the token) and scanResult's 200 (it is the result)."""
    record: dict = {"status": int(status), "headers": sorted({vocabulary.header(h) for h in headers})}
    if keep_body and body:
        try:
            data = json.loads(body.decode("utf-8", "replace"))
        except ValueError:
            record["body"] = {NOT_JSON: NOT_JSON}
        else:
            record["body"] = {p: s.to_record() for p, s in shape(data, vocabulary).items()}
    return record


class ResponsesSeen:
    """A live run's record of Microsoft's answers, by call: statuses, header names, and body paths with their types
    (2xx bodies under "body", others under "error_body")."""

    def __init__(self, vocabulary: Vocabulary):
        self.vocabulary = vocabulary
        self.calls: dict[str, dict] = {}

    def add(self, name: str, status: int, headers: Mapping[str, str], body: bytes | None) -> None:
        keep = name != "token" and not (name == "scanResult" and 200 <= status < 300)
        one = response_shape(status, headers, body, self.vocabulary, keep_body=keep)
        entry = self.calls.setdefault(name, {"statuses": [], "headers": [], "body": {}, "error_body": {}})
        if one["status"] not in entry["statuses"]:
            entry["statuses"] = sorted(entry["statuses"] + [one["status"]])
        entry["headers"] = sorted(set(entry["headers"]) | set(one["headers"]))
        target = entry["body"] if 200 <= status < 300 else entry["error_body"]
        for path, types in (one.get("body") or {}).items():
            merged = set(target.get(path, "").split(", ")) - {""} | set(types.split(", "))
            target[path] = ", ".join(sorted(merged))

    def record(self) -> dict:
        return {name: {k: v for k, v in entry.items() if v or k in ("statuses", "headers")}
                for name, entry in sorted(self.calls.items())}


def _call_of(entry_name: str) -> str:
    """Which call a recorded response in responses.json stands for ("any call" for the shared errors)."""
    if entry_name == "error_404_result":
        return "scanResult"
    prefix = entry_name.split("_", 1)[0]
    if prefix == "fabricError":
        return ANY_FABRIC_CALL
    return prefix if prefix in CALLS else ANY_CALL


def fixture_responses(root: Path | None, vocabulary: Vocabulary) -> dict[str, dict]:
    """What the recorded responses assume, by call, in the same shape as ResponsesSeen.record(). modified_200 and
    scanResult_200 are the headers tests/fake_powerbi.py answers those calls with (bodies from the fixture tenant).
    From C4b an entry may name `body_from`, a file of the made-up tenant capture (each of its answers is a page)."""
    folder = (root or ROOT) / RESPONSES_FILE.parent.parent
    data = json.loads(((root or ROOT) / RESPONSES_FILE).read_text(encoding="utf-8"))
    seen = ResponsesSeen(vocabulary)
    for name, entry in data.items():
        if name.startswith("_"):
            continue
        if entry.get("body_from"):
            source = json.loads((folder / entry["body_from"]).read_text(encoding="utf-8"))
            answers = source.get("answers") or list((source.get("by_app") or {}).values())
            for answer in answers:
                seen.add(_call_of(name), int(entry["status"]), entry.get("headers") or {},
                         json.dumps(answer).encode("utf-8"))
            continue
        body = json.dumps(entry.get("body")).encode("utf-8")
        seen.add(_call_of(name), int(entry["status"]), entry.get("headers") or {}, body)
    return seen.record()


def _side_by_side(label: str, real: Iterable, fixture: Iterable) -> list[str]:
    r, f = {str(x) for x in real}, {str(x) for x in fixture}
    out = []
    for word in sorted(r | f, key=str.lower):
        where = "both" if word in r and word in f else "real only" if word in r else "fixture only"
        out.append(f"    {label:<12} {word:<36} {where}")
    return out


def responses_lines(saved: dict, root: Path | None, vocabulary: Vocabulary,
                    calls: tuple[str, ...] = SCAN_CALLS) -> list[str]:
    """The saved run's answers against responses.json, by call (a scan's calls, or a tenant capture's: C4b). A run
    from before C2 kept call counts only."""
    counts = (saved.get("calls") or {}).get("counts") or {}
    fixture = fixture_responses(root, vocabulary)
    lines = ["Calls this run made: " + (", ".join(f"{k} {v}" for k, v in sorted(counts.items())) or "none recorded")]
    seen = saved.get("responses_seen")
    if not isinstance(seen, dict) or not seen:
        lines.append("Statuses, header names and body fields: not recorded by this run (live runs record them from "
                     "Connectors C2 on). Run a live scan, then compare again.")
        lines.append("What this run's record does show: each call answered in the shape the client checks (a list of "
                     "workspace IDs, a scan ID, a scan status, a scan result); a run with any other answer stops or "
                     "fails its batch.")
        return lines
    shared = [ANY_CALL] + ([ANY_FABRIC_CALL] if calls == TENANT_CALLS else [])
    for call in list(calls) + shared:
        real, fix = seen.get(call) or {}, fixture.get(call) or {}
        if not real and not fix:
            continue
        lines.append(f"  {call}")
        lines += _side_by_side("status", real.get("statuses", []), fix.get("statuses", []))
        lines += _side_by_side("header", real.get("headers", []), fix.get("headers", []))
        for part in ("body", "error_body"):
            r, f = real.get(part) or {}, fix.get(part) or {}
            for path in sorted(set(r) | set(f)):
                where = "both" if path in r and path in f else "real only" if path in r else "fixture only"
                types = r.get(path) or f.get(path)
                note = f"  type differs (real {r[path]}; fixture {f[path]})" if path in r and path in f and r[path] != f[path] else ""
                lines.append(f"    {part.replace('_', ' '):<12} {path:<36} {where}  {types}{note}")
    if "any call" in fixture:
        lines.append("Error answers (401, 403, 429, 5xx) are compared only when the real tenant gave one; otherwise they "
                     "stay Microsoft's documented shapes.")
    return lines
