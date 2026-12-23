"""A fake Power BI for the real client's tests (Connectors step C1b). Lives under tests/ so production code can't
pick it. Answers each allowed call from recorded responses (fixtures/powerbi_service/contoso/api/responses.json)
and the made-up fixture tenant, and records every request it was handed. Nothing here touches the network, and
network_blocked() makes sure nothing else does either."""

from __future__ import annotations

import contextlib
import datetime as dt
import email.utils
import json
import socket
import ssl
import urllib.parse
from pathlib import Path
from unittest import mock

import powerbi_admin_api as api
from countersign_core import service_scan as scan

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / scan.FIXTURE_DIR
RESPONSES = json.loads((FIXTURE / "api" / "responses.json").read_text(encoding="utf-8"))

# Fake sign-in values, made up inside the test process. Never a real .env.
FAKE_SECRET = "fake-secret-not-real-0123456789abcdef"
FAKE_ENV = {"POWERBI_TENANT_ID": "11111111-2222-4333-8444-555555555555",
            "POWERBI_CLIENT_ID": "66666666-7777-4888-9999-000000000000",
            "POWERBI_CLIENT_SECRET": FAKE_SECRET}
FAKE_TOKEN = RESPONSES["token"]["body"]["access_token"]
FAKE_FABRIC_TOKEN = RESPONSES["token_fabric"]["body"]["access_token"]
TENANT = FIXTURE / "tenant"                       # the made-up tenant capture's answers (Connectors C4b)
TENANT_FILES = {"tenantSettings": "tenantsettings.json", "connections": "connections.json", "gateways": "gateways.json",
                "capacities": "capacities.json", "pipelines": "pipelines.json", "apps": "apps.json"}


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


def _guid(n: int) -> str:
    return f"aaaaaaaa-0000-4000-8000-{n:012d}"


def _workspace_id(n: int) -> str:
    return f"bbbbbbbb-0000-4000-8000-{n:012d}"


