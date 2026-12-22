"""R-060 check 3, the automatic part (Connectors C8c, commit 3; docs/plans/catalog_links.md section 9): does a measure's
formula and format fit the catalog metric it links to? No AI, no file, no catalog and no ledger: plain values in, words out.

    fit(model, measure, calculation_type, unit)   Fit: what doesn't fit, what can't be told, and what does
    formula_kind(model, measure)                  the formula's outermost calculation: SUM, COUNT, AVERAGE, MIN, MAX or RATIO
    calculation(model, measure)                   the same, with the columns it is over ([amount], not the ones it filters by)
    format_kind(format_string)                    what a format string shows: dollars, another currency, percentage, whole ...

Only a clear mismatch fails. Everything this reader doesn't know (variables, IF, SWITCH, an iterator over a mixed formula, a
type, unit or format not in the tables below) is Unclear, which the caller reports as not checked, never as passed. Whether
the definition's words match the formula is a person's judgement, never made here. Reasons name kinds of calculation, never
the formula or anything in it.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field

MAX_STEPS = 10                    # measures followed from one formula
MAX_NESTING = 60                  # brackets and functions inside each other
SUM, COUNT, AVERAGE, MIN, MAX, RATIO = "SUM", "COUNT", "AVERAGE", "MIN", "MAX", "RATIO"
WORDS = {SUM: "a sum", COUNT: "a count", AVERAGE: "an average", MIN: "a minimum", MAX: "a maximum", RATIO: "a ratio"}
TYPES = {"SUM": SUM, "COUNT": COUNT, "AVERAGE": AVERAGE, "MIN": MIN, "MAX": MAX, "RATIO": RATIO, "PERCENTAGE": RATIO}
SIMPLE = {"SUM": SUM, "COUNT": COUNT, "COUNTA": COUNT, "COUNTROWS": COUNT, "DISTINCTCOUNT": COUNT, "AVERAGE": AVERAGE,
          "MIN": MIN, "MAX": MAX}
ITERATORS = {"SUMX": SUM, "AVERAGEX": AVERAGE, "MINX": MIN, "MAXX": MAX}

DOLLARS, OTHER_CURRENCY, PERCENT, WHOLE = "dollars", "another currency", "a percentage", "a whole number"
UNITS = {"DOLLARS": DOLLARS, "PERCENTAGE": PERCENT, "COUNT": WHOLE}
UNIT_WORDS = {"DOLLARS": "dollars", "PERCENTAGE": "a percentage", "COUNT": "a count"}

TOKEN = re.compile(r"""(?P<skip>\s+|//[^\n]*|--[^\n]*|/\*.*?(?:\*/|\Z))
    |(?P<text>"(?:[^"]|"")*")|(?P<table>'(?:[^']|'')*')|(?P<ref>\[(?:[^\]]|\]\])*\])
    |(?P<number>\d+(?:\.\d*)?(?:[eE][+-]?\d+)?|\.\d+)|(?P<word>[^\W\d][\w.]*)
    |(?P<op><=|>=|<>|==|&&|\|\||[-+*/^=<>&(),{}])|(?P<bad>.)""", re.S | re.X)
Token = tuple[str, str]                          # (kind, text)


class Unclear(Exception):
    """The formula or format can't be told apart from another kind: not checked. The message is safe to show."""


@dataclass
class Fit:
    wrong: list[str] = field(default_factory=list)
    unclear: list[str] = field(default_factory=list)
    right: list[str] = field(default_factory=list)


# ---------------------------------------------------------------- the formula

def _tokens(text: str) -> list[Token]:
    found = [(m.lastgroup, m.group()) for m in TOKEN.finditer(text) if m.lastgroup != "skip"]
    if any(kind == "bad" for kind, _ in found):
        raise Unclear("the formula couldn't be read")
    return found


def _depths(tokens: list[Token]) -> list[int]:
    """How many brackets each token is inside; a bracket itself counts as outside its own pair."""
    out, depth = [], 0
    for kind, text in tokens:
        if kind == "op" and text in ")}":
            depth -= 1
            if depth < 0:
                raise Unclear("the formula couldn't be read")
        out.append(depth)
        if kind == "op" and text in "({":
            depth += 1
    if depth:
        raise Unclear("the formula couldn't be read")
    return out


def _arguments(tokens: list[Token]) -> list[list[Token]]:
    parts: list[list[Token]] = [[]]
    for token, depth in zip(tokens, _depths(tokens)):
        if token == ("op", ",") and depth == 0:
            parts.append([])
        else:
            parts[-1].append(token)
    return parts


