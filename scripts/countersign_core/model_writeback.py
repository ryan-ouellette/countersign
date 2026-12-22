"""Write signed descriptions, metric endings and metric links into Power BI model files, and undo it (Connectors C7 and C8c, R-048). Only a person's side loads this:
no AI, no network, and no AI-side script, MCP server or review app can reach it (safety checks).

    plan_write(project, model, ...)   what would be written: the items, the new files (in memory), what is left out and why
    plan_undo(project, backup_id)     the same for putting back what one write or undo replaced
    write_plan(plan, count)           checks everything again, backs up, writes file by file, logs
    backups(project)                  what can be undone

Only /// description lines and a measure's one Countersign_MetricLink annotation change. A write takes only items whose
signature stands under the current rubric and whose text isn't in the file yet; a description someone else wrote there is never
overwritten. The work is done on bytes, and before anything is written the new version of every file is checked in memory
(new_files): with the changed description lines and annotations left out it is identical to the old one; the model reads back
with exactly the wanted texts, endings and links, and nothing else changed; it is under model_source.max_file_kb.

For a measure (C8c): a signed link or supporting choice puts the annotation in; a signed link also puts the metric ending under
a signed description. Both are replaced when the catalog's name or ID changed, and taken out when the link is revoked. An
annotation or ending nobody signed is only touched with include. Nothing is written from a missing, old, incomplete or made-up
catalog read: endings and links are then left as they are, and descriptions still go in.

Files: backups/model/<model>/<backup ID>/ (git-ignored: exact copies and manifest.json) and governance/model_writes.jsonl
(committed; hashes, never a description, an ending or a link). Model files are opened only by model_files.read_model_bytes and replaced only by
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

from . import ledger, metric_ending, metric_link, model_rules, pbi_items, pbi_links, runtime, snapshots, tmdl
from .identity import Acting, Identity, acting
from .ledger_store import ledger_store
from .model_files import ModelFileRefused, checked_path, read_model_bytes
from .model_pieces import model_items
from .model_write_log import LEFT_OUT, REFUSED, UNDONE, WRITTEN, read_log
from .pbip_model import LINK_ANNOTATION, Measure, Model, parse_link, read_model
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
                  "gone": "not in the model any more", "not_ours": "not what that write put there",
                  "link_not_checked": "metric link or ending not checked", "link_changed": "metric link changed in model",
                  "link_unsigned": "metric link not signed", "ending_unsigned": "metric ending without a signed link",
                  "ending_waits": "metric ending waiting for a signed description"}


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
class Link:
    """What the Countersign_MetricLink annotation should hold. raw: from a backup, the annotation's own lines and, with the line
    breaks before them, all that leaving it out would remove."""
    value: str | None                           # one line of JSON. None: no annotation
    raw: tuple[bytes, bytes] | None = None


@dataclass(frozen=True)
class Block:
    """What to put at an item: the /// lines above it, and a measure's link annotation. raw: exact bytes from a backup, used when
    the file still has the same indent and line endings."""
    text: str | None                            # the whole description, metric ending included. None: no description
    raw: bytes | None = None
    keep: bool = False                          # leave the /// lines as they are; text is what they say
    link: Link | None = None                    # None: leave the annotation as it is


@dataclass(frozen=True)
class Edit:
    key: str
    line: int                                   # 1-based line of the item's declaration, in the file as it is
    old_lines: tuple[int, int] | None           # its /// block now
    old_text: str | None                        # the whole description, metric ending included
    new_text: str | None
    keep: bool = False                          # the /// lines don't change
    end_line: int = 0                           # the last line of the item
    old_body: str | None = None                 # the texts without their metric endings, and the endings
    new_body: str | None = None
    old_ending: str | None = None
    new_ending: str | None = None
    links: bool = False                         # the annotation changes, from old_link to new_link
    old_link: str | None = None
    new_link: str | None = None
    link_lines: tuple[int, int] | None = None   # where the annotation is now

    @property
    def body_changes(self) -> bool:
        return not self.keep and pbi_items.text_sha(self.old_body) != pbi_items.text_sha(self.new_body)

    @property
    def ending_changes(self) -> bool:
        return not self.keep and pbi_items.text_sha(self.old_ending) != pbi_items.text_sha(self.new_ending)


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
    signed_links: dict[str, Signed] = field(default_factory=dict)       # item key -> the signature of its link or choice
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

    @property
    def has_links(self) -> bool:
        return any(e.links or e.ending_changes for e in self.edits)

    @property
    def noun(self) -> str:
        """What the count counts."""
        if not self.has_links:
            return "description"
        return "measure" if all(e.key.split(":")[2] == "measure" for e in self.edits) else "item"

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


def _offsets(lines: list[bytes]) -> list[int]:
    """Where each line starts, and where the last one ends."""
    found = [0]
    for line in lines:
        found.append(found[-1] + len(line))
    return found


def _said(line: bytes) -> str:
    """The text of one /// line, as the reader reads it."""
    text = line.strip().decode("utf-8")[3:]
    return text[1:] if text.startswith(" ") else text


