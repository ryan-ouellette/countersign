"""Where the sign-off ledger is kept: one interface, LedgerStore, and its one implementation today.

Every read and append of the ledger goes through a store. The rules (the chain, entry formats, statuses)
live in ledger.py as plain functions every store shares, so a Postgres store with an outside anchor (N-004)
can plug in later without changing signing, verify, the review app or the Status screen.

A store can read and append. It has no way to update, delete, rewrite, truncate or replace a line, not even
a private one (a safety check enforces this). Only people's decisions go in the ledger; rule results, scans
and findings never do (decision N11).

    store = ledger_store(project)     # picked by adapters.ledger_store in governance/organization.yml;
                                      # a missing or unknown value stops with the reason, never falls back
    store.location()                  # "governance/signoffs.jsonl", for messages and report.json
    store.read_lines()                # every stored line, oldest first, raw text kept (the chain hashes it)
    store.head()                      # hash of the newest line, or GENESIS: what an outside anchor records
    store.append(raws, expected_head) # finished lines from ledger.append; refuses unless the head is still
                                      # expected_head, and re-checks the chain and entry rules first

jsonl (governance/signoffs.jsonl, committed to git) is the only store. Git history is its anchor:
append_only_problems() checks that every committed version, and the working file, only added lines.
"""

from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

from . import ledger
from .ledger import Line
from .project import Project
from .settings import load_setting

LEDGER_FILE = "governance/signoffs.jsonl"


class LedgerStoreError(ledger.LedgerError):
    """No usable ledger store: adapters.ledger_store names one that isn't built."""


class LedgerStore(Protocol):
    name: str

    def location(self) -> str: ...

    def read_lines(self) -> list[Line]: ...

    def head(self) -> str: ...

    def append(self, raws: list[str], expected_head: str) -> None: ...


class JsonlLedgerStore:
    """governance/signoffs.jsonl: one JSON object per line, LF line endings (see .gitattributes)."""

    name = "jsonl"

    def __init__(self, path: Path, label: str | None = None):
        self.path = Path(path)
        self._label = label or self.path.as_posix()

    def location(self) -> str:
        return self._label

    def read_lines(self) -> list[Line]:
        if not self.path.exists():
            return []
        with open(self.path, "rb") as f:
            text = f.read().decode("utf-8")
        lines = []
        for number, raw in enumerate(text.split("\n"), start=1):
            raw = raw.rstrip("\r")       # git may check the file out with Windows line endings
            if raw.strip():
                lines.append(ledger.parse_line(number, raw))
        return lines

    def head(self) -> str:
        return ledger.head_of(self.read_lines())

    def append(self, raws: list[str], expected_head: str) -> None:
        """Add finished lines at the end of the file. Refuses, writing nothing, unless the head is still
        expected_head, every new line is one JSON object on one line, and the whole ledger with the new lines
        passes the chain and entry rules. Opens the file only in append mode and writes raw bytes, so the
        existing bytes are never rewritten and Windows never turns LF into CRLF."""
        if not raws:
            return
        for i, raw in enumerate(raws, start=1):
            if not isinstance(raw, str) or "\n" in raw or "\r" in raw:
                raise ledger.LedgerError(f"New line {i} is not a single line of text. Nothing was written.")
        lines = self.read_lines()
        if ledger.head_of(lines) != expected_head:
            raise ledger.LedgerConflict("The ledger changed since this was planned (another entry was written). "
                                        "Plan again. Nothing was written.")
        last = lines[-1].number if lines else 0
        new = [ledger.parse_line(last + i, raw) for i, raw in enumerate(raws, start=1)]
        bad = [f"line {line.number}: {line.error}" for line in new if line.entry is None]
        problems = bad or (ledger.new_entry_problems([line.entry for line in new])
                           + ledger.lines_problems(lines + new))
        if problems:
            raise ledger.LedgerError("Not appended, nothing was written: " + "; ".join(problems))
        self.path.parent.mkdir(parents=True, exist_ok=True)
        start = b"\n" if self._needs_line_break() else b""
        with open(self.path, "ab") as f:
            f.write(start + b"".join(raw.encode("utf-8") + b"\n" for raw in raws))
            f.flush()
            os.fsync(f.fileno())

    def _needs_line_break(self) -> bool:
        """True when the file has text but no final line break, so the first new line starts on its own."""
        if not self.path.exists() or self.path.stat().st_size == 0:
            return False
        with open(self.path, "rb") as f:
            f.seek(-1, os.SEEK_END)
            return f.read(1) != b"\n"


STORES = {"jsonl": lambda project: JsonlLedgerStore(project.root / LEDGER_FILE, LEDGER_FILE)}


