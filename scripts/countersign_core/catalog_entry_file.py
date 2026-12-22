"""The files catalog entries wait in, drafts/catalog/<catalog key>/<metric>.yml (Connectors C8d; docs/catalog_writes.md). Unsigned and
git-ignored. A person's commands write them (catalog_entries.py), and so does the AI drafter (catalog_drafting.py), which may load
nothing that can sign: so reading and writing a file is all this module does.

    {"catalog": <key>, "metric": <stable ID>, "fields": {attribute: {"from", "value"}}}
    a field drafted by AI also has "drafted_at", "evidence" [{"id", "used_for", "excerpt"}] and "conflicts"
    a field kept from a signed AI draft has "evidence" [{"id", "excerpt_sha256"}] instead: what was signed
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Mapping

import yaml

from .catalog_entry import FIELDS, FROM_AI
from .model_drafting import _header
from .project import Project


class EntryError(ValueError):
    """Nothing was written. The message never holds a value."""


def entry_path(project: Project, catalog_key: str, uid: str) -> Path:
    return project.catalog_drafts_dir / re.sub(r"[^A-Za-z0-9-]", "_", catalog_key) / f"{re.sub(r'[^A-Za-z0-9-]', '_', uid)}.yml"


def _texts(value: Any, *keys: str) -> bool:
    return isinstance(value, dict) and set(value) == set(keys) and all(isinstance(value[k], str) for k in keys)


def _field_ok(value: Any) -> bool:
    if not isinstance(value, dict) or not isinstance(value.get("from"), str) or not isinstance(value.get("value"), (str, type(None))):
        return False
    if value["from"] not in FROM_AI:                                   # a typed field may still have the draft's leftovers
        return set(value) <= {"from", "value", "drafted_at", "evidence", "conflicts"}
    evidence = value.get("evidence")
    if not isinstance(evidence, list):
        return False
    if set(value) == {"from", "value", "evidence"}:
        return all(_texts(e, "id", "excerpt_sha256") for e in evidence)
    return (set(value) == {"from", "value", "drafted_at", "evidence", "conflicts"} and isinstance(value["drafted_at"], str)
            and all(_texts(e, "id", "used_for", "excerpt") for e in evidence)
            and isinstance(value["conflicts"], list) and all(isinstance(c, str) for c in value["conflicts"]))


def read_entry(path: Path) -> dict | None:
    """The file's content, or None when there is no file."""
    if not path.exists():
        return None
    broken = EntryError(f"{path.name} can't be read as a catalog entry: prepare it again")
    try:
        data = yaml.safe_load(path.read_bytes().decode("utf-8"))
    except (OSError, UnicodeDecodeError, yaml.YAMLError):
        raise broken from None
    if not isinstance(data, dict) or set(data) != {"catalog", "metric", "fields"} or not isinstance(data["fields"], dict) \
            or not data["fields"] or not all(isinstance(data[k], str) for k in ("catalog", "metric")):
        raise broken
    if not all(attribute in FIELDS and _field_ok(value) for attribute, value in data["fields"].items()):
        raise broken
    return data


def signable(attribute: str, block: Mapping[str, Any]) -> bool:
    """block: organization.yml's catalog block. Only a field that catalog.attribute_map gives to AI drafts, never one people fill."""
    rule = block["attribute_map"].get(attribute)
    return attribute in FIELDS and rule is not None and rule["filled_by"] == "ai_drafts"


def current(metric: Mapping[str, Any], attribute: str) -> str | None:
    """What a saved read holds for one attribute of a metric; None when it is empty."""
    value = metric.get(attribute) if attribute in ("name", "display_name", "description") else (metric.get("attributes") or {}).get(attribute)
    return value if isinstance(value, str) and value.strip() else None


def logged_draft(project: Project, item: str, attribute: str, drafted_at: str) -> dict | None:
    """The draft log's line for one field of an entry: what the AI wrote and really cited."""
    match = None
    for line in project.draft_log.read_text(encoding="utf-8").splitlines() if project.draft_log.exists() else []:
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if isinstance(entry, dict) and (entry.get("event"), entry.get("item"), entry.get("field"), entry.get("at")) == \
                ("drafted", item, attribute, drafted_at):
            match = entry
    return match


def write_entry(path: Path, catalog_key: str, uid: str, fields: dict[str, dict], label: str) -> None:
    """label: the metric as people read it, with its status."""
    header = [f"Catalog entry for {label}. Not signed: signing is sign.py sign --catalog.",
              "If you change a value, set its from to: typed. Then: python scripts/review_catalog.py check <the metric's ID>"]
    data = {"catalog": catalog_key, "metric": uid, "fields": {a: dict(fields[a]) for a in FIELDS if a in fields}}
    path.parent.mkdir(parents=True, exist_ok=True)
    text = _header(header) + yaml.safe_dump(data, sort_keys=False, allow_unicode=True, width=110)
    path.write_bytes(text.encode("utf-8"))