def _lines_for(block: Block, declaration: bytes, fallback: bytes, now: list[bytes]) -> list[bytes]:
    """The /// lines for a description, indented like the declaration below them and with its line ending. now: the lines there
    now; one that already says the right thing stays byte for byte."""
    end, indent = _ending(declaration) or fallback, _indent(declaration)
    if block.raw is not None:
        raw = LINE.findall(block.raw)
        if all(_ending(x) == end and _indent(x) == indent for x in raw):
            return raw
    if not block.text:
        return []
    return [now[n] if n < len(now) and _ending(now[n]) == end and _said(now[n]) == x.rstrip()
            else indent + b"///" + (b" " + x.encode("utf-8") if x else b"") + end for n, x in enumerate(block.text.split("\n"))]


def _content_end(lines: list[bytes], at: list[int], n: int) -> int:
    """Where line n (0-based) ends, before its line break."""
    return at[n] + len(lines[n].rstrip(b"\r\n"))


def _link_span(lines: list[bytes], at: list[int], where: tuple[int, int]) -> tuple[int, int, int]:
    """An annotation at 1-based lines where: (the start with the line break and one blank line before it, the start of its own
    line, its end). Leaving out the first to the last takes the annotation out and touches nothing else."""
    first, last = where[0] - 1, where[1] - 1
    before = first - 2 if first >= 2 and not lines[first - 1].strip() else first - 1
    return _content_end(lines, at, before), at[first], _content_end(lines, at, last)


def _link_change(lines: list[bytes], at: list[int], edit: Edit, link: Link, fallback: bytes) -> tuple[int, int, bytes]:
    """(from, to, the new bytes) for the one annotation. A new one goes after a blank line at the end of the measure, where
    Desktop puts its own."""
    declaration = lines[edit.line - 1]
    end, indent = _ending(declaration) or fallback, _indent(declaration) + b"\t"
    own = b"" if link.value is None else indent + f"annotation {LINK_ANNOTATION} = {link.value}".encode("utf-8")
    lead = end + end
    if link.raw is not None:
        raw_lead, raw_own = link.raw
        if raw_own.startswith(indent) and set(re.findall(rb"\r\n|\r|\n", raw_lead + raw_own)) == {end}:
            lead, own = raw_lead, raw_own
    if edit.link_lines is None:
        where = _content_end(lines, at, edit.end_line - 1)
        return where, where, lead + own if own else b""
    start, line, stop = _link_span(lines, at, edit.link_lines)
    return (line, stop, own) if own else (start, stop, b"")


def _replaced(data: bytes, changes: list[tuple[int, int, bytes]]) -> bytes:
    for start, stop, new in sorted(changes, key=lambda c: -c[0]):         # from the bottom, so positions stay true
        data = data[:start] + new + data[stop:]
    return data


def _edited(data: bytes, edits: list[tuple[Edit, Block]]) -> bytes:
    mark, lines = _split(data)
    at = _offsets(lines)
    fallback = next((_ending(x) for x in lines if _ending(x)), b"\n")
    changes = []
    for edit, block in edits:
        declaration = edit.line - 1
        if not edit.keep:
            start = edit.old_lines[0] - 1 if edit.old_lines else declaration
            new = _lines_for(block, lines[declaration], fallback, lines[start:declaration])
            changes.append((at[start], at[declaration], b"".join(new)))
        if block.link is not None:
            changes.append(_link_change(lines, at, edit, block.link, fallback))
    return mark + _replaced(b"".join(lines), changes)


