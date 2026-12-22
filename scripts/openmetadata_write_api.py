"""Writing to the owner's local OpenMetadata (Connectors C8d, commit 1; docs/plans/catalog_writes.md section 2).

The only module that may change anything in OpenMetadata, and only on this machine: http, localhost or 127.0.0.1, port
8585, the seven calls in ALLOWED_CALLS: five GET, one POST (create a metric) and one PATCH (a metric's signed fields).
scripts/openmetadata_api.py stays GET only, with its own bot. No command uses this module yet: scripts/apply_catalog.py
(commit 2) will be the only one that may load it, run by the owner by hand.

    connect(project, block, ...)     the client, or a stop before any call. The order is fixed: offline mode and CI
                                     refuse before .env is read; then the allow-list self-check; the base URL; which
                                     fields the settings let it write; then OPENMETADATA_WRITE_JWT from .env, which
                                     must not be the reader's token
    WriteClient.preflight()          the release, a bot that isn't an admin, and exactly the rights in RIGHTS on Metric
                                     and nothing beyond viewing elsewhere, or a stop. create() and patch() refuse
                                     until it has passed
    WriteClient.metric(id)           one metric as it is now, or None when there is none
    WriteClient.metric_named(name)   the same by name: is a new metric's name free, did a create that timed out happen
    WriteClient.create(body)         one new metric. check_create() says what the body may hold
    WriteClient.patch(id, changes)   one metric's signed fields. check_patch() says which paths and operations

What can never be sent, whatever the settings say: a status, an owner, a reviewer, a domain, a tag, a metric ID, what a
model covers, the whole of `extension`, a new name for an existing metric; and there is no PUT and no DELETE. A new
metric's status is the catalog's own decision.

A GET is retried like the reader's. A write is never sent twice: when no clear answer comes it raises WriteUnknown, and
the caller reads the metric back to find out. A clear refusal is WriteRefused. Messages name the status and the metric's
part, never a value, the token or OpenMetadata's own message. Standard library only.
"""

from __future__ import annotations

import datetime as dt
import json
import re
import socket
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any, Callable, Mapping, Protocol, Sequence

from countersign_core import runtime
from countersign_core.catalog_openmetadata import (ALLOWED_ACCESS, API, METRIC_FIELDS, OPERATION, SETUP_DOC, VIEW,
                                                   PartFailed, ReadStopped, bot_check, version_check)
from countersign_core.service_scan import Clock
from countersign_core.settings import (OPENMETADATA_HOSTS, OPENMETADATA_PORT, OPENMETADATA_SCHEME,
                                       openmetadata_url_problem)
from openmetadata_api import (ENV_KEY as READER_KEY, EXPIRY_WARNING, MAX_BODY_BYTES, RETRY_AFTER_CAP, SERVER_RETRIES,
                              THROTTLE_TRIES, TIMEOUT_SECONDS, ConnectionRefused, NotAllowedCall, NotAnswering, Offline,
                              Response, TokenProblem, TransportTimeout, _NoRedirects, _Token, jwt_expiry, read_env_file,
                              scrub)

ALLOWED_HOSTS = ("localhost", "127.0.0.1")
ALLOWED_PORT = 8585
SCHEME = "http"
ENV_KEY = "OPENMETADATA_WRITE_JWT"
SETUP_STEP = f"{SETUP_DOC}, step 12"
JSON, JSON_PATCH = "application/json", "application/json-patch+json"

UUID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")
NAME = re.compile(r"[a-z][a-z0-9_]{0,127}")            # the technical names Countersign gives a new metric
PROPERTY = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,63}")
MAX_TEXT = 10_000                                      # characters in one value

CREATE_NEEDS = ("name", "displayName", "description")
CREATE_KEYS = (*CREATE_NEEDS, "metricType", "unitOfMeasurement", "metricExpression")
# The words release 2.1.2 accepts (its own API description).
METRIC_TYPES = ("COUNT", "SUM", "AVERAGE", "RATIO", "PERCENTAGE", "MIN", "MAX", "MEDIAN", "MODE", "STANDARD_DEVIATION",
                "VARIANCE", "SIMPLE", "CUMULATIVE", "DERIVED", "CONVERSION", "OTHER")
