"""Reading a real OpenMetadata, the plain part (Connectors C8b; docs/plans/catalog_openmetadata.md): no network here.

scripts/openmetadata_api.py is the only module that reaches OpenMetadata, and only the owner's local one
(localhost or 127.0.0.1, port 8585, GET only). This module never imports it: scan_catalog.py builds the
client and hands it in as a Fetcher. What lives here:

    read(fetcher, config, block, catalog_key)   the call plan, in order: the version (another major or minor release
                                  stops; another patch warns), who the token is (a bot, not an admin, or the read stops),
                                  what the bot may do (view only, or a warning naming the operations), which custom
                                  properties exist, then the three lists, page by page. Returns the CatalogRead (through
                                  catalog.parse_openmetadata, the parser the fixture uses) and what the read learned
                                  about the catalog (version, bot, rights, properties, warnings)
    dry_run_lines(...)            every call a live read would make, making none
    ResponsesSeen                 the shape of each answer (status, header names, body paths with their types and how
                                  often each occurs; never a value), saved with the read as responses_seen
    compare_lines(...)            a saved read's responses_seen against the made-up catalog's answers
                                  (scan_catalog.py --compare-fixture): field paths, types and counts only, every word
                                  from fixtures/catalog/field_names.json or a fixed label
    source_lines(saved)           what --read, --show and the Status screen say about the catalog itself

Kept from the version, whoami and permissions answers: the release number, two true or false values (isBot, isAdmin)
and the operation names allowed beyond viewing, counted by resource type. Never a name, address, role, policy or
message. People in the lists are kept only as hashed refs (catalog.py). Nothing here goes to AI or the ledger.
"""

from __future__ import annotations

import datetime as dt
import json
import re
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Protocol

from . import scan_shape
from .catalog import (MISSING, OPENMETADATA_CAPABILITIES, PARTIAL, CatalogConfig, CatalogError, CatalogRead,
                      parse_openmetadata)

ADAPTER = "openmetadata"
SETUP_DOC = "docs/setup/openmetadata-local.md"
API = "/api/v1"
PAGE_SIZE = 100
METRIC_FIELDS = "owners,reviewers,domains,tags,extension"
TERM_FIELDS = "owners,reviewers,tags"
MODEL_FIELDS = "owners,extension,columns"
LISTS = {"metrics": ("metrics", METRIC_FIELDS), "terms": ("terms", TERM_FIELDS), "models": ("models", MODEL_FIELDS)}
CALL_ORDER = ("version", "whoami", "permissions", "metricType", "modelType", "metrics", "terms", "models")
PATHS = {"version": "/system/version", "whoami": "/users/loggedInUser", "permissions": "/permissions",
         "metricType": "/metadata/types/name/metric", "modelType": "/metadata/types/name/dashboardDataModel",
         "metrics": "/metrics", "terms": "/glossaryTerms", "models": "/dashboard/datamodels"}
VOCABULARY_FILE = Path("fixtures") / "catalog" / "field_names.json"
FIXTURE_API = Path("fixtures") / "catalog" / "contoso" / "openmetadata" / "api" / "responses.json"
FIXTURE_LISTS = {"metrics": "metrics.json", "terms": "glossaryTerms.json", "models": "datamodels.json"}
RELEASE = re.compile(r"(\d{1,3})\.(\d{1,3})\.(\d{1,3})")
OPERATION = re.compile(r"[A-Z][A-Za-z]{1,40}")
VIEW = re.compile(r"View[A-Za-z]*")
ALLOWED_ACCESS = ("allow", "conditionalAllow")
EXPIRY_WARNING_DAYS = 7


class ReadStopped(CatalogError):
    """The read stopped before or during the calls: nothing is saved. The message never holds the token."""


class PartFailed(Exception):
    """One call failed (403, 404, no answer after the retries, the call budget used up, an answer that isn't JSON).
    `why` is short and plain, and never holds a value from the answer."""

    def __init__(self, why: str, status: int | None = None):
        super().__init__(why)
        self.why, self.status = why, status


class Fetcher(Protocol):
    """What the client gives this module: one allowed GET, its JSON answer, or PartFailed or ReadStopped."""

    base_url: str

    def get(self, name: str, query: Mapping[str, str] | None = None) -> Any: ...


# ---------------------------------------------------------------- the checks before the data calls

