"""The governance catalog, read side (Connectors C8a; docs/plans/catalog.md): what a catalog says about metrics,
business terms and Power BI models, in one shape whichever catalog said it.

One interface, read only:

    CatalogSource            name, capabilities(), catalog_key(), read(parts) -> CatalogRead
    Capabilities             what a catalog can and can't do; a check asks before it runs, and anything a catalog
                             can't do is "not checked" with cannot()'s reason, never a pass
    CatalogConfig            the organization's catalog settings (catalog: in organization.yml) plus the identity
                             patterns, loaded once by config_for(project)
    parse_openmetadata(...)  OpenMetadata's answers (metrics, glossary terms, dashboard data models) -> CatalogRead
    parse_collibra(...)      Collibra's REST 2.0 answers (assets, attributes, relations, responsibilities) -> CatalogRead

Both parsers are pure functions over answers already fetched (pages in order), so the fixture adapter
(catalog_fixture.py) and the real OpenMetadata reader (catalog_openmetadata.py, C8b) feed the same code.

What a read keeps, and what it never keeps:
- People (owners, reviewers, responsibilities, updatedBy) only as a short hash of the catalog's ID for them, with
  "user" or "team" in front: restricted, counted, never named (R-037). No name, address or display name of a person
  is ever kept.
- Every text value is checked against the identity patterns (R-037, C1c; service_scan.identity_patterns); a match
  withholds the whole value: it is not kept, and the field records only which pattern matched.
- Everything else is at catalog.sensitivity.
- A read result is never a ledger entry (decision N11) and nothing here reaches AI: this module imports no network
  library, no AI-side script and nothing that writes the ledger. Safety checks hold it to that.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import asdict, dataclass, field
from typing import Any, Iterable, Mapping

from .project import Project
from .service_scan import IdentityPatterns, identity_patterns_for
from .settings import ATTRIBUTE_FILLED_BY, CATALOG_MEANINGS, load_setting

ADAPTERS = ("none", "fixture", "openmetadata") # none and fixture built in C8a, openmetadata in C8b; collibra later
SHAPES = ("openmetadata", "collibra")          # the answer shapes a parser exists for
PARTS = ("metrics", "terms", "models", "stamps")
MEANINGS = CATALOG_MEANINGS                    # what a catalog status means to Countersign (R-052)
PRESENT, PARTIAL, MISSING = "present", "partial", "missing"
PERSON_KINDS = ("user", "team")
FILLED_BY = ATTRIBUTE_FILLED_BY
RESTRICTED = "restricted"
PAGE_LIMIT = 500                               # pages read per part before the part is partial

# The default attribute map's fields (R-049), each with who fills it. An organization renames, trims or extends them
# in catalog.attribute_map; a field it adds says who fills it there.
DEFAULT_FIELDS: dict[str, str] = {
    "name": "ai_drafts", "short_name": "ai_drafts", "display_name": "ai_drafts", "description": "ai_drafts",
    "business_definition": "ai_drafts", "extended_definition": "ai_drafts", "technical_definition": "ai_drafts",
    "calculation_type": "ai_drafts", "format": "ai_drafts", "unit": "ai_drafts", "methodology": "ai_drafts",
    "inclusion_rules": "ai_drafts", "exclusion_rules": "ai_drafts", "numerator": "ai_drafts",
    "denominator": "ai_drafts", "target_direction": "ai_drafts", "period_aggregation": "ai_drafts",
    "refresh_cadence": "ai_drafts", "data_source": "ai_drafts",
    "business_owner": "people", "product_owner": "people", "enterprise_owner": "people", "domain": "people",
    "group": "people", "subgroup": "people", "display_order": "people", "goal": "people", "notes": "people",
    "active": "people", "hidden": "people",
    "used_in_reports": "countersign",
}


class CatalogError(Exception):
    """A catalog can't be read at all (a broken setting, a fixture file that isn't there)."""


# ---------------------------------------------------------------- capabilities

@dataclass(frozen=True)
class Capabilities:
    """What one catalog can do. Every check asks; whatever is False is "not checked" with cannot()'s reason."""
    metrics: bool = False
    terms: bool = False
    models: bool = False
    coverage: bool = False
    status: bool = False
    owners_by_role: bool = False
    stamps: bool = False
    workflow: bool = False
    write: bool = False

    WHAT = {"metrics": "holds no metric definitions", "terms": "holds no business terms",
            "models": "holds no record of Power BI models", "coverage": "doesn't say which metrics a model covers",
            "status": "has no lifecycle status", "owners_by_role": "doesn't hold owners by role",
            "stamps": "has no change stamps", "workflow": "has no approval workflow",
            "write": "can't be written to by Countersign"}

    def cannot(self, what: str, catalog: str) -> str | None:
        """None when the catalog can; otherwise the reason a check shows as not checked."""
        if getattr(self, what):
            return None
        return f"not checked: the catalog ({catalog}) {self.WHAT[what]}"