UNITS = ("COUNT", "DOLLARS", "PERCENTAGE", "TIMESTAMP", "SIZE", "REQUESTS", "EVENTS", "TRANSACTIONS", "OTHER")
LANGUAGES = ("SQL", "Java", "JavaScript", "Python", "External")

# The attributes (catalog.attribute_map) an existing metric may have written: the description, and four texts that must
# be custom properties. The type, unit and formula are set only when a metric is created: changing them later needs a
# right that would also let the bot change owners and the status.
PATCH_ATTRIBUTES = ("description", "exclusion_rules", "numerator", "denominator", "data_source")
# Never a path, whatever the settings map an attribute to (compared without case).
NEVER_PROPERTIES = ("metricid", "models", "modelkey", "entitystatus", "status", "owners", "reviewers", "domains", "tags",
                    "certification")
RESOURCE = "metric"
RIGHTS = ("Create", "EditDescription", "EditCustomFields")       # and viewing


@dataclass(frozen=True)
class Call:
    method: str
    path: str                                    # {id} is a metric's UUID, {name} a name of Countersign's own form
    query: tuple[tuple[str, str], ...] = ()      # exactly these, or none
    content_type: str | None = None


_ONE = (("fields", METRIC_FIELDS),)
ALLOWED_CALLS: dict[str, Call] = {               # approved by the owner on 2026-12-22
    "version": Call("GET", API + "/system/version"),
    "whoami": Call("GET", API + "/users/loggedInUser"),
    "permissions": Call("GET", API + "/permissions", (("limit", "1000"),)),
    "metricById": Call("GET", API + "/metrics/{id}", _ONE),
    "metricByName": Call("GET", API + "/metrics/name/{name}", _ONE),
    "createMetric": Call("POST", API + "/metrics", content_type=JSON),
    "patchMetric": Call("PATCH", API + "/metrics/{id}", content_type=JSON_PATCH),
}
WRITES = ("createMetric", "patchMetric")
_REVIEWED = dict(ALLOWED_CALLS)


class WriteRefused(Exception):
    """OpenMetadata clearly refused this write, or it never left: nothing changed. `status` is the HTTP status, if any."""

    def __init__(self, why: str, status: int | None = None):
        super().__init__(why)
        self.why, self.status = why, status


class WriteUnknown(Exception):
    """The write was sent and no clear answer came, so it may have happened. Read the metric back; never send it again."""


# ---------------------------------------------------------------- what may be written

def writable_paths(block: Mapping[str, Any]) -> dict[str, str]:
    """{attribute: JSON Patch path} from catalog.attribute_map, for the attributes in PATCH_ATTRIBUTES. Raises
    ReadStopped when the settings point one at something Countersign never writes."""
    reserved = set(NEVER_PROPERTIES)
    for path in (block["metric_id"].get("attribute"), block.get("certified_attribute"),
                 (block.get("status") or {}).get("property"), (block.get("coverage") or {}).get("name"),
                 (block.get("coverage") or {}).get("model_key")):
        if isinstance(path, str):
            reserved.add(path.split(".")[-1].lower())
    found: dict[str, str] = {}
    for attribute in PATCH_ATTRIBUTES:
        rule = block["attribute_map"].get(attribute)
        if rule is None:
            continue
        field = str(rule["name"])
        if attribute == "description":
            if field != "description":
                raise ReadStopped("catalog.attribute_map.description must be OpenMetadata's own description to be written. "
                                  "Nothing was sent.")
            found[attribute] = "/description"
            continue
        prefix, _, name = field.partition(".")
        if prefix != "extension" or not PROPERTY.fullmatch(name) or name.lower() in reserved:
            raise ReadStopped(f"catalog.attribute_map.{attribute} names something Countersign never writes: only a custom "
                              "property of its own (extension.X), never an ID, a status, a person or what a model covers. "
                              "Nothing was sent.")
        found[attribute] = f"/extension/{name}"
    if len(set(found.values())) != len(found):
        raise ReadStopped("two attributes in catalog.attribute_map share one catalog field, so neither can be written. "
                          "Nothing was sent.")
    return found