def version_check(answer: Any, pinned: str) -> tuple[str, str | None]:
    """(the release, a warning or None). Raises ReadStopped for another major or minor release, or an answer the
    release can't be read from."""
    found = answer.get("version") if isinstance(answer, Mapping) else None
    match = RELEASE.match(found) if isinstance(found, str) else None
    want = RELEASE.fullmatch(pinned)
    if match is None or want is None:
        raise ReadStopped("OpenMetadata's version answer doesn't say which release it is, so the read stopped before "
                          f"any data call. Countersign reads {pinned}; see {SETUP_DOC}.")
    release = ".".join(match.groups())
    if match.groups()[:2] != want.groups()[:2]:
        raise ReadStopped(f"This OpenMetadata is {release}; Countersign reads {want.group(1)}.{want.group(2)}.x "
                          f"(checked against {pinned}). The read stopped before any data call. See {SETUP_DOC}.")
    if release != pinned:
        return release, (f"read with {release}; the reader was checked against {pinned}: run "
                         "scan_catalog.py --compare-fixture")
    return release, None


def bot_check(answer: Any) -> dict:
    """{"is_bot": True, "is_admin": False}, or ReadStopped. Nothing else from the answer is kept."""
    is_bot = answer.get("isBot") if isinstance(answer, Mapping) else None
    is_admin = answer.get("isAdmin") if isinstance(answer, Mapping) else None
    if not isinstance(is_bot, bool) or not isinstance(is_admin, bool):
        raise ReadStopped("OpenMetadata's answer doesn't say whether this token is a bot's, so nothing else was read. "
                          f"Countersign reads only with the read-only bot's token ({SETUP_DOC}, steps 5 to 7).")
    if not is_bot or is_admin:
        raise ReadStopped("This token belongs to a person, not a bot (or to an admin). Countersign reads only with the "
                          f"read-only bot's token ({SETUP_DOC}, steps 5 to 7). Nothing else was read.")
    return {"is_bot": True, "is_admin": False}


def rights_of(answer: Any) -> dict:
    """What the bot may do: {"view_only": bool, "beyond_view": {operation: number of resource types}}, or
    {"view_only": None, "why": ...} when the answer can't be read. Only OpenMetadata's operation words are kept."""
    items = answer.get("data") if isinstance(answer, Mapping) else answer
    if not isinstance(items, list):
        return {"view_only": None, "why": "the permissions answer isn't in the expected shape"}
    beyond: dict[str, int] = {}
    for item in items:
        if not isinstance(item, Mapping) or not isinstance(item.get("permissions"), list):
            return {"view_only": None, "why": "the permissions answer isn't in the expected shape"}
        seen: set[str] = set()
        for permission in item["permissions"]:
            if not isinstance(permission, Mapping):
                continue
            operation, access = permission.get("operation"), permission.get("access")
            if access not in ALLOWED_ACCESS or not isinstance(operation, str):
                continue
            if not OPERATION.fullmatch(operation):
                operation = "(an operation with an unexpected name)"
            elif VIEW.fullmatch(operation):
                continue
            seen.add(operation)
        for operation in seen:
            beyond[operation] = beyond.get(operation, 0) + 1
    return {"view_only": not beyond, "beyond_view": dict(sorted(beyond.items()))}


def properties_used(block: Mapping[str, Any]) -> dict[str, list[str]]:
    """The custom properties (extension.<name>) the settings read, by entity: metric and model."""
    def own(path: Any) -> str | None:
        return path.split(".")[1] if isinstance(path, str) and path.startswith("extension.") and path.count(".") >= 1 \
            else None
    metric = [block["metric_id"].get("attribute"), block.get("certified_attribute"),
              (block.get("status") or {}).get("property"), *(e["name"] for e in block["attribute_map"].values())]
    if block["coverage"].get("from") == "property":
        metric.append(block["coverage"].get("name"))
    model = [block["coverage"].get("model_key"), (block.get("model_metric_table") or {}).get("property")]
    return {"metric": sorted({n for n in map(own, metric) if n}), "model": sorted({n for n in map(own, model) if n})}


def defined_properties(answer: Any) -> set[str] | None:
    """The custom property names a type answer lists, or None when it can't be read."""
    props = answer.get("customProperties") if isinstance(answer, Mapping) else None
    if props is None and isinstance(answer, Mapping):
        return set()                              # a type with no custom properties leaves the key out
    if not isinstance(props, list):
        return None
    return {p["name"] for p in props if isinstance(p, Mapping) and isinstance(p.get("name"), str)}