def _fixed(tokens: list[Token]) -> bool:
    """Only numbers and arithmetic: nothing that comes from the data."""
    return bool(tokens) and all(kind in ("number", "op") for kind, _ in tokens)


class _Reader:
    def __init__(self, model):
        self.measures = {m.name.lower(): m for m in model.measures}
        self.columns = {(t.name.lower(), c.name.lower()) for t in model.tables for c in t.columns}
        self.followed: list[str] = []
        self.over: set[str] = set()              # the columns inside SUM, COUNT and the like

    def measure(self, measure) -> str:
        if measure.key in self.followed:
            raise Unclear("measures refer to each other in a circle")
        if len(self.followed) > MAX_STEPS:
            raise Unclear(f"the formula follows more than {MAX_STEPS} other measures")
        self.followed.append(measure.key)
        kind = self.kind(_tokens(measure.expression or ""), 0)
        self.followed.pop()
        return kind

    def _measure_named(self, tokens: list[Token]):
        """The measure a reference names ([Name] or Table[Name]), or None when it is a column or unknown."""
        name = tokens[-1][1][1:-1].replace("]]", "]").lower()
        if len(tokens) == 2:
            table = tokens[0][1]
            table = table[1:-1].replace("''", "'") if tokens[0][0] == "table" else table
            if (table.lower(), name) in self.columns:
                return None
        return self.measures.get(name)

    def _plain_row(self, tokens: list[Token]) -> bool:
        """An iterator's row formula of columns, numbers, + - * and RELATED only."""
        columns = 0
        for i, (kind, text) in enumerate(tokens):
            after = tokens[i + 1] if i + 1 < len(tokens) else ("", "")
            if kind == "ref":
                named = tokens[i - 1:i + 1] if i and tokens[i - 1][0] in ("table", "word") else tokens[i:i + 1]
                if self._measure_named(named) is not None:
                    return False
                columns += 1
            elif kind in ("table", "word"):
                if after[0] != "ref" and not (text.upper() == "RELATED" and after == ("op", "(")):
                    return False
            elif not (kind == "number" or (kind == "op" and text in ("+", "-", "*", "(", ")"))):
                return False
        return columns > 0

    def kind(self, tokens: list[Token], nesting: int) -> str:
        if nesting > MAX_NESTING:
            raise Unclear("the formula is nested too deeply to read")
        if not tokens:
            raise Unclear("the measure has no formula")
        if tokens[0][0] == "word" and tokens[0][1].upper() in ("VAR", "DEFINE", "EVALUATE"):
            raise Unclear("the formula uses variables")
        depths = _depths(tokens)
        top = [i for i, d in enumerate(depths) if d == 0 and tokens[i][0] == "op" and tokens[i][1] not in "(){}"]
        if any(tokens[i][1] not in "+-*/" for i in top):
            raise Unclear("the formula compares or joins values")
        if any(kind == "word" and text.upper() in ("IN", "NOT") and d == 0 for (kind, text), d in zip(tokens, depths)):
            raise Unclear("the formula compares or joins values")
        signs = [i for i in top if i == 0 or tokens[i - 1][0] == "op" and tokens[i - 1][1] not in ")}"]
        if 0 in signs:
            raise Unclear("the formula starts with a sign")
        joins = [i for i in top if i not in signs]
        adds = [i for i in joins if tokens[i][1] in "+-"]
        if adds:
            edges = [-1, *adds, len(tokens)]
            terms = [tokens[a + 1:b] for a, b in zip(edges, edges[1:])]
            if any(_fixed(t) for t in terms) or {self.kind(t, nesting + 1) for t in terms} != {SUM}:
                raise Unclear("the formula adds or subtracts parts that aren't all sums")
            return SUM
        if joins:
            if tokens[joins[-1]][1] == "*":
                raise Unclear("the formula multiplies its result")
            return self._ratio(tokens[joins[-1] + 1:])
        if tokens[0] == ("op", "(") and all(d for d in depths[1:-1]) and tokens[-1] == ("op", ")"):
            return self.kind(tokens[1:-1], nesting + 1)
        if tokens[-1][0] == "ref" and (len(tokens) == 1 or len(tokens) == 2 and tokens[0][0] in ("table", "word")):
            measure = self._measure_named(tokens)
            if measure is None:
                raise Unclear("the formula refers to something that isn't a measure of this model")
            return self.measure(measure)
        if (tokens[0][0] == "word" and len(tokens) > 2 and tokens[1] == ("op", "(") and tokens[-1] == ("op", ")")
                and all(d for d in depths[2:-1])):
            return self._function(tokens[0][1].upper(), _arguments(tokens[2:-1]), nesting)
        raise Unclear("the formula's calculation isn't one this check knows")

    def _ratio(self, below: list[Token]) -> str:
        if _fixed(below):
            raise Unclear("the formula divides by a fixed number")
        return RATIO

    def _note_columns(self, tokens: list[Token]) -> None:
        self.over |= {text[1:-1].replace("]]", "]") for kind, text in tokens if kind == "ref"}

    def _function(self, name: str, args: list[list[Token]], nesting: int) -> str:
        if name in SIMPLE and len(args) == 1:
            self._note_columns(args[0])
            return SIMPLE[name]
        if name in ITERATORS and len(args) == 2:
            if not self._plain_row(args[1]):
                raise Unclear("the formula goes row by row over a mixed formula")
            self._note_columns(args[1])
            return ITERATORS[name]
        if name == "DIVIDE" and len(args) in (2, 3):
            return self._ratio(args[1])
        if name == "CALCULATE":
            return self.kind(args[0], nesting + 1)
        if name in ("IF", "SWITCH"):
            raise Unclear("the formula chooses between results")
        raise Unclear("the formula's calculation isn't one this check knows")


