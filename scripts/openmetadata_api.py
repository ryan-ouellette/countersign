"""The OpenMetadata read-only client (Connectors C8b, R-050; docs/plans/catalog_openmetadata.md): the owner's local
OpenMetadata only.

The third module besides load_fec.py and powerbi_admin_api.py that may reach the network, and only this: http to
localhost or 127.0.0.1, port 8585, GET only, the eight calls in ALLOWED_CALLS. Every request goes through one function,
_send(), which checks it against ALLOWED_CALLS before anything is sent. There is no write call, no redirect is
followed, no proxy is used (an HTTP_PROXY in the environment can't carry the token anywhere), every call has a timeout
and every answer a size cap. A list call may carry `after` only exactly as the previous page of the same call gave it.

    connect(project, block, ...)  the client, or a stop before any call. The order is fixed: offline mode and CI
                                  refuse before .env is read; then the allow-list self-check; then the base URL; then
                                  OPENMETADATA_JWT from .env (missing, not a JWT or expired: stop; under 7 days left:
                                  a warning); then calls
    OpenMetadataClient.get()      one allowed GET and its JSON answer; retries a 5xx or a timeout after 2 and 5
                                  seconds, waits for a 429's Retry-After (at most 60 seconds, three tries); a 401
                                  stops the read; connection refused stops it at once (no retry); a 403, 404 or other
                                  failure is that call's part missing, with why
    token_status(project)         for the dry run: whether the token is set and when it expires, never the token
    scrub(text, secrets)          the last guard on every message: the token or anything token-shaped becomes [hidden]

The token is read from .env only (never the process environment), lives in memory in a _Token whose repr is
_Token(hidden), goes only in the Authorization header that _send builds, and is never printed, logged or saved. Its
middle part is decoded in memory only to read its expiry time (exp); nothing else from it is kept. From an error answer
only the status is kept, never its message. Standard library only.

Setup: docs/setup/openmetadata-local.md. Runs only by hand: python scripts/scan_catalog.py --read --live.
"""

from __future__ import annotations

import base64
import binascii
import datetime as dt
import json
import re
import socket
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Protocol

from countersign_core import runtime
from countersign_core.catalog_openmetadata import (API, METRIC_FIELDS, MODEL_FIELDS, SETUP_DOC, TERM_FIELDS,
                                                   PartFailed, ReadStopped, ResponsesSeen, load_vocabulary)
from countersign_core.scan_shape import VocabularyError
from countersign_core.scan_store import TOKEN_SHAPED
from countersign_core.service_scan import Clock
from countersign_core.settings import (OPENMETADATA_HOSTS, OPENMETADATA_PORT, OPENMETADATA_SCHEME,
                                       openmetadata_url_problem)

ALLOWED_HOSTS = ("localhost", "127.0.0.1")
ALLOWED_PORT = 8585
SCHEME = "http"                    # only for these two hosts; there is no https branch to misuse
ENV_KEY = "OPENMETADATA_JWT"
CONTINUATION = "continuation"      # a parameter kind: exactly the paging.after the previous page of this call gave
CONTINUATION_TEXT = re.compile(r"[A-Za-z0-9\-._~%+/=]{1,2048}\Z")
TIMEOUT_SECONDS = 30
MAX_BODY_BYTES = 32 * 1024 * 1024
SERVER_RETRIES = (2, 5)            # seconds before each retry after a 5xx or a timeout
THROTTLE_TRIES = 3
RETRY_AFTER_CAP = 60
EXPIRY_WARNING = dt.timedelta(days=7)
JWT_PART = re.compile(r"[A-Za-z0-9_\-]+={0,2}")


@dataclass(frozen=True)
class Call:
    path: str
    params: tuple[tuple[str, str], ...] = ()    # query keys and what their value may be: "int:LOW-HIGH",
                                                # "exactly:TEXT" or "continuation"
    method: str = "GET"