NO_CATALOG = Capabilities()
FIXTURE_CAPABILITIES = Capabilities(metrics=True, terms=True, models=True, coverage=True, status=True,
                                    owners_by_role=True, stamps=True, workflow=False, write=False)
OPENMETADATA_CAPABILITIES = FIXTURE_CAPABILITIES      # read only in C8b: no workflow, no write


# ---------------------------------------------------------------- settings

@dataclass(frozen=True)
class AttributeRule:
    name: str                  # the catalog's own field: a dotted path in OpenMetadata, an attribute type, a
                               # responsibility role or an asset field in Collibra
    rule: str                  # required, optional or required_for_ratios
    filled_by: str             # ai_drafts, people or countersign


@dataclass(frozen=True)
class CatalogConfig:
    adapter: str
    sensitivity: str
    fixture_shape: str
    metric_id_from: str                        # id, name or attribute
    metric_id_attribute: str | None
    metric_id_pattern: re.Pattern | None
    statuses: Mapping[str, str]                # the catalog's status word -> a meaning in MEANINGS
    certified_by: str                          # status or attribute
    certified_attribute: str | None
    attributes: Mapping[str, AttributeRule]
    coverage_from: str                         # property or relation
    coverage_name: str | None
    model_key_field: str | None
    asset_types: Mapping[str, str]             # Collibra: metric, term, model -> asset type name
    patterns: IdentityPatterns
    catalog_id: str | None = None              # C8c: the catalog's name in Countersign (catalog.id), which its key is made from
    status_from: str = "native"                # C8b: native (the catalog's own status) or property
    status_property: str | None = None
    model_table_from: str = "columns"          # C8b: how a model record says it has a metric table (R-061)
    model_table_property: str | None = None

    @property
    def people_fields(self) -> tuple[str, ...]:
        return tuple(f for f, r in self.attributes.items() if r.filled_by == "people")


def config_from(block: Mapping[str, Any], adapter: str, patterns: IdentityPatterns) -> CatalogConfig:
    """The catalog block of organization.yml (already checked by the settings rules) as a CatalogConfig."""
    mid = block["metric_id"]
    cov = block["coverage"]
    return CatalogConfig(
        adapter=adapter, sensitivity=block["sensitivity"], fixture_shape=block["fixture_shape"],
        metric_id_from=mid["from"], metric_id_attribute=mid["attribute"],
        metric_id_pattern=re.compile(mid["pattern"]) if mid["pattern"] else None,
        statuses=dict(block["statuses"]), certified_by=block["certified_by"],
        certified_attribute=block["certified_attribute"],
        attributes={k: AttributeRule(v["name"], v["rule"], v["filled_by"]) for k, v in block["attribute_map"].items()},
        coverage_from=cov["from"], coverage_name=cov["name"], model_key_field=cov["model_key"],
        asset_types=dict(block["asset_types"]), patterns=patterns, catalog_id=block.get("id"),
        status_from=(block.get("status") or {}).get("from", "native"),
        status_property=(block.get("status") or {}).get("property"),
        model_table_from=(block.get("model_metric_table") or {}).get("from", "columns"),
        model_table_property=(block.get("model_metric_table") or {}).get("property"))


def config_for(project: Project) -> CatalogConfig:
    """The organization's catalog settings. A broken setting raises SettingsError: nothing falls back."""
    return config_from(load_setting(project, "catalog"), load_setting(project, "adapters.governance_catalog"),
                       identity_patterns_for(project))


def catalog_key_of(adapter: str, address: str) -> str:
    """Eight hex characters naming which catalog a read is of, without saying where it is (like a scan's
    tenant_key). Never the address itself. 127.0.0.1 reads as localhost (C8b), so one local OpenMetadata keeps one
    key whichever of the two its base URL names."""
    address = address.strip().lower().rstrip("/").replace("://127.0.0.1:", "://localhost:")
    return hashlib.sha256(f"{adapter}:{address}".encode("utf-8")).hexdigest()[:8]


def catalog_key_for(catalog_id: str | None, adapter: str, address: str) -> str:
    """The key of a configured catalog (C8c). With catalog.id set it is made from that name alone, so moving the catalog to
    another address, or reading the made-up copy of it, keeps every signed link; without one, from the address."""
    if catalog_id is None:
        return catalog_key_of(adapter, address)
    return hashlib.sha256(f"catalog:{catalog_id}".encode("utf-8")).hexdigest()[:8]


def person_ref(kind: str, catalog_id: Any) -> str:
    """A person or team as Countersign keeps them: the kind and a short hash of the catalog's ID. Restricted."""
    kind = kind if kind in PERSON_KINDS else "user"
    return f"{kind}:{hashlib.sha256(str(catalog_id).encode('utf-8')).hexdigest()[:12]}"


