"""Catalog definitions as evidence for Power BI drafts (R-024, Connectors C8c, commit 3; docs/plans/catalog_links.md section
10): the only door from a saved catalog read to the AI side.

    load(project, now=None)         CatalogEvidence: each metric's ID, name, description, calculation and exclusions from the
                                    newest saved read, or why there is none (problem)
    CatalogEvidence.for_link(link)  the evidence for a measure's Countersign_MetricLink annotation, or why there is none
    CatalogEvidence.find(id)        the evidence with an ID a saved draft cites (catalog:MET-0001), as it is now

Never an owner, a reviewer, a note, a tag, a status or a withheld value: only the three texts leave this module, each cut to
TEXT_CHARS. A read that is missing, too old, incomplete, of another catalog.id or made up gives no evidence (made up counts
only in a test run's throwaway project). It calls no catalog and never reads the ledger, so it can't say whether a link is
signed: the review screen does (pbi_review.py). The level is catalog.sensitivity; who may use it is model_drafting.py's rule.
"""

from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping

from . import catalog_store, dbt_state, metric_link
from .catalog import catalog_key_for
from .project import DEFAULT_ROOT, Project
from .scan_store import ScanStoreError
from .settings import load_setting

PREFIX = "catalog:"
TEXT_CHARS = 600                                 # per text, so a long description never pushes the exclusions out
SAFE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}")


@dataclass(frozen=True)
class Definition:
    id: str                                      # the evidence ID: catalog:<display ID, or the stable ID>
    uid: str
    text: str


@dataclass
class CatalogEvidence:
    problem: str | None = None                   # why there is none at all. Safe to show
    level: str = "restricted"                    # catalog.sensitivity
    key: str | None = None
    run_id: str | None = None
    metrics: dict[str, Definition | None] = field(default_factory=dict)     # stable ID -> its evidence; None: no text

    def for_link(self, link: Mapping[str, Any] | None, problem: str | None = None) -> tuple[Definition | None, str | None]:
        """(the evidence, why there is none). (None, None): the measure links no metric."""
        if problem:
            return None, "the measure's link annotation isn't valid"
        if not link or link["classification"] == metric_link.SUPPORTING:
            return None, None
        if self.problem:
            return None, self.problem
        if link["catalog"] != self.key:
            return None, "the link names another catalog"
        if link["metric"] not in self.metrics:
            return None, "the linked metric is no longer in the catalog"
        found = self.metrics[link["metric"]]
        return (found, None) if found else (None, "the linked metric has no definition in the catalog")

    def find(self, eid: str) -> Definition | None:
        """By the ID it has now, or by its stable ID."""
        name = eid.removeprefix(PREFIX)
        return next((d for d in self.metrics.values() if d and (d.id == eid or d.uid == name)), None)


def _definition(metric: Mapping[str, Any], eid: str) -> Definition | None:
    withheld, attributes = metric.get("withheld") or {}, metric.get("attributes") or {}

    def text(name: str, value: Any) -> str:
        return " ".join(value.split())[:TEXT_CHARS] if isinstance(value, str) and name not in withheld else ""

    parts = [(label, text(name, value)) for label, name, value in (
        ("Description", "description", metric.get("description")),
        ("Calculation", "methodology", attributes.get("methodology")),
        ("Exclusions", "exclusion_rules", attributes.get("exclusion_rules")))]
    said = " ".join(f"{label}: {value}" for label, value in parts if value)
    if not said:
        return None
    name = text("display_name", metric.get("display_name")) or text("name", metric.get("name"))
    return Definition(eid, metric["uid"], f"{name}. {said}" if name else said)


def names(metric: Mapping[str, Any], eid: str) -> bool:
    """Whether an evidence ID is this metric's own definition."""
    return eid in (PREFIX + str(metric.get("display_id")), PREFIX + metric["uid"])


def text_without(metric: Mapping[str, Any], attributes: Iterable[str]) -> str | None:
    """A metric's evidence as it reads with these fields empty."""
    left_out = set(attributes)
    bare = {**metric, "description": None if "description" in left_out else metric.get("description"),
            "attributes": {a: v for a, v in (metric.get("attributes") or {}).items() if a not in left_out}}
    found = _definition(bare, PREFIX + metric["uid"])
    return found.text if found else None


def load(project: Project, now: dt.datetime | None = None) -> CatalogEvidence:
    """Raises SettingsError on a broken setting; anything else wrong is the problem."""
    adapter, block = load_setting(project, "adapters.governance_catalog"), load_setting(project, "catalog")
    found = CatalogEvidence(level=block["sensitivity"])
    if adapter == "none":
        found.problem = "no catalog is configured (adapters.governance_catalog is none)"
        return found
    try:
        saved = catalog_store.latest_for(project, adapter)
    except ScanStoreError as e:
        found.problem = str(e)
        return found
    stale = catalog_store.freshness(saved, int(block["max_age_hours"]), now)
    if stale:
        found.problem = stale.removeprefix("not checked: ")
        return found
    found.key, found.run_id = saved.get("catalog_key"), saved.get("run_id")
    if saved.get("complete") is not True:
        found.problem = f"catalog read {found.run_id} is incomplete"
    elif block["id"] is not None and found.key != catalog_key_for(block["id"], adapter, ""):
        found.problem = f"catalog read {found.run_id} was saved under another catalog.id"
    elif saved.get("stand_in") and not (dbt_state.stand_ins_accepted() and project.root.resolve() != DEFAULT_ROOT.resolve()):
        found.problem = "the newest catalog read is the made-up one, which is never evidence"
    if found.problem:
        return found
    metrics = (saved.get("read") or {}).get("metrics") or []
    shown = [m.get("display_id") for m in metrics]
    for m in metrics:
        display = m.get("display_id")
        usable = isinstance(display, str) and SAFE_ID.fullmatch(display) and shown.count(display) == 1
        found.metrics[m["uid"]] = _definition(m, PREFIX + (display if usable else m["uid"]))
    return found