def other_case(wanted: Iterable[str], defined: set[str]) -> dict[str, list[str]]:
    """For each wanted property the catalog doesn't define, the defined ones that differ from it only in case.
    OpenMetadata's names are case-sensitive. Nothing else the catalog defines is ever named."""
    found = {w: sorted(d for d in defined if d.lower() == w.lower()) for w in wanted if w not in defined}
    return {w: near for w, near in found.items() if near}


# ---------------------------------------------------------------- the read

def _list(fetcher: Fetcher, name: str, fields: str, max_pages: int) -> tuple[list | None, str | None]:
    """A list call's pages in order, following paging.after exactly as each page gave it. (pages, why) where why says
    the part is short: a failed call (pages so far, maybe none) or the page limit."""
    pages: list = []
    query = {"fields": fields, "limit": str(PAGE_SIZE), "include": "non-deleted"}
    while True:
        try:
            page = fetcher.get(name, query)
        except PartFailed as e:
            return (pages or None), e.why
        pages.append(page)
        after = (page.get("paging") or {}).get("after") if isinstance(page, Mapping) else None
        if not after:
            return pages, None
        if len(pages) >= max_pages:
            return pages, f"stopped after {max_pages} pages (catalog.openmetadata.max_pages)"
        query = {**query, "after": after}


def read(fetcher: Fetcher, config: CatalogConfig, block: Mapping[str, Any], catalog_key: str,
         notify: Callable[[str], None] | None = None) -> tuple[CatalogRead, dict]:
    """Every call in CALL_ORDER, then the parser. Raises ReadStopped (nothing to save) when OpenMetadata doesn't
    answer, the token is refused, the release is another one, or the token isn't a read-only bot's."""
    om = block["openmetadata"]
    say = notify or (lambda _line: None)
    try:
        release, version_warning = version_check(fetcher.get("version"), om["version"])
        bot = bot_check(fetcher.get("whoami"))
    except PartFailed as e:
        raise ReadStopped(f"OpenMetadata didn't answer the first calls ({e.why}), so nothing was read. See "
                          f"{SETUP_DOC}.") from None
    warnings = [version_warning] if version_warning else []
    try:
        rights = rights_of(fetcher.get("permissions", {"limit": "1000"}))
    except PartFailed as e:
        rights = {"view_only": None, "why": e.why}
    if rights.get("view_only") is None:
        warnings.append(f"the bot's rights couldn't be worked out ({rights['why']})")
    elif not rights["view_only"]:
        warnings.append("the bot may do more than view: " + _rights_words(rights)
                        + f". Countersign sends GET only, so it can't use them; see {SETUP_DOC}, step 5c")

    wanted = properties_used(block)
    properties: dict[str, dict] = {}
    for entity, call in (("metric", "metricType"), ("model", "modelType")):
        try:
            defined = defined_properties(fetcher.get(call, {"fields": "customProperties"}))
            why = None if defined is not None else "the type answer isn't in the expected shape"
        except PartFailed as e:
            defined, why = None, e.why
        if defined is None:
            properties[entity] = {"used": wanted[entity], "missing": None, "why": why}
            warnings.append(f"the custom properties on {entity} couldn't be worked out ({why})")
        else:
            properties[entity] = {"used": wanted[entity], "missing": [p for p in wanted[entity] if p not in defined],
                                  "others": len(defined - set(wanted[entity])),
                                  "other_case": other_case(wanted[entity], defined)}

    answers: dict[str, list | None] = {}
    short: dict[str, str] = {}
    for part, (call, fields) in LISTS.items():
        pages, why = _list(fetcher, call, fields, int(om["max_pages"]))
        answers[part] = pages
        if why:
            short[part] = why
            say(f"  {part}: {why}")
    catalog_read = parse_openmetadata(answers, config, catalog_key, OPENMETADATA_CAPABILITIES, ADAPTER)
    for part, why in short.items():                  # the parser's own words say only "none came": say why
        state = PARTIAL if answers.get(part) else MISSING
        catalog_read.parts[part] = {"state": state, "why": why}
    if catalog_read.parts["metrics"]["state"] == MISSING:
        catalog_read.parts["stamps"] = {"state": MISSING, "why": "the metrics part is missing"}
    info = {"version": release, "bot": bot, "rights": rights, "properties": properties, "warnings": warnings}
    return catalog_read, info


