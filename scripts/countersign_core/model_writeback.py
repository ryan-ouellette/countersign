"""Write signed descriptions into Power BI model files, and undo it (Connectors C7, R-048). Only a person's side loads this:
no AI, no network, and no AI-side script, MCP server or review app can reach it (safety checks).

    plan_write(project, model, ...)   what would be written: the items, the new files (in memory), what is left out and why
    plan_undo(project, backup_id)     the same for putting back what one write or undo replaced
    write_plan(plan, count)           checks everything again, backs up, writes file by file, logs
    backups(project)                  what can be undone

Only /// description lines change. A write takes only items whose signature stands under the current rubric and whose text
isn't in the file yet; a description someone else wrote there is never overwritten. The work is done on bytes, and before
anything is written the new version of every file is checked in memory (new_files): with the changed description lines left
out it is identical to the old one; the model reads back with exactly the wanted texts and nothing else changed; it is under
model_source.max_file_kb.

Files: backups/model/<model>/<backup ID>/ (git-ignored: exact copies and manifest.json) and governance/model_writes.jsonl
(committed; hashes, never a description). Model files are opened only by model_files.read_model_bytes and replaced only by
_replace_model_file, both limited to definition/**/*.tmdl here. The ledger is only read.
"""

from __future__ import annotations

import csv
import dataclasses
import datetime as dt
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from . import ledger, model_rules, pbi_items, runtime, tmdl
from .identity import Acting, Identity, acting
from .ledger_store import ledger_store
from .model_files import ModelFileRefused, checked_path, read_model_bytes
from .model_pieces import model_items
from .model_write_log import LEFT_OUT, REFUSED, UNDONE, WRITTEN, read_log
from .pbip_model import Model, read_model
from .project import DEFAULT_ROOT, Project
from .rubric import load_rubric, rubric_version
from .settings import load_setting

BOM = b"\xef\xbb\xbf"
LINE = re.compile(rb"[^\r\n]*(?:\r\n|\r|\n)|[^\r\n]+\Z")
BACKUP_ID = re.compile(r"\d{8}T\d{6}Z-[^/\\]+")
MANIFEST = "manifest.json"
DESKTOP = "pbidesktop.exe"
CLOSED, RUNNING, UNKNOWN = "closed", "running", "unknown"
KINDS = tuple(pbi_items.KINDS)
HIDDEN_ITEM = pbi_items.md.HIDDEN_ITEM
NOT_THE_SIGNED_TEXT = ("its description in the model isn't the signed text. Never overwritten: sign the new text with "
                       "--from-model, or clear it in Desktop and run this again")
# code -> how the summary counts it
LEFT_OUT_WORDS = {"unsigned": "not signed", "edited": "edited since signing", "changed": "changed in model", "revoked": "revoked",
                  "older_rubric": "signed under an older rubric", "fails_rules": "failing the rules", "not_checked": "not checked",
                  "taken_out": "taken out since it was written", "person": "with a person inside", "file": "in a refused file",
                  "gone": "not in the model any more", "not_ours": "not what that write put there"}


class WritebackError(Exception):
    """Nothing was written, and why."""


@dataclass(frozen=True)
class Reason:
    code: str                                   # what the write log records
    text: str                                   # what the person reads


@dataclass(frozen=True)
class LeftOut:
    item: str                                   # safe to show
    code: str
    text: str


@dataclass(frozen=True)
class Block:
    """The /// lines to put above an item. raw: exact bytes from a backup, used when the file still has the same indent and
    line endings."""
    text: str | None                            # None: no description
    raw: bytes | None = None


@dataclass(frozen=True)
class Edit:
    key: str
    line: int                                   # 1-based line of the item's declaration, in the file as it is
    old_lines: tuple[int, int] | None           # its /// block now
    old_text: str | None
    new_text: str | None


@dataclass
class FileChange:
    file: str
    before: bytes
    after: bytes
    edits: list[Edit]


@dataclass(frozen=True)
class Signed:
    fingerprint: str
    signer: str


@dataclass
class Filters:
    table: str | None = None
    kind: str | None = None
    items: tuple[str, ...] = ()
    limit: int | None = None

    def takes(self, target: Any) -> bool:
        return ((self.table is None or target.table.name.casefold() == self.table.casefold())
                and (self.kind is None or target.kind == self.kind)
                and (not self.items or target.key in self.items))


