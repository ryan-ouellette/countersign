"""A fake OpenMetadata for the catalog client's tests (Connectors C8b). Lives under tests/ so production code can't pick
it. Answers each allowed call from the recorded answers (fixtures/catalog/contoso/openmetadata/api/responses.json) and
the made-up catalog's lists, following paging.after, and records every request it was handed. Nothing here touches the
network, and network_blocked() makes sure nothing else does either."""

from __future__ import annotations

import base64
import contextlib
import datetime as dt
import json
import os
import socket
import ssl
import urllib.parse
from pathlib import Path
from unittest import mock

import openmetadata_api as api

ROOT = Path(__file__).resolve().parents[1]
FOLDER = ROOT / "fixtures" / "catalog" / "contoso" / "openmetadata"
RESPONSES = json.loads((FOLDER / "api" / "responses.json").read_text(encoding="utf-8"))
LIST_FILES = {"metrics": "metrics.json", "terms": "glossaryTerms.json", "models": "datamodels.json"}
BY_PATH = {call.path: name for name, call in api.ALLOWED_CALLS.items()}
BASE_URL = "http://127.0.0.1:8585"


def _b64(data: dict) -> str:
    return base64.urlsafe_b64encode(json.dumps(data).encode("utf-8")).decode("ascii").rstrip("=")


def make_token(expires: dt.datetime | None = None, subject: str = "countersign-reader",
               email: str = "countersign-reader@contoso.example") -> str:
    """A JWT-shaped fake bot token, made up inside the test process (never a real one). Its claims carry a name and an
    address, as a real bot token's do, so tests can prove neither is kept."""
    claims = {"sub": subject, "email": email, "isBot": True, "iss": "open-metadata.org"}
    if expires is not None:
        claims["exp"] = int(expires.timestamp())
    return f"{_b64({'alg': 'RS256', 'typ': 'JWT'})}.{_b64(claims)}.{_b64({'sig': 'fake-signature-not-real'})}"


NOW = dt.datetime(2026, 12, 19, 10, 0, tzinfo=dt.timezone.utc)
FAKE_TOKEN = make_token(NOW + dt.timedelta(days=30))
FAKE_ENV = {api.ENV_KEY: FAKE_TOKEN}


class NetworkBlocked(OSError):
    """A test tried to open a real connection."""


@contextlib.contextmanager
def network_blocked():
    """Every way to open a connection raises NetworkBlocked, so a test that reached the network fails loudly."""
    def refuse(*_args, **_kwargs):
        raise NetworkBlocked("the network is blocked in tests")
    with mock.patch.object(socket, "socket", refuse), mock.patch.object(socket, "create_connection", refuse), \
            mock.patch.object(socket, "getaddrinfo", refuse), mock.patch.object(ssl.SSLContext, "wrap_socket", refuse):
        yield


CI_VARIABLES = ("CI", "TF_BUILD")


@contextlib.contextmanager
def without_ci():
    """os.environ without CI or TF_BUILD while a test drives the openmetadata adapter through this fake, so it runs the
    same on a laptop and in CI (GitHub sets CI=true, and scan_catalog.py rightly refuses a real catalog there).
    COUNTERSIGN_OFFLINE is left as it is, and the caller keeps the network blocked. Tests that prove CI refuses don't
    use this."""
    base = {k: v for k, v in os.environ.items() if k not in CI_VARIABLES}
    with mock.patch.dict(os.environ, base, clear=True):
        yield


def list_pages(part: str, folder: Path = FOLDER) -> list:
    return json.loads((folder / LIST_FILES[part]).read_text(encoding="utf-8"))["answers"]