def _rights_words(rights: Mapping[str, Any]) -> str:
    beyond = rights.get("beyond_view") or {}
    return ", ".join(f"{op} on {n} resource type{'' if n == 1 else 's'}" for op, n in beyond.items())


def missing_property_for(saved: Mapping[str, Any], attribute_path: str) -> str | None:
    """The property name when an attribute's catalog field is a custom property the catalog doesn't define (from the
    saved read's types answer); otherwise None. For R-059: such an attribute is not checked, never "empty"."""
    if not isinstance(attribute_path, str) or not attribute_path.startswith("extension."):
        return None
    name = attribute_path.split(".")[1]
    props = ((saved.get("openmetadata") or {}).get("properties") or {}).get("metric") or {}
    return name if name in (props.get("missing") or []) else None


def case_words(saved: Mapping[str, Any], entity: str, name: str) -> str:
    """'a property "datasource" exists: names are case-sensitive', or "" when no near match exists."""
    part = saved.get("openmetadata") if isinstance(saved, Mapping) else None
    properties = part.get("properties") if isinstance(part, Mapping) else None
    props = properties.get(entity) if isinstance(properties, Mapping) else None
    props = props if isinstance(props, Mapping) else {}
    near = (props.get("other_case") or {}).get(name) or []
    if not near:
        return ""
    return (("a property " if len(near) == 1 else "properties ") + ", ".join(f'"{n}"' for n in near)
            + (" exists" if len(near) == 1 else " exist") + ": names are case-sensitive")


def coverage_gap(saved: Mapping[str, Any], block: Mapping[str, Any]) -> str | None:
    """Why a live read can't say which metrics a model covers, or None. The coverage property (on a metric) or the
    model key (on a model record) isn't defined, or whether it is couldn't be worked out and nothing was covered. Every
    check that needs coverage is then not checked, never "nothing to check"."""
    part = saved.get("openmetadata") if isinstance(saved, Mapping) else None
    properties = part.get("properties") if isinstance(part, Mapping) else None
    if not isinstance(properties, Mapping):
        return None                                   # no read, or not a live OpenMetadata read
    coverage = block["coverage"]
    needed = [("metric", "metrics", coverage.get("name") if coverage.get("from") == "property" else None),
              ("model", "model records", coverage.get("model_key"))]
    reasons = []
    for entity, label, path in needed:
        if not isinstance(path, str) or not path.startswith("extension."):
            continue
        name, props = path.split(".")[1], properties.get(entity)
        props = props if isinstance(props, Mapping) else {}
        if props.get("missing") is None:
            if not (saved.get("counts") or {}).get("coverage_pairs"):
                reasons.append(f"whether the catalog has a {name} custom property on {label} couldn't be worked out")
        elif name in props["missing"]:
            hint = case_words(saved, entity, name)
            reasons.append(f"the catalog has no {name} custom property on {label}" + (f" ({hint})" if hint else ""))
    return ("; ".join(reasons) + ", so which metrics a model covers can't be told") if reasons else None


# ---------------------------------------------------------------- what is printed

def source_lines(saved: Mapping[str, Any], now: dt.datetime | None = None) -> list[str]:
    """The lines about the catalog itself: version, bot and rights, token expiry, properties, calls, warnings."""
    om = saved.get("openmetadata")
    if not isinstance(om, Mapping):
        return []
    rights = om.get("rights") or {}
    if rights.get("view_only") is True:
        right_words = "view only"
    elif rights.get("view_only") is False:
        right_words = "view, and also " + _rights_words(rights)
    else:
        right_words = f"not worked out ({rights.get('why', 'no answer')})"
    lines = [f"Bot: a bot, not an admin; rights: {right_words}. " + expiry_words(om.get("token_expires"), now)]
    for entity, label in (("metric", "Metric"), ("model", "Dashboard Data Model")):
        p = (om.get("properties") or {}).get(entity) or {}
        used = p.get("used") or []
        if p.get("missing") is None:
            lines.append(f"  Custom properties on {label}: not worked out ({p.get('why', 'no answer')})")
        else:
            have = [n for n in used if n not in p["missing"]]
            lines.append(f"  Custom properties on {label}: {len(have)} of the {len(used)} the settings use are defined"
                         + (f"; missing: {', '.join(p['missing'])}" if p["missing"] else ""))
            lines += [f"    {name}: not defined ({case_words(saved, entity, name)})"
                      for name in p["missing"] if case_words(saved, entity, name)]
    calls = om.get("calls") or {}
    if calls:
        lines.append(f"  Calls: {sum(calls.values())} ("
                     + ", ".join(f"{name} {calls[name]}" for name in CALL_ORDER if name in calls) + ")")
    lines += [f"  Warning: {w}" for w in om.get("warnings") or []]
    return lines