_LIST = (("limit", "int:1-1000"), ("include", "exactly:non-deleted"), ("after", CONTINUATION))
ALLOWED_CALLS: dict[str, Call] = {   # every one GET, no body
    "version": Call(API + "/system/version"),
    "whoami": Call(API + "/users/loggedInUser"),
    "permissions": Call(API + "/permissions", (("limit", "int:1-1000"),)),
    "metricType": Call(API + "/metadata/types/name/metric", (("fields", "exactly:customProperties"),)),
    "modelType": Call(API + "/metadata/types/name/dashboardDataModel", (("fields", "exactly:customProperties"),)),
    "metrics": Call(API + "/metrics", (("fields", "exactly:" + METRIC_FIELDS),) + _LIST),
    "terms": Call(API + "/glossaryTerms", (("fields", "exactly:" + TERM_FIELDS),) + _LIST),
    "models": Call(API + "/dashboard/datamodels", (("fields", "exactly:" + MODEL_FIELDS),) + _LIST),
}
PAGED = ("metrics", "terms", "models")


class NotAllowedCall(Exception):
    """A request outside ALLOWED_CALLS. Nothing was sent."""


class Offline(ReadStopped):
    """Offline mode or CI: Countersign won't reach OpenMetadata, and .env wasn't read."""


class TokenProblem(ReadStopped):
    """OPENMETADATA_JWT is missing, not a JWT, expired, or refused (401). Never holds the token."""


class NotAnswering(ReadStopped):
    """OpenMetadata refused the connection: it isn't running, or not at this address."""


# ---------------------------------------------------------------- the transport (the one place bytes leave)

@dataclass
class Request:
    method: str
    url: str
    headers: dict
    timeout: float

    def __repr__(self) -> str:                       # never shows the headers (the token)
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
    """The call timed out or the connection broke. Retried, then that call's part is missing."""


class ConnectionRefused(TransportTimeout):
    """Nothing listens at the address. Not retried: the read stops."""


class Transport(Protocol):
    def send(self, request: Request) -> Response: ...