class FakeOpenMetadata:
    """script: call name -> entries used before the normal answer, one per call: a recorded response name
    ("error_403"), "timeout", "refused" or "ok". whoami and permissions pick the recorded answer for those calls.
    lists: part -> pages to answer instead of the fixture's. endless: list calls that always answer one more page.
    plant: text put into every answer's body (under an unlisted key), so tests can prove it is never kept."""

    def __init__(self, script: dict[str, list[str]] | None = None, whoami: str = "whoami_200",
                 permissions: str = "permissions_200", version: str = "2.1.2",
                 lists: dict[str, list] | None = None, endless: tuple[str, ...] = (),
                 bodies: dict[str, object] | None = None, headers: dict[str, str] | None = None):
        self.script = {k: list(v) for k, v in (script or {}).items()}
        self.whoami, self.permissions, self.version = whoami, permissions, version
        self.lists = {part: lists.get(part) for part in (lists or {})}
        self.endless = endless
        self.bodies = bodies or {}
        self.extra_headers = headers or {}
        self.requests: list[api.Request] = []
        self.tokens_seen: set[str] = set()

    @property
    def calls(self) -> list[str]:
        return [BY_PATH.get(urllib.parse.urlsplit(r.url).path, "?") for r in self.requests]

    def _answer(self, name: str, status: int = 200, body: object = None, headers: dict | None = None) -> api.Response:
        return api.Response(status, {**(headers or RESPONSES["list_headers"]["headers"]), **self.extra_headers},
                            json.dumps(body).encode("utf-8"))

    def _recorded(self, entry: str) -> api.Response:
        r = RESPONSES[entry]
        return self._answer(entry, int(r["status"]), r["body"], r["headers"])

    def send(self, request: api.Request) -> api.Response:
        self.requests.append(request)
        auth = request.headers.get("Authorization", "")
        if auth.startswith("Bearer "):
            self.tokens_seen.add(auth[len("Bearer "):])
        parts = urllib.parse.urlsplit(request.url)
        name = BY_PATH.get(parts.path)
        if name is None:
            return self._recorded("error_404")
        queue = self.script.get(name)
        if queue:
            step = queue.pop(0)
            if step == "timeout":
                raise api.TransportTimeout("no answer (timeout)")
            if step == "refused":
                raise api.ConnectionRefused("connection refused")
            if step != "ok":
                return self._recorded(step)
        if name in self.bodies:
            return self._answer(name, 200, self.bodies[name])
        if name == "version":
            body = dict(RESPONSES["version_200"]["body"], version=self.version)
            return self._answer(name, 200, body)
        if name == "whoami":
            return self._recorded(self.whoami)
        if name == "permissions":
            return self._recorded(self.permissions)
        if name in ("metricType", "modelType"):
            return self._recorded(f"{name}_200")
        query = dict(urllib.parse.parse_qsl(parts.query))
        if name in self.endless:
            n = int(query.get("after", "page0")[len("page"):]) if query.get("after") else 0
            return self._answer(name, 200, {"data": [], "paging": {"after": f"page{n + 1}", "total": 10_000}})
        pages = self.lists.get(name) if name in self.lists else list_pages(name)
        index = 0
        if "after" in query:
            afters = [(p.get("paging") or {}).get("after") for p in pages]
            index = afters.index(query["after"]) + 1
        return self._answer(name, 200, pages[index])


# ---------------------------------------------------------------- a catalog that remembers (Connectors C8d)

WRITER_TOKEN = make_token(NOW + dt.timedelta(days=5), "countersign-writer", "countersign-writer@contoso.example")
WRITER_ENV = {"OPENMETADATA_WRITE_JWT": WRITER_TOKEN, api.ENV_KEY: FAKE_TOKEN}
WRITER_RIGHTS = ("Create", "EditDescription", "EditCustomFields")
NEW_ID = "3f2b6c1e-0000-4000-8000-0000000000f1"


def permissions(on_metric: tuple[str, ...] = WRITER_RIGHTS, elsewhere: tuple[str, ...] = (), access: str = "allow",
                view: tuple[str, ...] = ("ViewAll",)) -> dict:
    """A permissions answer in the recorded shape: these operations on metrics and elsewhere, the rest not allowed."""
    known = (*WRITER_RIGHTS, "EditAll", "EditOwners", "EditStatus", "Delete")

    def rows(allowed: tuple[str, ...]) -> list:
        return ([{"operation": v, "access": "allow"} for v in view]
                + [{"operation": o, "access": access if o in allowed else "notAllow"} for o in dict.fromkeys((*known, *allowed))])
    return {"data": [{"resource": "metric", "permissions": rows(on_metric)},
                     {"resource": "glossaryTerm", "permissions": rows(elsewhere)}]}