# ---------------------------------------------------------------- what a read holds

@dataclass
class Metric:
    uid: str                                   # the catalog's stable ID (survives renames)
    display_id: str | None                     # the ID people see (metric_id); None: no ID yet
    name: str | None
    display_name: str | None
    description: str | None
    status: str | None                         # the catalog's own word; None: it has none
    meaning: str | None                        # the status's meaning from catalog.statuses; None: not in the map
    certified: bool | None                     # None: can't tell (the certification attribute is withheld)
    attributes: dict[str, Any] = field(default_factory=dict)   # attribute map field -> value (people as refs)
    models: list[str] = field(default_factory=list)            # model records' uids that cover it
    terms: list[str] = field(default_factory=list)             # business terms' uids linked to it
    version: str | None = None                 # the catalog's own version or modified stamp, as text
    modified: int | None = None                # the catalog's modified time, in milliseconds since 1970
    withheld: dict[str, str] = field(default_factory=dict)     # field -> why its value isn't kept

    @property
    def shown_name(self) -> str | None:
        return self.display_name or self.name

    def people(self) -> dict[str, list[str]]:
        """Owners and other people by attribute field: refs only."""
        return {f: v for f, v in self.attributes.items() if isinstance(v, list) and v and all(_is_ref(x) for x in v)}


@dataclass
class Term:
    uid: str
    name: str | None
    description: str | None
    status: str | None
    meaning: str | None
    owners: list[str] = field(default_factory=list)
    metrics: list[str] = field(default_factory=list)
    version: str | None = None
    modified: int | None = None
    withheld: dict[str, str] = field(default_factory=dict)


@dataclass
class ModelRecord:
    uid: str
    name: str | None
    model_key: str | None                      # matches pbip_model's model key; None: the record carries none
    metrics: list[str] = field(default_factory=list)
    version: str | None = None
    modified: int | None = None
    withheld: dict[str, str] = field(default_factory=dict)
    tables: dict[str, list[str]] | None = None # C8b: the tables the record lists, each with its column names; None:
                                               # the record lists none (or the catalog's shape doesn't say)
    metric_table: bool | None = None           # C8b, catalog.model_metric_table.from property: the record's own
                                               # true or false; None: not read that way, or no value


@dataclass
class CatalogRead:
    adapter: str
    shape: str
    catalog_key: str
    capabilities: Capabilities
    parts: dict[str, dict] = field(default_factory=dict)       # part -> {"state": present|partial|missing, "why": ...}
    metrics: list[Metric] = field(default_factory=list)
    terms: list[Term] = field(default_factory=list)
    models: list[ModelRecord] = field(default_factory=list)
    unread_fields: int = 0                     # fields the parser doesn't know, left out (never shown)
    metric_tags: dict[str, Any] | None = None  # C8b: tags on metrics, counted by where they come from (tag_counts);
                                               # None: the catalog's shape doesn't say. Never a tag's name

    def as_dict(self) -> dict:
        data = asdict(self)
        data["capabilities"] = asdict(self.capabilities)
        return data

    def people(self) -> set[str]:
        found: set[str] = set()
        for m in self.metrics:
            for refs in m.people().values():
                found.update(refs)
        for t in self.terms:
            found.update(t.owners)
        return found

    def metric(self, uid: str) -> Metric | None:
        return next((m for m in self.metrics if m.uid == uid), None)


def _is_ref(value: Any) -> bool:
    return isinstance(value, str) and value.split(":", 1)[0] in PERSON_KINDS and len(value.split(":", 1)) == 2 \
        and re.fullmatch(r"[0-9a-f]{12}", value.split(":", 1)[1]) is not None


# ---------------------------------------------------------------- shared pieces

class _Withheld:
    """Collects which fields of one item a person was found in."""

    def __init__(self, patterns: IdentityPatterns):
        self.patterns = patterns
        self.found: dict[str, str] = {}

    def text(self, fieldname: str, value: Any) -> Any:
        """A text value kept as it is, or None with the reason when an identity pattern matches anywhere in it.
        Lists and numbers pass through (each text in a list is checked; one match withholds the whole list)."""
        if isinstance(value, str):
            value = value.strip()
            if not value:
                return None
            hits = self.patterns.found_in(value)
            if hits:
                self.found[fieldname] = "a person is inside it (" + ", ".join(hits) + ")"
                return None
            return value
        if isinstance(value, list):
            for item in value:
                if isinstance(item, str) and not _is_ref(item) and self.patterns.found_in(item):
                    self.found[fieldname] = "a person is inside it (" + ", ".join(self.patterns.found_in(item)) + ")"
                    return None
            return value
        return value


