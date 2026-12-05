"""Write a generated report only when its content really changed (Connectors step C1b).

governance/report.json, governance/ai_safety_report.json and governance/ai_exposure_report.md are rewritten by every
pipeline run. Their timestamps ("checked_at", the "Generated" line) change every time even when nothing real did, so
git always showed them modified. These helpers compare the new content with the file on disk, leaving out the parts
that change on every run, and write nothing when the rest is the same: the old timestamp stays, and it then says when
the content last changed. A real change is always written, with its new timestamp.

    write_json_if_changed(path, data, ignore_keys)    top-level keys to leave out of the comparison
    write_text_if_changed(path, text, ignore_prefixes) lines starting with these are left out of the comparison

Files are written as UTF-8 bytes with LF line endings (no Windows conversion), whole: a temporary file, then rename.
Both return True when the file was written.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Iterable


def _write_bytes(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.part")
    temporary.write_bytes(text.replace("\r\n", "\n").encode("utf-8"))
    os.replace(temporary, path)


def json_text(data: dict) -> str:
    return json.dumps(data, indent=2, ensure_ascii=False) + "\n"


def write_json_if_changed(path: Path, data: dict, ignore_keys: Iterable[str] = ()) -> bool:
    ignore = set(ignore_keys)
    text = json_text(data)
    if path.exists():
        try:
            raw = path.read_bytes()
            previous = json.loads(raw.decode("utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            previous = None
        if isinstance(previous, dict):
            def kept(d: dict) -> dict:
                return {k: v for k, v in d.items() if k not in ignore}
            # Same content, same layout: leave the file alone. A layout-only difference (an older writer's
            # line endings or indentation) is written once, so the file settles on one form.
            if kept(previous) == kept(data) and json_text(previous).encode("utf-8") == raw:
                return False
    _write_bytes(path, text)
    return True


def write_text_if_changed(path: Path, text: str, ignore_prefixes: Iterable[str] = ()) -> bool:
    prefixes = tuple(ignore_prefixes)

    def kept(t: str) -> list[str]:
        return [line for line in t.replace("\r\n", "\n").split("\n") if not (prefixes and line.startswith(prefixes))]
    if path.exists():
        try:
            raw = path.read_bytes()
            previous = raw.decode("utf-8")
        except (OSError, UnicodeDecodeError):
            previous = None
        if previous is not None and b"\r\n" not in raw and kept(previous) == kept(text):
            return False
    _write_bytes(path, text)
    return True