def formula_kind(model, measure) -> str:
    """The outermost calculation of a measure, following the measures it only passes on. Raises Unclear."""
    return _Reader(model).measure(measure)


def calculation(model, measure) -> tuple[str, set[str]]:
    """(formula_kind, the names of the columns it is over; none for a ratio or a count of rows). Raises Unclear."""
    reader = _Reader(model)
    kind = reader.measure(measure)
    return kind, set() if kind == RATIO else reader.over


# ---------------------------------------------------------------- the format

def format_kind(format_string: str | None) -> str:
    """What a format string shows, from its first section (positive numbers). Raises Unclear."""
    if not (format_string or "").strip():
        raise Unclear("the measure has no format string")
    text = format_string.strip()
    named = {"currency": DOLLARS, "percent": PERCENT}.get(text.lower())
    if named:
        return named
    shown, bare, i = "", "", 0                    # everything shown; only what isn't quoted or escaped
    while i < len(text) and text[i] != ";":
        if text[i] == "\\":
            shown += text[i + 1:i + 2]
            i += 2
        elif text[i] == '"':
            end = text.find('"', i + 1)
            end = len(text) if end == -1 else end
            shown += text[i + 1:end]
            i = end + 1
        else:
            shown += text[i]
            bare += text[i]
            i += 1
    money = {c for c in shown if unicodedata.category(c) == "Sc"}
    if money and "%" not in shown:
        return DOLLARS if money == {"$"} else OTHER_CURRENCY
    if "%" in shown and not money:
        return PERCENT
    if not money and re.fullmatch(r"[#0]+(,[#0]+)*", bare.strip()):
        return WHOLE
    raise Unclear("the format string doesn't say which unit it shows")


# ---------------------------------------------------------------- both, against the metric

def _known(value, table: dict) -> str | None:
    word = value.strip().upper() if isinstance(value, str) else None
    return word if word in table else None


def fit(model, measure, calculation_type, unit) -> Fit:
    """calculation_type and unit: the catalog's own words (None: empty or withheld)."""
    found = Fit()
    kind_word = _known(calculation_type, TYPES)
    if kind_word is None:
        found.unclear.append("the metric's calculation type is empty, or not one this check knows")
    else:
        wanted = TYPES[kind_word]
        try:
            kind = formula_kind(model, measure)
        except Unclear as e:
            found.unclear.append(str(e))
        else:
            if kind == wanted:
                found.right.append(WORDS[wanted])
            elif (wanted, kind) == (AVERAGE, RATIO):
                found.unclear.append("the metric is an average and the formula a ratio: many averages are written that way")
            else:
                found.wrong.append(f"the metric is {WORDS[wanted]}, the formula is {WORDS[kind]}")
    unit_word = _known(unit, UNITS)
    if unit_word is None:
        found.unclear.append("the metric's unit is empty, or not one this check knows")
        return found
    try:
        shown = format_kind(measure.format_string)
    except Unclear as e:
        found.unclear.append(str(e))
        return found
    if shown == UNITS[unit_word]:
        found.right.append(f"shown as {shown}")
    elif shown in (DOLLARS, PERCENT):
        found.wrong.append(f"the metric's unit is {UNIT_WORDS[unit_word]}, the format shows {shown}")
    elif shown == OTHER_CURRENCY and unit_word != "DOLLARS":
        found.wrong.append(f"the metric's unit is {UNIT_WORDS[unit_word]}, the format shows a currency")
    else:
        found.unclear.append(f"the metric's unit is {UNIT_WORDS[unit_word]}, and the format shows only {shown}"
                             if shown == WHOLE else "the format shows another currency than dollars")
    return found