def _text_problem(value: Any) -> str | None:
    if not isinstance(value, str):
        return "isn't text"
    if not value.strip():
        return "is empty"
    return f"is longer than {MAX_TEXT} characters" if len(value) > MAX_TEXT else None


def check_create(body: Any) -> None:
    """Raise NotAllowedCall unless a new metric's body holds only what the owner approved. Names keys, never values."""
    def no(why: str) -> NotAllowedCall:
        return NotAllowedCall(f"createMetric: {why}. Nothing was sent.")
    if not isinstance(body, dict):
        raise no("the body isn't an object")
    extra = sorted(str(k) for k in body if k not in CREATE_KEYS)
    if extra:
        raise no(f"{', '.join(extra)} may not be sent")
    for key in (*CREATE_NEEDS, *(k for k in ("metricType", "unitOfMeasurement") if k in body)):
        problem = _text_problem(body.get(key))
        if problem:
            raise no(f"{key} {problem}")
    if not NAME.fullmatch(body["name"]):
        raise no("name must be small letters, digits and underscores, starting with a letter")
    for key, words in (("metricType", METRIC_TYPES), ("unitOfMeasurement", UNITS)):
        if key in body and body[key] not in words:
            raise no(f"{key} isn't one of OpenMetadata's words")
    if "metricExpression" in body:
        formula = body["metricExpression"]
        if not isinstance(formula, dict) or set(formula) != {"language", "code"}:
            raise no("metricExpression must hold exactly language and code")
        if formula["language"] not in LANGUAGES or _text_problem(formula["code"]):
            raise no("metricExpression's language isn't one of OpenMetadata's words, or its code isn't usable text")


def check_patch(changes: Any, paths: Mapping[str, str], undo: bool = False) -> None:
    """Raise NotAllowedCall unless every change is an allowed operation on an allowed path. `test` lines come first and
    name a path that changes too; each path changes once; `remove` only in an undo. Never repeats a value."""
    def no(why: str) -> NotAllowedCall:
        return NotAllowedCall(f"patchMetric: {why}. Nothing was sent.")
    if not isinstance(changes, (list, tuple)) or not changes:
        raise no("there is nothing to change")
    allowed, tested, changed = set(paths.values()), [], []
    for change in changes:
        op = change.get("op") if isinstance(change, dict) else None
        if op not in ("test", "add", "replace", "remove"):
            raise no("an operation other than test, add, replace or remove")
        if set(change) != ({"op", "path"} if op == "remove" else {"op", "path", "value"}):
            raise no(f"a {op} with parts it may not have")
        if change["path"] not in allowed:
            raise no("a path Countersign may not write")
        if op == "remove" and not undo:
            raise no("remove is only for an undo")
        if op != "remove":
            problem = _text_problem(change["value"])
            if problem:
                raise no(f"a value {problem}")
        if op == "test":
            if changed:
                raise no("a test must come before the changes")
            tested.append(change["path"])
        else:
            changed.append(change["path"])
    if len(set(changed)) != len(changed) or len(set(tested)) != len(tested):
        raise no("a path is named twice")
    if not changed or set(tested) - set(changed):
        raise no("a test without its change")


def rights_problem(answer: Any) -> str | None:
    """Why this bot may not be used to write, or None. It needs viewing and RIGHTS on Metric, always allowed, and nothing
    beyond viewing anywhere else. An answer that can't be read is a problem, never a pass. Names operations only."""
    items = answer.get("data") if isinstance(answer, Mapping) else answer
    if not isinstance(items, list) or not items:
        return "its rights couldn't be read"
    sure: set[str] = set()                       # allowed outright on Metric
    extra: set[str] = set()
    for item in items:
        if not isinstance(item, Mapping) or not isinstance(item.get("permissions"), list) \
                or not isinstance(item.get("resource"), str):
            return "its rights couldn't be read"
        on_metric = item["resource"] == RESOURCE
        for permission in item["permissions"]:
            if not isinstance(permission, Mapping) or not isinstance(permission.get("operation"), str) \
                    or not isinstance(permission.get("access"), str):
                return "its rights couldn't be read"
            operation, access = permission["operation"], permission["access"]
            if access not in ALLOWED_ACCESS:
                continue
            if on_metric and access == "allow":
                sure.add(operation)
            if VIEW.fullmatch(operation) or (on_metric and operation in RIGHTS):
                continue
            extra.add((operation if OPERATION.fullmatch(operation) else "(an operation with an unexpected name)")
                      + (" on metrics" if on_metric else " on something other than metrics"))
    if extra:
        return "it may do more than it needs: " + ", ".join(sorted(extra))
    missing = [r for r in ("ViewAll", *RIGHTS) if r not in sure]
    return f"it lacks {', '.join(missing)} on metrics" if missing else None