class FakeTransport:
    """script: call name -> list of entries used before the normal answer, one per call: a recorded response name,
    "timeout" (no answer) or "ok" (the normal answer). statuses: recorded scanStatus responses each scan reports in
    turn, the last repeating. generated: answer with that many empty workspaces instead of the fixture tenant.
    server_time: Microsoft's time, sent as the sign-in answer's Date and used for modifiedSince (default: now);
    date_header=False leaves Date out.

    Tenant calls (C4b) are answered from fixtures/powerbi_service/contoso/tenant/: a Fabric list call's pages in turn,
    each following the continuationToken the previous one gave; pipelines and apps by $top and $skip; app users by
    app ID. The Fabric sign-in answers token_fabric; script it with the key "token:fabric". endless: Fabric calls that
    always answer one more page (for the page limit). tenant_override: call name -> a list of answers to use instead
    of the fixture file's.

    The activity events call (L1) is answered from fixtures/powerbi_service/contoso/activity/ by day, and a next page only
    for the exact token text a page gave, compared undecoded. activity: day (days before server_time) -> pages to use
    instead."""

    def __init__(self, script: dict[str, list[str]] | None = None,
                 statuses: tuple[str, ...] = ("scanStatus_notstarted", "scanStatus_succeeded"),
                 generated: int | None = None, planted: str = FAKE_SECRET,
                 status_for_batch: dict[int, tuple[str, ...]] | None = None, token_lifetime: int | None = None,
                 server_time: dt.datetime | None = None, date_header: bool = True,
                 endless: tuple[str, ...] = (), tenant_override: dict[str, list[dict]] | None = None,
                 activity: dict[int, list[dict]] | None = None):
        self.script = {k: list(v) for k, v in (script or {}).items()}
        self.statuses, self.status_for_batch = statuses, status_for_batch or {}
        self.generated, self.planted, self.token_lifetime = generated, planted, token_lifetime
        self.server_time = server_time or dt.datetime.now(dt.timezone.utc).replace(microsecond=0)
        self.date_header = date_header
        self.endless = set(endless)
        self.tenant = {name: json.loads((TENANT / file).read_text(encoding="utf-8"))["answers"]
                       for name, file in TENANT_FILES.items()}
        self.tenant.update(tenant_override or {})
        log = json.loads((FIXTURE / "activity" / "activityevents.json").read_text(encoding="utf-8"))
        self.activity = {int(back): [log["answers"][n] for n in numbers] for back, numbers in log["days"].items()}
        if activity is not None:
            self.activity = activity
        self.app_users = json.loads((TENANT / "app_users.json").read_text(encoding="utf-8"))["by_app"]
        self.fixture = scan.FixtureScanner(FIXTURE, now=lambda: self.server_time)
        self.requests: list[api.Request] = []
        self.scans: dict[str, dict] = {}
        self.open: set[str] = set()
        self.most_open = 0

    # ---- what the fake was asked
    def names(self) -> list[str]:
        return [self.identify(r) for r in self.requests]

    @staticmethod
    def identify(request: api.Request) -> str:
        path = urllib.parse.urlsplit(request.url).path
        for name, call in api.ALLOWED_CALLS.items():
            if call.path_pattern().match(path):
                return name
        return "unknown"

    # ---- answers
    def recorded(self, name: str, scan_id: str = "") -> api.Response:
        entry = RESPONSES[name]
        text = json.dumps(entry["body"]).replace("{scan_id}", scan_id).replace("{planted_secret}", self.planted)
        if name == "token" and self.token_lifetime is not None:
            body = json.loads(text)
            body["expires_in"] = self.token_lifetime
            text = json.dumps(body)
        return api.Response(entry["status"], self.headers_of(entry), text.encode("utf-8"))

    def headers_of(self, entry: dict) -> dict:
        """A recorded entry's headers, its Date set to the simulated server time (or left out with date_header off).
        The client reads Microsoft's time from the sign-in answer only; the Date on other answers is never used."""
        headers = dict(entry["headers"])
        if "Date" in headers:
            if self.date_header:
                headers["Date"] = email.utils.format_datetime(self.server_time, usegmt=True)
            else:
                del headers["Date"]
        return headers

    def ok(self, name: str, data) -> api.Response:
        """A successful modified or scanResult answer: the recorded headers (RequestId and Date, as the trial tenant
        sent them), with a body from the fixture tenant."""
        entry = RESPONSES[f"{name}_200"]
        return api.Response(entry["status"], self.headers_of(entry), json.dumps(data).encode("utf-8"))

    @staticmethod
    def scope_of(request: api.Request) -> str | None:
        """Which scope a sign-in asked for: "powerbi" or "fabric" (None for any other request)."""
        if FakeTransport.identify(request) != "token":
            return None
        form = dict(urllib.parse.parse_qsl((request.body or b"").decode("ascii", "replace")))
        return "fabric" if form.get("scope") == api.FABRIC_SCOPE else "powerbi"

    def tenant_answer(self, name: str, query: dict, path: str) -> api.Response:
        entry = RESPONSES[f"{name}_200"]
        if name == "appUsers":
            app_id = path.rstrip("/").split("/")[-2]
            if app_id not in self.app_users:
                return api.Response(404, {"Content-Type": "application/json"},
                                    b'{"error": {"code": "ItemNotFound", "message": "Not found."}}')
            return api.Response(200, self.headers_of(entry), json.dumps(self.app_users[app_id]).encode("utf-8"))
        answers = self.tenant[name]
        if name in ("pipelines", "apps"):
            values = [v for a in answers for v in a.get("value") or []]
            skip, top = int(query.get("$skip", 0)), int(query.get("$top", 0))
            body = {"value": values[skip:skip + top]}
        elif name in api.FABRIC_CALLS:
            token = query.get("continuationToken")
            index = 0 if token is None else int(token.rsplit("-", 1)[-1]) if token.startswith("fake-page-") else None
            if index is None:
                return api.Response(400, {"Content-Type": "application/json"},
                                    b'{"errorCode": "InvalidContinuationToken", "message": "Bad token."}')
            body = dict(answers[min(index, len(answers) - 1)]) if name not in self.endless else dict(answers[0])
            body.pop("continuationUri", None)
            more = name in self.endless or index + 1 < len(answers)
            if more:
                body["continuationToken"] = f"fake-page-{index + 1}"
            else:
                body.pop("continuationToken", None)
        else:
            body = answers[0]
        return api.Response(200, self.headers_of(entry), json.dumps(body).encode("utf-8"))

    def activity_answer(self, raw_query: str) -> api.Response:
        entry = RESPONSES["activityEvents_200"]
        body = None
        if raw_query.startswith("continuationToken='") and raw_query.endswith("'"):
            token = raw_query[len("continuationToken='"):-1]
            for pages in self.activity.values():
                for n, page in enumerate(pages[:-1]):
                    if page.get("continuationToken") == token:
                        body = pages[n + 1]
        else:
            days = [back for back in range(28) if raw_query == api.activity_day_query(
                self.server_time.date() - dt.timedelta(days=back))]
            if days:
                body = (self.activity.get(days[0]) or [{"activityEventEntities": [], "continuationUri": None,
                                                        "continuationToken": None, "lastResultSet": True}])[0]
        if body is None:
            return api.Response(400, {"Content-Type": "application/json"},
                                b'{"error": {"code": "BadRequest", "message": "Bad activity query."}}')
        return api.Response(200, self.headers_of(entry), json.dumps(body).encode("utf-8"))

    def send(self, request: api.Request) -> api.Response:
        self.requests.append(request)
        name = self.identify(request)
        parts = urllib.parse.urlsplit(request.url)
        scan_id = parts.path.rsplit("/", 1)[-1] if name in ("scanStatus", "scanResult") else ""
        fabric_sign_in = self.scope_of(request) == "fabric"
        queue = self.script.get("token:fabric" if fabric_sign_in else name)
        if queue:
            entry = queue.pop(0)
            if entry == "timeout":
                raise api.TransportTimeout("no answer (timeout)")
            if entry != "ok":
                if name == "scanStatus" and entry == "scanStatus_failed":
                    self.open.discard(scan_id)
                return self.recorded(entry, scan_id)
        if name == "token":
            return self.recorded("token_fabric" if fabric_sign_in else "token")
        query = dict(urllib.parse.parse_qsl(parts.query))
        if name == api.ACTIVITY_CALL:
            return self.activity_answer(request.url.partition("?")[2])
        if name in api.TENANT_CALLS:
            return self.tenant_answer(name, query, parts.path)
        if name == "modified":
            if self.generated is not None:
                return self.ok("modified", [{"id": _workspace_id(i)} for i in range(self.generated)])
            since = query.get("modifiedSince")
            moment = (dt.datetime.strptime(since[:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=dt.timezone.utc)
                      if since else None)
            try:
                ids = self.fixture.modified_workspaces(query.get("excludePersonalWorkspaces") == "true",
                                                       query.get("excludeInActiveWorkspaces") == "true", since=moment)
            except scan.ScanStopped:                      # Microsoft refuses a modifiedSince outside its window
                return api.Response(400, {"Content-Type": "application/json"},
                                    b'{"error": {"code": "InvalidRequest", "message": "Bad modifiedSince."}}')
            return self.ok("modified", [{"id": i} for i in ids])
        if name == "getInfo":
            ids = json.loads(request.body)["workspaces"]
            options = {o: query.get(scan.API_OPTIONS[o]) == "true" for o in scan.OPTIONS}
            fixture_id = None if self.generated is not None else self.fixture.request_scan(ids, options)
            guid = _guid(len(self.scans) + 1)
            self.scans[guid] = {"fixture_id": fixture_id, "ids": ids, "polls": 0, "batch": len(self.scans) + 1}
            self.open.add(guid)
            self.most_open = max(self.most_open, len(self.open))
            return self.recorded("getInfo_202", guid)
        if name == "scanStatus":
            job = self.scans[scan_id]
            statuses = self.status_for_batch.get(job["batch"], self.statuses)
            status = statuses[min(job["polls"], len(statuses) - 1)]
            job["polls"] += 1
            if status == "scanStatus_failed":
                self.open.discard(scan_id)
            return self.recorded(status, scan_id)
        if name == "scanResult":
            job = self.scans[scan_id]
            self.open.discard(scan_id)
            if job["fixture_id"] is None:
                return self.ok("scanResult", {"workspaces": [{"id": i, "name": f"W{n}", "users": [], "datasets": []}
                                               for n, i in enumerate(job["ids"])]})
            return self.ok("scanResult", self.fixture.scan_result(job["fixture_id"]))
        return api.Response(400, {}, b"{}")


def connect(transport: FakeTransport, clock: scan.Clock | None = None, notes: list[str] | None = None,
            **kwargs) -> api.AdminApiScanner:
    """The real client over the fake transport, with fake keys and a simulated clock."""
    return api.connect(None, transport=transport, env=FAKE_ENV, clock=clock or scan.SimulatedClock(),
                       notify=(notes.append if notes is not None else None), **kwargs)