def expiry_words(expires: str | None, now: dt.datetime | None = None) -> str:
    """"Token expires 2027-01-18 (in 30 days)." from the saved date (a date is not a secret)."""
    if not expires:
        return "Token expiry: not in the token."
    try:
        day = dt.date.fromisoformat(expires)
    except ValueError:
        return "Token expiry: not readable."
    today = (now or dt.datetime.now(dt.timezone.utc)).date()
    days = (day - today).days
    if days < 0:
        return f"Token expired on {day.isoformat()}."
    return f"Token expires {day.isoformat()} (in {days} day{'' if days == 1 else 's'})."


def dry_run_lines(base_url: str, block: Mapping[str, Any], token_line: str) -> list[str]:
    om = block["openmetadata"]
    host = base_url.split("://", 1)[-1].rstrip("/")
    why = {"version": f"once; {om['version']} expected", "whoami": "once; the token must be a bot's, not an admin's",
           "permissions": "once; what the bot may do", "metricType": "once; fields=customProperties",
           "modelType": "once; fields=customProperties"}
    lines = [f"Dry run, catalog read, adapter openmetadata ({base_url}, read only): nothing will be called.",
             token_line, "Would call, in order:"]
    for name in CALL_ORDER:
        target = f"GET {host}{API}{PATHS[name]}"
        if name in why:
            lines.append(f"  {target:<62} {why[name]}")
        elif name == "metrics":
            lines.append(f"  {target:<62} limit={PAGE_SIZE}, then each after, at most {om['max_pages']} pages")
        else:
            lines.append(f"  {target:<62} the same")
    lines.append(f"Budget: at most {om['max_calls']} calls. No other call can be made (ALLOWED_CALLS in "
                 "scripts/openmetadata_api.py).")
    lines.append("Run again with --live to read. Nothing is sent to AI; nothing goes to the ledger; nothing is "
                 "written to the catalog.")
    return lines


# ---------------------------------------------------------------- the shape of each answer (never a value)

def load_vocabulary(root: Path | None = None) -> scan_shape.Vocabulary:
    return scan_shape.load_vocabulary(root, VOCABULARY_FILE)


class ResponsesSeen:
    """A live read's record of OpenMetadata's answers, by call: statuses, header names, how many answers, and each
    body path's types, how often it occurs and how many distinct unlisted keys sit there. 2xx bodies under "body",
    others under "error_body". Never a value, header value or unlisted key."""

    def __init__(self, vocabulary: scan_shape.Vocabulary):
        self.vocabulary = vocabulary
        self.calls: dict[str, dict] = {}

    def add(self, name: str, status: int, headers: Mapping[str, str], body: bytes | None) -> None:
        entry = self.calls.setdefault(name, {"statuses": [], "headers": [], "answers": 0, "body": {}, "error_body": {}})
        if int(status) not in entry["statuses"]:
            entry["statuses"] = sorted(entry["statuses"] + [int(status)])
        entry["headers"] = sorted(set(entry["headers"]) | {self.vocabulary.header(h) for h in headers})
        entry["answers"] += 1
        target = entry["body"] if 200 <= int(status) < 300 else entry["error_body"]
        if not body:
            return
        try:
            data = json.loads(body.decode("utf-8", "replace"))
        except ValueError:
            target.setdefault(scan_shape.NOT_JSON, {"types": scan_shape.NOT_JSON, "count": 0, "unlisted": 0})
            target[scan_shape.NOT_JSON]["count"] += 1
            return
        for path, found in scan_shape.shape(data, self.vocabulary).items():
            mine = target.setdefault(path, {"types": "", "count": 0, "unlisted": 0})
            types = set(mine["types"].split(", ")) - {""} | found.types
            mine["types"] = ", ".join(sorted(types))
            mine["count"] += found.count
            mine["unlisted"] = max(mine["unlisted"], len(found.unlisted))

    def record(self) -> dict:
        return {name: {k: v for k, v in entry.items() if v or k in ("statuses", "headers", "answers")}
                for name, entry in sorted(self.calls.items())}


