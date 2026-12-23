"""The Microsoft read-only client (Connectors steps C1b and C4b, R-073, R-070, R-083; lineage step L1): the Power BI
admin scanner APIs, from C4b the tenant capture's calls (tenant settings, connections and gateways on Fabric;
capacities, deployment pipelines, apps and app users on Power BI), and from L1 the activity events call.

The second and last module besides load_fec.py that may reach the network, and only these three hosts:
login.microsoftonline.com (sign-in), api.powerbi.com (the four scanner calls, four tenant calls and the activity events) and
api.fabric.microsoft.com (three tenant calls, GET only). Nothing calls Microsoft Graph. Every request goes through
one function, _send(), which checks it against ALLOWED_CALLS before anything is sent; there is no write call. From
Connectors C2 the modified call may carry modifiedSince, only in Microsoft's format and only 30 minutes to 30 days
before Microsoft's time, taken from the sign-in answer's Date header (never this machine's clock). From C4b the
Fabric list calls may carry continuationToken, only exactly the one the previous page of the same call returned. From
L1 the activity events call may carry one whole UTC day inside Microsoft's 28-day window, or its own next page's token,
in exactly the approved text (activity_query_problem); its answers name people, so they are handed over page by page
to be counted in memory and are never kept here.

    connect(project, ...)   the client, or a stop before any call: offline mode and CI refuse before .env is read;
                            then the allow-list self-check; then the three .env keys (a missing or empty one stops,
                            naming the key and never its value)
    AdminApiScanner         a service_scan.Scanner: modified_workspaces, request_scan, scan_status, scan_result; and
                            for the tenant capture (C4b): begin, fetch_tenant_part, fetch_app_users; and for the
                            activity capture (L1): read_activity_day
    dry_run_lines(...)      every call a real scan would make, without making any (tenant_dry_run_lines: a capture)
    responses_seen()        the shape of each answer (status, header names, body field paths and types; never a
                            value), saved with the scan so the recorded responses can be checked (Connectors C2)
    scrub(text, secrets)    the last guard on every message: a secret or token-shaped text becomes [hidden]

Sign-in is OAuth client credentials (Microsoft identity platform), one token per scope: Power BI
(https://analysis.windows.net/powerbi/api/.default) and Fabric (https://api.fabric.microsoft.com/.default, C4b). Each
call carries only its own host's token. Tokens live in memory only, are never printed, logged or saved, and are each
renewed 5 minutes before they expire. The secret goes only in the token request's form body.

Limits (Microsoft, checked 2026-12-04 and 2026-12-11; a per-run budget 10% under each): modified 30 per hour,
getInfo 500 per hour and 16 scans at once, scanStatus 10,000 per hour, scanResult 500 per hour (results kept 24
hours); capacities, pipelines, apps, app users and activity events 200 per hour each; tenant settings 25 per minute, connections and
gateways 50 per minute each, and 500 per minute for all Fabric calls together. 429: wait for Retry-After (capped),
otherwise a capped back-off; 5xx or a timeout: a few retries, then that batch or part fails; 401: one fresh sign-in,
then stop; 403: stop (a tenant capture marks that part missing instead). People's identities in the results are
restricted (service_scan.classify, tenant_capture.pieces) and nothing from a scan or capture is sent to AI.
Standard library only.

Setup: docs/setup/powerbi-trial-tenant.md. Runs only by hand: python scripts/scan_service.py --live, and
python scripts/scan_service.py --tenant --live (or --activity --live).
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
import ssl
import socket
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable, Mapping, Protocol

from countersign_core import runtime, scan_shape
from countersign_core.scan_store import TOKEN_SHAPED
from countersign_core.service_scan import API_OPTIONS, BATCH_SIZE, OPTIONS, Clock, Refused, ScanError, ScanStopped

SETUP_DOC = "docs/setup/powerbi-trial-tenant.md"
ENV_KEYS = ("POWERBI_TENANT_ID", "POWERBI_CLIENT_ID", "POWERBI_CLIENT_SECRET")
POWERBI_SCOPE = "https://analysis.windows.net/powerbi/api/.default"
FABRIC_SCOPE = "https://api.fabric.microsoft.com/.default"     # C4b: Microsoft's pages don't state it (plan section 1)
TOKEN_SCOPE = POWERBI_SCOPE                                     # the scanner's scope, as in C1b
SCOPES = {"powerbi": POWERBI_SCOPE, "fabric": FABRIC_SCOPE}

# ---------------------------------------------------------------- the allow-lists (the only place a URL is made)

POWERBI_HOST = "api.powerbi.com"
FABRIC_HOST = "api.fabric.microsoft.com"
ALLOWED_HOSTS = ("login.microsoftonline.com", POWERBI_HOST, FABRIC_HOST)
SCOPE_HOSTS = {"powerbi": POWERBI_HOST, "fabric": FABRIC_HOST}    # each scope's token goes to its own host only
GUID = "[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
GUID_ONLY = re.compile(GUID + r"\Z")
ADMIN = "/v1.0/myorg/admin/workspaces"
PBI_ADMIN = "/v1.0/myorg/admin"
CONTINUATION = "continuation"         # a parameter kind: exactly the continuationToken the previous page returned
CONTINUATION_TEXT = re.compile(r"[A-Za-z0-9\-._~%+/=]{1,4096}\Z")


@dataclass(frozen=True)
class Call:
    method: str
    host: str
    path: str                       # {id} stands for one GUID
    query: tuple[str, ...] = ()     # query keys whose value is "true" or "false"
    body: str = "none"              # none, form (sign-in) or workspaces ({"workspaces": [1 to 100 GUIDs]})
    since: tuple[str, ...] = ()     # query keys whose value is a time (C2): exactly SINCE_FORMAT, and 30 minutes to
                                    # 30 days before Microsoft's time (check_request is given it)
    params: tuple[tuple[str, str], ...] = ()   # C4b: other query keys and what their value may be: "int:LOW-HIGH",
                                               # "exactly:TEXT" or "continuation"
    required: tuple[str, ...] = ()  # query keys that must be present
    scope: str | None = "powerbi"   # whose token the call carries: powerbi, fabric, or None (sign-in itself)
    activity: bool = False          # L1: the query is checked as raw text by activity_query_problem, nothing else

    def path_pattern(self) -> re.Pattern:
        return re.compile(re.escape(self.path).replace(re.escape("{id}"), GUID) + r"\Z")


_PAGES = (("$top", "int:1-5000"), ("$skip", "int:1-10000000"))
ALLOWED_CALLS: dict[str, Call] = {
    "token": Call("POST", "login.microsoftonline.com", "/{id}/oauth2/v2.0/token", body="form", scope=None),
    "modified": Call("GET", POWERBI_HOST, ADMIN + "/modified",
                     ("excludePersonalWorkspaces", "excludeInActiveWorkspaces"), since=("modifiedSince",)),
    "getInfo": Call("POST", POWERBI_HOST, ADMIN + "/getInfo", tuple(API_OPTIONS[o] for o in OPTIONS),
                    body="workspaces"),
    "scanStatus": Call("GET", POWERBI_HOST, ADMIN + "/scanStatus/{id}"),
    "scanResult": Call("GET", POWERBI_HOST, ADMIN + "/scanResult/{id}"),
    # the tenant capture (C4b): every one GET, no body
    "tenantSettings": Call("GET", FABRIC_HOST, "/v1/admin/tenantsettings",
                           params=(("continuationToken", CONTINUATION),), scope="fabric"),
    "connections": Call("GET", FABRIC_HOST, "/v1/connections", params=(("continuationToken", CONTINUATION),),
                        scope="fabric"),
    "gateways": Call("GET", FABRIC_HOST, "/v1/gateways", params=(("continuationToken", CONTINUATION),), scope="fabric"),
    "capacities": Call("GET", POWERBI_HOST, PBI_ADMIN + "/capacities"),
    "pipelines": Call("GET", POWERBI_HOST, PBI_ADMIN + "/pipelines",
                      params=(("$expand", "exactly:users,stages"),) + _PAGES, required=("$expand", "$top")),
    "apps": Call("GET", POWERBI_HOST, PBI_ADMIN + "/apps", params=_PAGES, required=("$top",)),
    "appUsers": Call("GET", POWERBI_HOST, PBI_ADMIN + "/apps/{id}/users"),
    # the activity capture (L1): GET, no body, no $filter; one UTC day, or that day's next page
    "activityEvents": Call("GET", POWERBI_HOST, PBI_ADMIN + "/activityevents", activity=True),
}
TENANT_CALLS = ("tenantSettings", "connections", "gateways", "capacities", "pipelines", "apps", "appUsers")
FABRIC_CALLS = ("tenantSettings", "connections", "gateways")
ACTIVITY_CALL = "activityEvents"
# The activity events call (L1), as approved on 2026-12-23: both times in one UTC day, within the last 28 days, in single
# quotes. Microsoft's continuationToken arrives already percent-encoded, so it is sent back unchanged, in quotes.
ACTIVITY_WINDOW = dt.timedelta(days=28)
ACTIVITY_DAY = re.compile(r"startDateTime='(\d{4}-\d{2}-\d{2})T00:00:00\.000Z'&endDateTime='(\d{4}-\d{2}-\d{2})T23:59:59\.999Z'\Z")
ACTIVITY_TOKEN = re.compile(r"[A-Za-z0-9\-._~%+/=:$!*(),;@]{1,8192}\Z")   # never a quote, "&", "#" or a space

# modifiedSince (Connectors C2): Microsoft's sample format, and its window: "30 minutes (to allow workspace changes to
# take effect) to 30 days prior to the current time" (GetModifiedWorkspaces).
SINCE_FORMAT = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.0000000Z\Z")
SINCE_NEWEST = dt.timedelta(minutes=30)
SINCE_OLDEST = dt.timedelta(days=30)
TIMEOUT_SECONDS = 60
MAX_BODY_BYTES = 256 * 1024 * 1024
HOURLY_CAPS = {"modified": 30, "getInfo": 500, "scanStatus": 10_000, "scanResult": 500}   # Microsoft's
# The tenant capture's calls (C4b, checked 2026-12-11): Microsoft's cap and the window it is counted in, in seconds.
# FABRIC_PLATFORM is Fabric's shared quota for all its platform calls, counted on top of each call's own.
FABRIC_PLATFORM = "fabricPlatform"
TENANT_CAPS = {"tenantSettings": (25, 60), "connections": (50, 60), "gateways": (50, 60),
               "capacities": (200, 3600), "pipelines": (200, 3600), "apps": (200, 3600), "appUsers": (200, 3600),
               FABRIC_PLATFORM: (500, 60)}
ACTIVITY_CAPS = {ACTIVITY_CALL: 200}                      # Microsoft's, per hour (L1, checked 2026-12-23)
BUDGET = {**{name: cap * 9 // 10 for name, cap in (HOURLY_CAPS | ACTIVITY_CAPS).items()}, "token": 60,  # ours: 10% under
          **{name: cap * 9 // 10 for name, (cap, _) in TENANT_CAPS.items()}}
BUDGET_WINDOW = {name: window for name, (_, window) in TENANT_CAPS.items()}               # others: an hour
RETRY_AFTER_CAP = 600                 # seconds: never wait longer than this for one 429
THROTTLE_TRIES = 5                    # a call answered 429 this many times fails its batch
THROTTLE_BACKOFF = (30, 60, 120, 240)  # seconds, when a 429 carries no Retry-After (capped at 300)
BACKOFF_CAP = 300
SERVER_RETRIES = (10, 30, 60)          # seconds before each retry after a 5xx, a timeout or a network error
TOKEN_MARGIN = 300                     # sign in again when fewer than 5 minutes are left on the token
WINDOW = 3600                          # the budget's rolling hour, in seconds
SAFE_CODE = re.compile(r"[A-Za-z0-9_.\-]{1,80}\Z")
REQUEST_ID_HEADERS = ("requestid", "x-ms-request-id", "request-id")
SIGN_IN_HINTS = {
    "7000215": "the client secret is wrong",
    "7000222": "the client secret has expired",
    "700016": "no app with this client ID in the tenant",
    "90002": "the tenant wasn't found",
    "900023": "the tenant ID isn't valid",
}


class NotAllowedCall(Exception):
    """A request outside ALLOWED_CALLS. Nothing was sent."""


class Offline(ScanStopped):
    """Offline mode or CI: Countersign won't reach Power BI or Microsoft sign-in, and .env wasn't read."""


class MissingKeys(ScanStopped):
    """A sign-in key is missing, empty or malformed in .env. No call was made."""


class SignInFailed(Refused):
    """Microsoft sign-in refused the token request. No Power BI call was made."""


class AccessRefused(Refused):
    """Power BI refused the service principal (403, or 401 twice). The scan stopped; nothing was saved. A tenant
    capture (C4b) marks only that part missing, with `short`: the status, call, error code and request ID."""

    def __init__(self, message: str, short: str = ""):
        super().__init__(message)
        self.short = short or message


# ---------------------------------------------------------------- the transport (the one place bytes leave)

@dataclass
class Request:
    method: str
    url: str
    headers: dict
    body: bytes | None
    timeout: float

    def __repr__(self) -> str:                       # never shows headers or the body (token, secret)
        return f"Request({self.method} {self.url.split('?')[0]})"


@dataclass
class Response:
    status: int
    headers: dict
    body: bytes

    def header(self, name: str) -> str | None:
        for key, value in self.headers.items():
            if key.lower() == name.lower():
                return value
        return None


class TransportTimeout(Exception):
    """The call timed out or the connection failed. Retried, then the batch fails."""


class Transport(Protocol):
    def send(self, request: Request) -> Response: ...


class _NoRedirects(urllib.request.HTTPRedirectHandler):
    """Every redirect is refused: a 3xx comes back as a failed call, never a request to another host."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D401
        return None


