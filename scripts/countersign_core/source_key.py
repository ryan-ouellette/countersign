"""What a Power BI data source points at (Connectors step C4a: R-079, R-080; reused later by the lineage steps,
R-051 and R-064, to match Power BI sources to warehouse tables).

    source_of(instance, patterns) -> SourceRef     one datasourceInstances entry of a Service scan, normalized

A SourceRef carries a stable key ("type|server-or-host|database-or-path", lowercased, so two spellings of one source
match), whether the source sits in personal storage, whether a person is inside its address, and what a finding may
show: the type, the server or host and the database, never a path or anything past a URL's host (paths carry file and
site names). The key lives only in memory; nothing here writes a file, reaches the network or imports the AI side.

Personal storage: a person is inside the connection details (an identity pattern matches: OneDrive /personal/ paths,
user folders, addresses, the organization's own patterns), or the path is on a local drive (C:\\...). A person in the
address means the data lives in someone's own space.
"""

from __future__ import annotations

import fnmatch
import re
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

NO_ADDRESS = "(no address)"
MAX_SHOWN = 120                              # characters for each shown piece, as for names in findings
HIDDEN = {"server": "(server not shown: a person is inside it)", "host": "(host not shown: a person is inside it)",
          "database": "(database not shown: a person is inside it)"}
LOCAL_DRIVE = re.compile(r"^[A-Za-z]:[\\/]")
_PORT = re.compile(r"[,:]\d+$")
FIELDS = ("type", "server", "database", "host", "path")   # what an environment map's source entry may match


@dataclass(frozen=True)
class SourceRef:
    type: str                                # datasourceType, lowercased: "sql", "web", "file", ...
    server: str | None                       # connectionDetails.server, lowercased, "tcp:" and a port removed
    database: str | None                     # connectionDetails.database, lowercased
    host: str | None                         # a URL's host, or a UNC path's server, lowercased
    path: str | None                         # a URL's path (no query or fragment) or connectionDetails.path, "/" only
    key: str                                 # "type|server-or-host|database-or-path": stable, for matching
    personal: bool                           # points at personal storage
    restricted: bool                         # a person is inside the address: only `shown` may be printed
    shown: str                               # what a finding may print
    patterns_found: tuple[str, ...] = ()     # which identity patterns matched (names only, never the value)

    def value(self, field: str) -> str | None:
        return getattr(self, field)


def _text(value: Any) -> str | None:
    return value.strip() if isinstance(value, str) and value.strip() else None


def _one_line(text: str) -> str:
    line = re.sub(r"\s+", " ", text).strip()
    return line if len(line) <= MAX_SHOWN else line[:MAX_SHOWN - 3] + "..."


def _server(raw: str) -> str:
    s = raw.strip().lower()
    if s.startswith("tcp:"):
        s = s[4:]
    return _PORT.sub("", s)


def _path(raw: str) -> str:
    return raw.replace("\\", "/").lower()


def source_of(instance: dict, patterns) -> SourceRef:
    """One data source as rules see it. `patterns` is service_scan.IdentityPatterns (C1c)."""
    details = instance.get("connectionDetails") if isinstance(instance.get("connectionDetails"), dict) else {}
    kind_raw = _text(instance.get("datasourceType"))
    kind = (kind_raw or "unknown").lower()
    server_raw, database_raw = _text(details.get("server")), _text(details.get("database"))
    url_raw, path_raw = _text(details.get("url")), _text(details.get("path"))

    host_raw = path_value = None
    if url_raw:
        parts = urlsplit(url_raw)
        host_raw = parts.hostname or None
        path_value = parts.path or None
    elif path_raw:
        unc = re.match(r"^(?:\\\\|//)([^\\/]+)(.*)$", path_raw)
        if unc:
            host_raw, path_value = unc.group(1), unc.group(2) or None
        else:
            path_value = path_raw

    found: list[str] = []
    for value in details.values():
        if isinstance(value, str):
            found += [n for n in patterns.found_in(value) if n not in found]
    restricted = bool(found)
    personal = restricted or bool(path_raw and LOCAL_DRIVE.match(path_raw))

    server = _server(server_raw) if server_raw else None
    database = database_raw.lower() if database_raw else None
    host = host_raw.lower() if host_raw else None
    path = _path(path_value) if path_value else None
    address = server or host
    detail = database or path
    key = f"{kind}|{address}|{detail or ''}" if address or detail else f"{kind}|{NO_ADDRESS}"

    def piece(field: str, raw: str | None) -> str | None:
        if raw is None:
            return None
        return HIDDEN[field] if patterns.found_in(raw) else _one_line(raw)

    words = [_one_line(kind_raw) if kind_raw else "(unknown type)"]
    shown_address = piece("server", server_raw) if server_raw else piece("host", host_raw)
    if shown_address:
        words.append(shown_address)
    if database_raw:
        words += ["/", piece("database", database_raw)]
    flags = []
    if personal:
        flags.append("personal storage")
    if path and path != "/":
        flags.append("path not shown")
    if not address and not database_raw and not path:
        words.append(NO_ADDRESS)
    shown = " ".join(words) + (f" ({'; '.join(flags)})" if flags else "")
    return SourceRef(kind, server, database, host, path, key, personal, restricted, shown, tuple(found))


URL = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*://")


def source_of_connection(kind: Any, path: Any, patterns) -> SourceRef:
    """A named connection (Fabric's List Connections: connectionDetails.type and .path, Connectors C4b) read into the
    same SourceRef as a scan's data source, so the environment map, personal storage and what may be shown work the
    same way. Microsoft doesn't document the path's form; the forms read here: a URL; a UNC path or a local drive
    path; "server;database" (SQL and other database types); anything else as a server name. A form that can't be
    read gives a SourceRef with no address, whose environment then can't be told (not checked, never a guess)."""
    details: dict[str, str] = {}
    text = _text(path)
    if text:
        if URL.match(text):
            details["url"] = text
        elif LOCAL_DRIVE.match(text) or text.startswith(("\\\\", "//")):
            details["path"] = text
        elif ";" in text:
            server, _, database = text.partition(";")
            if server.strip():
                details["server"] = server.strip()
            if database.strip():
                details["database"] = database.strip()
        else:
            details["server"] = text
    return source_of({"datasourceType": _text(kind), "connectionDetails": details}, patterns)


def matches(ref: SourceRef, entry: dict) -> bool:
    """An environment map entry ({type, server, database, host, path}, any of them, * and ? wildcards, ignoring case)
    matches when every field it gives matches. A field the source doesn't have never matches."""
    for field in FIELDS:
        if field not in entry:
            continue
        have = ref.value(field)
        if have is None or not fnmatch.fnmatchcase(have, str(entry[field]).strip().lower()):
            return False
    return True