def _meaning(config: CatalogConfig, status: str | None) -> str | None:
    return config.statuses.get(status) if status is not None else None


def _display_id(config: CatalogConfig, uid: str, name: str | None, attribute_value: Any) -> str | None:
    if config.metric_id_from == "id":
        value = uid
    elif config.metric_id_from == "name":
        value = name
    else:
        value = attribute_value
    if not isinstance(value, str) or not value.strip():
        return None
    value = value.strip()
    if config.metric_id_pattern is not None and not config.metric_id_pattern.search(value):
        return None
    return value


def _stamp_state(items: Iterable[Any]) -> dict:
    items = list(items)
    if not items:
        return {"state": PRESENT, "why": None}
    without = sum(1 for i in items if i.version is None and i.modified is None)
    if without == 0:
        return {"state": PRESENT, "why": None}
    if without == len(items):
        return {"state": MISSING, "why": "no item carries a version or modified stamp"}
    return {"state": PARTIAL, "why": f"{without} item(s) carry no version or modified stamp"}


def _pages(answers: Any, key: str, part: str, parts: dict, follow: str) -> list[dict]:
    """The items of one part from its pages in order. A page that isn't the expected shape stops the part as
    partial with why; a missing answer list makes it missing. Never an empty list in place of a failure."""
    if answers is None:
        parts[part] = {"state": MISSING, "why": "no answer for this part"}
        return []
    items: list[dict] = []
    for n, page in enumerate(answers):
        if n >= PAGE_LIMIT:
            parts[part] = {"state": PARTIAL, "why": f"stopped after {PAGE_LIMIT} pages"}
            return items
        if not isinstance(page, dict) or not isinstance(page.get(key), list) \
                or not all(isinstance(i, dict) for i in page[key]):
            parts[part] = {"state": PARTIAL if items else MISSING,
                           "why": f"page {n + 1} isn't in the expected shape (no list under {key!r})"}
            return items
        items += page[key]
        last = n == len(answers) - 1
        if follow == "after":                      # OpenMetadata: a page with paging.after has a next one
            more = bool((page.get("paging") or {}).get("after"))
        else:                                      # Collibra: offset + results < total
            total, offset = page.get("total"), page.get("offset", 0)
            more = isinstance(total, int) and isinstance(offset, int) and offset + len(page[key]) < total
        if more and last:
            parts[part] = {"state": PARTIAL, "why": f"page {n + 1} says more follow, but none came"}
            return items
        if not more:
            if not last:
                parts[part] = {"state": PARTIAL, "why": f"page {n + 1} says it is the last, but more came"}
                return items
            break
    parts[part] = {"state": PRESENT, "why": None}
    return items


# ---------------------------------------------------------------- OpenMetadata

OM_METRIC_KEYS = frozenset({
    "id", "name", "fullyQualifiedName", "displayName", "description", "metricExpression", "metricType",
    "unitOfMeasurement", "customUnitOfMeasurement", "granularity", "owners", "reviewers", "experts", "domains",
    "dataProducts", "tags", "certification", "entityStatus", "status", "extension", "relatedMetrics", "followers",
    "votes", "version", "updatedAt", "updatedBy", "href", "deleted", "changeDescription", "incrementalChangeDescription",
    "lifeCycle", "style", "provider"})
OM_TERM_KEYS = frozenset({
    "id", "name", "fullyQualifiedName", "displayName", "description", "glossary", "parent", "children",
    "relatedTerms", "references", "synonyms", "owners", "reviewers", "experts", "domains", "tags", "entityStatus",
    "status", "extension", "version", "updatedAt", "updatedBy", "href", "deleted", "changeDescription",
    "incrementalChangeDescription", "usageCount", "childrenCount", "style", "mutuallyExclusive", "provider",
    "certification", "followers", "votes"})
OM_MODEL_KEYS = frozenset({
    "id", "name", "fullyQualifiedName", "displayName", "description", "dataModelType", "service", "serviceType",
    "columns", "sql", "project", "owners", "domains", "tags", "extension", "version", "updatedAt", "updatedBy", "href",
    "deleted", "changeDescription", "incrementalChangeDescription", "followers", "votes", "certification",
    "entityStatus", "lifeCycle"})


def _om_path(entity: Mapping, path: str) -> Any:
    value: Any = entity
    for part in path.split("."):
        if not isinstance(value, Mapping) or part not in value:
            return None
        value = value[part]
    return value


