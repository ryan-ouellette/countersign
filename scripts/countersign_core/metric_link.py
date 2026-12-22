"""The shape of a metric link (Connectors C8c; docs/plans/catalog_links.md section 6): what its signature covers, and how a
Countersign_MetricLink annotation in a Power BI model says it.

    definition(model, tag, ...)    the signed definition of one measure's link: its hash is the fingerprint in the ledger.
                                   Covers the model, the measure's lineageTag, the catalog's key, the metric's stable ID and
                                   the choice (business metric or supporting measure, R-057). Not the names, the display
                                   ID, the metric's status or the formula, so none of those voids a link
    short(fingerprint)             "sha256:" and the first 8 hex characters: what the annotation carries

A supporting measure has no catalog and no metric. Shape only: nothing here reads the ledger, a catalog or a file, so it can't
say whether a link is signed (pbi_links.py does), and any part of Countersign may load it.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

PREFIX = "pbilink:"
KIND = "pbi_link"
BUSINESS = "business_metric"
SUPPORTING = "supporting_measure"
CLASSIFICATIONS = (BUSINESS, SUPPORTING)
SHORT = len("sha256:") + 8


def is_link(ref: str) -> bool:
    return ref.startswith(PREFIX)


def link_id(model_key: str, lineage_tag: str) -> str:
    return f"{PREFIX}{model_key}:{lineage_tag}"


def model_of(item_id: str) -> str | None:
    """The model key inside a link's item ID."""
    parts = item_id.split(":", 2)
    return parts[1] if len(parts) == 3 and is_link(item_id) else None


def definition(model_key: str, lineage_tag: str, *, catalog: str | None = None, metric: str | None = None) -> dict[str, Any]:
    """A business metric's link with catalog and metric; a supporting measure's choice without either."""
    if (catalog is None) != (metric is None):
        raise ValueError("a link needs both the catalog and the metric, a supporting measure neither")
    found = {"kind": KIND, "item": link_id(model_key, lineage_tag), "model": model_key, "lineage_tag": lineage_tag}
    if metric is None:
        return {**found, "classification": SUPPORTING}
    return {**found, "catalog": catalog, "metric": metric, "classification": BUSINESS}


def short(fingerprint: str) -> str:
    return fingerprint[:SHORT]


def same_target(annotation: dict, signed: dict) -> bool:
    """Whether an annotation, as the model reader gives it, names what a signed definition does."""
    return all(annotation.get(k) == signed.get(k) for k in ("classification", "catalog", "metric"))


# ---------------------------------------------------------------- what is signed, as plain data

@dataclass(frozen=True)
class Fact:
    """One link or choice, worked out by pbi_links.py from the ledger, for the checks that may not read the ledger."""
    model: str
    measure: str | None                          # the measure's item key, when it is in the model
    item: str
    metric: str | None                           # the signed metric; None for a supporting measure or an unsigned link
    result: str                                  # passed (signed, and the model says so), failed or not checked
    why: str = ""
    note: str = ""
    waiting: bool = False                        # signed, but not in the model yet


@dataclass(frozen=True)
class Facts:
    problem: str | None = None                   # nothing can be said about any link: every line about one is not checked
    links: tuple[Fact, ...] = ()
    endings: tuple[Fact, ...] = ()               # one per measure with a signed metric or a metric ending
    choices: dict[tuple[str, str], str] = field(default_factory=dict)    # (model key, lineageTag) -> the signed choice


NOT_LOOKED_UP = Facts("whether links are signed wasn't looked up")
