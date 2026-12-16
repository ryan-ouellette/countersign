"""What a Power BI model item may send to AI, as labelled pieces (Connectors C6, commit 1).

The drafter (commit 2) wraps each Piece in the gateway's Item and the gateway decides what leaves: the allow-list, the
audience's ceiling, the detectors. This module decides what is *built* at all, and at what level:

    model_metadata   the item's kind, table, name, data type, display folder, format string (a measure's; for a dateTime
                     column only whether its format shows dates without a time), hidden or not; its current
                     description (if any); the names, never values, of other columns and measures in the same table; the
                     table's traced source kind, and the dbt model's name only when it links to one. The model's level
    expression       the DAX of a measure or calculated column after strip_expression (policy expression_text): the
                     model's level when literals are stripped, at least confidential when they are kept

Never built, so there is nothing a level could lift: M text (the reader keeps only its fingerprint), connection details,
server and object names from M, file paths, parameter values, RLS filter text, role members, entered-data rows, data or
sample values. A table whose source has a person inside it sends nothing about its source. Every text is checked against
the identity patterns again: a match makes that piece restricted, whatever the model's level. An item whose own name, or
whose table's name, has a person inside it isn't built at all.

Plain code: no network, nothing from the AI side (the core never imports the gateway).
"""

from __future__ import annotations

from dataclasses import dataclass

from .ai_policy import EXPRESSION_TEXT_CHOICES, STRIP_COMMENTS, STRIP_LITERALS
from .model_levels import LEVELS, ModelLevel
from .pbip_model import Column, Measure, Model, Table

MODEL_METADATA = "model_metadata"
EXPRESSION = "expression"
KINDS = (MODEL_METADATA, EXPRESSION)
LITERAL_PLACEHOLDER = '"…"'
DEFAULT_NEIGHBOUR_NAMES = 50
KEPT_LITERALS_FLOOR = "confidential"   # an expression that keeps its literals counts as at least this


@dataclass(frozen=True)
class Piece:
    kind: str
    text: str
    source: str                    # the item's key, with #description, #names, #source or #expression
    sensitivity: str | None        # None: unclassified
    label: str


@dataclass(frozen=True)
class ItemPieces:
    key: str
    pieces: tuple[Piece, ...]
    refused: str | None = None     # set: nothing about this item is built, and why (safe to show)


# ---------------------------------------------------------------- DAX

def strip_expression(text: str, mode: str) -> str:
    """A DAX formula with its comments removed (always) and, in strip_literals_and_comments, each string literal
    replaced by "…". 'Table name' and [Column] are names and stay. A doubled quote inside a literal or name is part
    of it. An unclosed literal or comment runs to the end, so nothing after it leaks."""
    if mode not in EXPRESSION_TEXT_CHOICES:
        raise ValueError(f"expression_text must be one of {', '.join(EXPRESSION_TEXT_CHOICES)}")
    out: list[str] = []
    i, n = 0, len(text)
    while i < n:
        ch = text[i]
        two = text[i:i + 2]
        if two in ("//", "--"):                                   # line comment
            end = text.find("\n", i)
            i = n if end == -1 else end
            continue
        if two == "/*":                                           # block comment
            end = text.find("*/", i + 2)
            i = n if end == -1 else end + 2
            out.append(" ")
            continue
        if ch == '"':                                             # string literal, "" inside
            j = i + 1
            while j < n:
                if text[j] == '"':
                    if j + 1 < n and text[j + 1] == '"':
                        j += 2
                        continue
                    break
                j += 1
            literal = text[i:j + 1]
            out.append(LITERAL_PLACEHOLDER if mode == STRIP_LITERALS else literal)
            i = j + 1
            continue
        if ch in ("'", "["):                                      # a table name or a column/measure reference
            close = "'" if ch == "'" else "]"
            j = i + 1
            while j < n:
                if text[j] == close:
                    if j + 1 < n and text[j + 1] == close:
                        j += 2
                        continue
                    break
                j += 1
            out.append(text[i:j + 1])
            i = j + 1
            continue
        out.append(ch)
        i += 1
    lines = ["".join(line).rstrip() for line in "".join(out).splitlines()]
    return "\n".join(line for line in lines if line.strip()).strip()