@dataclass
class Plan:
    project: Project
    event: str                                  # WRITTEN or UNDONE
    model: str                                  # the model key; safe to show and log
    level: str
    run_by: str | None = None                   # the signer ID, once the identity is confirmed
    problems: list[Reason] = field(default_factory=list)        # stop everything, the dry run included
    write_problems: list[Reason] = field(default_factory=list)  # stop a real write; a dry run only shows them
    files: list[FileChange] = field(default_factory=list)
    refused_files: list[tuple[str, Reason]] = field(default_factory=list)
    left_out: list[LeftOut] = field(default_factory=list)
    already: int = 0                            # signed, and the file holds the text
    over_limit: int = 0
    signed: dict[str, Signed] = field(default_factory=dict)
    ledger_head: str | None = None
    undoes: str | None = None
    folder: Path | None = None
    max_bytes: int = 0
    hides: Callable[[str], Any] = lambda text: ()               # the identity patterns: never print a match
    again: Callable[[], "Plan"] | None = None                   # makes the same plan from what is there now

    @property
    def stops(self) -> list[Reason]:
        return self.problems + self.write_problems

    @property
    def edits(self) -> list[Edit]:
        return [e for f in self.files for e in f.edits]

    @property
    def count(self) -> int:
        return len(self.edits)

    def shown(self, text: str, instead: str = "(file name not shown)") -> str:
        return instead if self.hides(text) else text


@dataclass
class Outcome:
    written: list[FileChange] = field(default_factory=list)
    refused_files: list[tuple[str, Reason]] = field(default_factory=list)
    backup_id: str | None = None
    notes: list[str] = field(default_factory=list)              # something to look at, although files were written

    @property
    def count(self) -> int:
        return sum(len(f.edits) for f in self.written)


# ---------------------------------------------------------------- bytes: the only place a file's new version is made

def _split(data: bytes) -> tuple[bytes, list[bytes]]:
    """(byte-order mark or nothing, the lines with their endings). Counts lines the way tmdl.parse does."""
    mark = BOM if data.startswith(BOM) else b""
    return mark, LINE.findall(data[len(mark):])


def _ending(line: bytes) -> bytes:
    return line[len(line.rstrip(b"\r\n")):]


def _indent(line: bytes) -> bytes:
    return line[:len(line) - len(line.lstrip(b"\t"))]


def _lines_for(block: Block, declaration: bytes, fallback: bytes) -> list[bytes]:
    """The /// lines for a description, indented like the declaration below them and with its line ending."""
    end, indent = _ending(declaration) or fallback, _indent(declaration)
    if block.raw is not None:
        raw = LINE.findall(block.raw)
        if all(_ending(x) == end and _indent(x) == indent for x in raw):
            return raw
    if not block.text:
        return []
    return [indent + b"///" + (b" " + x.encode("utf-8") if x else b"") + end for x in block.text.split("\n")]


def _edited(data: bytes, edits: list[tuple[Edit, Block]]) -> bytes:
    mark, lines = _split(data)
    fallback = next((_ending(x) for x in lines if _ending(x)), b"\n")
    for edit, block in sorted(edits, key=lambda e: -e[0].line):           # from the bottom, so line numbers stay true
        declaration = edit.line - 1
        start = edit.old_lines[0] - 1 if edit.old_lines else declaration
        lines[start:declaration] = _lines_for(block, lines[declaration], fallback)
    return mark + b"".join(lines)


def _without(data: bytes, blocks: list[tuple[int, int] | None]) -> bytes | None:
    """The file with some /// blocks left out. None when one of them isn't only /// lines."""
    mark, lines = _split(data)
    gone = {n for b in blocks if b for n in range(b[0] - 1, b[1])}
    if not all(lines[n].lstrip(b"\t").startswith(b"///") for n in gone):
        return None
    return mark + b"".join(x for n, x in enumerate(lines) if n not in gone)


def described(data: bytes, rel: str, model_key: str) -> dict[str, list[tmdl.Node]]:
    """Every table, column and measure declared in one file, by item key."""
    found: dict[str, list[tmdl.Node]] = {}
    for table in tmdl.parse(data.decode("utf-8-sig"), rel):
        if table.kind != "table" or not table.name:
            continue
        found.setdefault(f"pbi:{model_key}:table:{table.name}", []).append(table)
        for node in table.children:
            if node.kind in ("column", "measure") and node.name:
                found.setdefault(f"pbi:{model_key}:{node.kind}:{table.name}:{node.name}", []).append(node)
    return found