def _om_value(raw: Any) -> Any:
    """An OpenMetadata value as Countersign keeps it: entity references to users and teams become refs; other
    references (domains, glossary terms) become their name; text, numbers and flags stay."""
    if isinstance(raw, Mapping):
        kind = raw.get("type")
        if kind in PERSON_KINDS:
            return [person_ref(kind, raw.get("id"))]
        if "id" in raw and ("name" in raw or "fullyQualifiedName" in raw):
            return raw.get("displayName") or raw.get("name") or raw.get("fullyQualifiedName")
        if "tagLabel" in raw:                       # a certification: its tag
            return (raw.get("tagLabel") or {}).get("tagFQN")
        if "tagFQN" in raw:
            return raw.get("tagFQN")
        return None
    if isinstance(raw, list):
        out: list = []
        for item in raw:
            value = _om_value(item)
            if isinstance(value, list):
                out += value
            elif value is not None:
                out.append(value)
        if len(out) == 1 and not _is_ref(out[0]):     # one domain, one tag: the value itself, as Collibra gives it
            return out[0]
        return out or None
    if isinstance(raw, (str, int, float, bool)):
        return raw
    return None


def _om_stamp(entity: Mapping) -> tuple[str | None, int | None]:
    version = entity.get("version")
    modified = entity.get("updatedAt")
    return (str(version) if isinstance(version, (int, float)) and not isinstance(version, bool) else None,
            modified if isinstance(modified, int) and not isinstance(modified, bool) else None)


def _om_status(entity: Mapping, config: CatalogConfig | None = None) -> str | None:
    """The status word: OpenMetadata's entityStatus (the older glossary field status), or from C8b a custom property
    (catalog.status.from property), where a one-item list (a single-select enum) gives its one word."""
    if config is not None and config.status_from == "property":
        status = _om_path(entity, config.status_property) if config.status_property else None
        if isinstance(status, list) and len(status) == 1:
            status = status[0]
    else:
        status = entity.get("entityStatus", entity.get("status"))
    return status.strip() if isinstance(status, str) and status.strip() else None


TAG_SOURCES = ("Classification", "Glossary")


def tag_counts(metrics_raw: Iterable[Mapping]) -> dict[str, Any]:
    """The tags on metrics, counted: {"tags": all, "metrics": how many metrics have one, "by_source": {source: n}}.
    The source is one of OpenMetadata's two words, or "other": a tag's name or any other word is never kept."""
    by_source: dict[str, int] = {}
    tagged = 0
    for raw in metrics_raw:
        tags = [t for t in raw.get("tags") or [] if isinstance(t, Mapping)] if isinstance(raw.get("tags"), list) else []
        tagged += bool(tags)
        for tag in tags:
            source = tag.get("source") if tag.get("source") in TAG_SOURCES else "other"
            by_source[source] = by_source.get(source, 0) + 1
    return {"tags": sum(by_source.values()), "metrics": tagged, "by_source": dict(sorted(by_source.items()))}


def _om_tables(columns: Any, w: "_Withheld") -> dict[str, list[str]] | None:
    """A model record's tables from its columns (C8b): a column with child columns is a table, and its children are
    its columns. None when the record lists no table. A name with a person inside it is left out, and the record
    notes it (withheld "tables")."""
    if not isinstance(columns, list):
        return None
    tables: dict[str, list[str]] = {}
    for column in columns:
        if not isinstance(column, Mapping) or not isinstance(column.get("children"), list) or not column["children"]:
            continue
        name = w.text("tables", column.get("displayName") or column.get("name"))
        if not isinstance(name, str):
            continue
        children = []
        for child in column["children"]:
            if isinstance(child, Mapping):
                child_name = w.text("tables", child.get("displayName") or child.get("name"))
                if isinstance(child_name, str):
                    children.append(child_name)
        tables[name] = children
    return tables or None


