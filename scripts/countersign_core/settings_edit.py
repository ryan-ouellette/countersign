"""Change a setting in a throwaway copy of organization.yml by meaning, not by its exact line. Tests and safety checks only.

Tests used to find and replace exact lines such as "  service_scanner: fixture", so a valid reformat of the file (an
editor's format-on-save, another indentation, a block list instead of [a, b]) or the owner switching the adapter
locally broke them. These helpers find a key by its dotted path in the parsed YAML instead:

    set_value(path, "adapters.service_scanner", "fixture")   replace one value in place: layout and comments kept
    rename_key(path, "adapters.ledger_store", "ledger_stor")  rename one key in place: layout and comments kept
    repeat_key(path, "toggles.built_in_catalog")              write one key a second time (a duplicate, on purpose)
    remove_key(path, "adapters.ledger_store")                 remove one key; the file is written back by PyYAML,
                                                              so comments are lost (no test needs them)
    add_top_level(path, "extra_section", {})                  append a new top-level key

Each refuses to write inside the real project folder: only copies in temporary folders are ever edited (a safety
check keeps every other caller out). Plain YAML only: no network, nothing from the AI side.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

REAL_ROOT = Path(__file__).resolve().parents[2]


class SettingsEditError(Exception):
    """The edit can't be made (the key isn't there, or the file is the real one)."""


def _guard(path: Path) -> Path:
    path = Path(path).resolve()
    if path.is_relative_to(REAL_ROOT):
        raise SettingsEditError(f"settings_edit only changes throwaway copies, never {path.relative_to(REAL_ROOT).as_posix()}")
    return path


def _flow(value: Any) -> str:
    """value written as YAML on one line ({a: 1}, [x, y], 'text', true)."""
    text = yaml.safe_dump({"x": value}, default_flow_style=True, width=1 << 20, allow_unicode=True).strip()
    return text[len("{x: "):-1]


def _find(text: str, dotted: str) -> tuple[yaml.Node, yaml.Node, yaml.Node]:
    """(parent mapping node, key node, value node) for a dotted path."""
    node = yaml.compose(text, Loader=yaml.SafeLoader)
    parent = key = None
    for part in dotted.split("."):
        if not isinstance(node, yaml.MappingNode):
            raise SettingsEditError(f"{dotted}: {part} is not inside a map")
        match = next(((k, v) for k, v in node.value if isinstance(k, yaml.ScalarNode) and k.value == part), None)
        if match is None:
            raise SettingsEditError(f"{dotted}: not found in the settings file")
        parent, (key, node) = node, match
    return parent, key, node


def _end(node: yaml.Node) -> int:
    """Where a value's own text ends. A block collection's end mark runs on to the next key (past newlines and
    comments), so it ends with its last child instead."""
    if isinstance(node, (yaml.MappingNode, yaml.SequenceNode)) and not node.flow_style and node.value:
        last = node.value[-1]
        return _end(last[1] if isinstance(last, tuple) else last)
    return node.end_mark.index


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _write(path: Path, text: str) -> None:
    path.write_text(text, encoding="utf-8")


def _get(data: Any, dotted: str) -> Any:
    for part in dotted.split("."):
        data = data[part]
    return data


def set_value(path: Path, dotted: str, value: Any) -> None:
    """Replace one existing setting's value where it is written; everything else in the file is left as it was."""
    path = _guard(path)
    text = _read(path)
    _, key, node = _find(text, dotted)
    start, end = node.start_mark.index, _end(node)
    empty = isinstance(node, yaml.ScalarNode) and node.value == "" and start == end and not node.style
    if empty or node.start_mark.line != key.end_mark.line:
        # A value written on the lines below its key (a block list or map), or no value at all: write the new one on
        # the key's own line, right after the colon, so it can't be read as a sibling key.
        start = text.index(":", key.end_mark.index) + 1
        end = start if empty else end
        new = " " + _flow(value)
    else:
        new = _flow(value)
    changed = text[:start] + new + text[end:]
    if _get(yaml.safe_load(changed), dotted) != value:
        raise SettingsEditError(f"{dotted}: the edit didn't give the value asked for")
    _write(path, changed)


def rename_key(path: Path, dotted: str, new_name: str) -> None:
    """Rename one key where it is written (its value stays)."""
    path = _guard(path)
    text = _read(path)
    _, key, _ = _find(text, dotted)
    _write(path, text[:key.start_mark.index] + new_name + text[key.end_mark.index:])


def repeat_key(path: Path, dotted: str) -> None:
    """Write one key a second time, right after itself, with the same value: a duplicate key on purpose."""
    path = _guard(path)
    text = _read(path)
    parent, key, node = _find(text, dotted)
    end = _end(node)
    entry = text[key.start_mark.index:end]
    if parent.flow_style:
        insert = f", {entry}"
    else:
        insert = "\n" + " " * key.start_mark.column + entry
    _write(path, text[:end] + insert + text[end:])


def remove_key(path: Path, dotted: str) -> None:
    """Remove one key. The file is written back by PyYAML (comments are lost; layout becomes PyYAML's)."""
    path = _guard(path)
    data = yaml.safe_load(_read(path))
    *parents, last = dotted.split(".")
    holder = _get(data, ".".join(parents)) if parents else data
    if last not in holder:
        raise SettingsEditError(f"{dotted}: not found in the settings file")
    del holder[last]
    _write(path, yaml.safe_dump(data, sort_keys=False, default_flow_style=None, allow_unicode=True))


def add_top_level(path: Path, key: str, value: Any) -> None:
    """Append a new top-level key at the end of the file."""
    path = _guard(path)
    text = _read(path)
    _write(path, text + ("" if text.endswith("\n") else "\n") + f"{key}: {_flow(value)}\n")


def reformat(path: Path) -> None:
    """Rewrite a copy in a different but valid layout: four-space indentation, every list in block style, flow maps
    for small blocks, comments on their own lines. For tests that prove nothing depends on the file's layout."""
    path = _guard(path)
    text = _read(path)
    data = yaml.safe_load(text)
    comments = [line.split("#", 1)[1].strip() for line in text.splitlines() if "#" in line]
    body = yaml.safe_dump({k: v for k, v in data.items() if k not in ("service_scan", "notices")}, sort_keys=False,
                          default_flow_style=False, indent=4, allow_unicode=True)
    flow = "".join(f"{k}: {_flow(data[k])}\n" for k in ("service_scan", "notices") if k in data)
    moved = "".join(f"# {c}\n" for c in comments[:12])
    _write(path, moved + body.replace("\n", "\n    # a moved comment\n", 3) + flow)