class _NoRedirects(urllib.request.HTTPRedirectHandler):
    """Every redirect is refused: a 3xx comes back as a failed call, never a request to another place."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D401
        return None


class UrllibTransport:
    """http to this machine only, no redirects, no proxies from the environment, a timeout on every call."""

    def __init__(self) -> None:
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirects())

    def send(self, request: Request) -> Response:
        if runtime.offline():                        # a second guard: connect() already refused
            raise Offline(f"Offline mode is on ({runtime.offline_reason()}): Countersign won't reach OpenMetadata.")
        parts = urllib.parse.urlsplit(request.url)
        if parts.scheme != SCHEME or parts.hostname not in ALLOWED_HOSTS or parts.port != ALLOWED_PORT \
                or request.method != "GET":
            raise NotAllowedCall("only GET over http to localhost or 127.0.0.1 port 8585 is allowed. Nothing was sent.")
        req = urllib.request.Request(request.url, method="GET", headers=request.headers)
        try:
            with self._opener.open(req, timeout=request.timeout) as answer:
                body = answer.read(MAX_BODY_BYTES + 1)
                if len(body) > MAX_BODY_BYTES:
                    raise TransportTimeout(f"the answer was larger than {MAX_BODY_BYTES // (1024 * 1024)} MB")
                return Response(answer.status, dict(answer.headers.items()), body)
        except urllib.error.HTTPError as e:
            return Response(e.code, dict(e.headers.items()) if e.headers else {}, e.read(64 * 1024) if e.fp else b"")
        except urllib.error.URLError as e:
            if isinstance(e.reason, ConnectionRefusedError):
                raise ConnectionRefused("connection refused") from None
            raise TransportTimeout(f"no answer ({e.reason.__class__.__name__})") from None
        except ConnectionRefusedError:
            raise ConnectionRefused("connection refused") from None
        except (socket.timeout, TimeoutError, ConnectionError) as e:
            raise TransportTimeout(f"no answer ({e.__class__.__name__})") from None


# ---------------------------------------------------------------- requests, checked before sending

def param_problem(kind: str, value: str, continuation: str | None) -> str | None:
    """Why a query value may not be sent, or None. Never repeats the value."""
    if kind == CONTINUATION:
        if continuation is None:
            return "can only be the after the previous page gave, and there was none"
        if not CONTINUATION_TEXT.match(value):
            return "isn't a paging value Countersign accepts (at most 2048 URL-safe characters)"
        if value != continuation:
            return "isn't the one the previous page gave"
        return None
    if kind.startswith("exactly:"):
        return None if value == kind[len("exactly:"):] else f"must be exactly {kind[len('exactly:'):]}"
    if kind.startswith("int:"):
        low, high = (int(x) for x in kind[len("int:"):].split("-"))
        if not (value.isdigit() and low <= int(value) <= high):
            return f"must be a whole number from {low} to {high}"
        return None
    return "has no allowed form"


def build_url(base_url: str, name: str, query: Mapping[str, str] | None = None) -> str:
    call = ALLOWED_CALLS.get(name)
    if call is None:
        raise NotAllowedCall(f"{name!r} is not in ALLOWED_CALLS. Nothing was sent.")
    url = base_url.rstrip("/") + call.path
    return url + ("?" + urllib.parse.urlencode(dict(query), safe=",") if query else "")


def check_request(name: str, method: str, url: str, continuation: str | None = None) -> None:
    """Raise NotAllowedCall unless this exact request is one ALLOWED_CALLS allows. Messages name the method, host
    and path only, never a query value or header. `continuation` is the paging.after the previous page of this call
    gave in this read."""
    call = ALLOWED_CALLS.get(name)
    parts = urllib.parse.urlsplit(url)
    try:
        port = parts.port
    except ValueError:
        port = None
    where = f"{method} {parts.hostname or '?'}{f':{port}' if port else ''}{parts.path}"
    if call is None:
        raise NotAllowedCall(f"{where} ({name!r}) is not in ALLOWED_CALLS. Nothing was sent.")
    if method != "GET" or call.method != "GET":
        raise NotAllowedCall(f"{where}: only GET is allowed. Nothing was sent.")
    if parts.scheme != SCHEME:
        raise NotAllowedCall(f"{where}: only http to localhost or 127.0.0.1 is allowed. Nothing was sent.")
    if parts.hostname not in ALLOWED_HOSTS or parts.username or parts.password:
        raise NotAllowedCall(f"{where}: host not allowed; allowed: {', '.join(ALLOWED_HOSTS)}. Nothing was sent.")
    if port != ALLOWED_PORT:
        raise NotAllowedCall(f"{where}: only port {ALLOWED_PORT} is allowed. Nothing was sent.")
    if parts.path != call.path or parts.fragment:
        raise NotAllowedCall(f"{where} is not in ALLOWED_CALLS. Nothing was sent.")
    pairs = urllib.parse.parse_qsl(parts.query, keep_blank_values=True)
    params = dict(call.params)
    for key, value in pairs:
        if key not in params:
            raise NotAllowedCall(f"{where}: query option {key!r} is not allowed for {name}. Nothing was sent.")
        problem = param_problem(params[key], value, continuation)
        if problem:
            raise NotAllowedCall(f"{where}: {key} {problem}. Nothing was sent.")
    if len({k for k, _ in pairs}) != len(pairs):
        raise NotAllowedCall(f"{where}: a query option is repeated. Nothing was sent.")


def self_check() -> None:
    """The allow-list itself, before .env is read: the eight reviewed calls, every one GET, the two hosts and the one
    port the settings allow, and `after` on the three lists only."""
    if set(ALLOWED_CALLS) != {"version", "whoami", "permissions", "metricType", "modelType", *PAGED} \
            or any(c.method != "GET" for c in ALLOWED_CALLS.values()):
        raise ReadStopped("the OpenMetadata call allow-list is not the one this version was reviewed with")
    if ALLOWED_HOSTS != OPENMETADATA_HOSTS or ALLOWED_PORT != OPENMETADATA_PORT or SCHEME != OPENMETADATA_SCHEME:
        raise ReadStopped("the OpenMetadata client's hosts, port or scheme differ from the settings' allow-list")
    paged = {name for name, c in ALLOWED_CALLS.items() if CONTINUATION in dict(c.params).values()}
    if paged != set(PAGED) or any(not c.path.startswith(API + "/") for c in ALLOWED_CALLS.values()):
        raise ReadStopped("only the three list calls may page; the allow-list says otherwise")


# ---------------------------------------------------------------- the token and messages

def read_env_file(path: Path, keys: tuple[str, ...] = (ENV_KEY,)) -> dict[str, str]:
    """OPENMETADATA_JWT from .env (or the keys the write client asks for), and nothing else from it. Never the process
    environment, so a CI runner or a shell variable can't supply a token. Never prints anything."""
    found: dict[str, str] = {}
    if not path.is_file():
        return found
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip().removeprefix("export ").strip()
        if key in keys:
            value = value.strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
                value = value[1:-1]
            found[key] = value
    return found