def _without(data: bytes, blocks: list[tuple[int, int] | None], links: list[tuple[int, int] | None] = ()) -> bytes | None:
    """The file with some /// blocks and link annotations left out. None when one of them holds anything else."""
    mark, lines = _split(data)
    at, cuts = _offsets(lines), []
    for block in filter(None, blocks):
        if not all(x.lstrip(b"\t").startswith(b"///") for x in lines[block[0] - 1:block[1]]):
            return None
        cuts.append((at[block[0] - 1], at[block[1]], b""))
    for where in filter(None, links):
        if where[0] != where[1] or not lines[where[0] - 1].lstrip(b"\t").startswith(f"annotation {LINK_ANNOTATION} ".encode()):
            return None
        start, _, stop = _link_span(lines, at, where)
        cuts.append((start, stop, b""))
    return mark + _replaced(b"".join(lines), cuts)


def link_lines(node: tmdl.Node) -> tuple[int, int] | None:
    """Where a measure's one link annotation is. The reader refuses two."""
    found = [a for a in node.child("annotation") if a.name == LINK_ANNOTATION]
    return (found[0].line, found[0].end_line) if found else None


def whole_text(item: Any) -> str | None:
    """A description as the file holds it, metric ending included."""
    return item.full_description if isinstance(item, Measure) else item.description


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
    """Everything the reader knows about a model, without where things sit, the changed descriptions and the links."""
    def item(x: Any) -> dict:
        kept = {f.name: getattr(x, f.name) for f in dataclasses.fields(x)
                if f.name not in ("place", "fingerprint", "columns", "measures")}
        if x.key in changed:                     # each of these is compared on its own
            for name in ("description", "full_description", "ending", "metric_link"):
                kept.pop(name, None)
        return kept

    whole = {f.name: getattr(model, f.name) for f in dataclasses.fields(model) if f.name not in ("tables", "content_fingerprint")}
    return {**whole, "items": [item(x) for _, x in model_items(model)]}


def _edit_for(model: Model, item: Any, block: Block, nodes: dict[str, list[tmdl.Node]]) -> Edit:
    split = model.ending_rule.split if isinstance(item, Measure) else (lambda text: (text, None))
    old = whole_text(item)
    new = old if block.keep else block.text or None
    (old_body, old_ending), (new_body, new_ending) = split(old), split(new)
    place, link = item.place, {}
    if block.link is not None:
        where = link_lines(nodes[item.key][0])
        link = {"links": True, "old_link": _value(item.metric_link) if where else None, "new_link": block.link.value, "link_lines": where}
    return Edit(item.key, place.line, place.description_lines, old, new, block.keep, place.end_line, old_body, new_body, old_ending,
                new_ending, **link)


def _value(link: dict | None) -> str | None:
    """A link as the annotation's one line of JSON."""
    if link is None:
        return None
    if link["classification"] == metric_link.SUPPORTING:
        return _json({"v": 1, "classification": metric_link.SUPPORTING, "signed": link["signed"]})
    return _json({"v": 1, **{k: link[k] for k in ("catalog", "metric", "id", "signed")}})


def _json(value: dict) -> str:
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False)