def _apart_from_texts(model: Model, changed: set[str]) -> dict:
    """Everything the reader knows about a model, without where things sit and without the changed descriptions."""
    def item(x: Any) -> dict:
        kept = {f.name: getattr(x, f.name) for f in dataclasses.fields(x)
                if f.name not in ("place", "fingerprint", "columns", "measures")}
        if x.key in changed:
            kept.pop("description")
        return kept

    whole = {f.name: getattr(model, f.name) for f in dataclasses.fields(model) if f.name not in ("tables", "content_fingerprint")}
    return {**whole, "items": [item(x) for _, x in model_items(model)]}


def new_files(model: Model, patterns: Any, max_bytes: int, max_depth: int, texts: dict[str, Block]) -> list[FileChange]:
    """The new version of every file that holds one of the items, made and checked in memory. Raises WritebackError when a
    check fails; nothing is written here."""
    wanted: dict[str, list[tuple[Edit, Block]]] = {}
    for _, item in model_items(model):
        if item.key in texts:
            edit = Edit(item.key, item.place.line, item.place.description_lines, item.description, texts[item.key].text)
            wanted.setdefault(item.place.file, []).append((edit, texts[item.key]))
    changes = []
    for rel, edits in wanted.items():
        edits.sort(key=lambda e: e[0].line)                                  # shown from the top of the file down
        before = read_model_bytes(model.folder, _only_tmdl(rel), max_bytes)
        changes.append(FileChange(rel, before, _edited(before, edits), [e for e, _ in edits]))

    def failed(rel: str, why: str) -> WritebackError:
        return WritebackError(f"the new version of {rel} failed its check ({why}), so nothing was written. Report it")

    for c in changes:
        if len(c.after) > max_bytes:
            raise WritebackError(f"{c.file} would be over model_source.max_file_kb ({max_bytes // 1024:,} KB), so nothing was "
                                 "written")
        try:
            now = described(c.after, c.file, model.key)
            old = _without(c.before, [e.old_lines for e in c.edits])
            new = _without(c.after, [now[e.key][0].description_lines for e in c.edits])
        except (tmdl.TmdlError, UnicodeDecodeError, KeyError, IndexError):
            raise failed(c.file, "it doesn't read back") from None
        if old is None or old != new:
            raise failed(c.file, "another line changed")
    again = read_model(model.configured, model.folder, max_bytes, patterns, max_depth,
                       {c.file: c.after.decode("utf-8-sig") for c in changes})
    held = {item.key: item.description for _, item in model_items(again)}
    for c in changes:
        if any((held.get(e.key) or None) != (e.new_text or None) for e in c.edits):
            raise failed(c.file, "a description doesn't read back as it should")
    if _apart_from_texts(model, set(texts)) != _apart_from_texts(again, set(texts)):
        raise WritebackError("the model would read differently in more than the descriptions, so nothing was written")
    return changes


# ---------------------------------------------------------------- what stops a write

def _only_tmdl(rel: str) -> str:
    """The writer's own, narrower allow-list."""
    if not rel.lower().startswith("definition/") or not rel.lower().endswith(".tmdl"):
        raise ModelFileRefused(f"{rel}: only definition/**/*.tmdl files are written")
    return rel


def desktop_state() -> str:
    """Whether Power BI Desktop is running, from Windows' own list of programs. UNKNOWN whenever that can't be told."""
    command = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "tasklist.exe"
    try:
        out = subprocess.run([str(command), "/FO", "CSV", "/NH"], capture_output=True, timeout=60)
    except (OSError, subprocess.SubprocessError):
        return UNKNOWN
    names = [row[0].strip().lower() for row in csv.reader(out.stdout.decode("utf-8", "replace").splitlines()) if row]
    if out.returncode != 0 or not any(n.endswith(".exe") for n in names):
        return UNKNOWN
    return RUNNING if DESKTOP in names else CLOSED


def _temporary_copy(project: Project, folder: Path) -> bool:
    """Whether the whole project, the model included, is a throwaway copy: where the tests write, in CI too."""
    root, temp = project.root.resolve(), Path(tempfile.gettempdir()).resolve()
    return root != DEFAULT_ROOT.resolve() and temp in root.parents and root in folder.resolve().parents


