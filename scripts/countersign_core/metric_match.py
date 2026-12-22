"""Does the catalog have a metric for this measure already? (Connectors C8d, commit 3; R-058, docs/plans/catalog_writes.md section
10.2.) Names and formulas are compared, with no AI. Whether two definitions mean the same is a person's judgement, never made here.

    match(names, measured, metrics)   Match: the metrics with the same name, and the near ones with why
        same name    the same words as the metric's name or display name, ignoring capitals, spaces and underscores
        near         at least half of the longer name's words are the same; or the calculation, unit and columns are the same; or
                     the metric's name is withheld, so a person has to look
    measure(model, measure)           Measured: a measure's calculation, unit and columns, as far as they can be read

Plain values in, IDs and counts of words out: no file, no ledger, no catalog.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Any, Mapping

from . import formula_fit

SAME_CALCULATION = "the same calculation, unit and column"
WITHHELD = "its name is withheld: a person is inside it"


@dataclass(frozen=True)
class Measured:
    kind: str | None = None                            # formula_fit's words; None: can't be told
    unit: str | None = None
    columns: frozenset[str] = frozenset()
    unclear: tuple[str, ...] = ()                      # why the kind or unit can't be told


@dataclass
class Match:
    same: list[str] = field(default_factory=list)      # stable IDs
    near: dict[str, str] = field(default_factory=dict) # stable ID -> why


def measure(model, item) -> Measured:
    kind = unit = None
    columns: set[str] = set()
    unclear = []
    try:
        kind, columns = formula_fit.calculation(model, item)
    except formula_fit.Unclear as e:
        unclear.append(str(e))
    try:
        unit = formula_fit.format_kind(item.format_string)
    except formula_fit.Unclear as e:
        unclear.append(str(e))
    return Measured(kind, unit, frozenset(columns), tuple(unclear))


def flat(name: Any) -> str:
    """A name without capitals, spaces and underscores: Net Revenue, net_revenue and NetRevenue are the same."""
    return re.sub(r"[\s_]+", "", str(name or "")).casefold()


def words(name: Any) -> Counter:
    return Counter(re.findall(r"[^\W_]+", str(name or "").casefold()))


def shared(a: Any, b: Any) -> tuple[int, int]:
    """(how many words two names share, how many the longer one has)."""
    x, y = words(a), words(b)
    return sum((x & y).values()), max(sum(x.values()), sum(y.values()))


def _same_calculation(measured: Measured, metric: Mapping[str, Any]) -> bool:
    held = metric.get("attributes") or {}
    kind = formula_fit.TYPES.get(str(held.get("calculation_type") or "").strip().upper())
    unit = formula_fit.UNITS.get(str(held.get("unit") or "").strip().upper())
    if not measured.columns or None in (kind, unit) or (measured.kind, measured.unit) != (kind, unit):
        return False
    named = {flat(w) for w in re.findall(r"\w+", str(held.get("methodology") or ""))}
    return {flat(c) for c in measured.columns} <= named


def match(names: list[str], measured: Measured, metrics: Mapping[str, Mapping[str, Any]]) -> Match:
    """names: the measure's own, and any it would get in the catalog. Every metric is looked at, whatever its status or model."""
    found = Match()
    for uid, metric in metrics.items():
        theirs = [metric[k] for k in ("display_name", "name") if metric.get(k)]
        if any(flat(a) and flat(a) == flat(b) for a in names for b in theirs):
            found.same.append(uid)
            continue
        why = []
        hits, longest = max((shared(a, b) for a in names for b in theirs), key=lambda s: s[0] / (s[1] or 1), default=(0, 0))
        if longest and hits * 2 >= longest:
            why.append(f"{hits} of {longest} words")
        if _same_calculation(measured, metric):
            why.append(SAME_CALCULATION)
        if {"name", "display_name"} & set(metric.get("withheld") or {}):
            why.append(WITHHELD)
        if why:
            found.near[uid] = "; ".join(why)
    return found