# ---------------------------------------------------------------- the transport (the one place bytes leave)

@dataclass
class Request:
    method: str
    url: str
    headers: dict
    timeout: float
    body: bytes | None = None

    def __repr__(self) -> str:                   # never the headers (the token) or the body (definitions)
        return f"Request({self.method} {self.url.split('?')[0]})"


class Transport(Protocol):
    def send(self, request: Request) -> Response: ...


class UrllibWriteTransport:
    """http to this machine only, GET, POST and PATCH only, no redirects, no proxies, a timeout on every call."""

    def __init__(self) -> None:
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirects())

    def send(self, request: Request) -> Response:
        if runtime.offline():                    # a second guard: connect() already refused
            raise Offline(f"Offline mode is on ({runtime.offline_reason()}): Countersign won't reach OpenMetadata.")
        parts = urllib.parse.urlsplit(request.url)
        if parts.scheme != SCHEME or parts.hostname not in ALLOWED_HOSTS or parts.port != ALLOWED_PORT \
                or request.method not in ("GET", "POST", "PATCH"):
            raise NotAllowedCall("only GET, POST and PATCH over http to localhost or 127.0.0.1 port 8585 are allowed. "
                                 "Nothing was sent.")
        req = urllib.request.Request(request.url, data=request.body, method=request.method, headers=request.headers)
        try:
            with self._opener.open(req, timeout=request.timeout) as answer:
                body = answer.read(MAX_BODY_BYTES + 1)
                if len(body) > MAX_BODY_BYTES:
                    raise TransportTimeout(f"the answer was larger than {MAX_BODY_BYTES // (1024 * 1024)} MB")
                return Response(answer.status, dict(answer.headers.items()), body)
        except urllib.error.HTTPError as e:
            return Response(e.code, dict(e.headers.items()) if e.headers else {}, b"")      # only the status is used
        except urllib.error.URLError as e:
            if isinstance(e.reason, ConnectionRefusedError):
                raise ConnectionRefused("connection refused") from None
            raise TransportTimeout(f"no answer ({e.reason.__class__.__name__})") from None
        except ConnectionRefusedError:
            raise ConnectionRefused("connection refused") from None
        except (socket.timeout, TimeoutError, OSError) as e:
            raise TransportTimeout(f"no answer ({e.__class__.__name__})") from None
        except Exception as e:                   # http.client's own errors: the call may have gone through
            if e.__class__.__module__ != "http.client":
                raise
            raise TransportTimeout(f"no answer ({e.__class__.__name__})") from None


# ---------------------------------------------------------------- requests, checked before sending

def build_url(base_url: str, name: str, target: str | None = None) -> str:
    call = ALLOWED_CALLS.get(name)
    if call is None:
        raise NotAllowedCall(f"{name!r} is not in ALLOWED_CALLS. Nothing was sent.")
    path = call.path.replace("{id}", target or "").replace("{name}", target or "")
    query = "?" + urllib.parse.urlencode(call.query, safe=",") if call.query else ""
    return base_url.rstrip("/") + path + query