def parse_openmetadata(answers: Mapping[str, Any], config: CatalogConfig, catalog_key: str,
                       capabilities: Capabilities = FIXTURE_CAPABILITIES, adapter: str = "fixture") -> CatalogRead:
    """OpenMetadata's answers, each part a list of pages in order: metrics (GET /api/v1/metrics), terms
    (GET /api/v1/glossaryTerms) and models (GET /api/v1/dashboard/datamodels). Pages are joined by paging.after."""
    read = CatalogRead(adapter=adapter, shape="openmetadata", catalog_key=catalog_key, capabilities=capabilities)
    metrics_raw = _pages(answers.get("metrics"), "data", "metrics", read.parts, "after")
    terms_raw = _pages(answers.get("terms"), "data", "terms", read.parts, "after")
    models_raw = _pages(answers.get("models"), "data", "models", read.parts, "after")

    terms_by_fqn: dict[str, Term] = {}
    for raw in terms_raw:
        read.unread_fields += len(set(raw) - OM_TERM_KEYS)
        w = _Withheld(config.patterns)
        status = _om_status(raw)
        version, modified = _om_stamp(raw)
        term = Term(uid=str(raw.get("id")), name=w.text("name", raw.get("displayName") or raw.get("name")),
                    description=w.text("description", raw.get("description")), status=status,
                    meaning=_meaning(config, status), owners=_om_value(raw.get("owners")) or [],
                    version=version, modified=modified)
        term.withheld = w.found
        read.terms.append(term)
        if isinstance(raw.get("fullyQualifiedName"), str):
            terms_by_fqn[raw["fullyQualifiedName"]] = term

    models_by_key: dict[str, ModelRecord] = {}
    for raw in models_raw:
        read.unread_fields += len(set(raw) - OM_MODEL_KEYS)
        w = _Withheld(config.patterns)
        version, modified = _om_stamp(raw)
        key = _om_path(raw, config.model_key_field) if config.model_key_field else None
        record = ModelRecord(uid=str(raw.get("id")), name=w.text("name", raw.get("displayName") or raw.get("name")),
                             model_key=w.text("model_key", key) if isinstance(key, str) else None,
                             version=version, modified=modified, tables=_om_tables(raw.get("columns"), w))
        if config.model_table_from == "property" and config.model_table_property:
            flag = _om_path(raw, config.model_table_property)
            if isinstance(flag, list) and len(flag) == 1:
                flag = flag[0]
            if isinstance(flag, str) and flag.strip().lower() in ("true", "false"):
                flag = flag.strip().lower() == "true"
            record.metric_table = flag if isinstance(flag, bool) else None
        record.withheld = w.found
        read.models.append(record)
        if record.model_key:
            models_by_key[record.model_key] = record

    read.metric_tags = tag_counts(metrics_raw)
    for raw in metrics_raw:
        read.unread_fields += len(set(raw) - OM_METRIC_KEYS)
        metric = _om_metric(raw, config)
        read.metrics.append(metric)
        if config.coverage_from == "property" and config.coverage_name:
            covered = _om_path(raw, config.coverage_name)
            keys = [covered] if isinstance(covered, str) else covered if isinstance(covered, list) else []
            for key in keys:
                record = models_by_key.get(key) if isinstance(key, str) else None
                if record is not None:
                    metric.models.append(record.uid)
                    record.metrics.append(metric.uid)
        for tag in raw.get("tags") or []:
            if isinstance(tag, Mapping) and tag.get("source") == "Glossary" and tag.get("tagFQN") in terms_by_fqn:
                term = terms_by_fqn[tag["tagFQN"]]
                metric.terms.append(term.uid)
                term.metrics.append(metric.uid)

    if read.parts["metrics"]["state"] != MISSING:
        read.parts["stamps"] = _stamp_state([*read.metrics, *read.terms, *read.models])
    else:
        read.parts["stamps"] = {"state": MISSING, "why": "the metrics part is missing"}
    return read


def _om_metric(raw: Mapping, config: CatalogConfig) -> Metric:
    w = _Withheld(config.patterns)
    uid = str(raw.get("id"))
    attributes: dict[str, Any] = {}
    for fieldname, rule in config.attributes.items():
        attributes[fieldname] = w.text(fieldname, _om_value(_om_path(raw, rule.name)))
    status = _om_status(raw, config)
    version, modified = _om_stamp(raw)
    id_value = _om_value(_om_path(raw, config.metric_id_attribute)) if config.metric_id_attribute else None
    name = w.text("name", raw.get("name"))
    metric = Metric(
        uid=uid, display_id=_display_id(config, uid, name, w.text("metric_id", id_value)),
        name=name, display_name=w.text("display_name", raw.get("displayName")),
        description=w.text("description", raw.get("description")), status=status, meaning=_meaning(config, status),
        certified=_certified(config, status, _om_value(_om_path(raw, config.certified_attribute))
                             if config.certified_attribute else None, w, "certified"),
        attributes=attributes, version=version, modified=modified)
    metric.withheld = w.found
    return metric


def _certified(config: CatalogConfig, status: str | None, attribute_value: Any, w: _Withheld,
               fieldname: str) -> bool | None:
    if config.certified_by == "status":
        meaning = _meaning(config, status)
        return None if meaning is None else meaning == "accepted"     # a status not in the map: can't tell
    value = w.text(fieldname, attribute_value)
    if fieldname in w.found:
        return None
    if isinstance(value, bool):
        return value
    return bool(value)


# ---------------------------------------------------------------- Collibra

COLLIBRA_ASSET_KEYS = frozenset({
    "id", "name", "displayName", "type", "status", "domain", "createdBy", "createdOn", "lastModifiedBy",
    "lastModifiedOn", "system", "resourceType", "articulationScore", "excludedFromAutoHyperlinking", "avgRating",
    "ratingsCount"})


def _collibra_ref(value: Any) -> str | None:
    if isinstance(value, Mapping):
        name = value.get("name")
        return name if isinstance(name, str) else None
    return None


