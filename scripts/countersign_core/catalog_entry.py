"""The shape of a catalog entry (Connectors C8d, commit 2; docs/plans/catalog_writes.md section 3): "these fields of this catalog
metric should hold these values". A person signs it, and only signed values are ever written to a catalog.

    definition(key, metric, fields)   the signed definition: its hash is the fingerprint in the ledger. It covers the
                                      catalog's key, the metric's stable ID and, per field, the catalog's own field name, the
                                      value and where the value came from. Not the metric's name, ID people see, status or
                                      version, so none of those voids an entry
    clean(text)                       a text as it is signed and written: one space between words, a blank line between
                                      paragraphs, nothing at the ends
    same_words(a, b)                  whether two texts differ only in spacing

The fields are attributes of catalog.attribute_map. A name, an ID, a status, a person and what a model covers are never
among them. The type, unit and formula are set only when a metric is created, so only a shell holds them.

A shell (commit 3) is the other thing signed for a catalog: "make this metric, from this measure".

    shell_definition(...)             the signed definition of a new metric: its name, display name and short definition, the
                                      calculation type, unit and formula read from the measure, which measure (its
                                      lineageTag), and the near matches a person turned down

Shape only: nothing here reads the ledger, a catalog or a file, so it can't say whether an entry is signed
(catalog_entries.py does), and any part of Countersign may load it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Mapping

PREFIX = "catalogentry:"
KIND = "catalog_entry"
FIELDS = ("description", "exclusion_rules", "numerator", "denominator", "data_source")    # an existing metric's fields
DBT, MEASURE, TYPED = "dbt:", "measure:", "typed"
AI_DRAFT, BEST_GUESS = "ai_draft", "best_guess"         # drafted by AI: with evidence cited, or with none
FROM_AI = (AI_DRAFT, BEST_GUESS)
FORMULA = "formula"                                      # read from the measure by formula_fit.py. No AI
SHELL_PREFIX = "catalogshell:"
SHELL_KIND = "catalog_shell"
SHELL_FIELDS = ("name", "display_name", "description", "calculation_type", "unit", "methodology")
SHELL_NEEDS = ("name", "display_name", "description")
MAX_TEXT = 10_000


def is_entry(ref: str) -> bool:
    return ref.startswith(PREFIX)


def entry_id(catalog_key: str, metric: str) -> str:
    return f"{PREFIX}{catalog_key}:{metric}"


def parse_id(item_id: str) -> tuple[str, str] | None:
    """(the catalog's key, the metric's stable ID)."""
    parts = item_id.split(":", 2)
    return (parts[1], parts[2]) if is_entry(item_id) and len(parts) == 3 and all(parts) else None


def definition(catalog_key: str, metric: str, fields: Mapping[str, Mapping[str, str]]) -> dict[str, Any]:
    """fields: attribute -> {"field": the catalog's field, "value": text, "from": source}; an AI draft's also has its
    "evidence", [{"id", "excerpt_sha256"}]."""
    unknown = sorted(set(fields) - set(FIELDS))
    if unknown or not fields:
        raise ValueError(f"an entry can't hold {', '.join(unknown)}" if unknown else "an entry needs a field")
    return {"kind": KIND, "item": entry_id(catalog_key, metric), "catalog": catalog_key, "metric": metric,
            "fields": {a: _field(fields[a]) for a in FIELDS if a in fields}}


def _field(value: Mapping[str, Any]) -> dict[str, Any]:
    found: dict[str, Any] = {k: str(value[k]) for k in ("field", "value", "from")}
    if value["from"] in FROM_AI:
        found["evidence"] = [{k: str(e[k]) for k in ("id", "excerpt_sha256")} for e in value.get("evidence") or []]
    return found


# ---------------------------------------------------------------- a shell: a metric that doesn't exist yet

def is_shell(ref: str) -> bool:
    return ref.startswith(SHELL_PREFIX)


def shell_id(model_key: str, lineage_tag: str) -> str:
    return f"{SHELL_PREFIX}{model_key}:{lineage_tag}"


def parse_shell(item_id: str) -> tuple[str, str] | None:
    """(the model's key, the measure's lineageTag)."""
    parts = item_id.split(":", 2)
    return (parts[1], parts[2]) if is_shell(item_id) and len(parts) == 3 and all(parts) else None


def shell_definition(catalog_key: str, model_key: str, lineage_tag: str, fields: Mapping[str, Mapping[str, str]],
                     turned_down: list[str]) -> dict[str, Any]:
    """fields: as definition(), from SHELL_FIELDS. turned_down: the stable IDs of the near matches a person looked at."""
    if set(fields) - set(SHELL_FIELDS) or set(SHELL_NEEDS) - set(fields):
        raise ValueError("a new metric needs a name, a display name and a definition, and holds nothing else than those, a "
                         "calculation type, a unit and a formula")
    return {"kind": SHELL_KIND, "item": shell_id(model_key, lineage_tag), "catalog": catalog_key, "model": model_key,
            "measure": lineage_tag, "fields": {a: _field(fields[a]) for a in SHELL_FIELDS if a in fields},
            "turned_down": sorted(set(turned_down))}


def one_line(text: str) -> str:
    return " ".join(text.split())


def clean(text: str) -> str:
    return "\n\n".join(p for p in (one_line(part) for part in re.split(r"\n[^\S\n]*\n", text.replace("\r\n", "\n"))) if p)


def same_words(a: Any, b: Any) -> bool:
    return isinstance(a, str) and isinstance(b, str) and one_line(a) == one_line(b)


# ---------------------------------------------------------------- what is signed, as plain data

@dataclass(frozen=True)
class Fact:
    """One signed entry, worked out by catalog_entries.py from the ledger, for the checks that may not read the ledger."""
    metric: str                                  # the stable ID
    label: str
    result: str                                  # passed, failed or not checked
    why: str = ""                                # names fields, never a text
    note: str = ""


@dataclass(frozen=True)
class Facts:
    problem: str | None = None                   # nothing can be said about any entry
    entries: tuple[Fact, ...] = ()