def _who_and_where(plan: Plan, owner: str | None, identity: Identity | None, desktop: Callable[[], str] | None) -> None:
    """Fill in who is asking, and everything that stops a real write."""
    who: Acting = acting(plan.project, identity=identity)
    stops = plan.write_problems
    if not load_setting(plan.project, "model_writeback.enabled"):
        stops.append(Reason("off", "model_writeback.enabled is false (organization.yml)"))
    if runtime.in_ci() and not _temporary_copy(plan.project, plan.folder):
        stops.append(Reason("ci", "writes never run in CI"))
    stops += [Reason("identity", p) for p in who.problems]
    if who.ok:
        plan.run_by = who.signer.id
        if owner is None:
            stops.append(Reason("not_owner", "the model has no owner: set owner: on its entry in model_source.folders"))
        elif owner != who.signer.id:
            stops.append(Reason("not_owner", f"the model's owner is {owner}; only the owner can write to it"))
    state = (desktop or desktop_state)()
    if state == RUNNING:
        stops.append(Reason("desktop_running", "Power BI Desktop is running: close it, then run this again"))
    elif state != CLOSED:
        stops.append(Reason("desktop_unknown", "not checked: couldn't list running programs, so Desktop may be open"))


def _start(project: Project, name: str, event: str) -> tuple[Plan, pbi_items.Models, Any]:
    """(a plan with the problems that stop everything, every model, this model's run)."""
    models = pbi_items.load(project)
    if models.problem:
        raise WritebackError(f"not checked: {models.problem}")
    run = next((r for r in models.runs if r.key.casefold() == name.casefold()), None)
    if run is None:
        raise WritebackError(f"no configured Power BI model is called {name} (known: "
                             f"{', '.join(r.key for r in models.runs) or 'none'})")
    plan = Plan(project, event, run.key, run.level, max_bytes=int(load_setting(project, "model_source.max_file_kb")) * 1024)
    if run.context is None:
        plan.problems.append(Reason("not_checked", f"not checked: {run.refused}"))
        return plan, models, run
    model = run.context.model
    plan.folder, plan.hides = model.folder, run.context.patterns.found_in
    for rel, reason in model.not_checked:
        shown = "a file whose name isn't shown (a person is inside it)" if plan.hides(f"{rel} {reason}") else reason
        plan.problems.append(Reason("not_checked", f"not checked: {shown}. The model has to read cleanly before a write"))
    return plan, models, run


def _make_files(plan: Plan, run: Any, texts: dict[str, Block]) -> None:
    """plan.files for the items, leaving out every file where an item is declared more than once."""
    model = run.context.model
    places: dict[str, list[str]] = {}
    for _, item in model_items(model):
        places.setdefault(item.key, []).append(item.place.file)
    refused: set[str] = set()
    for rel in sorted({f for key in texts for f in places[key]}):
        key = next((k for k, files in places.items() if len(files) > 1 and rel in files), None)
        if key is not None:
            refused.add(rel)
            plan.refused_files.append((rel, Reason("declared_twice", f"{plan.shown(key, HIDDEN_ITEM)} is declared more than once, "
                                                                     "so its description has no single place")))
    for key in [k for k in texts if set(places[k]) & refused]:
        plan.left_out.append(LeftOut(key, "file", "its file is refused (above)"))
        del texts[key]
    if texts:
        try:
            plan.files = new_files(model, run.context.patterns, plan.max_bytes,
                                   run.context.book.checks["lineage"]["max_reference_depth"], texts)
        except (WritebackError, ModelFileRefused) as e:
            plan.problems.append(Reason("failed_check", plan.shown(str(e), "a file failed its check, so nothing was written")))


# ---------------------------------------------------------------- planning a write

def _last_written(entries: list[dict], key: str, text_sha: str) -> str | None:
    """The date this very text was last written to the item, from the write log."""
    dates = [e["at"][:10] for e in entries if e["event"] == WRITTEN
             for i in e.get("items", []) if i.get("item") == key and i.get("after") == text_sha]
    return dates[-1] if dates else None


