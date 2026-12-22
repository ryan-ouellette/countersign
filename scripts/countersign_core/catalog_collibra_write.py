"""What writing signed work to Collibra would send (Connectors C8d, commit 3; docs/plans/catalog_writes.md section 11): payloads only.

Pure functions from the same changes the OpenMetadata writer gets (catalog_writes.MetricChange and NewMetric) to a method, a path and a
body. **Nothing sends them.** No Collibra address, client or token exists in this repo, and only the tests load this module.
The shapes are Collibra's REST 2.0 as Countersign understands it, checked against made-up answers, not against a Collibra.

    changed_fields(change, ids, pages)    a field that was empty: POST an attribute; one that had a value: PATCH that attribute
    new_metric(new, ids)                  POST an asset, with no status
    new_metric_fields(asset, new, ids)    then its fields, once Collibra answered with the asset's ID
    submit(asset, ids)                    start the approval workflow. Countersign never approves anything
    not_built(kind)                       owners, statuses and lineage are named, and refused
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping, NamedTuple

LATER = ("owner", "status", "relation")          # each needs its own decision: a person, a status or lineage would be sent
NAMES = ("name", "display_name")                 # on the asset itself, never attributes


class CannotSend(ValueError):
    """No payload was built. The message never holds a value."""


class Call(NamedTuple):
    method: str
    path: str
    body: dict[str, Any]


@dataclass(frozen=True)
class Ids:
    """An organization's own Collibra IDs. They would come from its settings; none exist yet."""
    domain: str
    metric_type: str
    workflow: str
    attribute_types: Mapping[str, str] = field(default_factory=dict)      # an attribute type's name -> its ID


def not_built(kind: str) -> None:
    raise CannotSend(f"writing a {kind} to Collibra: not built" if kind in LATER else "this kind of change isn't known")


def _type_of(name: str, ids: Ids) -> str:
    if name.lower() in LATER or name not in ids.attribute_types:
        raise CannotSend(f"no attribute type ID is known for {name}")
    return ids.attribute_types[name]


def _held(pages: Iterable[Mapping[str, Any]], asset: str, name: str) -> list[Mapping[str, Any]]:
    """The attributes of one type an asset has, with their own IDs: the reader's parser drops those."""
    return [a for page in pages for a in page.get("results") or []
            if (a.get("asset") or {}).get("id") == asset and (a.get("type") or {}).get("name") == name]


def changed_fields(change: Any, ids: Ids, pages: Iterable[Mapping[str, Any]]) -> list[Call]:
    """change: catalog_writes.MetricChange. pages: GET /rest/2.0/attributes, as read just before."""
    pages, calls = list(pages), []
    for c in change.changes:
        if c.attribute in NAMES:
            raise CannotSend(f"{c.attribute}: Countersign never renames a metric")
        if not c.after:
            raise CannotSend(f"{c.attribute} would be emptied")
        type_id, held = _type_of(c.field, ids), _held(pages, change.metric, c.field)
        if len(held) > 1:
            raise CannotSend(f"{c.attribute} has more than one value in the catalog")
        if (held[0].get("value") if held else None) != c.before:
            raise CannotSend(f"{c.attribute} changed in the catalog since it was read")
        calls.append(Call("PATCH", f"/rest/2.0/attributes/{held[0]['id']}", {"value": c.after}) if held else
                     Call("POST", "/rest/2.0/attributes", {"assetId": change.metric, "typeId": type_id, "value": c.after}))
    return calls


def new_metric(new: Any, ids: Ids) -> Call:
    """new: catalog_writes.NewMetric. The status is Collibra's to give."""
    return Call("POST", "/rest/2.0/assets", {"name": new.fields["name"]["value"], "displayName": new.fields["display_name"]["value"],
                                             "domainId": ids.domain, "typeId": ids.metric_type})


def new_metric_fields(asset: str, new: Any, ids: Ids) -> list[Call]:
    return [Call("POST", "/rest/2.0/attributes", {"assetId": asset, "typeId": _type_of(f["field"], ids), "value": f["value"]})
            for a, f in new.fields.items() if a not in NAMES]


def submit(asset: str, ids: Ids) -> Call:
    return Call("POST", "/rest/2.0/workflowInstances", {"workflowDefinitionId": ids.workflow, "businessItemIds": [asset],
                                                        "businessItemType": "ASSET"})