def jwt_expiry(token: str) -> tuple[dt.datetime | None, str | None]:
    """(when the token expires, or None when it carries no exp; a problem, or None). Decodes the middle part in memory
    only; keeps nothing else from it. Never repeats the token."""
    pieces = token.split(".")
    if len(pieces) != 3 or not all(JWT_PART.fullmatch(p) for p in pieces[:2]) or not pieces[2] \
            or not JWT_PART.fullmatch(pieces[2]):
        return None, "isn't a JWT (three parts separated by dots): copy the bot's whole token"
    middle = pieces[1] + "=" * (-len(pieces[1]) % 4)
    try:
        claims = json.loads(base64.urlsafe_b64decode(middle.encode("ascii")).decode("utf-8"))
    except (binascii.Error, ValueError, UnicodeDecodeError):
        return None, "isn't a JWT (its middle part can't be read): copy the bot's whole token"
    exp = claims.get("exp") if isinstance(claims, dict) else None
    if exp is None:
        return None, None
    if isinstance(exp, bool) or not isinstance(exp, (int, float)):
        return None, "has an expiry time that isn't a number"
    try:
        return dt.datetime.fromtimestamp(exp, dt.timezone.utc), None
    except (OverflowError, OSError, ValueError):
        return None, "has an expiry time that can't be read"


def scrub(text: str, secrets: Iterable[str] = ()) -> str:
    """The token, and anything shaped like a bearer token, becomes [hidden]."""
    for secret in secrets:
        if secret and len(secret) >= 8:
            text = text.replace(secret, "[hidden]")
    return TOKEN_SHAPED.sub("[hidden]", text)


def _retry_after(response: Response) -> int | None:
    value = response.header("Retry-After")
    try:
        return max(0, min(int(str(value).strip()), RETRY_AFTER_CAP)) if value is not None else None
    except ValueError:
        return None


class _Token:
    __slots__ = ("_value",)

    def __init__(self, value: str):
        self._value = value

    def __repr__(self) -> str:
        return "_Token(hidden)"


# ---------------------------------------------------------------- the client