def check_request(name: str, method: str, url: str, body: bytes | None, paths: Mapping[str, str],
                  undo: bool = False) -> None:
    """Raise NotAllowedCall unless this exact request, its body included, is one ALLOWED_CALLS allows."""
    call = ALLOWED_CALLS.get(name)
    parts = urllib.parse.urlsplit(url)
    try:
        port = parts.port
    except ValueError:
        port = None
    where = f"{method} {parts.hostname or '?'}{f':{port}' if port else ''}"          # the path may hold a metric's name
    if call is None or method != call.method:
        raise NotAllowedCall(f"{where} ({name!r}) is not in ALLOWED_CALLS. Nothing was sent.")
    if parts.scheme != SCHEME or parts.hostname not in ALLOWED_HOSTS or parts.username or parts.password \
            or port != ALLOWED_PORT:
        raise NotAllowedCall(f"{where}: only http to {' or '.join(ALLOWED_HOSTS)}, port {ALLOWED_PORT}, is allowed. "
                             "Nothing was sent.")
    shape = re.escape(call.path).replace(r"\{id\}", UUID.pattern).replace(r"\{name\}", NAME.pattern)
    if not re.fullmatch(shape, parts.path) or parts.fragment:
        raise NotAllowedCall(f"{where}: that address is not in ALLOWED_CALLS ({name}). Nothing was sent.")
    if tuple(urllib.parse.parse_qsl(parts.query, keep_blank_values=True)) != call.query:
        raise NotAllowedCall(f"{where}: the query isn't the one allowed for {name}. Nothing was sent.")
    if name not in WRITES:
        if body is not None:
            raise NotAllowedCall(f"{where}: {name} may not carry a body. Nothing was sent.")
        return
    try:
        data = json.loads((body or b"").decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        raise NotAllowedCall(f"{where}: {name} needs a JSON body. Nothing was sent.") from None
    check_create(data) if name == "createMetric" else check_patch(data, paths, undo)


def self_check() -> None:
    """The allow-list itself, before .env is read: exactly the seven approved calls, two of them writes."""
    methods = sorted(call.method for call in ALLOWED_CALLS.values())
    if ALLOWED_CALLS != _REVIEWED or methods != ["GET"] * 5 + ["PATCH", "POST"] \
            or {n for n, c in ALLOWED_CALLS.items() if c.method != "GET"} != set(WRITES):
        raise ReadStopped("the OpenMetadata write allow-list is not the one the owner approved. Nothing was sent.")
    if ALLOWED_HOSTS != OPENMETADATA_HOSTS or ALLOWED_PORT != OPENMETADATA_PORT or SCHEME != OPENMETADATA_SCHEME:
        raise ReadStopped("the OpenMetadata write client's hosts, port or scheme differ from the settings' allow-list. "
                          "Nothing was sent.")


# ---------------------------------------------------------------- the client

class WriteClient:
    """Build it with connect(), never directly in production code; tests pass a fake transport."""

    def __init__(self, base_url: str, token: str, transport: Transport, *, paths: Mapping[str, str], version: str,
                 max_calls: int, clock: Clock | None = None, token_expires: dt.datetime | None = None):
        self.base_url = base_url.rstrip("/")
        self.paths = dict(paths)
        self.pinned = version
        self.max_calls = max_calls
        self.clock = clock or Clock()
        self.token_expires = token_expires
        self.counts: dict[str, int] = {}
        self._token = _Token(token)
        self._transport = transport
        self._ready = False

    def __repr__(self) -> str:
        return f"WriteClient({self.base_url})"

    def secrets(self) -> tuple[str, ...]:
        return (self._token._value,)

    def _send(self, name: str, target: str | None = None, data: Any = None, undo: bool = False) -> Response:
        """The one sending function: the URL and body checked against ALLOWED_CALLS, then the one Authorization header."""
        if sum(self.counts.values()) >= self.max_calls:
            raise PartFailed(f"the call budget (catalog.openmetadata.max_calls {self.max_calls}) is used up")
        call = ALLOWED_CALLS.get(name)
        if call is None:
            raise NotAllowedCall(f"{name!r} is not in ALLOWED_CALLS. Nothing was sent.")
        if name in WRITES and not self._ready:
            raise NotAllowedCall(f"{name}: the release, the bot and its rights haven't been checked. Nothing was sent.")
        url = build_url(self.base_url, name, target)
        body = None if data is None else json.dumps(data, ensure_ascii=False).encode("utf-8")
        check_request(name, call.method, url, body, self.paths, undo)
        headers = {"Accept": JSON, "User-Agent": "countersign-catalog-writer",
                   "Authorization": "Bearer " + self._token._value}
        if call.content_type:
            headers["Content-Type"] = call.content_type
        self.counts[name] = self.counts.get(name, 0) + 1
        return self._transport.send(Request(call.method, url, headers, TIMEOUT_SECONDS, body))

    def _not_answering(self) -> NotAnswering:
        return NotAnswering(f"OpenMetadata isn't answering at {self.base_url} (connection refused). Is it running? docker "
                            "compose ps (in your OpenMetadata folder); start it with docker compose up --detach.")

    @staticmethod
    def _token_refused() -> TokenProblem:
        return TokenProblem(f"OpenMetadata refused the writer bot's token (401). Copy it again ({SETUP_STEP}).")

    @staticmethod
    def _json(response: Response) -> dict | None:
        try:
            data = json.loads(response.body.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return None
        return data if isinstance(data, dict) else None

    # ---- reading

    def _get(self, name: str, target: str | None = None) -> dict | None:
        """One allowed GET, with retries. None for a 404. Raises PartFailed or ReadStopped."""
        server_tries = throttle_tries = 0
        while True:
            try:
                response = self._send(name, target)
            except ConnectionRefused:
                raise self._not_answering() from None
            except TransportTimeout as e:
                if server_tries >= len(SERVER_RETRIES):
                    raise PartFailed(f"no answer after {server_tries + 1} tries ({scrub(str(e), self.secrets())})") from None
                self.clock.sleep(SERVER_RETRIES[server_tries])
                server_tries += 1
                continue
            status = response.status
            if status == 429:
                throttle_tries += 1
                if throttle_tries >= THROTTLE_TRIES:
                    raise PartFailed(f"rate limited (429) {throttle_tries} times", status)
                asked = response.header("Retry-After")
                self.clock.sleep(min(int(asked), RETRY_AFTER_CAP) if asked and asked.isdigit() else 5)
                continue
            if status >= 500 and server_tries < len(SERVER_RETRIES):
                self.clock.sleep(SERVER_RETRIES[server_tries])
                server_tries += 1
                continue
            if status == 401:
                raise self._token_refused()
            if status == 404:
                return None
            if status == 403:
                raise PartFailed(f"permission denied (403): the writer bot's role doesn't allow viewing this ({SETUP_STEP})",
                                 status)
            if status != 200:
                raise PartFailed(f"OpenMetadata answered {status}", status)
            data = self._json(response)
            if data is None:
                raise PartFailed("the answer isn't a JSON object", status)
            return data

    def preflight(self) -> str | None:
        """The checks before any write: the release, the bot, its rights. Returns a warning (another 2.1 patch) or None;
        raises ReadStopped when the bot may not be used."""
        self._ready = False
        try:
            _, warning = version_check(self._get("version"), self.pinned)
            self._check_bot(self._get("whoami"))
            rights = self._get("permissions")
        except PartFailed as e:
            raise ReadStopped(f"OpenMetadata didn't answer the checks before a write ({e.why}). Nothing was written.") from None
        problem = rights_problem(rights)
        if problem:
            raise ReadStopped(f"The writer bot can't be used: {problem}. It needs exactly viewing, {', '.join(RIGHTS)} on "
                              f"metrics ({SETUP_STEP}). Nothing was written.")
        self._ready = True
        return warning

    @staticmethod
    def _check_bot(answer: Any) -> None:
        try:
            bot_check(answer)
        except ReadStopped:                      # its words are about the read bot
            raise ReadStopped(f"The token in {ENV_KEY} isn't a bot's, or it is an admin's. Countersign writes only with the "
                              f"writer bot's token ({SETUP_STEP}). Nothing was written.") from None

    def metric(self, metric_id: str) -> dict | None:
        """The metric as it is now, or None when it is gone."""
        found = self._get("metricById", metric_id)
        if found is not None and found.get("id") != metric_id:
            raise PartFailed("OpenMetadata answered with another metric")
        return found

    def metric_named(self, name: str) -> dict | None:
        return self._get("metricByName", name)

    # ---- writing: sent once, never again

    def _write(self, name: str, target: str | None, data: Any, undo: bool = False) -> dict:
        try:
            response = self._send(name, target, data, undo)
        except PartFailed as e:
            raise WriteRefused(e.why) from None                          # the call budget: it never left
        except ConnectionRefused:
            raise self._not_answering() from None                        # it never left
        except TransportTimeout as e:
            raise WriteUnknown(f"no answer ({scrub(str(e), self.secrets())}): it may have been written") from None
        status = response.status
        if status in (200, 201):
            answer = self._json(response)
            if answer is None:
                raise WriteUnknown(f"OpenMetadata answered {status} with something that isn't a JSON object: it may have been "
                                   "written")
            return answer
        if status == 401:
            raise self._token_refused()
        if 300 <= status < 500 and status != 408:
            why = {400: "OpenMetadata didn't accept it (400)",
                   403: "permission denied (403): the bot's role, or a workflow in the catalog, doesn't allow it",
                   404: "the metric is gone (404)",
                   409: "OpenMetadata says it conflicts with something there (409), such as a name in use",
                   412: "the metric changed at the same moment (412)",
                   429: "OpenMetadata asked Countersign to slow down (429)"}
            raise WriteRefused(why.get(status, f"OpenMetadata answered {status}"), status)
        raise WriteUnknown(f"OpenMetadata answered {status}: it may have been written")

    def create(self, body: Mapping[str, Any]) -> dict:
        """One new metric: OpenMetadata's answer. The status it comes back with is the catalog's own choice."""
        return self._write("createMetric", None, dict(body))

    def patch(self, metric_id: str, changes: Sequence[Mapping[str, Any]], *, undo: bool = False) -> dict:
        """One metric's fields, all in one patch, so a metric is never half written: OpenMetadata's answer."""
        return self._write("patchMetric", metric_id, [dict(c) for c in changes], undo)


# ---------------------------------------------------------------- building the client

def connect(project, block: Mapping[str, Any], *, transport: Transport | None = None,
            env: Mapping[str, str] | None = None, clock: Clock | None = None, now: dt.datetime | None = None,
            notify: Callable[[str], None] | None = None) -> WriteClient:
    """The write client, or a stop before any call. Tests pass a fake transport and a fake env; with the real transport,
    offline mode (CI always) refuses before .env is read."""
    if transport is None and runtime.offline():
        raise Offline(f"Offline mode is on ({runtime.offline_reason()}): Countersign won't reach OpenMetadata, and .env was "
                      "not read.")
    self_check()
    om = block["openmetadata"]
    problem = openmetadata_url_problem(om["base_url"])
    if problem:
        raise ReadStopped(f"catalog.openmetadata.base_url {problem}. Nothing was sent.")
    paths = writable_paths(block)
    values = dict(env) if env is not None else read_env_file(project.root / ".env", (ENV_KEY, READER_KEY))
    token = str(values.get(ENV_KEY, "")).strip()
    if not token:
        raise TokenProblem(f"{ENV_KEY} is missing or empty in .env. Add the writer bot's token ({SETUP_STEP}). Nothing was "
                           "sent.")
    if token == str(values.get(READER_KEY, "")).strip():
        raise TokenProblem(f"{ENV_KEY} and {READER_KEY} hold the same token. The read bot never writes: make a separate "
                           f"writer bot ({SETUP_STEP}). Nothing was sent.")
    expires, problem = jwt_expiry(token)
    if problem:
        raise TokenProblem(f"{ENV_KEY} in .env {problem} ({SETUP_STEP}). Nothing was sent.")
    now = now or dt.datetime.now(dt.timezone.utc)
    if expires is not None and expires <= now:
        raise TokenProblem(f"The writer bot's token expired on {expires.date().isoformat()}. Make a new one ({SETUP_STEP}). "
                           "Nothing was sent.")
    if notify and expires is None:
        notify(f"Warning: the writer bot's token never expires. Make one that lasts only for the run ({SETUP_STEP}).")
    elif notify and expires - now < EXPIRY_WARNING:
        notify(f"The writer bot's token expires on {expires.date().isoformat()}.")
    return WriteClient(om["base_url"], token, transport or UrllibWriteTransport(), paths=paths, version=om["version"],
                       max_calls=int(om["max_calls"]), clock=clock, token_expires=expires)