def ledger_store(project: Project | None = None) -> LedgerStore:
    """The ledger store organization.yml names (adapters.ledger_store). Reads only that one setting, so
    sign.py status and verify still work when another setting is broken; a missing file, missing key or
    unknown value raises SettingsError or LedgerStoreError, and nothing falls back to jsonl."""
    project = project or Project()
    name = load_setting(project, "adapters.ledger_store")
    if name not in STORES:
        raise LedgerStoreError(f"adapters.ledger_store is {name!r}, and no ledger store of that name is built "
                               f"(built: {', '.join(STORES)})")
    return STORES[name](project)


# ---------------------------------------------------------------- jsonl anchor: append-only across git history

@dataclass
class AppendOnlyResult:
    commits: int = 0                  # commits looked at
    changes: int = 0                  # commits that changed the ledger
    working_file: str = ""            # what the working-file check found, when it ran
    problems: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems


def _git(project: Project, *args: str, stdin: bytes | None = None) -> subprocess.CompletedProcess:
    """git with every GIT_* variable removed, so no environment setting changes what it reads. Bytes out."""
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
    return subprocess.run(["git", *args], cwd=project.root, capture_output=True, input=stdin, env=env, timeout=60)


def _is_append(old: bytes, new: bytes) -> bool:
    return (not old or old.endswith(b"\n")) and new.startswith(old)


def append_only_problems(project: Project, revs: list[str] | None = None) -> AppendOnlyResult:
    """Read only. For every commit reachable from HEAD (or from each rev) whose ledger differs from a parent's,
    the parent's ledger must be an exact byte-for-byte start of the commit's. Without revs, HEAD's ledger must
    also be an exact start of the working file, so an uncommitted edit to the newest line is caught."""
    result = AppendOnlyResult()
    shallow = _git(project, "rev-parse", "--is-shallow-repository")
    if shallow.returncode != 0:
        result.problems.append("not a git repository, so the ledger's history can't be checked")
        return result
    if shallow.stdout.strip() == b"true":
        result.problems.append("history is incomplete (shallow clone); fetch the full history "
                               "(git fetch --unshallow, or fetch-depth: 0 in CI)")
        return result
    check_working = not revs
    has_head = _git(project, "rev-parse", "--verify", "--quiet", "HEAD^{commit}").returncode == 0
    revs = revs or (["HEAD"] if has_head else [])
    for rev in revs:
        if _git(project, "rev-parse", "--verify", "--quiet", f"{rev}^{{commit}}").returncode != 0:
            result.problems.append(f"{rev} is not a commit in this repository")
    if result.problems:
        return result

    pairs = []
    if revs:
        listing = _git(project, "rev-list", "--parents", *revs, "--")
        if listing.returncode != 0:
            result.problems.append("git rev-list failed, so the ledger's history can't be checked")
            return result
        for line in listing.stdout.decode("ascii").splitlines():
            sha, *parents = line.split()
            result.commits += 1
            pairs += [(sha, parent) for parent in parents] or [(sha, None)]   # a root commit: from nothing
    commits = sorted({c for pair in pairs for c in pair if c} | ({"HEAD"} if has_head else set()))
    query = "".join(f"{c}:{LEDGER_FILE}\n" for c in commits).encode("ascii")
    found = _git(project, "cat-file", "--batch-check", stdin=query)
    blob_of: dict[str, str | None] = {}
    for commit, line in zip(commits, found.stdout.decode("utf-8").splitlines()):
        parts = line.split()
        blob_of[commit] = parts[0] if len(parts) == 3 and parts[1] == "blob" else None
    contents: dict[str, bytes] = {}

    def content(blob: str) -> bytes:
        if blob not in contents:
            contents[blob] = _git(project, "cat-file", "blob", blob).stdout
        return contents[blob]

    changed = set()
    for sha, parent in pairs:
        old, new = (blob_of.get(parent) if parent else None), blob_of.get(sha)
        if old == new:
            continue
        changed.add(sha)
        if new is None:
            result.problems.append(f"commit {sha[:12]}: removed {LEDGER_FILE}")
        elif old is not None and not _is_append(content(old), content(new)):
            result.problems.append(f"commit {sha[:12]}: changed or removed a line already in {LEDGER_FILE} "
                                   f"(as of its parent {(parent or '')[:12]}); the ledger may only grow")
    result.changes = len(changed)

    if check_working:
        working = project.root / LEDGER_FILE
        committed = content(blob_of["HEAD"]) if has_head and blob_of.get("HEAD") else None
        if committed is None:
            result.working_file = "not committed yet"
        elif not working.exists():
            result.problems.append(f"the working copy of {LEDGER_FILE} is missing, but HEAD has one")
        else:
            with open(working, "rb") as f:
                now = f.read()
            if _is_append(committed, now):
                added = now[len(committed):].count(b"\n")
                result.working_file = ("matches HEAD" if not added
                                       else f"HEAD plus {added} new line(s), not committed yet")
            else:
                result.problems.append(f"the working copy of {LEDGER_FILE} changed or removed a line that is "
                                       f"committed in HEAD; the ledger may only grow")
    return result