def _why_not(run: Any, target: Any, s: pbi_items.PbiStatus, version: int) -> tuple[str, str] | None:
    """(code, reason) when an item can't be written; None when its signed text can be."""
    if s.status == ledger.UNSIGNED:
        return "unsigned", "not signed"
    if s.status == ledger.REVOKED:
        return "revoked", "its signature was revoked"
    if s.status == ledger.EDITED:
        return "edited", f"{s.reason}: review and sign it again"
    if s.status == pbi_items.CHANGED_IN_MODEL:
        return "changed", NOT_THE_SIGNED_TEXT
    signed_under = int(s.entry.get("rubric_version") or 0) if s.entry else 0
    if s.status == ledger.OLDER_RUBRIC or (s.status == pbi_items.NOT_IN_MODEL and signed_under < version):
        return "older_rubric", f"signed under rubric version {signed_under}; the rubric is at {version}: sign it again"
    if s.status != pbi_items.NOT_IN_MODEL:
        return "not_checked", f"not checked: {s.reason or s.status}"
    text = s.definition["description"]
    if run.context.patterns.found_in(text):
        return "person", "its signed text has a person inside it"
    if pbi_items.has_control_character(text):
        return "fails_rules", "its signed text has a control character"
    _, problems, _ = model_rules.text_result(run.context.book, target.item, text)
    if problems:
        return "fails_rules", f"its signed text fails the rubric: {'; '.join(problems)}"
    return None


def plan_write(project: Project, model: str, filters: Filters | None = None, include: tuple[str, ...] = (), *,
               identity: Identity | None = None, desktop: Callable[[], str] | None = None) -> Plan:
    """What would be written into one model. Writes nothing. identity and desktop: tests only."""
    filters = filters or Filters()
    store = ledger_store(project)
    head = store.head()
    plan, models, run = _start(project, model, WRITTEN)
    plan.again = lambda: plan_write(project, model, filters, include, identity=identity, desktop=desktop)
    plan.ledger_head = head
    plan.problems += [Reason("ledger", f"the ledger has a problem: {p}")
                      for p in ledger.verify_chain(store) + ledger.verify_entries(store)]
    log, log_problem = read_log(project)
    if log_problem:
        plan.problems.append(Reason("write_log", f"not checked: {log_problem}"))
    if run.context is not None:
        _who_and_where(plan, run.owner, identity, desktop)
        if run.context.level.problem:
            plan.problems.append(Reason("not_checked", f"not checked: {run.context.level.problem}"))
        elif run.level != pbi_items.SIGNABLE_LEVEL:
            plan.problems.append(Reason("not_public", f"the model's level is {run.level}: only a public model's items can be "
                                                      "signed, so there is nothing to write"))
    if plan.problems:
        return plan

    version = rubric_version(load_rubric(project))
    mine = {k: t for k, (r, t) in models.items.items() if r is run}
    unknown = [i for i in (*filters.items, *include) if i not in mine]
    if unknown:
        raise WritebackError(f"{run.key} has no item {', '.join(unknown)}")
    texts: dict[str, Block] = {}
    for key, s in pbi_items.statuses(project, models).items():
        target = mine.get(key)
        if target is None:                       # signed once, and not in the model any more
            if key.split(":")[1] == run.key and not (filters.items or filters.table or filters.kind):
                plan.left_out.append(LeftOut(plan.shown(key, HIDDEN_ITEM), "gone", f"not checked: {s.reason}"))
            continue
        if not filters.takes(target) or not pbi_items.listed(models, s):
            continue
        if pbi_items.person_inside(run.context, target):
            plan.left_out.append(LeftOut(HIDDEN_ITEM, "person", "a person is inside its name or text"))
            continue
        if s.status == ledger.SIGNED:
            plan.already += 1
            continue
        why = _why_not(run, target, s, version)
        if why is not None:
            plan.left_out.append(LeftOut(key, *why))
            continue
        text = s.definition["description"]
        date = _last_written(log, key, pbi_items.text_sha(text))
        if date and key not in include:
            plan.left_out.append(LeftOut(key, "taken_out", f"written on {date} and taken out since: add it back with --include"))
            continue
        if filters.limit is not None and len(texts) >= filters.limit:
            plan.over_limit += 1
            continue
        texts[key] = Block(text)
        plan.signed[key] = Signed(s.entry["fingerprint"], s.entry["signer"])
    refused = {o.item: o.text for o in plan.left_out}
    for key in include:
        if key in refused:
            raise WritebackError(f"{key} can't be added back: {refused[key]}")
    _make_files(plan, run, texts)
    return plan