def parse_collibra(answers: Mapping[str, Any], config: CatalogConfig, catalog_key: str,
                   capabilities: Capabilities = FIXTURE_CAPABILITIES, adapter: str = "fixture") -> CatalogRead:
    """Collibra's REST 2.0 answers, each a list of pages (offset, limit, total, results): assets (GET /rest/2.0/assets,
    every asset type), attributes (GET /rest/2.0/attributes), relations (GET /rest/2.0/relations) and
    responsibilities (GET /rest/2.0/responsibilities). Which asset type is a metric, a term or a model is set in
    catalog.asset_types; nothing is guessed from a name."""
    read = CatalogRead(adapter=adapter, shape="collibra", catalog_key=catalog_key, capabilities=capabilities)
    found: dict[str, dict] = {}
    assets = _pages(answers.get("assets"), "results", "assets", found, "offset")
    attributes = _pages(answers.get("attributes"), "results", "attributes", found, "offset")
    relations = _pages(answers.get("relations"), "results", "relations", found, "offset")
    responsibilities = _pages(answers.get("responsibilities"), "results", "responsibilities", found, "offset")

    def worst(*names: str) -> dict:
        states = [found[n] for n in names]
        for state in (MISSING, PARTIAL):
            hit = next((s for s in states if s["state"] == state), None)
            if hit is not None:
                which = next(n for n in names if found[n] is hit)
                return {"state": state, "why": f"{which}: {hit['why']}"}
        return {"state": PRESENT, "why": None}

    read.parts["metrics"] = worst("assets", "attributes", "responsibilities")
    read.parts["terms"] = worst("assets", "attributes", "relations")
    read.parts["models"] = worst("assets", "attributes", "relations")

    attrs_by_asset: dict[str, dict[str, Any]] = {}
    for a in attributes:
        asset_id = (a.get("asset") or {}).get("id")
        type_name = _collibra_ref(a.get("type"))
        if asset_id is None or type_name is None:
            continue
        attrs_by_asset.setdefault(str(asset_id), {})[type_name] = a.get("value")
    people_by_asset: dict[str, dict[str, list[str]]] = {}
    for r in responsibilities:
        asset_id = (r.get("resource") or r.get("baseResource") or {}).get("id")
        role = _collibra_ref(r.get("role"))
        owner = r.get("owner") or {}
        if asset_id is None or role is None or "id" not in owner:
            continue
        kind = "team" if owner.get("resourceType") == "UserGroup" else "user"
        people_by_asset.setdefault(str(asset_id), {}).setdefault(role, []).append(person_ref(kind, owner["id"]))

    types = config.asset_types
    by_type: dict[str, list[dict]] = {"metric": [], "term": [], "model": []}
    for asset in assets:
        type_name = _collibra_ref(asset.get("type"))
        read.unread_fields += len(set(asset) - COLLIBRA_ASSET_KEYS)
        for kind in by_type:
            if type_name is not None and type_name == types.get(kind):
                by_type[kind].append(asset)

    metrics: dict[str, Metric] = {}
    for asset in by_type["metric"]:
        metric = _collibra_metric(asset, attrs_by_asset.get(str(asset.get("id")), {}),
                                  people_by_asset.get(str(asset.get("id")), {}), config)
        metrics[metric.uid] = metric
        read.metrics.append(metric)
    terms: dict[str, Term] = {}
    for asset in by_type["term"]:
        uid = str(asset.get("id"))
        w = _Withheld(config.patterns)
        own = attrs_by_asset.get(uid, {})
        status = _collibra_ref(asset.get("status"))
        desc_field = config.attributes.get("description")
        term = Term(uid=uid, name=w.text("name", asset.get("displayName") or asset.get("name")),
                    description=w.text("description", own.get(desc_field.name) if desc_field else None),
                    status=status, meaning=_meaning(config, status),
                    owners=[ref for refs in people_by_asset.get(uid, {}).values() for ref in refs],
                    version=_ms_text(asset.get("lastModifiedOn")), modified=_ms(asset.get("lastModifiedOn")))
        term.withheld = w.found
        terms[uid] = term
        read.terms.append(term)
    models: dict[str, ModelRecord] = {}
    for asset in by_type["model"]:
        uid = str(asset.get("id"))
        w = _Withheld(config.patterns)
        key = attrs_by_asset.get(uid, {}).get(config.model_key_field) if config.model_key_field else None
        record = ModelRecord(uid=uid, name=w.text("name", asset.get("displayName") or asset.get("name")),
                             model_key=w.text("model_key", key) if isinstance(key, str) else None,
                             version=_ms_text(asset.get("lastModifiedOn")), modified=_ms(asset.get("lastModifiedOn")))
        record.withheld = w.found
        models[uid] = record
        read.models.append(record)

    for rel in relations:
        source, target = str((rel.get("source") or {}).get("id")), str((rel.get("target") or {}).get("id"))
        role = (rel.get("type") or {}).get("role")
        for a, b in ((source, target), (target, source)):
            if a in models and b in metrics and config.coverage_from == "relation" and role == config.coverage_name:
                models[a].metrics.append(b)
                metrics[b].models.append(a)
            if a in terms and b in metrics:
                terms[a].metrics.append(b)
                metrics[b].terms.append(a)

    read.parts["stamps"] = (_stamp_state([*read.metrics, *read.terms, *read.models])
                            if found["assets"]["state"] != MISSING else
                            {"state": MISSING, "why": "assets: " + str(found["assets"]["why"])})
    return read