def fixture_responses(root: Path, vocabulary: scan_shape.Vocabulary) -> dict:
    """What the made-up catalog assumes, in ResponsesSeen's shape: the three lists from its files (each page an
    answer) and the other calls from api/responses.json (name_status entries; error answers under "any call")."""
    seen = ResponsesSeen(vocabulary)
    data = json.loads((root / FIXTURE_API).read_text(encoding="utf-8"))
    list_headers = (data.get("list_headers") or {}).get("headers") or {}
    for part, file in FIXTURE_LISTS.items():
        pages = json.loads((root / FIXTURE_API.parent.parent / file).read_text(encoding="utf-8"))["answers"]
        for page in pages:
            seen.add(LISTS[part][0], 200, list_headers, json.dumps(page).encode("utf-8"))
    for name, entry in data.items():
        if name.startswith("_") or name == "list_headers":
            continue
        call = name.split("_", 1)[0]
        call = call if call in CALL_ORDER else "any call"
        seen.add(call, int(entry["status"]), entry.get("headers") or {}, json.dumps(entry.get("body")).encode("utf-8"))
    return seen.record()


def _shapes(part: Mapping[str, Any]) -> dict[str, scan_shape.PathShape]:
    out = {}
    for path, info in (part or {}).items():
        shape = scan_shape.PathShape(set(str(info.get("types", "")).split(", ")) - {""}, int(info.get("count", 0)))
        shape.unlisted = {f"#{i}" for i in range(int(info.get("unlisted", 0)))}     # counted only
        out[path] = shape
    return out


def compare_lines(saved: Mapping[str, Any], root: Path, vocabulary: scan_shape.Vocabulary) -> list[str]:
    """--compare-fixture: a saved live read's answers against the made-up catalog, call by call."""
    om = saved.get("openmetadata") or {}
    lines = [f"Structure check: catalog read {saved.get('run_id')} (openmetadata {om.get('version', '?')}) against "
             f"{FIXTURE_API.parent.parent.as_posix()}.",
             "Field paths, types and counts only. No value, name or ID is printed; a key that isn't in "
             f"{VOCABULARY_FILE.as_posix()} shows as {scan_shape.UNLISTED}.", ""]
    real = saved.get("responses_seen")
    if not isinstance(real, Mapping) or not real:
        return lines + ["This read recorded no answer shapes (only a live read does). Run scan_catalog.py --read "
                        "--live, then compare again."]
    fixture = fixture_responses(root, vocabulary)
    for call in (*CALL_ORDER, "any call"):
        r, f = real.get(call) or {}, fixture.get(call) or {}
        if not r and not f:
            continue
        parts = saved.get("parts") or {}
        part = next((p for p, (c, _) in LISTS.items() if c == call), None)
        state = f" (real: {(parts.get(part) or {}).get('state', 'missing')})" if part else ""
        lines.append(f"{call}{state}: answers real {r.get('answers', 0)}, fixture {f.get('answers', 0)}")
        lines += _side_by_side("status", r.get("statuses", []), f.get("statuses", []))
        lines += _side_by_side("header", r.get("headers", []), f.get("headers", []))
        for which in ("body", "error_body"):
            if not (r.get(which) or f.get(which)):
                continue
            lines.append(f"  {which.replace('_', ' ')}:")
            lines += ["    " + line for line in scan_shape.compare_lines(_shapes(r.get(which)), _shapes(f.get(which)))]
        lines.append("")
    lines.append("Error answers (401, 403, 429, 5xx) are compared only when the real catalog gave one.")
    return lines


def _side_by_side(label: str, real: Iterable, fixture: Iterable) -> list[str]:
    r, f = {str(x) for x in real}, {str(x) for x in fixture}
    return [f"  {label:<8} {word:<28} {'both' if word in r and word in f else 'real only' if word in r else 'fixture only'}"
            for word in sorted(r | f, key=str.lower)]
