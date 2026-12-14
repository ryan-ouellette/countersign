"""A small reader for TMDL, the text format Power BI Desktop saves a semantic model in (Connectors C5).

TMDL nests by tabs. Each object is a line "kind Name" (a name with spaces is quoted: 'Order Count'), optionally followed
by "= expression"; its properties are one tab deeper ("dataType: int64", or a word alone for true, "isHidden"); its
description is the "///" lines right above it. An expression continues on the lines below, two tabs deeper than the line
that starts it, or between ``` fences. For example (made up):

    table Sales
    	/// Revenue from completed orders, in US dollars.
    	measure 'Net Revenue' = SUM(Sales[Amount])
    		formatString: \\$#,0.00
    		displayFolder: Revenue
    	partition Sales = m
    		mode: import
    		source =
    				let Source = Sql.Database("sql.contoso.example", "SalesDW") in Source

parse(text, file) gives the objects in a file as Nodes. It doesn't know every object kind Microsoft has: any
"kind Name" line is kept as an object of that kind. A line it can't place (indented too deep, indented with spaces, an
unfinished quoted name or fence, a description above nothing, a property outside an object) raises TmdlError with the
file and line, so the whole file is "not checked" and nothing in it can pass. It never evaluates anything.

Plain text handling only: no network, no data, nothing from the AI side.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

FENCE = "```"
_WORD = re.compile(r"([A-Za-z][A-Za-z0-9_]*)(.*)\Z", re.S)
NO_NAME_KINDS = {"calculationGroup", "model"}        # may stand alone on a line ("calculationGroup")
FLAG_TRUE = True


class TmdlError(Exception):
    def __init__(self, file: str, line: int, message: str):
        super().__init__(f"{file} line {line}: {message}")
        self.file, self.line, self.message = file, line, message


@dataclass
class Node:
    kind: str
    name: str | None
    file: str
    line: int                                   # 1-based line of the declaration
    indent: int
    value: str | None = None                    # what follows "=" (an expression, or "m" for a partition)
    description: str | None = None
    description_lines: tuple[int, int] | None = None   # first and last line of the /// block
    props: dict[str, str | bool] = field(default_factory=dict)
    prop_lines: dict[str, int] = field(default_factory=dict)
    children: list["Node"] = field(default_factory=list)
    end_line: int = 0                           # last line that belongs to the object (its children included)

    def child(self, kind: str) -> list["Node"]:
        return [c for c in self.children if c.kind == kind]

    def prop(self, name: str) -> str | bool | None:
        return self.props.get(name)


def parse_name(text: str, file: str, line: int) -> tuple[str, str]:
    """(name, the rest) from the start of text: 'Quoted Name' ('' for a quote inside) or a word up to a space or =."""
    if text.startswith("'"):
        out, i = [], 1
        while i < len(text):
            ch = text[i]
            if ch == "'":
                if text[i + 1:i + 2] == "'":
                    out.append("'")
                    i += 2
                    continue
                return "".join(out), text[i + 1:]
            out.append(ch)
            i += 1
        raise TmdlError(file, line, "a quoted name isn't closed")
    m = re.match(r"[^\s=]+", text)
    if not m:
        raise TmdlError(file, line, "a name was expected")
    return m.group(0), text[m.end():]


def unquote(value: str) -> str:
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        q = value[0]
        return value[1:-1].replace(q + q, q)
    return value


def _tabs(raw: str) -> int:
    n = 0
    while n < len(raw) and raw[n] == "\t":
        n += 1
    return n


def _expression(first: str, lines: list[str], i: int, decl_indent: int, file: str) -> tuple[str, int]:
    """The expression that starts after "=" on line i (0-based): (text, index of its last line)."""
    first = first.strip()
    if first.startswith(FENCE):
        body = first[len(FENCE):]
        if body.rstrip().endswith(FENCE) and len(body.strip()) >= len(FENCE):
            return body.rstrip()[:-len(FENCE)].strip(), i
        collected = [body] if body.strip() else []
        j = i + 1
        while j < len(lines):
            if lines[j].strip() == FENCE:
                return _dedent(collected), j
            collected.append(lines[j])
            j += 1
        raise TmdlError(file, i + 1, "a ``` fenced expression isn't closed")
    collected: list[str] = []
    last = i
    j = i + 1
    while j < len(lines):
        raw = lines[j]
        if not raw.strip():
            collected.append("")
            j += 1
            continue
        if _tabs(raw) >= decl_indent + 2:
            collected.append(raw)
            last = j
            j += 1
            continue
        break
    collected = collected[:last - i]                  # no blank lines after the last expression line
    rest = _dedent(collected)
    if first and rest:
        return first + "\n" + rest, last
    return (first or rest), last


def _dedent(rows: list[str]) -> str:
    rows = [r.rstrip("\r") for r in rows]
    widths = [_tabs(r) for r in rows if r.strip()]
    cut = min(widths) if widths else 0
    return "\n".join(r[cut:] if r.strip() else "" for r in rows).strip("\n")


def _has_children(lines: list[str], i: int, indent: int) -> bool:
    """Whether the next non-blank line after line i (0-based) is indented deeper: then a bare word ("database",
    "dataAccessOptions", "calculationGroup") is an object without a name, not a flag."""
    for raw in lines[i + 1:]:
        if raw.strip():
            return _tabs(raw) > indent
    return False


def parse(text: str, file: str) -> list[Node]:
    """The top-level objects of one TMDL file. Raises TmdlError on a line it can't place."""
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    top: list[Node] = []
    stack: list[Node] = []
    desc: list[str] = []
    desc_start = 0
    i = 0
    while i < len(lines):
        raw = lines[i]
        number = i + 1
        if not raw.strip():
            if desc:
                raise TmdlError(file, desc_start, "a /// description isn't followed by the object it describes")
            i += 1
            continue
        indent = _tabs(raw)
        rest = raw[indent:].rstrip()
        if rest.startswith(" "):
            raise TmdlError(file, number, "indented with spaces (TMDL indents with tabs)")
        if rest.startswith("///"):
            if not desc:
                desc_start = number
            text_part = rest[3:]
            desc.append(text_part[1:] if text_part.startswith(" ") else text_part)
            i += 1
            continue
        while stack and stack[-1].indent >= indent:
            stack.pop()
        parent = stack[-1] if stack else None
        if (parent is None and indent > 0) or (parent is not None and indent > parent.indent + 1):
            raise TmdlError(file, number, "indented deeper than the object it belongs to")
        m = _WORD.match(rest)
        if not m:
            raise TmdlError(file, number, "expected a property or an object")
        word, tail = m.group(1), m.group(2)

        if tail.startswith(":"):                                   # property: value
            if parent is None:
                raise TmdlError(file, number, f"property {word} outside any object")
            if desc:
                raise TmdlError(file, desc_start, "a /// description above a property")
            parent.props[word] = tail[1:].strip()
            parent.prop_lines[word] = number
            parent.end_line = number
            i += 1
            continue
        if not tail.strip() and word not in NO_NAME_KINDS and not _has_children(lines, i, indent):   # a flag: true
            if parent is None:
                raise TmdlError(file, number, f"property {word} outside any object")
            if desc:
                raise TmdlError(file, desc_start, "a /// description above a property")
            parent.props[word] = FLAG_TRUE
            parent.prop_lines[word] = number
            parent.end_line = number
            i += 1
            continue
        if tail.lstrip().startswith("="):                           # property = expression
            if parent is None:
                raise TmdlError(file, number, f"property {word} outside any object")
            if desc:
                raise TmdlError(file, desc_start, "a /// description above a property")
            value, last = _expression(tail.lstrip()[1:], lines, i, indent, file)
            parent.props[word] = value
            parent.prop_lines[word] = number
            parent.end_line = last + 1
            # such a property may carry its own properties one tab deeper ("linguisticMetadata =" then
            # "contentType: json"): they belong to it, kept as a child of the same kind
            holder = Node(word, None, file, number, indent, value=value, end_line=last + 1)
            parent.children.append(holder)
            stack.append(holder)
            i = last + 1
            continue

        # an object: kind Name [= value]
        name: str | None = None
        after = tail.strip()
        if word == "ref":
            m2 = re.match(r"([A-Za-z][A-Za-z0-9_]*)\s+(.*)\Z", after)
            if not m2:
                raise TmdlError(file, number, "ref needs a kind and a name")
            ref_name, after = parse_name(m2.group(2), file, number)
            name = f"{m2.group(1)} {ref_name}"
            after = after.strip()
        elif after:
            name, after = parse_name(after, file, number)
            after = after.strip()
        node = Node(word, name, file, number, indent)
        last = i
        if after:
            if not after.startswith("="):
                raise TmdlError(file, number, f"unexpected text after the name of {word} {name}")
            node.value, last = _expression(after[1:], lines, i, indent, file)
        if desc:
            node.description = "\n".join(desc).strip()
            node.description_lines = (desc_start, number - 1)
            desc = []
        node.end_line = last + 1
        (parent.children if parent else top).append(node)
        stack.append(node)
        i = last + 1
    if desc:
        raise TmdlError(file, desc_start, "a /// description at the end of the file describes nothing")
    for node in top:
        _close(node)
    return top


def _close(node: Node) -> int:
    end = node.end_line
    for c in node.children:
        end = max(end, _close(c))
    node.end_line = end
    return end
