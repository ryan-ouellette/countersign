"""Which files of a Power BI semantic model Countersign may open, and the one way it opens them (Connectors C5).

A PBIP semantic model folder (*.SemanticModel) holds the model's definition as text, and also a .pbi/ folder with a copy
of the model's DATA (cache.abf) and per-user settings (localSettings.json). Countersign reads metadata only, so it opens
only an allow-list of files, through read_model_bytes(), the only open call in the C5 code (a safety check proves it):

    definition.pbism                                   the model's format and version (JSON)
    .platform                                          the model's logicalId and display name (JSON)
    definition/**/*.tmdl                               the model, in the TMDL format
    Copilot/Instructions/instructions.md, version.json AI instructions
    Copilot/schema.json                                the AI data schema
    Copilot/VerifiedAnswers/version.json, definitions/**/*.json   verified answers

A report folder (*.Report, lineage step L1) has its own allow-list, read through the same open call: definition.pbir, .platform,
report.json, definition/report.json, and pages.json, page.json and visual.json under definition/pages/.

model.bim (the older TMSL format) is only checked for existence, never opened. Everything else is left alone: .pbi/,
diagramLayout.json, any data file, anything outside the configured folder. Links (symbolic links, Windows junctions) are
never followed, and a file bigger than model_source.max_file_kb isn't read.

    walk(folder)                       the allow-listed files, what was left alone, and any links found
    checked_path(folder, rel)          where an allow-listed file is, links and paths leaving the folder refused
    read_model_bytes(folder, rel, max) one allow-listed file's bytes; ModelFileRefused with the reason otherwise
    read_model_file(folder, rel, max)  the same, as text
    data_file_reason(path)             why a path must never be committed (.pbi/, *.abf, localSettings.json), or None
    staged_or_tracked_data_files(root) such paths git tracks or has staged

No network, no data library, nothing from the AI side.
"""

from __future__ import annotations

import fnmatch
import os
import stat
import subprocess
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

PBIM = "definition.pbism"
PLATFORM = ".platform"
MODEL_BIM = "model.bim"
DATA_FOLDER = ".pbi"

# The allow-list, as patterns on the path relative to the model folder (forward slashes, compared ignoring case).
# "**/" matches any number of folders, including none.
ALLOWED = (
    PBIM,
    PLATFORM,
    "definition/**/*.tmdl",
    "Copilot/Instructions/instructions.md",
    "Copilot/Instructions/version.json",
    "Copilot/schema.json",
    "Copilot/VerifiedAnswers/version.json",
    "Copilot/VerifiedAnswers/definitions/**/*.json",
)
# Folders the walk may go into; every other folder is left alone without being listed inside.
WALKED = ("definition", "definition/**", "Copilot", "Copilot/Instructions", "Copilot/VerifiedAnswers",
          "Copilot/VerifiedAnswers/definitions", "Copilot/VerifiedAnswers/definitions/**")

# A report on disk (lineage step L1): which model it reads, and the fields its pages and visuals name.
REPORT_ALLOWED = (
    "definition.pbir",
    PLATFORM,
    "report.json",                                        # the older single-file format: only to say so
    "definition/report.json",
    "definition/pages/pages.json",
    "definition/pages/*/page.json",
    "definition/pages/*/visuals/*/visual.json",
)
REPORT_WALKED = ("definition", "definition/pages", "definition/pages/*", "definition/pages/*/visuals",
                 "definition/pages/*/visuals/*")

_REPARSE_POINT = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)


class ModelFileRefused(Exception):
    """A file Countersign won't open, with the reason (shown as "not checked")."""


def _matches(rel: str, pattern: str) -> bool:
    rel, pattern = rel.lower(), pattern.lower()
    if "**/" in pattern:
        head, tail = pattern.split("**/", 1)
        if not rel.startswith(head):
            return False
        rest = rel[len(head):]
        parts = rest.split("/")
        # the tail may match the rest, or the rest after dropping any number of leading folders
        return any(_matches("/".join(parts[i:]), tail) for i in range(len(parts)))
    if pattern.endswith("/**"):
        return rel == pattern[:-3] or rel.startswith(pattern[:-2])
    return fnmatch.fnmatchcase(rel, pattern) and rel.count("/") == pattern.count("/")


def allowed(rel: str, report: bool = False) -> bool:
    """Whether a path relative to the model (or report) folder is on its allow-list."""
    return any(_matches(rel, p) for p in (REPORT_ALLOWED if report else ALLOWED))


def _walked(rel_dir: str, report: bool = False) -> bool:
    return any(_matches(rel_dir, p) for p in (REPORT_WALKED if report else WALKED))


def is_link(path: Path) -> bool:
    """A symbolic link or any other reparse point (a Windows junction), checked without following it."""
    try:
        info = os.lstat(path)
    except OSError:
        return False
    if stat.S_ISLNK(info.st_mode):
        return True
    return bool(getattr(info, "st_file_attributes", 0) & _REPARSE_POINT)


@dataclass
class Listing:
    files: list[str] = field(default_factory=list)        # allow-listed files, relative, sorted
    left_alone: list[str] = field(default_factory=list)   # files and folders not on the allow-list ("dir/" for a folder)
    links: list[str] = field(default_factory=list)        # links found inside the folder: never followed
    model_bim: bool = False                               # model.bim exists (never opened)