def new_files(model: Model, patterns: Any, max_bytes: int, max_depth: int, texts: dict[str, Block]) -> list[FileChange]:
    """The new version of every file that holds one of the items, made and checked in memory. Raises WritebackError when a
    check fails; nothing is written here."""
    wanted: dict[str, list[tuple[Edit, Block]]] = {}
    for _, item in model_items(model):
        if item.key in texts:
            wanted.setdefault(item.place.file, []).append((item, texts[item.key]))
    changes = []
    for rel, items in wanted.items():
        items.sort(key=lambda i: i[0].place.line)                            # shown from the top of the file down
        before = read_model_bytes(model.folder, _only_tmdl(rel), max_bytes)
        try:
            edits = [(_edit_for(model, item, block, described(before, rel, model.key)), block) for item, block in items]
        except (tmdl.TmdlError, UnicodeDecodeError, KeyError):
            raise WritebackError(f"{rel} changed while it was read, so nothing was written: run this again") from None
        changes.append(FileChange(rel, before, _edited(before, edits), [e for e, _ in edits]))

    def failed(rel: str, why: str) -> WritebackError:
        return WritebackError(f"the new version of {rel} failed its check ({why}), so nothing was written. Report it")

    for c in changes:
        if len(c.after) > max_bytes:
            raise WritebackError(f"{c.file} would be over model_source.max_file_kb ({max_bytes // 1024:,} KB), so nothing was "
                                 "written")
        try:
            now = described(c.after, c.file, model.key)
            old = _without(c.before, [e.old_lines for e in c.edits if not e.keep], [e.link_lines for e in c.edits if e.links])
            new = _without(c.after, [now[e.key][0].description_lines for e in c.edits if not e.keep],
                           [link_lines(now[e.key][0]) for e in c.edits if e.links])
        except (tmdl.TmdlError, UnicodeDecodeError, KeyError, IndexError):
            raise failed(c.file, "it doesn't read back") from None
        if old is None or old != new:
            raise failed(c.file, "another line changed")
    again = read_model(model.configured, model.folder, max_bytes, patterns, max_depth,
                       {c.file: c.after.decode("utf-8-sig") for c in changes}, model.ending_rule)
    was, held = ({item.key: item for _, item in model_items(m)} for m in (model, again))
    for c in changes:
        for e in c.edits:
            item = held.get(e.key)
            if item is None or (whole_text(item) or None) != (e.new_text or None):
                raise failed(c.file, "a description doesn't read back as it should")
            if isinstance(item, Measure):
                link = was[e.key].metric_link if not e.links else parse_link(e.new_link)[0] if e.new_link else None
                if (item.description, item.ending, item.metric_link) != (e.new_body, e.new_ending, link) or (e.links and item.link_problem):
                    raise failed(c.file, "a metric ending or link doesn't read back as it should")
    if _apart_from_texts(model, set(texts)) != _apart_from_texts(again, set(texts)):
        raise WritebackError("the model would read differently in more than the descriptions and links, so nothing was written")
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
             for i in e.get("items", []) if i.get("item") == key and i.get("after") == text_sha != i.get("before")]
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


@dataclass
class _Wanted:
    """What a measure's link asks for. A tuple holds the new value; None in it means "take it out"."""
    ending: tuple[str | None] | None = None      # None: leave the ending as it is
    link: tuple[str | None] | None = None        # None: leave the annotation as it is
    signed: Signed | None = None
    left: list[tuple[str, str]] = field(default_factory=list)
    included: bool = False                       # --include is what lets it be changed


def _measure_link(project: Project, run: Any, target: Any, catalog: pbi_links.Catalog, blocked: str | None,
                  links: list[pbi_links.LinkStatus], body: pbi_items.PbiStatus, body_ready: bool, include: bool) -> _Wanted:
    """What to do with a measure's ending and annotation. blocked: why nothing may be written from the catalog. body_ready: the
    signed description is in the model, or goes in with this write."""
    want, measure = _Wanted(), target.item
    link = pbi_links.link_of(links, run, target.key, measure)
    if link is None and not measure.ending:
        return want
    if link is not None and link.status == pbi_links.NOT_CHECKED and (link.measure is None or measure.link_problem or (
            link.entry is not None and link.definition is None) or not link.item):
        want.left.append(("link_not_checked", f"its metric link is not checked, so link and ending are left alone: {link.reason}"))
        return want
    before = pbi_links.signed_before(project, link.item) if link is not None and link.item else set()
    held, ours = measure.metric_link, False
    if held is not None:
        ours = pbi_links.fingerprint_of(held, link.item) in before
    signed = link.definition if link is not None else None

    def take_out(what: str, code: str, was_ours: bool) -> None:
        if was_ours or include:
            setattr(want, what, (None,))
            want.included |= not was_ours
        else:
            named = {"link": "metric link", "ending": "metric ending"}[what]
            want.left.append((code, f"its {named} in the model isn't from a signed link: sign the link, or take the {named} out "
                                    "with --include"))

    # An ending under a measure that has, or had, a signed metric is the one Countersign writes. Any other is a person's.
    linked_before = any(e is not None and e.get("metric") for e in _definitions(project, before))
    if signed is None:                           # nobody signed it, or the signature was revoked
        if held is not None:
            take_out("link", "link_unsigned", ours)
        if measure.ending:
            take_out("ending", "ending_unsigned", linked_before)
        return want
    if body.status in (pbi_items.CHANGED_IN_MODEL, pbi_items.NOT_CHECKED):
        return want                              # the description's own line says why nothing changes here
    want.signed = Signed(link.entry["fingerprint"], link.entry["signer"])
    supporting = signed["classification"] == metric_link.SUPPORTING
    ending = None
    if not supporting:
        if blocked:
            want.left.append(("link_not_checked", f"its metric link and ending are left alone: {blocked}"))
            return want
        ending, why = pbi_links.expected_ending(catalog, signed, run.context.model.ending_rule)
        if catalog.key != signed["catalog"] or signed["metric"] not in catalog.metrics:
            want.left.append(("link_not_checked", f"its metric link and ending are left alone: {why}"))
            return want
    if held is not None and not ours and not metric_link.same_target(held, signed):
        if not include:
            want.left.append(("link_changed", "the metric link in the model isn't the signed one. Never overwritten: sign the new "
                                              "one, or put the signed one back with --include"))
            return want
        want.included = True
    value = pbi_links.annotation_for(signed, link.entry, catalog)
    if held != parse_link(_json(value))[0]:
        want.link = (_json(value),)
    if supporting:
        if measure.ending:
            take_out("ending", "ending_unsigned", linked_before)
    elif ending is None or run.context.patterns.found_in(ending):
        want.left.append(("link_not_checked", f"its metric ending is left alone: {why or 'a person is inside it'}"))
    elif not body_ready:
        want.left.append(("ending_waits", "its metric ending waits until the model holds a signed description"))
    elif metric_ending.one_line(measure.ending or "") != ending:
        want.ending = (ending,)
    return want