class RememberingOpenMetadata:
    """The seven calls of openmetadata_write_api against the made-up metrics, which change when they are written.

    script: call name -> steps used before the normal answer, one per call: "ok", "refused", "timeout" (nothing happened),
    "timeout_after" (it happened, and the answer was lost), "not_json" (the same, with an answer that can't be read) or a
    status number (nothing happened). new_status: what the catalog sets on a new metric. after_write: called with a metric
    once it is written, as a workflow might. before_send: called with each call's name, to change something in between.
    """

    def __init__(self, script: dict[str, list] | None = None, *, version: str = "2.1.2", whoami: str = "whoami_200",
                 rights: object = None, new_status: str = "Unprocessed", after_write=None, before_send=None):
        import copy
        self.script = {k: list(v) for k, v in (script or {}).items()}
        self.version, self.whoami = version, whoami
        self.rights = permissions() if rights is None else rights
        self.new_status, self.after_write, self.before_send = new_status, after_write, before_send
        self.metrics = {m["id"]: m for page in copy.deepcopy(list_pages("metrics")) for m in page["data"]}
        self.requests: list = []

    @staticmethod
    def name_of(request) -> str:
        path = urllib.parse.urlsplit(request.url).path.removeprefix("/api/v1")
        fixed = {"/system/version": "version", "/users/loggedInUser": "whoami", "/permissions": "permissions"}
        if path in fixed:
            return fixed[path]
        if path.startswith("/metrics/name/"):
            return "metricByName"
        return {"POST": "createMetric", "PATCH": "patchMetric"}.get(request.method, "metricById")

    @property
    def calls(self) -> list[str]:
        return [self.name_of(r) for r in self.requests]

    @staticmethod
    def _answer(body: object, status: int = 200) -> api.Response:
        return api.Response(status, {"Content-Type": "application/json"}, json.dumps(body).encode("utf-8"))

    def _error(self, status: int) -> api.Response:
        # a real message can hold a value and an address: tests prove neither is ever repeated
        return self._answer({"code": status, "message": "Principal: Jordan Sample may not change 'Planted text'"}, status)

    def send(self, request) -> api.Response:
        self.requests.append(request)
        name = self.name_of(request)
        if self.before_send:
            self.before_send(name)
        step = (self.script.get(name) or ["ok"]).pop(0)
        if step == "refused":
            raise api.ConnectionRefused("connection refused")
        if step == "timeout":
            raise api.TransportTimeout("no answer (timeout)")
        if isinstance(step, int):
            return self._error(step)
        answer = self._do(name, request)
        if step == "timeout_after":
            raise api.TransportTimeout("no answer (timeout)")
        return api.Response(200, {}, b"<html>") if step == "not_json" else answer

    def _do(self, name: str, request) -> api.Response:
        if name == "version":
            return self._answer(dict(RESPONSES["version_200"]["body"], version=self.version))
        if name == "whoami":
            return self._answer(RESPONSES[self.whoami]["body"])
        if name == "permissions":
            return self._answer(self.rights)
        last = urllib.parse.urlsplit(request.url).path.rsplit("/", 1)[-1]
        if name == "metricByName":
            found = next((m for m in self.metrics.values() if m["name"] == last), None)
            return self._answer(found) if found else self._error(404)
        if name == "createMetric":
            body = json.loads(request.body)
            if any(m["name"] == body["name"] for m in self.metrics.values()):
                return self._error(409)
            new = {"id": NEW_ID, "fullyQualifiedName": body["name"], **body, "entityStatus": self.new_status, "version": 0.1,
                   "owners": [], "reviewers": [], "domains": [], "tags": [], "deleted": False}
            self.metrics[NEW_ID] = new
            return self._written(new, 201)
        if last not in self.metrics:
            return self._error(404)
        metric = self.metrics[last]
        if name == "metricById":
            return self._answer(metric)
        return self._patch(metric, json.loads(request.body))

    def _patch(self, metric: dict, changes: list) -> api.Response:
        import copy
        new = copy.deepcopy(metric)
        for change in changes:
            *above, key = change["path"].strip("/").split("/")
            place = new
            for part in above:
                if part not in place:
                    return self._error(400)
                place = place[part]
            if change["op"] == "test":
                if place.get(key) != change["value"]:
                    return self._error(400)
            elif change["op"] == "remove":
                if key not in place:
                    return self._error(400)
                del place[key]
            else:
                place[key] = change["value"]
        new["version"] = round(new["version"] + 0.1, 1)
        metric.clear()
        metric.update(new)
        return self._written(metric, 200)

    def _written(self, metric: dict, status: int) -> api.Response:
        if self.after_write:
            self.after_write(metric)
        return self._answer(metric, status)
