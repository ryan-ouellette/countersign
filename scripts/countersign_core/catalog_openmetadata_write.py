"""OpenMetadata's side of a catalog write (Connectors C8d, commit 2), with no network of its own: pure functions that
scripts/apply_catalog.py puts between catalog_writes.py and the write client.

    metric_now(answer, config, key)       one metric's answer in the shape a saved read has, through the reader's own parser, so
                                          the two compare field by field and people stay hashed refs
    patch(changes, paths, answer, undo)   the JSON Patch for one metric's fields: for each field that has a value now, a `test`
                                          that it is still that value, then the change. An empty field is added; in an undo a
                                          field that was empty before is removed, never the metric
    create_body(fields)                   the body of one new metric, from a signed shell: never a status, a person or an ID
"""

from __future__ import annotations

from dataclasses import asdict
from typing import Any, Mapping

from .catalog import OPENMETADATA_CAPABILITIES, CatalogConfig, parse_openmetadata

NO_PROPERTIES = ("the metric has no custom properties at all, and Countersign never writes them as a whole: fill one in by hand in the "
                 "catalog first")


# A new metric's fields: attribute -> (the catalog field it must be mapped to, the body's key). DAX isn't among OpenMetadata's
# languages, so a measure's formula is sent as External.
CREATE_FIELDS = {"name": ("name", "name"), "display_name": ("displayName", "displayName"), "description": ("description", "description"),
                 "calculation_type": ("metricType", "metricType"), "unit": ("unitOfMeasurement", "unitOfMeasurement"),
                 "methodology": ("metricExpression.code", "metricExpression")}
LANGUAGE = "External"


class CannotPatch(ValueError):
    """Nothing was sent. The message never holds a value."""


def metric_now(answer: Mapping[str, Any], config: CatalogConfig, catalog_key: str) -> dict:
    pages = [{"data": [dict(answer)], "paging": {"total": 1}}]
    read = parse_openmetadata({"metrics": pages, "terms": [], "models": []}, config, catalog_key, OPENMETADATA_CAPABILITIES,
                              "openmetadata")
    return asdict(read.metrics[0])


def _raw(answer: Mapping[str, Any], path: str) -> Any:
    value: Any = answer
    for part in path.strip("/").split("/"):
        value = value.get(part) if isinstance(value, Mapping) else None
    return value


def patch(changes: list, paths: Mapping[str, str], answer: Mapping[str, Any], undo: bool = False) -> list[dict]:
    """changes: catalog_writes.FieldChange. paths: the client's own attribute -> path. answer: the metric as just read."""
    tests, edits = [], []
    for change in changes:
        path = paths.get(change.attribute)
        if path is None or path != "/" + change.field.replace(".", "/"):
            raise CannotPatch(f"{change.attribute} isn't a field Countersign may write")
        if path.startswith("/extension/") and not isinstance(answer.get("extension"), Mapping):
            raise CannotPatch(NO_PROPERTIES)
        held = _raw(answer, path)
        filled = isinstance(held, str) and held.strip() != ""
        if held is not None and not isinstance(held, str):
            raise CannotPatch(f"{change.attribute} doesn't hold plain text in the catalog")
        if filled:
            tests.append({"op": "test", "path": path, "value": held})
        if change.after is None:
            if not undo:
                raise CannotPatch(f"{change.attribute} would be emptied, which only an undo may do")
            edits.append({"op": "remove", "path": path})
        else:
            edits.append({"op": "replace" if held is not None else "add", "path": path, "value": change.after})
    return tests + edits


def create_body(fields: Mapping[str, Mapping[str, str]]) -> dict[str, Any]:
    """fields: the signed ones, attribute -> {"field", "value"}."""
    body: dict[str, Any] = {}
    for attribute, signed in fields.items():
        expected, key = CREATE_FIELDS.get(attribute, (None, None))
        if key is None or signed["field"] != expected:
            raise CannotPatch(f"{attribute} isn't a field Countersign may give a new metric")
        body[key] = {"language": LANGUAGE, "code": signed["value"]} if attribute == "methodology" else signed["value"]
    return body
