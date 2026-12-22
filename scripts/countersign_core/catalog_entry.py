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
among them. The type, unit and formula are set only when a metric is created.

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
    """fields: attribute -> {"field": the catalog's field, "value": text, "from": source}."""
    unknown = sorted(set(fields) - set(FIELDS))
    if unknown or not fields:
        raise ValueError(f"an entry can't hold {', '.join(unknown)}" if unknown else "an entry needs a field")
    return {"kind": KIND, "item": entry_id(catalog_key, metric), "catalog": catalog_key, "metric": metric,
            "fields": {a: {k: str(fields[a][k]) for k in ("field", "value", "from")} for a in FIELDS if a in fields}}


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