# ---------------------------------------------------------------- backups, and planning an undo

def _sha(data: bytes) -> str:
    return "sha256:" + hashlib.sha256(data).hexdigest()


def _backup_folders(project: Project, model: str | None = None) -> list[Path]:
    """Every backup, oldest first. Only folders named like one."""
    root = project.model_backups_dir
    found = [b for m in (root.iterdir() if root.is_dir() else ()) if m.is_dir() and model in (None, m.name)
             for b in m.iterdir() if b.is_dir() and BACKUP_ID.fullmatch(b.name)]
    return sorted(found, key=_order)


def _order(folder: Path) -> tuple[str, int, str]:
    """A backup's place in time: its stamp, then its number within that second (the plain name is 1; "-2" and "-002"
    are both 2, so the older unpadded names still sort right)."""
    stamp, rest = folder.name[:16], folder.name[16:]
    tail = rest[len(folder.parent.name) + 1:] if rest.startswith(f"-{folder.parent.name}") else rest
    number = int(tail[1:]) if re.fullmatch(r"-\d+", tail) else 1
    return stamp, number, folder.name


def _read_backup(folder: Path) -> tuple[dict, dict[str, bytes]]:
    """(the manifest, the files as they were). Raises WritebackError when anything isn't as it was saved."""
    damaged = WritebackError(f"not checked: the backup {folder.name} is damaged, so it can't be used")
    try:
        manifest = json.loads((folder / MANIFEST).read_bytes().decode("utf-8"))
        if manifest["backup_id"] != folder.name or manifest["model"] != folder.parent.name \
                or manifest["made_for"] not in (WRITTEN, UNDONE):
            raise damaged
        files = {}
        for entry in manifest["files"]:
            rel = _only_tmdl(entry["file"])
            if ".." in rel.split("/") or "\\" in rel:
                raise damaged
            files[rel] = (folder / "files" / rel).read_bytes()
            if _sha(files[rel]) != entry["sha256_before"] or not all(
                    isinstance(i["item"], str) and {"before", "after"} <= set(i) for i in entry["items"]):
                raise damaged
        return manifest, files
    except (OSError, ValueError, KeyError, TypeError, AttributeError, ModelFileRefused):
        raise damaged from None


@dataclass(frozen=True)
class BackupInfo:
    backup_id: str
    model: str
    line: str


def backups(project: Project, model: str | None = None) -> list[BackupInfo]:
    """What can be undone, newest first."""
    found = []
    for folder in reversed(_backup_folders(project)):
        if model is not None and folder.parent.name.casefold() != model.casefold():
            continue
        try:
            manifest, files = _read_backup(folder)
            count = sum(len(f["items"]) for f in manifest["files"])
            what = "a write" if manifest["made_for"] == WRITTEN else f"the undo of {manifest.get('undoes')}"
            line = f"before {what} by {manifest.get('run_by')}: {count} description(s) in {len(files)} file(s)"
        except WritebackError as e:
            line = str(e)
        found.append(BackupInfo(folder.name, folder.parent.name, line))
    return found


def plan_undo(project: Project, backup_id: str, *, identity: Identity | None = None,
              desktop: Callable[[], str] | None = None) -> Plan:
    """Put back, item by item, the descriptions one write or undo replaced. Anything saved since then stays. Writes nothing."""
    folder = next((b for b in _backup_folders(project) if b.name == backup_id), None)
    if folder is None:
        raise WritebackError(f"there is no backup {backup_id}: apply_model.py --backups lists them")
    manifest, old_files = _read_backup(folder)
    plan, models, run = _start(project, manifest["model"], UNDONE)
    plan.again = lambda: plan_undo(project, backup_id, identity=identity, desktop=desktop)
    plan.undoes = backup_id
    if run.context is not None:
        _who_and_where(plan, run.owner, identity, desktop)
    if plan.problems:
        return plan
    texts: dict[str, Block] = {}
    for entry in manifest["files"]:
        data = old_files[entry["file"]]
        _, lines = _split(data)
        try:
            nodes = described(data, entry["file"], run.key)
        except (tmdl.TmdlError, UnicodeDecodeError):
            raise WritebackError(f"not checked: the backup {backup_id} can't be read as a model file") from None
        for saved in entry["items"]:
            key = saved["item"]
            shown = plan.shown(key, HIDDEN_ITEM)
            _, target, _ = models.find(key)
            if target is None or len(nodes.get(key, ())) != 1:
                plan.left_out.append(LeftOut(shown, "gone", "it isn't in the model any more"))
                continue
            if pbi_items.text_sha(target.item.description) != saved["after"]:
                plan.left_out.append(LeftOut(shown, "not_ours", "its description isn't what that write put there, so it is left "
                                                                "as it is"))
                continue
            node = nodes[key][0]
            block = node.description_lines
            texts[key] = Block(node.description or None, b"".join(lines[block[0] - 1:block[1]]) if block else b"")
    _make_files(plan, run, texts)
    return plan