class UrllibTransport:
    """HTTPS with certificate checks, no redirects, no proxies from the environment, a timeout on every call."""

    def __init__(self) -> None:
        self._opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({}), _NoRedirects(),
            urllib.request.HTTPSHandler(context=ssl.create_default_context()))

    def send(self, request: Request) -> Response:
        if runtime.offline():                        # a second guard: connect() already refused
            raise Offline(f"Offline mode is on ({runtime.offline_reason()}): Countersign won't reach Power BI or "
                          "Microsoft sign-in.")
        if not request.url.startswith("https://"):
            raise NotAllowedCall("only https is allowed. Nothing was sent.")
        req = urllib.request.Request(request.url, data=request.body, method=request.method, headers=request.headers)
        try:
            with self._opener.open(req, timeout=request.timeout) as answer:
                body = answer.read(MAX_BODY_BYTES + 1)
                if len(body) > MAX_BODY_BYTES:
                    raise TransportTimeout(f"the answer was larger than {MAX_BODY_BYTES // (1024 * 1024)} MB")
                return Response(answer.status, dict(answer.headers.items()), body)
        except urllib.error.HTTPError as e:
            return Response(e.code, dict(e.headers.items()) if e.headers else {}, e.read(64 * 1024) if e.fp else b"")
        except (urllib.error.URLError, socket.timeout, TimeoutError, ConnectionError, ssl.SSLError) as e:
            reason = getattr(e, "reason", e)
            raise TransportTimeout(f"no answer ({reason.__class__.__name__})") from None


# ---------------------------------------------------------------- requests, checked before sending

def format_since(moment: dt.datetime) -> str:
    """A modifiedSince value in Microsoft's sample format: 2026-12-14T08:30:00.0000000Z (UTC, whole seconds)."""
    return moment.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S") + ".0000000Z"