def _definitions(project: Project, fingerprints: set[str]) -> list[dict | None]:
    found = []
    for fp in fingerprints:
        try:
            found.append(snapshots.read_snapshot(project, fp))
        except snapshots.SnapshotError:
            found.append(None)
    return found


def _held_body(measure: Measure, signed_text: str | None) -> str | None:
    """The body to keep above a new ending: as the file has it, unless Desktop joined the ending onto its last line."""
    if measure.ending and not (measure.full_description or "").endswith("\n" + measure.ending) and signed_text:
        return signed_text
    return measure.description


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
    catalog = pbi_links.load_catalog(project)
    blocked, links = pbi_links.cannot_write_from(project, catalog), pbi_links.statuses(project, models, catalog)
    mine = {k: t for k, (r, t) in models.items.items() if r is run}
    unknown = [i for i in (*filters.items, *include) if i not in mine]
    if unknown:
        raise WritebackError(f"{run.key} has no item {', '.join(unknown)}")
    texts: dict[str, Block] = {}
    changed_by_include: set[str] = set()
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
        in_model, why, put_back = s.status == ledger.SIGNED, None, False
        if not in_model:
            why = _why_not(run, target, s, version)
            if why is None:
                date = _last_written(log, key, pbi_items.text_sha(s.definition["description"]))
                put_back = bool(date) and key in include         # --include is then used up on the description
                if date and not put_back:
                    why = "taken_out", f"written on {date} and taken out since: add it back with --include"
            if why is not None:
                plan.left_out.append(LeftOut(key, *why))
        want = _Wanted()
        if isinstance(target.item, Measure):
            want = _measure_link(project, run, target, catalog, blocked, links, s, in_model or why is None,
                                 key in include and not put_back)
            plan.left_out += [LeftOut(key, *left) for left in want.left]
        new_body = not in_model and why is None
        if not new_body and want.ending is None and want.link is None:
            plan.already += in_model
            continue
        if filters.limit is not None and len(texts) >= filters.limit:
            plan.over_limit += 1
            continue
        link = Link(*want.link) if want.link is not None else None
        if new_body or want.ending is not None:
            ending = want.ending[0] if want.ending is not None else getattr(target.item, "ending", None)
            text = s.definition["description"] if s.definition else None
            body = text if new_body else _held_body(target.item, text)
            texts[key] = Block(metric_ending.add_to(body, ending), link=link)
        else:
            texts[key] = Block(whole_text(target.item), keep=True, link=link)
        if new_body or in_model:
            plan.signed[key] = Signed(s.entry["fingerprint"], s.entry["signer"])
        if want.signed is not None:
            plan.signed_links[key] = want.signed
        changed_by_include |= {key} if want.included or put_back else set()
    refused = {o.item: o.text for o in plan.left_out}
    for key in include:
        if key in refused and key not in changed_by_include:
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