# ---------------------------------------------------------------- writing

def _now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def _log(plan: Plan, event: str, count: int, items: list[dict] | None = None, **fields: Any) -> None:
    """Add one line to the committed write log. Never a description; item IDs only for a public model."""
    entry = {"at": _now().isoformat(timespec="seconds"), "event": event, "model": plan.model, "model_level": plan.level,
             "run_by": plan.run_by, "count": count, **{k: v for k, v in fields.items() if v is not None}}
    if items and plan.level == pbi_items.SIGNABLE_LEVEL:
        entry["items"] = [i for i in items if i["item"] != HIDDEN_ITEM and not plan.hides(i["item"])]
    with open(plan.project.model_writes_log, "ab") as f:
        f.write(json.dumps(entry, ensure_ascii=False).encode("utf-8") + b"\n")
        f.flush()
        os.fsync(f.fileno())


def log_refusal(plan: Plan) -> None:
    """A real attempt that was stopped before anything was written."""
    for reason in plan.stops:
        _log(plan, REFUSED, plan.count, reason=reason.code, undoes=plan.undoes)


def _hashes(plan: Plan, edits: list[Edit]) -> list[dict]:
    found = []
    for e in edits:
        signed = plan.signed.get(e.key)
        found.append({"item": e.key, "before": pbi_items.text_sha(e.old_text), "after": pbi_items.text_sha(e.new_text),
                      **({"signed": signed.fingerprint} if signed else {})})
    return found


def _save_backup(plan: Plan, files: list[FileChange]) -> Path:
    """Exact copies of the files about to change, read back to check them."""
    parent = plan.project.model_backups_dir / plan.model
    parent.mkdir(parents=True, exist_ok=True)
    backup_id = _new_backup_id(plan.project, plan.model, _now().strftime("%Y%m%dT%H%M%SZ"))
    folder = parent / backup_id
    manifest = {"backup_id": backup_id, "model": plan.model, "made_for": plan.event, "undoes": plan.undoes, "run_by": plan.run_by,
                "files": []}
    for f in files:
        path = folder / "files" / f.file
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(f.before)
        items = _hashes(plan, f.edits)
        for i in items:
            signed = plan.signed.get(i["item"])
            i |= {"signer": signed.signer} if signed else {}
        manifest["files"].append({"file": f.file, "sha256_before": _sha(f.before), "sha256_after": _sha(f.after), "items": items})
    (folder / MANIFEST).write_bytes(json.dumps(manifest, indent=1, ensure_ascii=False).encode("utf-8"))
    _, saved = _read_backup(folder)
    if saved != {f.file: f.before for f in files}:
        raise WritebackError("the backup didn't read back as it was written, so nothing was written to the model")
    return folder


def _new_backup_id(project: Project, model: str, stamp: str) -> str:
    """A backup ID that sorts after every backup of this model, so the newest is never mistaken for an older one: the
    plain "STAMP-model" for the first backup in a second, then "STAMP-model-002", "-003" ... above the highest number
    already used in that second (a name freed by pruning is never used again). If the newest backup's stamp is later
    than the clock, its stamp is used."""
    existing = _backup_folders(project, model)
    if not existing:
        return f"{stamp}-{model}"
    newest_stamp, newest_number, _ = _order(existing[-1])
    if newest_stamp < stamp:
        return f"{stamp}-{model}"
    return f"{newest_stamp}-{model}-{newest_number + 1:03d}"