def _ms(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _ms_text(value: Any) -> str | None:
    return str(value) if _ms(value) is not None else None


def _collibra_metric(asset: Mapping, attrs: Mapping[str, Any], people: Mapping[str, list[str]],
                     config: CatalogConfig) -> Metric:
    w = _Withheld(config.patterns)
    uid = str(asset.get("id"))
    asset_fields = {"name": asset.get("name"), "displayName": asset.get("displayName"),
                    "domain": _collibra_ref(asset.get("domain"))}

    def lookup(name: str | None) -> Any:
        if name is None:
            return None
        if name in attrs:
            return attrs[name]
        if name in people:
            return list(people[name])
        return asset_fields.get(name)

    attributes = {f: w.text(f, lookup(rule.name)) for f, rule in config.attributes.items()}
    status = _collibra_ref(asset.get("status"))
    name = w.text("name", asset.get("name"))
    desc_field = config.attributes.get("description")
    metric = Metric(
        uid=uid, display_id=_display_id(config, uid, name, w.text("metric_id", lookup(config.metric_id_attribute))),
        name=name, display_name=w.text("display_name", asset.get("displayName")),
        description=w.text("description", lookup(desc_field.name) if desc_field else None),
        status=status, meaning=_meaning(config, status),
        certified=_certified(config, status, lookup(config.certified_attribute), w, "certified"),
        attributes=attributes, version=_ms_text(asset.get("lastModifiedOn")), modified=_ms(asset.get("lastModifiedOn")))
    metric.withheld = w.found
    return metric


PARSERS = {"openmetadata": parse_openmetadata, "collibra": parse_collibra}


# ---------------------------------------------------------------- the metric ending (designed in C8a, used from C8c)

DEFAULT_ENDING = "Metric: {name} ({id})"


def ending_regex(template: str = DEFAULT_ENDING) -> re.Pattern:
    """What a metric ending looks like at the very end of a description: the template with {name} as any text on one
    line and {id} as text with no space or parenthesis, after whitespace or at the start (docs/plans/catalog.md,
    section 4). Text in the middle of a description never matches."""
    body = re.escape(template).replace(re.escape("{name}"), r"(?P<name>[^\n]+?)") \
                              .replace(re.escape("{id}"), r"(?P<id>[^\s()]+)")
    return re.compile(r"(?:\A|\s)" + body + r"\s*\Z")


def ends_like_ending(text: str | None, template: str = DEFAULT_ENDING, id_pattern: re.Pattern | None = None) -> bool:
    """True when the text ends in the ending's pattern (and its ID matches id_pattern, when one is given). A signed
    body may never do so (C8c), so splitting body from ending is never ambiguous."""
    if not text:
        return False
    match = ending_regex(template).search(text)
    return match is not None and (id_pattern is None or id_pattern.search(match.group("id")) is not None)


# ---------------------------------------------------------------- counts

def counts(read: CatalogRead) -> dict[str, Any]:
    """Every number a read summary shows, worked out here by code. Counts only: no names, no values."""
    by_meaning = {m: sum(1 for x in read.metrics if x.meaning == m) for m in MEANINGS}
    people = read.people()
    return {
        "metrics": len(read.metrics), "metrics_by_meaning": by_meaning,
        "metrics_status_not_in_map": sum(1 for x in read.metrics if x.status is not None and x.meaning is None),
        "metrics_no_status": sum(1 for x in read.metrics if x.status is None),
        "metrics_certified": sum(1 for x in read.metrics if x.certified),
        "metrics_with_id": sum(1 for x in read.metrics if x.display_id),
        "metrics_without_id": sum(1 for x in read.metrics if not x.display_id),
        "terms": len(read.terms), "terms_linked": sum(1 for t in read.terms if t.metrics),
        "models": len(read.models),
        "coverage_pairs": sum(len(m.models) for m in read.metrics),
        "people": sum(1 for p in people if p.startswith("user:")),
        "teams": sum(1 for p in people if p.startswith("team:")),
        "values_withheld": sum(len(x.withheld) for x in [*read.metrics, *read.terms, *read.models]),
        "unread_fields": read.unread_fields,
    }