def _has_link(item: dict) -> bool:
    return any(k.startswith(("link_", "ending_")) for k in item)


def _annotation(node: tmdl.Node) -> str | None:
    return next((a.value for a in node.child("annotation") if a.name == LINK_ANNOTATION), None)


def link_sha(link: dict | None) -> str | None:
    """The hash of what an annotation says, however its JSON is spaced."""
    return _sha(json.dumps(link, sort_keys=True, ensure_ascii=False).encode("utf-8")) if link else None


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
            word = "item" if any(_has_link(i) for f in manifest["files"] for i in f["items"]) else "description"
            line = f"before {what} by {manifest.get('run_by')}: {count} {word}(s) in {len(files)} file(s)"
        except WritebackError as e:
            line = str(e)
        found.append(BackupInfo(folder.name, folder.parent.name, line))
    return found


def plan_undo(project: Project, backup_id: str, *, identity: Identity | None = None,
              desktop: Callable[[], str] | None = None) -> Plan:
    """Put back, item by item, the descriptions, endings and links one write or undo replaced. Anything saved since then stays.
    Writes nothing."""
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
        at, whole = _offsets(lines), b"".join(lines)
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
            item, node = target.item, nodes[key][0]
            touched_link = "link_after" in saved
            touched_text = not touched_link or any(saved.get(f"{x}before") != saved.get(f"{x}after") for x in ("", "ending_"))
            text_now = pbi_items.text_sha(item.description), pbi_items.text_sha(getattr(item, "ending", None))
            if touched_text and text_now != (saved["after"], saved.get("ending_after")):
                plan.left_out.append(LeftOut(shown, "not_ours", "its description isn't what that write put there, so it is left "
                                                                "as it is"))
                continue
            if touched_link and (item.link_problem or link_sha(item.metric_link) != saved["link_after"]):
                plan.left_out.append(LeftOut(shown, "not_ours", "its metric link isn't what that write put there, so it is left "
                                                                "as it is"))
                continue
            block, link = node.description_lines, None
            if touched_link:
                where = link_lines(node)
                link = Link(None)
                if where:
                    start, own, stop = _link_span(lines, at, where)
                    link = Link(_value(parse_link(_annotation(node))[0]), (whole[start:own], whole[own:stop]))
            raw = b"".join(lines[block[0] - 1:block[1]]) if block else b""
            texts[key] = Block(node.description or None, raw, link=link) if touched_text else Block(whole_text(item), keep=True, link=link)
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
        signed, link = plan.signed.get(e.key), plan.signed_links.get(e.key)
        line = {"item": e.key, "before": pbi_items.text_sha(e.old_body), "after": pbi_items.text_sha(e.new_body)}
        if e.old_ending or e.new_ending:
            line |= {"ending_before": pbi_items.text_sha(e.old_ending), "ending_after": pbi_items.text_sha(e.new_ending)}
        if e.links:
            line |= {"link_before": link_sha(parse_link(e.old_link)[0]) if e.old_link else None,
                     "link_after": link_sha(parse_link(e.new_link)[0]) if e.new_link else None}
        found.append(line | ({"signed": signed.fingerprint} if signed else {}) | ({"link_signed": link.fingerprint} if link else {}))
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
            signed = plan.signed.get(i["item"]) or plan.signed_links.get(i["item"])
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
    """Write a plan a person has read. count: the number they typed. Everything is read again first; a file
    where anything differs from the plan is refused as a whole, and the others go on."""
    if plan.stops:
        log_refusal(plan)
        raise WritebackError("; ".join(r.text for r in plan.stops))
    if not plan.files or count != plan.count:
        raise WritebackError(f"that isn't the number of {plan.noun}s")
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
        if fresh.get(f.file) == f and all((now.signed.get(e.key), now.signed_links.get(e.key))
                                              == (plan.signed.get(e.key), plan.signed_links.get(e.key)) for e in f.edits):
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