def _prune(project: Project, model: str) -> None:
    keep = int(load_setting(project, "model_writeback.keep_backups"))
    for folder in _backup_folders(project, model)[:-keep]:
        shutil.rmtree(folder, ignore_errors=True)


def _replace_model_file(folder: Path, change: FileChange, max_bytes: int) -> Reason | None:
    """The only code that writes a model file: the new version next to it, then one rename. Returns why it wasn't replaced."""
    part = None
    try:
        path = checked_path(folder, _only_tmdl(change.file))
        part = path.with_name(f".{path.name}.countersign-part")
        part.unlink(missing_ok=True)                                # left by a write that was cut off
        with open(part, "xb") as f:
            f.write(change.after)
            f.flush()
            os.fsync(f.fileno())
        shutil.copymode(path, part)
        if read_model_bytes(folder, change.file, max_bytes) != change.before:
            return Reason("file_changed", f"{change.file} changed since the diff was shown")
        os.replace(part, path)
        return None
    except ModelFileRefused as e:
        return Reason("file_refused", str(e))
    except OSError:
        return Reason("in_use", f"{change.file} couldn't be replaced (in use?); it is unchanged")
    finally:
        if part is not None:
            try:
                part.unlink(missing_ok=True)
            except OSError:
                pass


def write_plan(plan: Plan, count: int) -> Outcome:
    """Write a plan a person has read. count: the number of descriptions they typed. Everything is read again first; a file
    where anything differs from the plan is refused as a whole, and the others go on."""
    if plan.stops:
        log_refusal(plan)
        raise WritebackError("; ".join(r.text for r in plan.stops))
    if not plan.files or count != plan.count:
        raise WritebackError("that isn't the number of descriptions")
    now = plan.again()
    if plan.event == WRITTEN and now.ledger_head != plan.ledger_head:
        now.write_problems.append(Reason("ledger_changed", "the ledger changed since the diff was shown: run this again"))
    if now.stops:
        log_refusal(now)
        raise WritebackError("; ".join(r.text for r in now.stops))

    result = Outcome(refused_files=list(plan.refused_files))
    fresh = {f.file: f for f in now.files}
    ready = []
    for f in plan.files:
        if fresh.get(f.file) == f and all(now.signed.get(e.key) == plan.signed.get(e.key) for e in f.edits):
            ready.append(f)
        else:
            result.refused_files.append((f.file, Reason("file_changed", f"{f.file} changed since the diff was shown")))
    backup = None
    if ready:
        try:
            backup = _save_backup(plan, ready)
        except OSError:
            raise WritebackError("the backup couldn't be saved, so nothing was written to the model") from None
        result.backup_id = backup.name

    log_name, logging = plan.project.rel(plan.project.model_writes_log), True
    for f in ready:
        if not logging:
            result.refused_files.append((f.file, Reason("write_log", f"{f.file} wasn't written: {log_name} can't be added to")))
            continue
        why = _replace_model_file(plan.folder, f, plan.max_bytes)
        if why is not None:
            result.refused_files.append((f.file, why))
            continue
        result.written.append(f)
        try:
            _log(plan, plan.event, len(f.edits), _hashes(plan, f.edits), file=plan.shown(f.file), backup_id=backup.name,
                 undoes=plan.undoes)
        except OSError:
            logging = False
            result.notes.append(f"{plan.shown(f.file)} was written, but {log_name} couldn't be added to, so this write isn't logged")
    if backup is not None and not result.written:
        shutil.rmtree(backup, ignore_errors=True)
        result.backup_id = None
    if logging:
        edits = {f.file: f.edits for f in plan.files}
        for rel, reason in result.refused_files:
            _log(plan, REFUSED, len(edits.get(rel, [])), _hashes(plan, edits.get(rel, [])), file=plan.shown(rel),
                 reason=reason.code, undoes=plan.undoes)
        if plan.left_out:
            _log(plan, LEFT_OUT, len(plan.left_out), [{"item": o.item, "reason": o.code} for o in plan.left_out],
                 undoes=plan.undoes)
    for f in result.written:
        try:
            same = read_model_bytes(plan.folder, f.file, plan.max_bytes) == f.after
        except (OSError, ModelFileRefused):
            same = False
        if not same:
            result.notes.append(f"{plan.shown(f.file)} isn't what was just written: something else changed it. Check it")
    if result.written:
        _prune(plan.project, plan.model)
    return result