def expression_level(level: ModelLevel, mode: str) -> str | None:
    """The level of a stripped expression: the model's when literals are stripped; at least confidential when kept."""
    piece_level = level.piece_level
    if mode == STRIP_COMMENTS:
        if piece_level is None:
            return None                                           # unclassified already counts as at least confidential
        return piece_level if LEVELS.index(piece_level) >= LEVELS.index(KEPT_LITERALS_FLOOR) else KEPT_LITERALS_FLOOR
    return piece_level


# ---------------------------------------------------------------- one item

def _yes(flag: bool) -> str:
    return "yes" if flag else "no"


def item_pieces(model: Model, table: Table, item: Table | Column | Measure, level: ModelLevel, expression_text: str,
                patterns, dbt_link: str | None = None, neighbour_names: int = DEFAULT_NEIGHBOUR_NAMES) -> ItemPieces:
    """The pieces one item may send. item is the table itself, or one of its columns or measures. dbt_link: the dbt
    model the table links to by name (C5's link), if any. patterns: the identity patterns (service_scan)."""
    key = item.key
    if level.problem:
        return ItemPieces(key, (), level.problem)
    if level.level == "restricted":
        return ItemPieces(key, (), "the model's level is restricted: nothing from it reaches AI")
    if patterns.found_in(model.folder.name) or patterns.found_in(model.key):
        return ItemPieces(key, (), "the model's name has a person inside it, so nothing from it may be sent")
    if table.name in model.restricted_names or item.name in model.restricted_names or patterns.found_in(key):
        return ItemPieces(key, (), "its name has a person inside it, so nothing about it may be sent")
    meta_level = level.piece_level
    pieces: list[Piece] = []

    def add(kind: str, text: str, source: str, label: str, sensitivity: str | None = meta_level) -> None:
        if not text:
            return
        if patterns.found_in(text):
            sensitivity = "restricted"                            # a person inside: withheld whatever the level
        pieces.append(Piece(kind, text, source, sensitivity, label))

    label = f"Item {key}"
    if isinstance(item, Table):
        kind_line = f"table {item.name}; {item.kind}; hidden: {_yes(item.hidden)}"
    elif isinstance(item, Column):
        kind_line = (f"column {table.name}[{item.name}]; data type: {item.data_type or 'not set'}; "
                     f"display folder: {item.display_folder or 'none'}; hidden: {_yes(item.hidden)}"
                     + ("; calculated column" if item.calculated else "")
                     + ("; holds dates only, no time of day" if item.holds_dates_only else ""))
    else:
        kind_line = (f"measure {table.name}[{item.name}]; format string: {item.format_string or 'none'}; "
                     f"display folder: {item.display_folder or 'none'}; hidden: {_yes(item.hidden)}")
    add(MODEL_METADATA, kind_line, key, label)
    if item.description:
        add(MODEL_METADATA, f"Current description: {item.description}",
            f"{key}#description", label)

    others = [c.name for c in table.columns if c is not item and c.name not in model.restricted_names]
    measures = [m.name for m in table.measures if m is not item and m.name not in model.restricted_names]
    names = (others + measures)[:max(0, neighbour_names)]
    if names:
        shown_columns = [n for n in names if n in others]
        shown_measures = [n for n in names if n in measures]
        text = f"Other names in table {table.name}: columns: {', '.join(shown_columns) or 'none'}"
        text += f"; measures: {', '.join(shown_measures) or 'none'}"
        add(MODEL_METADATA, text, f"{table.key}#names", label)

    if not table.source_restricted:
        source = f"Source of table {table.name}: {table.source.kind}"
        if dbt_link:
            source += f"; dbt model {dbt_link}"
        add(MODEL_METADATA, source, f"{table.key}#source", label)

    formula = item.expression if isinstance(item, (Column, Measure)) else None
    if formula:
        stripped = strip_expression(formula, expression_text)
        if stripped:
            add(EXPRESSION, stripped, f"{key}#expression", label, expression_level(level, expression_text))
    return ItemPieces(key, tuple(pieces))


def model_items(model: Model) -> list[tuple[Table, Table | Column | Measure]]:
    """Every item of a model, with its table: each table, then its columns, then its measures."""
    found = []
    for t in model.tables:
        found.append((t, t))
        found += [(t, c) for c in t.columns]
        found += [(t, m) for m in t.measures]
    return found