def walk(folder: Path, report: bool = False) -> Listing:
    """List the model folder without opening a file and without following a link. .pbi/ and other folders off the
    allow-list are listed as left alone, never entered."""
    listing = Listing()

    def visit(directory: Path, rel_dir: str) -> None:
        with os.scandir(directory) as entries:
            for entry in sorted(entries, key=lambda e: e.name.lower()):
                rel = f"{rel_dir}/{entry.name}" if rel_dir else entry.name
                path = Path(entry.path)
                if is_link(path):
                    listing.links.append(rel)
                    continue
                if entry.is_dir(follow_symlinks=False):
                    if entry.name.lower() == DATA_FOLDER or not _walked(rel, report):
                        listing.left_alone.append(rel + "/")
                    else:
                        visit(path, rel)
                elif entry.is_file(follow_symlinks=False):
                    if rel.lower() == MODEL_BIM:
                        listing.model_bim = True
                    if allowed(rel, report):
                        listing.files.append(rel)
                    else:
                        listing.left_alone.append(rel)

    visit(folder, "")
    listing.files.sort(key=str.lower)
    return listing


def checked_path(folder: Path, rel: str, report: bool = False) -> Path:
    """Where one allow-listed file of the model is. Refuses (ModelFileRefused) anything off the allow-list, anything in
    .pbi/, a path leaving the folder, a link anywhere on the way, and anything that isn't a file."""
    rel = rel.replace("\\", "/")
    pure = PurePosixPath(rel)
    if not rel or pure.is_absolute() or ":" in rel or rel.startswith("//"):
        raise ModelFileRefused(f"{rel}: only a path inside the model folder can be read")
    parts = pure.parts
    if ".." in parts or "." in parts:
        raise ModelFileRefused(f"{rel}: a path with . or .. isn't read")
    if any(p.lower() == DATA_FOLDER for p in parts):
        raise ModelFileRefused(f"{rel}: .pbi/ holds the model's data cache and local settings, which are never read")
    if not allowed(rel, report):
        raise ModelFileRefused(f"{rel}: not on the model file allow-list")
    if is_link(folder):
        raise ModelFileRefused("the model folder itself is a link, which isn't followed")
    here = folder
    for part in parts:
        here = here / part
        if is_link(here):
            raise ModelFileRefused(f"{rel}: a link isn't followed")
    root = folder.resolve()
    target = here.resolve()
    if root != target and root not in target.parents:
        raise ModelFileRefused(f"{rel}: leaves the model folder")
    try:
        info = os.lstat(here)
    except OSError:
        raise ModelFileRefused(f"{rel}: not found") from None
    if not stat.S_ISREG(info.st_mode):
        raise ModelFileRefused(f"{rel}: not a file")
    return here


def read_model_bytes(folder: Path, rel: str, max_bytes: int, report: bool = False) -> bytes:
    """One allow-listed file of the model, exactly as it is on disk. Refuses what checked_path refuses, and a file over
    max_bytes."""
    here = checked_path(folder, rel, report)
    info = os.lstat(here)
    if info.st_size > max_bytes:
        raise ModelFileRefused(f"{rel}: too big to be a model file ({info.st_size // 1024:,} KB > "
                               f"{max_bytes // 1024:,} KB)")
    with open(here, "rb") as f:       # the only open call in the C5 code
        data = f.read(max_bytes + 1)
    if len(data) > max_bytes:
        raise ModelFileRefused(f"{rel}: too big to be a model file (over {max_bytes // 1024:,} KB)")
    return data


def read_model_file(folder: Path, rel: str, max_bytes: int, report: bool = False) -> str:
    """The same file as text. Refuses a file that isn't UTF-8 too."""
    data = read_model_bytes(folder, rel, max_bytes, report)
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise ModelFileRefused(f"{rel}: not UTF-8 text") from None


# ---------------------------------------------------------------- never committed

def data_file_reason(path: str) -> str | None:
    """Why a path must never be committed: a .pbi/ folder (the data cache and local settings), an .abf file (a model's
    data) or localSettings.json (per-user settings). None when the path is fine."""
    parts = [p for p in path.replace("\\", "/").split("/") if p]
    if any(p.lower() == DATA_FOLDER for p in parts):
        return "inside a .pbi folder (a Power BI data cache and local settings)"
    if parts and parts[-1].lower().endswith(".abf"):
        return "an .abf file (a Power BI model's data)"
    if parts and parts[-1].lower() == "localsettings.json":
        return "localSettings.json (Power BI's per-user settings)"
    return None


def staged_or_tracked_data_files(root: Path) -> tuple[list[str], str | None]:
    """(paths, problem): Power BI data files git tracks or has staged in the repository at root. problem says why
    git couldn't be asked (then paths is empty and the caller must not treat that as clean)."""
    found: list[str] = []
    for args in (["ls-files", "-z"], ["diff", "--cached", "--name-only", "-z"]):
        try:
            out = subprocess.run(["git", *args], cwd=root, capture_output=True, timeout=60)
        except (OSError, subprocess.SubprocessError) as e:
            return [], f"git couldn't run ({e.__class__.__name__})"
        if out.returncode != 0:
            return [], "not a git repository, or git failed"
        for name in out.stdout.decode("utf-8", "replace").split("\0"):
            if name and data_file_reason(name) and name not in found:
                found.append(name)
    return found, None