class OpenMetadataClient:
    """A catalog_openmetadata.Fetcher. Build it with connect(), never directly in production code; tests pass a fake
    transport."""

    name = "openmetadata"

    def __init__(self, base_url: str, token: str, transport: Transport, *, max_calls: int, clock: Clock | None = None,
                 token_expires: dt.datetime | None = None, vocabulary=None, notify: Callable[[str], None] | None = None):
        self.base_url = base_url.rstrip("/")
        self._token = _Token(token)
        self._transport = transport
        self.max_calls = max_calls
        self.clock = clock or Clock()
        self.token_expires = token_expires
        self.counts: dict[str, int] = {}
        self._continuation: dict[str, str] = {}
        self._responses = ResponsesSeen(vocabulary or load_vocabulary())
        self._notify = notify

    def __repr__(self) -> str:
        return f"OpenMetadataClient({self.base_url})"

    def secrets(self) -> tuple[str, ...]:
        return (self._token._value,)

    def responses_seen(self) -> dict:
        return self._responses.record()

    def _say(self, line: str) -> None:
        if self._notify:
            self._notify(scrub(line, self.secrets()))

    def _send(self, name: str, query: Mapping[str, str] | None = None) -> Response:
        """The one sending function: every URL from ALLOWED_CALLS, checked, then the one Authorization header."""
        if sum(self.counts.values()) >= self.max_calls:
            raise PartFailed(f"the call budget (catalog.openmetadata.max_calls {self.max_calls}) is used up")
        url = build_url(self.base_url, name, query)
        check_request(name, "GET", url, continuation=self._continuation.get(name))
        headers = {"Accept": "application/json", "User-Agent": "countersign-catalog-reader",
                   "Authorization": "Bearer " + self._token._value}
        self.counts[name] = self.counts.get(name, 0) + 1
        response = self._transport.send(Request("GET", url, headers, TIMEOUT_SECONDS))
        self._responses.add(name, response.status, response.headers, response.body)   # shapes only, never values
        return response

    def get(self, name: str, query: Mapping[str, str] | None = None) -> Any:
        """One allowed GET and its JSON answer, with retries. Raises PartFailed (that call's part is missing or short)
        or ReadStopped (connection refused, a 401: nothing more is read)."""
        server_tries = throttle_tries = 0
        while True:
            try:
                response = self._send(name, query)
            except ConnectionRefused:
                raise NotAnswering(f"OpenMetadata isn't answering at {self.base_url} (connection refused). Is it "
                                   "running? docker compose ps (in your OpenMetadata folder); start it with docker "
                                   "compose up --detach. Nothing was read.") from None
            except TransportTimeout as e:
                if server_tries < len(SERVER_RETRIES):
                    self.clock.sleep(SERVER_RETRIES[server_tries])
                    server_tries += 1
                    continue
                raise PartFailed(f"no answer after {server_tries + 1} tries ({scrub(str(e), self.secrets())})") from None
            status = response.status
            if status == 429:
                throttle_tries += 1
                if throttle_tries >= THROTTLE_TRIES:
                    raise PartFailed(f"rate limited (429) {throttle_tries} times")
                wait = _retry_after(response)
                self._say(f"OpenMetadata asked Countersign to slow down (429); waiting {wait or 5} seconds.")
                self.clock.sleep(wait if wait is not None else 5)
                continue
            if status >= 500:
                if server_tries < len(SERVER_RETRIES):
                    self.clock.sleep(SERVER_RETRIES[server_tries])
                    server_tries += 1
                    continue
                raise PartFailed(f"OpenMetadata answered {status} after {server_tries + 1} tries", status)
            if status == 401:
                raise TokenProblem(f"OpenMetadata refused the token (401). Copy the bot's token again ({SETUP_DOC}, "
                                   "step 7): the whole token, not the bot's name. Nothing else was read.")
            if status == 403:
                raise PartFailed("permission denied (403): the bot's role doesn't allow viewing this "
                                 f"({SETUP_DOC}, step 5)", status)
            if 300 <= status < 400:
                raise PartFailed(f"OpenMetadata answered {status}, a redirect, which Countersign never follows", status)
            if status != 200:
                raise PartFailed(f"OpenMetadata answered {status}", status)
            try:
                data = json.loads(response.body.decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                raise PartFailed("the answer isn't JSON", status) from None
            if name in PAGED:
                after = (data.get("paging") or {}).get("after") if isinstance(data, dict) else None
                if isinstance(after, str) and after:
                    self._continuation[name] = after
                else:
                    self._continuation.pop(name, None)
            return data


# ---------------------------------------------------------------- building the client

def _offline_message() -> str:
    return (f"Offline mode is on ({runtime.offline_reason()}): Countersign won't reach OpenMetadata, and .env was "
            "not read.")


def connect(project, block: Mapping[str, Any], *, transport: Transport | None = None,
            env: Mapping[str, str] | None = None, clock: Clock | None = None,
            now: dt.datetime | None = None, notify: Callable[[str], None] | None = None) -> OpenMetadataClient:
    """The real client, or a stop before any call. Order: offline mode (CI always) refuses before .env is read; then
    the allow-list self-check; then the base URL; then the token. Tests pass a fake transport and a fake env; with the
    real transport, offline mode always refuses."""
    if transport is None and runtime.offline():
        raise Offline(_offline_message())
    self_check()
    om = block["openmetadata"]
    problem = openmetadata_url_problem(om["base_url"])
    if problem:
        raise ReadStopped(f"catalog.openmetadata.base_url {problem}. Nothing was read.")
    try:
        vocabulary = load_vocabulary(project.root)
    except VocabularyError as e:
        raise ReadStopped(f"Catalog read stopped before any call: {e}.") from None
    values = dict(env) if env is not None else read_env_file(project.root / ".env")
    token = str(values.get(ENV_KEY, "")).strip()
    if not token:
        raise TokenProblem(f"{ENV_KEY} is missing or empty in .env. Add the bot's token ({SETUP_DOC}, step 7). "
                           "Nothing was read.")
    expires, problem = jwt_expiry(token)
    if problem:
        raise TokenProblem(f"{ENV_KEY} in .env {problem} ({SETUP_DOC}, step 7). Nothing was sent.")
    now = now or dt.datetime.now(dt.timezone.utc)
    if expires is not None and expires <= now:
        raise TokenProblem(f"The bot's token expired on {expires.date().isoformat()}. Make a new one ({SETUP_DOC}, "
                           f"step 6) and put it in .env. Nothing was sent.")
    if expires is not None and expires - now < EXPIRY_WARNING and notify:
        notify(f"Warning: the bot's token expires on {expires.date().isoformat()}, in {(expires - now).days} days. "
               f"Make a new one soon ({SETUP_DOC}, step 6).")
    return OpenMetadataClient(om["base_url"], token, transport or UrllibTransport(), max_calls=int(om["max_calls"]),
                              clock=clock, token_expires=expires, vocabulary=vocabulary, notify=notify)


def token_status(project, env: Mapping[str, str] | None = None, now: dt.datetime | None = None) -> str:
    """For the dry run: whether the token is set and when it expires, never the token. In offline mode .env isn't
    opened at all."""
    if env is None and runtime.offline():
        return f".env not read: offline mode is on ({runtime.offline_reason()})"
    values = dict(env) if env is not None else read_env_file(project.root / ".env")
    token = str(values.get(ENV_KEY, "")).strip()
    if not token:
        return f".env: {ENV_KEY} MISSING"
    expires, problem = jwt_expiry(token)
    if problem:
        return f".env: {ENV_KEY} set, but it {problem}"
    if expires is None:
        return f".env: {ENV_KEY} set (a JWT with no expiry time: make one that expires in 30 days)"
    days = (expires - (now or dt.datetime.now(dt.timezone.utc))).days
    if days < 0 or expires <= (now or dt.datetime.now(dt.timezone.utc)):
        return f".env: {ENV_KEY} set (a JWT; EXPIRED on {expires.date().isoformat()})"
    return f".env: {ENV_KEY} set (a JWT; expires {expires.date().isoformat()}, in {days} days)"