def since_problem(value: str, now: dt.datetime | None) -> str | None:
    """Why a modifiedSince value may not be sent, or None. Never repeats the value."""
    if not SINCE_FORMAT.match(value):
        return "is not in Microsoft's format (YYYY-MM-DDTHH:MM:SS.0000000Z)"
    if now is None:
        return "can't be checked: Microsoft's time isn't known yet"
    moment = dt.datetime.strptime(value[:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=dt.timezone.utc)
    if moment > now - SINCE_NEWEST:
        return "is less than 30 minutes before Microsoft's time"
    if moment < now - SINCE_OLDEST:
        return "is more than 30 days before Microsoft's time"
    return None


def activity_day_query(day: dt.date) -> str:
    """The first page's query for one UTC day, exactly as approved (L1)."""
    return f"startDateTime='{day.isoformat()}T00:00:00.000Z'&endDateTime='{day.isoformat()}T23:59:59.999Z'"


def activity_day_problem(day: dt.date, now: dt.datetime | None) -> str | None:
    """Why a day can't be asked for, or None. The whole day must be inside Microsoft's 28 days, by Microsoft's time."""
    if now is None:
        return "can't be checked: Microsoft's time isn't known yet"
    start = dt.datetime.combine(day, dt.time(), tzinfo=dt.timezone.utc)
    if start > now:
        return "is after today by Microsoft's time"
    if start < now - ACTIVITY_WINDOW:
        return "starts more than 28 days before Microsoft's time"
    return None


def activity_query_problem(query: str, now: dt.datetime | None, continuation: str | None) -> str | None:
    """Why the activity events call's query may not be sent, or None: it must be one whole day inside the window, or
    the previous page's token unchanged and in quotes, with nothing before or after it. Compared as raw text, never
    decoded, so nothing can hide in an encoding. Never repeats the query."""
    if query.startswith("continuationToken="):
        if continuation is None:
            return "carries a continuationToken, and the previous page returned none"
        if not ACTIVITY_TOKEN.match(continuation) or query != f"continuationToken='{continuation}'":
            return "must be exactly the continuationToken the previous page returned, in single quotes"
        return None
    match = ACTIVITY_DAY.match(query)
    if match is None or match.group(1) != match.group(2):
        return "must be one whole UTC day in the approved format"
    try:
        day = dt.date.fromisoformat(match.group(1))
    except ValueError:
        return "must be one whole UTC day in the approved format"
    problem = activity_day_problem(day, now)
    return f"asks for a day that {problem}" if problem else None


def _query_value(value: bool | int | str) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def _query_text(query: Mapping[str, bool | int | str]) -> str:
    return urllib.parse.urlencode({k: _query_value(v) for k, v in query.items()}, safe=":$,")


def param_problem(kind: str, value: str, continuation: str | None) -> str | None:
    """Why a C4b query value may not be sent, or None. Never repeats the value."""
    if kind == CONTINUATION:
        if continuation is None:
            return "can only be the continuationToken the previous page returned, and there was none"
        if not CONTINUATION_TEXT.match(value):
            return "isn't a continuation token Countersign accepts (at most 4096 URL-safe characters)"
        if value != continuation:
            return "isn't the one the previous page returned"
        return None
    if kind.startswith("exactly:"):
        return None if value == kind[len("exactly:"):] else f"must be {kind[len('exactly:'):]}"
    if kind.startswith("int:"):
        low, high = (int(x) for x in kind[len("int:"):].split("-"))
        if not (value.isdigit() and low <= int(value) <= high):
            return f"must be a whole number from {low} to {high}"
        return None
    return "has no allowed form"


def build_url(name: str, ident: str | None = None, query: Mapping[str, bool | int | str] | str | None = None) -> str:
    """`query` is a mapping, encoded here; the activity events call's (L1) is its exact text, sent as it is."""
    call = ALLOWED_CALLS.get(name)
    if call is None:
        raise NotAllowedCall(f"{name!r} is not in ALLOWED_CALLS. Nothing was sent.")
    path = call.path.replace("{id}", ident or "")
    url = "https://" + call.host + path            # always an allowed host; check_request() confirms it again
    if isinstance(query, str) != call.activity:
        raise NotAllowedCall(f"{name}: the query isn't in the form this call takes. Nothing was sent.")
    return url + (f"?{query if isinstance(query, str) else _query_text(query)}" if query else "")


def check_request(name: str, method: str, url: str, body: bytes | None, now: dt.datetime | None = None,
                  continuation: str | None = None) -> None:
    """Raise NotAllowedCall unless this exact request is one ALLOWED_CALLS allows. Messages name the method, host
    and path only, never a query value, header or body. `now` is Microsoft's time, for a time-valued key (C2);
    `continuation` is the continuationToken the previous page of this call returned in this run (C4b)."""
    call = ALLOWED_CALLS.get(name)
    parts = urllib.parse.urlsplit(url)
    where = f"{method} {parts.hostname or '?'}{parts.path}"
    if call is None:
        raise NotAllowedCall(f"{where} ({name!r}) is not in ALLOWED_CALLS. Nothing was sent.")
    if method != call.method:
        raise NotAllowedCall(f"{where}: {name} must be {call.method}. Nothing was sent.")
    if parts.scheme != "https":
        raise NotAllowedCall(f"{where}: only https is allowed. Nothing was sent.")
    if parts.hostname not in ALLOWED_HOSTS or parts.hostname != call.host or parts.port not in (None, 443) \
            or parts.username or parts.password:
        raise NotAllowedCall(f"{where}: host not allowed for {name}; allowed: {', '.join(ALLOWED_HOSTS)}. "
                             "Nothing was sent.")
    if not call.path_pattern().match(parts.path):
        raise NotAllowedCall(f"{where} is not in ALLOWED_CALLS. Nothing was sent.")
    if parts.fragment:
        raise NotAllowedCall(f"{where}: no fragment allowed. Nothing was sent.")
    if call.activity:
        problem = activity_query_problem(url.partition("?")[2], now, continuation)
        if problem:
            raise NotAllowedCall(f"{where}: the query {problem}. Nothing was sent.")
    pairs = [] if call.activity else urllib.parse.parse_qsl(parts.query, keep_blank_values=True)
    params = dict(call.params)
    for key, value in pairs:
        if key in call.since:
            problem = since_problem(value, now)
            if problem:
                raise NotAllowedCall(f"{where}: {key} {problem}. Nothing was sent.")
        elif key in params:
            problem = param_problem(params[key], value, continuation)
            if problem:
                raise NotAllowedCall(f"{where}: {key} {problem}. Nothing was sent.")
        elif key not in call.query or value not in ("true", "false"):
            raise NotAllowedCall(f"{where}: query option {key!r} is not allowed for {name}. Nothing was sent.")
    if len({k for k, _ in pairs}) != len(pairs):
        raise NotAllowedCall(f"{where}: a query option is repeated. Nothing was sent.")
    missing = [k for k in call.required if k not in {k for k, _ in pairs}]
    if missing:
        raise NotAllowedCall(f"{where}: {', '.join(missing)} is required for {name}. Nothing was sent.")
    if call.body == "none" and body:
        raise NotAllowedCall(f"{where}: {name} takes no body. Nothing was sent.")
    if call.body == "form":
        fields = dict(urllib.parse.parse_qsl((body or b"").decode("ascii", "replace")))
        if set(fields) != {"client_id", "client_secret", "grant_type", "scope"} \
                or fields.get("grant_type") != "client_credentials" or fields.get("scope") not in SCOPES.values():
            raise NotAllowedCall(f"{where}: the sign-in form must be client credentials for Power BI or Fabric. "
                                 "Nothing was sent.")
    if call.body == "workspaces":
        try:
            data = json.loads(body or b"")
        except ValueError:
            data = None
        ids = data.get("workspaces") if isinstance(data, dict) and set(data) == {"workspaces"} else None
        if not (isinstance(ids, list) and 1 <= len(ids) <= BATCH_SIZE
                and all(isinstance(i, str) and GUID_ONLY.match(i) for i in ids)):
            raise NotAllowedCall(f"{where}: the body must be 1 to {BATCH_SIZE} workspace IDs. Nothing was sent.")


REVIEWED_METHODS = ["GET"] * 11 + ["POST"] * 2      # 3 scanner GETs, 7 tenant GETs (C4b), the activity events (L1);
                                                    # sign-in and getInfo POST


def self_check() -> None:
    """The allow-list itself: eleven GETs and exactly two POSTs (sign-in and getInfo), the three hosts, every call's
    token going to its own host, https only. Run before .env is read."""
    methods = sorted(c.method for c in ALLOWED_CALLS.values())
    if methods != REVIEWED_METHODS or {c.host for c in ALLOWED_CALLS.values()} != set(ALLOWED_HOSTS) \
            or {n for n, c in ALLOWED_CALLS.items() if c.method == "POST"} != {"token", "getInfo"}:
        raise ScanStopped("the Microsoft call allow-list is not the one this version was reviewed with")
    for name, call in ALLOWED_CALLS.items():
        if call.scope is None:
            if name != "token" or call.host != "login.microsoftonline.com":
                raise ScanStopped(f"only sign-in may carry no token; {name} does")
        elif SCOPE_HOSTS.get(call.scope) != call.host:
            raise ScanStopped(f"{name} would carry the {call.scope} token to another host")
        if call.host == FABRIC_HOST and (call.method != "GET" or call.body != "none"):
            raise ScanStopped(f"{name} is not a read on the Fabric host; only GET is allowed there")
    if {name: c.since for name, c in ALLOWED_CALLS.items() if c.since} != {"modified": ("modifiedSince",)}:
        raise ScanStopped("only the modified call may take a time (modifiedSince); the allow-list says otherwise")
    paged = {name for name, c in ALLOWED_CALLS.items() if CONTINUATION in dict(c.params).values()}
    if paged != set(FABRIC_CALLS):
        raise ScanStopped("only the three Fabric list calls may take a continuationToken; the allow-list says otherwise")
    if ALLOWED_CALLS.get(ACTIVITY_CALL) != Call("GET", POWERBI_HOST, PBI_ADMIN + "/activityevents", activity=True) \
            or [name for name, c in ALLOWED_CALLS.items() if c.activity] != [ACTIVITY_CALL]:
        raise ScanStopped("the activity events call isn't the one the owner approved; the allow-list says otherwise")


# ---------------------------------------------------------------- secrets and messages

def read_env_file(path: Path) -> dict[str, str]:
    """The three POWERBI_ keys from .env, and nothing else from it. Never the process environment, so a CI
    runner or a shell variable can't supply a secret. Never prints anything."""
    found: dict[str, str] = {}
    if not path.is_file():
        return found
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip().removeprefix("export ").strip()
        if key in ENV_KEYS:
            value = value.strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
                value = value[1:-1]
            found[key] = value
    return found


def scrub(text: str, secrets: Iterable[str] = ()) -> str:
    """Any sign-in secret or token, and anything shaped like a bearer token, becomes [hidden]."""
    for secret in secrets:
        if secret and len(secret) >= 8:
            text = text.replace(secret, "[hidden]")
    return TOKEN_SHAPED.sub("[hidden]", text)


def _error_code(response: Response) -> tuple[str | None, str | None]:
    """Microsoft's error code (Power BI's error.code; sign-in's error plus its AADSTS number), and the AADSTS
    number alone. Only short code-shaped text is kept; descriptions and bodies are never shown."""
    try:
        data = json.loads(response.body.decode("utf-8", "replace"))
    except ValueError:
        return None, None
    if not isinstance(data, dict):
        return None, None
    fabric = data.get("errorCode")                    # Fabric's error shape (C4b): {"errorCode": ..., "message": ...}
    if isinstance(fabric, str):
        return (fabric if SAFE_CODE.match(fabric) else None), None
    error = data.get("error")
    if isinstance(error, dict):
        code = error.get("code")
        return (code if isinstance(code, str) and SAFE_CODE.match(code) else None), None
    aadsts = None
    numbers = data.get("error_codes")
    if isinstance(numbers, list) and numbers and isinstance(numbers[0], int):
        aadsts = str(numbers[0])
    code = error if isinstance(error, str) and SAFE_CODE.match(error) else None
    return code, aadsts


def _request_id(response: Response) -> str | None:
    for name in REQUEST_ID_HEADERS:
        value = response.header(name)
        if value and SAFE_CODE.match(value):
            return value
    return None


def describe(name: str, response: Response) -> str:
    """'403 on getInfo, error code PowerBINotAuthorizedException, request ID 7c1e…': status, call, code, ID only."""
    code, aadsts = _error_code(response)
    bits = [f"{response.status} on {name}"]
    if code:
        bits.append(f"error code {code}" + (f", AADSTS{aadsts}" if aadsts else ""))
    elif aadsts:
        bits.append(f"AADSTS{aadsts}")
    request_id = _request_id(response)
    if request_id:
        bits.append(f"request ID {request_id}")
    return ", ".join(bits)


def sign_in_failed_message(response: Response) -> str:
    _, aadsts = _error_code(response)
    hint = SIGN_IN_HINTS.get(aadsts or "")
    return (f"sign-in failed: Microsoft sign-in refused the token request ({describe('token', response)}"
            + (f": {hint}" if hint else "") + "). No Power BI call was made.\n"
            "Check POWERBI_TENANT_ID, POWERBI_CLIENT_ID and POWERBI_CLIENT_SECRET in .env, and that the secret "
            f"hasn't expired (see {SETUP_DOC}, steps 2, 3 and 6).")


def fabric_sign_in_failed_message(response: Response) -> str:
    """The Fabric sign-in refused after the Power BI one worked (C4b): the secret is fine, so the Fabric scope or
    the Fabric tenant setting is the likely cause. Only the Fabric parts of a capture are affected."""
    _, aadsts = _error_code(response)
    hint = SIGN_IN_HINTS.get(aadsts or "")
    return (f"the Fabric sign-in was refused ({describe('token', response)}" + (f": {hint}" if hint else "")
            + "). No Fabric call was made. Likely causes: the Fabric token scope (api.fabric.microsoft.com) isn't "
            "accepted for this app, or \"Service principals can call Fabric public APIs\" isn't on for the scanner's "
            f"security group (see {SETUP_DOC}, 9g)")


def access_refused_message(name: str, response: Response, twice: bool = False) -> str:
    what = "401 twice, even with a fresh sign-in" if twice else "403"
    return (f"Power BI refused the service principal ({what}: {describe(name, response)}).\n"
            "Likely causes:\n"
            "  1. The tenant setting \"Service principals can access read-only admin APIs\" is off, or isn't applied\n"
            "     to your security group. Settings can take a while to apply: wait and run again.\n"
            "  2. The app isn't a member of that security group.\n"
            "  3. The app has admin-consent-required Power BI permissions. Entra ID > Enterprise applications >\n"
            "     the app > Permissions must list none.\n"
            f"See {SETUP_DOC}, steps 4, 5 and 7.")


# ---------------------------------------------------------------- the call budget

class CallBudget:
    """Counts every call by name in a rolling window (an hour, or a minute for the Fabric calls: BUDGET_WINDOW) and
    never lets one go over BUDGET. A Fabric call also counts against FABRIC_PLATFORM, Fabric's shared quota. `prior`
    holds the clock times (negative: before this run) of calls that scans and captures saved in the last hour made,
    so back-to-back runs count together."""

    def __init__(self, clock: Clock, prior: Mapping[str, list[float]] | None = None,
                 limits: Mapping[str, int] | None = None):
        self.clock = clock
        self.limits = dict(limits or BUDGET)
        self.times: dict[str, list[float]] = {name: sorted(prior.get(name, [])) if prior else [] for name in self.limits}

    @staticmethod
    def window(name: str) -> int:
        return BUDGET_WINDOW.get(name, WINDOW)

    @staticmethod
    def counters(name: str) -> tuple[str, ...]:
        """The budgets one call of this kind counts against."""
        return (name, FABRIC_PLATFORM) if name in FABRIC_CALLS else (name,)

    def _wait_one(self, name: str) -> float:
        now, window = self.clock.now(), self.window(name)
        recent = [t for t in self.times[name] if t > now - window]
        self.times[name] = recent
        if len(recent) < self.limits[name]:
            return 0.0
        return recent[len(recent) - self.limits[name]] + window - now

    def wait_for(self, name: str) -> float:
        """Seconds until a call of this kind is allowed (0 when it is allowed now)."""
        return max(self._wait_one(key) for key in self.counters(name) if key in self.limits)

    def record(self, name: str) -> None:
        for key in self.counters(name):
            if key in self.times:
                self.times[key].append(self.clock.now())

    def most_in_any_window(self, name: str) -> int:
        times, window = sorted(self.times[name]), self.window(name)
        best, start = 0, 0
        for end, t in enumerate(times):
            while times[start] <= t - window:
                start += 1
            best = max(best, end - start + 1)
        return best

    def most_in_any_hour(self, name: str) -> int:
        """For the hourly calls (C1b's name); a Fabric call's window is a minute."""
        return self.most_in_any_window(name)


# ---------------------------------------------------------------- the client

class _Token:
    __slots__ = ("_value", "expires_at")

    def __init__(self, value: str, expires_at: float):
        self._value, self.expires_at = value, expires_at

    def __repr__(self) -> str:
        return "_Token(hidden)"


class AdminApiScanner:
    """Microsoft's admin scanner APIs as a service_scan.Scanner. Build it with connect(), never directly in
    production code; tests pass a fake transport."""

    name = "powerbi_admin_api"
    stand_in = False

    def __init__(self, tenant_id: str, client_id: str, client_secret: str, transport: Transport, *,
                 clock: Clock | None = None, notify: Callable[[str], None] | None = None,
                 prior_calls: Mapping[str, list[float]] | None = None, max_budget_wait: float = 1800,
                 started: dt.datetime | None = None, vocabulary: scan_shape.Vocabulary | None = None):
        self._tenant, self._client, self._secret = tenant_id, client_id, client_secret
        self._transport = transport
        self.clock = clock or Clock()
        self._notify = notify or (lambda _m: None)
        self._tokens: dict[str, _Token] = {}                   # by scope (powerbi, fabric); memory only
        self._continuation: dict[str, str] = {}                # C4b: the token the last page of each call returned
        self._refused_scopes: dict[str, str] = {}              # C4b: a scope whose sign-in was refused, and why
        self.budget = CallBudget(self.clock, prior_calls)
        self.max_budget_wait = max_budget_wait
        self._clock_start = self.clock.now()
        self._wall_start = started or dt.datetime.now(dt.timezone.utc)
        self.counts: dict[str, int] = {}
        self.call_times: dict[str, list[str]] = {}
        self.errors: dict[str, str] = {}
        self.sign_ins = 0
        self.sign_ins_by_scope: dict[str, int] = {}
        self._server_at: tuple[dt.datetime, float] | None = None   # Microsoft's Date at the last sign-in, and our clock
        self.server_started_at: str | None = None                 # Microsoft's time at the first sign-in (C2)
        self._responses = scan_shape.ResponsesSeen(vocabulary or scan_shape.load_vocabulary())

    def __repr__(self) -> str:
        held = ", ".join(sorted(self._tokens)) or "none"
        return f"AdminApiScanner(tenant set, client set, secret hidden, tokens hidden: {held})"

    @property
    def _token(self) -> _Token | None:
        """The Power BI token (C1b's single token), for the scanner calls."""
        return self._tokens.get("powerbi")

    @_token.setter
    def _token(self, value: _Token | None) -> None:
        if value is None:
            self._tokens.pop("powerbi", None)
        else:
            self._tokens["powerbi"] = value

    def tenant_key(self) -> str:
        """A short fingerprint of the tenant ID, so a changed-only run never builds on another tenant's scan (C2).
        Saved in the git-ignored scan, never printed."""
        return hashlib.sha256(self._tenant.strip().lower().encode("utf-8")).hexdigest()[:12]

    def server_now(self) -> dt.datetime | None:
        """Microsoft's time now, from the Date header of the last sign-in answer plus our clock since; None until a
        sign-in answered with a readable Date."""
        if self._server_at is None:
            return None
        moment, at = self._server_at
        return moment + dt.timedelta(seconds=self.clock.now() - at)

    def clock_skew_seconds(self) -> float | None:
        """How far this machine's clock is from Microsoft's (positive: ours is ahead), or None."""
        server = self.server_now()
        if server is None:
            return None
        return (self._wall_start + dt.timedelta(seconds=self.clock.now() - self._clock_start) - server).total_seconds()

    def secrets(self) -> list[str]:
        """What must never appear in any output or file: the secret and every current token."""
        return [s for s in [self._secret] + [t._value for t in self._tokens.values()] if s]

    def _say(self, message: str) -> None:
        self._notify(scrub(message, self.secrets()))

    def _wall(self) -> str:
        moment = self._wall_start + dt.timedelta(seconds=self.clock.now() - self._clock_start)
        return moment.strftime("%Y-%m-%dT%H:%M:%SZ")

    # ---- the one sending function
    def _send(self, name: str, ident: str | None = None, query: Mapping[str, bool | int | str] | str | None = None,
              body: bytes | None = None, content_type: str | None = None) -> Response:
        call = ALLOWED_CALLS.get(name)
        if call is None:
            raise NotAllowedCall(f"{name!r} is not in ALLOWED_CALLS. Nothing was sent.")
        url = build_url(name, ident, query)
        check_request(name, call.method, url, body, now=self.server_now(), continuation=self._continuation.get(name))
        wait = self.budget.wait_for(name)
        per = "minute" if CallBudget.window(name) == 60 else "hourly"
        if wait > self.max_budget_wait:
            raise ScanError(f"the {per} call budget for {name} is used up for another {int(wait)} seconds", "budget")
        if wait > 0:
            self._say(f"Waiting {int(wait)} seconds: the {per} budget for {name} ({BUDGET[name]}) is used up.")
            self.clock.sleep(wait)
        headers = {"Accept": "application/json", "User-Agent": "countersign-scanner"}
        if content_type:
            headers["Content-Type"] = content_type
        if call.scope is not None:
            headers["Authorization"] = "Bearer " + self._bearer(call.scope)   # only this call's own host's token
        self.budget.record(name)
        self.counts[name] = self.counts.get(name, 0) + 1
        self.call_times.setdefault(name, []).append(self._wall())
        response = self._transport.send(Request(call.method, url, headers, body, TIMEOUT_SECONDS))
        self._responses.add(name, response.status, response.headers, response.body)   # shapes only, never values
        return response

    # ---- sign-in
    def _bearer(self, scope: str = "powerbi") -> str:
        if scope in self._refused_scopes:
            raise SignInFailed(self._refused_scopes[scope])
        token = self._tokens.get(scope)
        if token is None or token.expires_at - self.clock.now() < TOKEN_MARGIN:
            try:
                self._sign_in(scope)
            except SignInFailed as e:
                if scope != "powerbi":                    # C4b: don't ask again for a scope already refused this run
                    self._refused_scopes[scope] = str(e)
                raise
        return self._tokens[scope]._value

    def _sign_in(self, scope: str = "powerbi") -> None:
        form = urllib.parse.urlencode({"client_id": self._client, "client_secret": self._secret,
                                       "grant_type": "client_credentials", "scope": SCOPES[scope]}).encode("ascii")
        tries = 0
        while True:
            try:
                response = self._send("token", self._tenant, body=form, content_type="application/x-www-form-urlencoded")
            except TransportTimeout as e:
                tries += 1
                if tries > len(SERVER_RETRIES):
                    raise SignInFailed(f"sign-in failed: Microsoft sign-in didn't answer ({e}). No Power BI call was "
                                       f"made. See {SETUP_DOC}.") from None
                self.clock.sleep(SERVER_RETRIES[tries - 1])
                continue
            if response.status >= 500 and tries < len(SERVER_RETRIES):
                tries += 1
                self.clock.sleep(SERVER_RETRIES[tries - 1])
                continue
            break
        if response.status != 200:
            raise SignInFailed(scrub(sign_in_failed_message(response) if scope == "powerbi"
                                     else fabric_sign_in_failed_message(response), self.secrets()))
        try:
            data = json.loads(response.body.decode("utf-8"))
            value, lifetime = data["access_token"], float(data.get("expires_in", 3599))
            assert isinstance(value, str) and value and str(data.get("token_type", "Bearer")).lower() == "bearer"
        except (ValueError, KeyError, TypeError, AssertionError):
            raise SignInFailed("sign-in failed: Microsoft sign-in answered 200 without a usable bearer token. "
                               f"No Power BI call was made. See {SETUP_DOC}.") from None
        self._tokens[scope] = _Token(value, self.clock.now() + lifetime)
        self.sign_ins += 1
        self.sign_ins_by_scope[scope] = self.sign_ins_by_scope.get(scope, 0) + 1
        server = _http_date(response.header("Date"))
        if server is not None:
            self._server_at = (server, self.clock.now())
            if self.server_started_at is None:
                self.server_started_at = server.strftime("%Y-%m-%dT%H:%M:%SZ")

    # ---- one call, with retries
    def _call(self, name: str, ident: str | None = None, query: Mapping[str, bool | int | str] | str | None = None,
              body: bytes | None = None) -> object:
        throttled = server = 0
        renewed = False
        scope = ALLOWED_CALLS[name].scope or "powerbi"
        service = "Fabric" if scope == "fabric" else "Power BI"
        while True:
            try:
                response = self._send(name, ident, query, body, "application/json" if body else None)
            except TransportTimeout as e:
                server += 1
                if server > len(SERVER_RETRIES):
                    raise ScanError(f"{name} got no answer {server} times ({e}); gave up after "
                                    f"{len(SERVER_RETRIES)} retries", "timeout", server) from None
                self._say(f"No answer on {name} ({e}). Trying again in {SERVER_RETRIES[server - 1]} seconds "
                          f"(retry {server} of {len(SERVER_RETRIES)}).")
                self.clock.sleep(SERVER_RETRIES[server - 1])
                continue
            status = response.status
            if 200 <= status < 300:
                try:
                    return json.loads(response.body.decode("utf-8")) if response.body else {}
                except ValueError:
                    raise ScanError(f"{name} answered {status} with something that isn't JSON", "refused") from None
            if status == 429:
                throttled += 1
                if throttled >= THROTTLE_TRIES:
                    raise ScanError(f"{name} was throttled (429) {throttled} times; gave up", "throttled", throttled)
                retry_after = _retry_after(response)
                if retry_after is not None and retry_after > RETRY_AFTER_CAP:
                    raise ScanError(f"{name} was throttled (429) and {service} asked us to wait {retry_after} seconds, "
                                    f"longer than the {RETRY_AFTER_CAP}-second limit", "throttled", throttled)
                wait = retry_after if retry_after is not None else min(
                    THROTTLE_BACKOFF[min(throttled - 1, len(THROTTLE_BACKOFF) - 1)], BACKOFF_CAP)
                because = "as its Retry-After says" if retry_after is not None else "no Retry-After, so backing off"
                self._say(f"{service} asked us to slow down (429 on {name}). Waiting {wait} seconds, {because} "
                          f"(try {throttled + 1} of {THROTTLE_TRIES}).")
                self.clock.sleep(wait)
                continue
            if status >= 500:
                server += 1
                if server > len(SERVER_RETRIES):
                    raise ScanError(f"{name} answered {describe(name, response)} {server} times; gave up after "
                                    f"{len(SERVER_RETRIES)} retries", "server_error", server)
                self._say(f"{service} had a problem ({describe(name, response)}). Trying again in "
                          f"{SERVER_RETRIES[server - 1]} seconds (retry {server} of {len(SERVER_RETRIES)}).")
                self.clock.sleep(SERVER_RETRIES[server - 1])
                continue
            if status == 401 and not renewed:
                renewed = True
                self._tokens.pop(scope, None)          # one fresh sign-in, then one retry of this call
                continue
            if status in (401, 403):
                short = describe(name, response) + (" (401 twice, even with a fresh sign-in)" if status == 401 else "")
                raise AccessRefused(scrub(access_refused_message(name, response, twice=status == 401), self.secrets()),
                                    short=scrub(short, self.secrets()))
            if name == "scanResult" and status in (404, 410):
                raise ScanError(f"the scan result is no longer available ({describe(name, response)}); Microsoft "
                                "keeps results for 24 hours", "result_expired")
            raise ScanError(f"{name} was refused ({describe(name, response)})", "refused")

    # ---- the Scanner interface
    def modified_workspaces(self, exclude_personal: bool, exclude_inactive: bool,
                            since: dt.datetime | None = None) -> list[str]:
        """Workspace IDs: every one, or with `since` only those Microsoft says changed after it (C2). `since` must be
        30 minutes to 30 days before Microsoft's time (from the sign-in answer's Date); check_request refuses
        anything else before it is sent."""
        query: dict[str, bool | str] = {"excludePersonalWorkspaces": exclude_personal,
                                        "excludeInActiveWorkspaces": exclude_inactive}
        if since is not None:
            self._bearer()                                 # sign in first: Microsoft's time comes with it
            if self.server_now() is None:
                raise ScanStopped("couldn't ask which workspaces changed: Microsoft's sign-in answer had no readable "
                                  "Date, so modifiedSince can't be checked against Microsoft's time. Nothing was scanned.")
            query["modifiedSince"] = format_since(since)
        try:
            data = self._call("modified", query=query)
        except ScanError as e:
            raise ScanStopped(f"couldn't list the workspaces: {e}. Nothing was scanned.") from None
        if not isinstance(data, list):
            raise ScanStopped("couldn't list the workspaces: the answer wasn't a list. Nothing was scanned.")
        ids = [w.get("id") for w in data if isinstance(w, dict)]
        bad = [i for i in ids if not (isinstance(i, str) and GUID_ONLY.match(i))]
        if bad:
            raise ScanStopped(f"couldn't list the workspaces: {len(bad)} IDs aren't GUIDs. Nothing was scanned.")
        return list(dict.fromkeys(ids))

    def request_scan(self, workspace_ids: list[str], options: dict[str, bool]) -> str:
        body = json.dumps({"workspaces": list(workspace_ids)}).encode("utf-8")
        data = self._call("getInfo", query={API_OPTIONS[o]: bool(options[o]) for o in OPTIONS}, body=body)
        scan_id = data.get("id") if isinstance(data, dict) else None
        if not (isinstance(scan_id, str) and GUID_ONLY.match(scan_id)):
            raise ScanError("getInfo answered without a scan ID", "refused")
        return scan_id

    def scan_status(self, scan_id: str) -> str:
        data = self._call("scanStatus", scan_id)
        if not isinstance(data, dict):
            return ""
        error = data.get("error")
        if isinstance(error, dict) and isinstance(error.get("code"), str) and SAFE_CODE.match(error["code"]):
            self.errors[scan_id] = error["code"]
        return str(data.get("status", ""))

    def scan_error(self, scan_id: str) -> str | None:
        return self.errors.get(scan_id)

    def scan_result(self, scan_id: str) -> dict:
        data = self._call("scanResult", scan_id)
        if not isinstance(data, dict):
            raise ScanError("scanResult answered something that isn't a scan result", "refused")
        return data

    # ---- the tenant capture (C4b)
    def begin(self) -> None:
        """Sign in for Power BI first. If that is refused, the secret or tenant is wrong and nothing could work, so
        the whole capture stops (SignInFailed); a refused Fabric sign-in later only marks the Fabric parts missing."""
        self._bearer("powerbi")

    def fetch_tenant_part(self, part: str, max_pages: int, page_size: int = 1000) -> tuple[list, int, str | None]:
        """One part of a tenant capture: (items, pages read, why it is partial or None). Raises ScanError,
        AccessRefused or SignInFailed when the part can't be read; the capture marks it missing."""
        name = TENANT_PART_CALLS[part]
        if name in FABRIC_CALLS:
            return self._continuation_pages(name, max_pages)
        if name == "capacities":
            return _values(self._call(name), name), 1, None
        query: dict[str, int | str] = {"$expand": "users,stages"} if name == "pipelines" else {}
        items: list = []
        for page in range(max_pages):
            query["$top"] = page_size
            if page:
                query["$skip"] = page * page_size
            batch = _values(self._call(name, query=dict(query)), name)
            items += batch
            if len(batch) < page_size:
                return items, page + 1, None
        return items, max_pages, f"stopped after {max_pages} pages (tenant_capture.max_pages)"

    def _continuation_pages(self, name: str, max_pages: int) -> tuple[list, int, str | None]:
        items: list = []
        self._continuation.pop(name, None)
        try:
            for page in range(max_pages):
                token = self._continuation.get(name)
                data = self._call(name, query={"continuationToken": token} if token else None)
                items += _values(data, name)
                following = data.get("continuationToken") if isinstance(data, dict) else None
                if following is None or following == "":
                    return items, page + 1, None
                if not (isinstance(following, str) and CONTINUATION_TEXT.match(following)):
                    raise ScanError(f"{name} answered a continuationToken Countersign doesn't accept", "refused")
                self._continuation[name] = following            # memory only: never saved or printed
            return items, max_pages, f"stopped after {max_pages} pages (tenant_capture.max_pages)"
        finally:
            self._continuation.pop(name, None)

    def fetch_app_users(self, app_id: str) -> list:
        if not (isinstance(app_id, str) and GUID_ONLY.match(app_id)):
            raise ScanError("an app ID isn't a GUID", "refused")
        return _values(self._call("appUsers", app_id), "appUsers")

    # ---- the activity capture (L1)
    def read_activity_day(self, day: dt.date, max_pages: int, on_page: Callable[[list], None]) -> str | None:
        """One UTC day of the activity log, page by page: each page's events go to on_page, which counts them, and are
        then dropped. Returns why the day was cut short, or None. Raises ScanError or a Refused as other calls do; the
        pages read before that were already counted, so the capture marks the day partial. Ends only when Microsoft
        returns no token: an empty page can still have one."""
        name = ACTIVITY_CALL
        self._bearer("powerbi")                                  # Microsoft's time comes with the sign-in
        problem = activity_day_problem(day, self.server_now())
        if problem:
            raise ScanError(f"not asked for: the day {problem}", "refused")
        seen: set[str] = set()
        self._continuation.pop(name, None)
        try:
            for page in range(max_pages):
                token = self._continuation.get(name)
                data = self._call(name, query=f"continuationToken='{token}'" if token else activity_day_query(day))
                events = data.get("activityEventEntities") if isinstance(data, dict) else None
                if not isinstance(events, list):
                    raise ScanError(f"{name} answered something that isn't a list of events", "refused")
                on_page(events)
                following = data.get("continuationToken")
                if following is None or following == "":
                    return None
                if not (isinstance(following, str) and ACTIVITY_TOKEN.match(following)):
                    raise ScanError(f"{name} answered a continuationToken Countersign doesn't accept", "refused")
                if following in seen:
                    raise ScanError(f"{name} answered the same continuationToken twice", "refused")
                seen.add(following)
                self._continuation[name] = following            # memory only: never saved or printed
            return CALL_LIMIT_REASON
        finally:
            self._continuation.pop(name, None)

    def call_record(self) -> dict:
        """Calls this run made, by kind, with their times (UTC, to the second): saved in the scan, so the next run's
        budget counts them."""
        return {"counts": dict(sorted(self.counts.items())), "at": {k: list(v) for k, v in sorted(self.call_times.items())}}

    def responses_seen(self) -> dict:
        """By call: the statuses Microsoft answered with, the header names (from the vocabulary, else "(unlisted
        header)") and the body's field paths with their types. Never a header value or a body value; the token answer's
        body and scanResult's result are not recorded at all."""
        return self._responses.record()


CALL_LIMIT_REASON = "stopped at the limit of calls (activity_capture.max_calls)"
TENANT_PART_CALLS = {"tenant_settings": "tenantSettings", "connections": "connections", "gateways": "gateways",
                     "capacities": "capacities", "pipelines": "pipelines", "apps": "apps"}


def _values(data: object, name: str) -> list:
    """The `value` list of a list answer (Fabric and Power BI both wrap lists so). Anything else fails the part."""
    items = data.get("value") if isinstance(data, dict) else None
    if not (isinstance(items, list) and all(isinstance(i, dict) for i in items)):
        raise ScanError(f"{name} answered something that isn't a list of items", "refused")
    return items


def _http_date(value: str | None) -> dt.datetime | None:
    """An HTTP Date header as a UTC time, or None when it is missing or unreadable."""
    if not value:
        return None
    try:
        from email.utils import parsedate_to_datetime
        moment = parsedate_to_datetime(value.strip())
    except (TypeError, ValueError, IndexError):
        return None
    if moment is None or moment.tzinfo is None:
        return None
    return moment.astimezone(dt.timezone.utc)


def _retry_after(response: Response) -> int | None:
    value = response.header("Retry-After")
    if value is None:
        return None
    value = value.strip()
    if value.isdigit():
        return int(value)
    try:                                              # an HTTP date
        from email.utils import parsedate_to_datetime
        moment = parsedate_to_datetime(value)
        return max(0, int((moment - dt.datetime.now(dt.timezone.utc)).total_seconds()))
    except (TypeError, ValueError):
        return None


# ---------------------------------------------------------------- building the client

def _offline_message() -> str:
    return (f"Offline mode is on ({runtime.offline_reason()}): Countersign won't reach Power BI or Microsoft "
            "sign-in, and .env was not read.")


def check_keys(values: Mapping[str, str]) -> list[str]:
    """Problems with the three keys, naming keys only, never a value."""
    problems = [f"{k} is missing or empty in .env" for k in ENV_KEYS if not str(values.get(k, "")).strip()]
    for key in ("POWERBI_TENANT_ID", "POWERBI_CLIENT_ID"):
        value = str(values.get(key, "")).strip()
        if value and not GUID_ONLY.match(value):
            problems.append(f"{key} in .env is not a GUID (the ID shown in Entra ID)")
    return problems


def connect(project, *, transport: Transport | None = None, env: Mapping[str, str] | None = None,
            clock: Clock | None = None, notify: Callable[[str], None] | None = None,
            prior_calls: Mapping[str, list[float]] | None = None,
            max_budget_wait: float = 1800) -> AdminApiScanner:
    """The real client, or a stop before any call. Order: offline mode (CI always) refuses before .env is read;
    then the allow-list self-check; then the three keys. Tests pass a fake transport and fake values; with the real
    transport, offline mode always refuses."""
    if transport is None and runtime.offline():
        raise Offline(_offline_message())
    self_check()
    try:
        vocabulary = scan_shape.load_vocabulary()
    except scan_shape.VocabularyError as e:
        raise ScanStopped(f"Power BI Service scan stopped before any call: {e}.") from None
    values = dict(env) if env is not None else read_env_file(project.root / ".env")
    problems = check_keys(values)
    if problems:
        raise MissingKeys("Power BI Service scan stopped before any call: " + "; ".join(problems) + ".\n"
                          f"Add the values (see {SETUP_DOC}, step 6). Nothing was scanned and no scan file was written.")
    return AdminApiScanner(values["POWERBI_TENANT_ID"].strip(), values["POWERBI_CLIENT_ID"].strip(),
                           values["POWERBI_CLIENT_SECRET"].strip(), transport or UrllibTransport(),
                           clock=clock, notify=notify, prior_calls=prior_calls, max_budget_wait=max_budget_wait,
                           vocabulary=vocabulary)


def key_status(project) -> str:
    """For the dry run: which keys are set, never a value. In offline mode .env isn't opened at all."""
    if runtime.offline():
        return f".env not read: offline mode is on ({runtime.offline_reason()})"
    values = read_env_file(project.root / ".env")
    return ".env: " + ", ".join(f"{k} {'set' if str(values.get(k, '')).strip() else 'MISSING'}" for k in ENV_KEYS)


def dry_run_lines(project, options: Mapping[str, bool], filters: Mapping[str, bool], *, poll_seconds: int,
                  batch_minutes: int, in_flight: int, changed: Mapping | None = None) -> list[str]:
    """Every call a real run would make, in order, making none. `changed` is a changed-only run's plan (from
    scan_service.py): kind ("changed", "full" or "wait"), reason, since (a UTC datetime) and base ("run ID, started
    ..."); with kind "changed" the modifiedSince call is listed with the rest."""
    flag = {True: "true", False: "false"}
    on = ", ".join(f"{API_OPTIONS[o]}={flag[bool(options[o])]}" for o in OPTIONS)
    calls = ALLOWED_CALLS
    kind = changed.get("kind") if changed else None
    lines = ["Dry run, adapter powerbi_admin_api (real tenant, read only)"
             + (", changed-only" if changed else "") + ": nothing will be called.",
             key_status(project)]
    if changed and changed.get("base"):
        lines.append(f"Base: {changed['base']}, if it is of the same tenant (checked after sign-in)")
    if kind == "wait":
        lines.append(f"No call would be made: {changed.get('reason')}")
        lines.append("No other call can be made (ALLOWED_CALLS in scripts/powerbi_admin_api.py).")
        return lines
    if kind == "full":
        lines.append(f"It would run a full scan: {changed.get('reason')}")
    listing = (f"excludePersonalWorkspaces={flag[bool(filters['exclude_personal_workspaces'])]}, "
               f"excludeInActiveWorkspaces={flag[bool(filters['exclude_inactive_workspaces'])]}")
    lines += [
        "Would call, in order:",
        f"  {calls['token'].method:<4} {calls['token'].host}/<tenant>/oauth2/v2.0/token       sign in (client "
        "credentials); again before the token expires" + ("; its Date header gives Microsoft's time" if changed else ""),
        f"  {calls['modified'].method:<4} {calls['modified'].host}{calls['modified'].path}      {listing}"
        + (" (today's list)" if kind == "changed" else ""),
    ]
    if kind == "changed":
        lines.append(f"  {calls['modified'].method:<4} {calls['modified'].host}{calls['modified'].path}      the same, "
                     f"plus modifiedSince={format_since(changed['since'])} (what changed; worked out from Microsoft's "
                     "time at sign-in, so it may move)")
    lines += [
        f"  {calls['getInfo'].method:<4} {calls['getInfo'].host}{calls['getInfo'].path}       "
        + ("only for workspaces changed, new or stale: " if kind == "changed" else "")
        + f"once per {BATCH_SIZE} workspaces, up to {in_flight} at a time; {on}",
        f"  {calls['scanStatus'].method:<4} {calls['scanStatus'].host}{ADMIN}/scanStatus/<id> every {poll_seconds} "
        f"seconds until Succeeded, at most {batch_minutes} minutes per batch",
        f"  {calls['scanResult'].method:<4} {calls['scanResult'].host}{ADMIN}/scanResult/<id> once per batch, right "
        "after Succeeded",
        "Budget per hour: " + ", ".join(f"{k} {BUDGET[k]:,}" for k in HOURLY_CAPS) + " (Microsoft's limits less 10%).",
        "No other call can be made (ALLOWED_CALLS in scripts/powerbi_admin_api.py). Run again with --live to scan.",
    ]
    return lines


def tenant_dry_run_lines(project, parts: Mapping[str, bool], *, max_pages: int, max_app_user_calls: int,
                         page_size: int = 1000) -> list[str]:
    """Every call a real tenant capture (C4b) would make, in order, making none."""
    c = ALLOWED_CALLS
    lines = ["Dry run, tenant capture, adapter powerbi_admin_api (real tenant, read only): nothing will be called.",
             key_status(project), "Would call, in order:",
             f"  POST {c['token'].host}/<tenant>/oauth2/v2.0/token   sign in for Power BI (scope "
             "analysis.windows.net/powerbi/api); again before the token expires"]
    fabric = [p for p in ("tenant_settings", "connections", "gateways") if parts.get(p)]
    if fabric:
        lines.append(f"  POST {c['token'].host}/<tenant>/oauth2/v2.0/token   sign in for Fabric (scope "
                     f"{FABRIC_HOST}); again before the token expires")
    shared = {"connections": " (connections shared with the scanner only)",
              "gateways": " (gateways shared with the scanner only)"}
    for part in fabric:
        call = c[TENANT_PART_CALLS[part]]
        lines.append(f"  GET  {call.host}{call.path:<28} then each continuationToken, at most {max_pages} pages"
                     + shared.get(part, ""))
    if parts.get("capacities"):
        lines.append(f"  GET  {POWERBI_HOST}{c['capacities'].path:<34} once")
    if parts.get("pipelines"):
        lines.append(f"  GET  {POWERBI_HOST}{c['pipelines'].path:<34} $expand=users,stages, $top={page_size}, $skip in "
                     f"steps of {page_size}, at most {max_pages} pages")
    if parts.get("apps"):
        lines.append(f"  GET  {POWERBI_HOST}{c['apps'].path:<34} $top={page_size}, $skip the same")
        if parts.get("app_users"):
            lines.append(f"  GET  {POWERBI_HOST}{PBI_ADMIN}/apps/<id>/users{'':<12} once per app, at most "
                         f"{max_app_user_calls}")
    lines += [f"Budget: tenantSettings {BUDGET['tenantSettings']} a minute, connections {BUDGET['connections']}, "
              f"gateways {BUDGET['gateways']} (Fabric {BUDGET[FABRIC_PLATFORM]} together); capacities, pipelines, apps, "
              f"appUsers {BUDGET['capacities']} an hour each (Microsoft's limits less 10%).",
              "No other call can be made (ALLOWED_CALLS in scripts/powerbi_admin_api.py). Run again with --live to "
              "capture."]
    return lines


def activity_dry_run_lines(project, days: list[dt.date], *, max_calls: int) -> list[str]:
    """Every call a real activity capture (L1) would make, in order, making none. The days are by this computer's
    clock; a real run works them out from Microsoft's time at sign-in."""
    c = ALLOWED_CALLS
    first = ["  GET  " + build_url(ACTIVITY_CALL, query=activity_day_query(day)) for day in days]
    path = first[0].partition("?")[0]
    if len(first) > 4:
        first = first[:2] + [f"       ... one call for each day in between ({len(first) - 3} more)"] + first[-1:]
    return ["Dry run, activity capture, adapter powerbi_admin_api (real tenant, read only): nothing will be called.",
            key_status(project), "Would call, in order:",
            f"  POST {c['token'].host}/<tenant>/oauth2/v2.0/token   sign in for Power BI (scope "
            "analysis.windows.net/powerbi/api); its Date header gives Microsoft's time"] + first + [
            f"{path}?continuationToken='<exactly the token the previous page returned>'",
            f"       only when a page returns a token; at most {max_calls} calls in all (activity_capture.max_calls), "
            "retries aside",
            f"{len(days)} UTC day{'' if len(days) == 1 else 's'}, today included, by this computer's clock; a real run "
            "uses Microsoft's time.",
            f"Budget: {ACTIVITY_CALL} {BUDGET[ACTIVITY_CALL]} an hour (Microsoft's limit of "
            f"{ACTIVITY_CAPS[ACTIVITY_CALL]} less 10%).",
            "Kept: counts by day, item and activity name. Never kept: people, addresses, browsers, names of items.",
            "No other call can be made (ALLOWED_CALLS in scripts/powerbi_admin_api.py). Run again with --live to "
            "capture."]


def prior_calls_from(saved_scans: Iterable[dict], now: dt.datetime, clock_now: float) -> dict[str, list[float]]:
    """Clock times (before clock_now) of calls that real scans, tenant captures (C4b) and activity captures (L1) saved in
    the last hour made, for the budget."""
    prior: dict[str, list[float]] = {}
    for saved in saved_scans:
        if saved.get("adapter") != AdminApiScanner.name:
            continue
        for name, stamps in ((saved.get("calls") or {}).get("at") or {}).items():
            if name not in BUDGET or not isinstance(stamps, list):
                continue
            for stamp in stamps:
                try:
                    moment = dt.datetime.strptime(str(stamp), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.timezone.utc)
                except ValueError:
                    continue
                ago = (now - moment).total_seconds()
                if 0 <= ago < WINDOW:
                    for key in CallBudget.counters(name):           # a Fabric call also counts against Fabric's quota
                        prior.setdefault(key, []).append(clock_now - ago)
    return prior
