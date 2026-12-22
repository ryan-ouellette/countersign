"""The metric ending (Connectors C8c; docs/plans/catalog_links.md section 7): the last line of a linked measure's description in
the model file, such as "Metric: Candidates targeted (MET-0003)".

Nobody signs an ending and no AI sees one. Countersign builds it from the signed link and the catalog's current name
(pbi_links.py), and apply_model.py writes it after the signed text and one blank line. The model reader splits it off with
split(), so everything that reads a measure's description (the rubric, drafting, evidence, signing) gets the signed part, the body.

    EndingRule(template, id_pattern, written)   catalog.ending, catalog.metric_id.pattern, and the hashes of the endings
                                       Countersign has written (from the write log): one of those is still an ending after the
                                       template or the pattern changes, so a change makes it out of date and voids nothing
        split(text)                    (body, ending or None). Only at the very end, after whitespace, and only when the ID
                                       matches the pattern; text in the middle of a description is never an ending
        ends_like(text)                whether a text ends like one: such a text is never signed or drafted, so a signed
                                       body can't be mistaken for body and ending
        build(name, id)                (the ending, or why there can't be one)

Shape only: nothing here reads the ledger, a catalog or a file, so any part of Countersign may load it.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from functools import lru_cache
from typing import Any, Iterable, Mapping

from .fingerprint import sha256_text

DEFAULT = "Metric: {name} ({id})"
REFUSED = "the text ends like a metric ending; leave it out, Countersign adds it from the signed link"
MAX_TEMPLATE = 100
_PLACE = re.compile(r"\{name\}|\{id\}")


@lru_cache(maxsize=32)
def _pattern(template: str) -> re.Pattern:
    """Body, then ending. The body takes as much as it can, so of two endings in a row only the last is split off."""
    ending = re.escape(template).replace(re.escape("{name}"), r"(?P<name>[^\n]+?)").replace(re.escape("{id}"), r"(?P<id>[^\s()]+)")
    return re.compile(r"(?P<body>[\s\S]*\s|)(?P<ending>" + ending + r")\s*\Z")


def one_line(text: str) -> str:
    return " ".join(text.split())


def _control(text: str) -> bool:
    return any(unicodedata.category(c) in ("Cc", "Zl", "Zp") for c in text)


@dataclass(frozen=True)
class EndingRule:
    template: str = DEFAULT
    id_pattern: str | None = None
    written: frozenset[str] = frozenset()

    def split(self, text: str | None) -> tuple[str | None, str | None]:
        match = _pattern(self.template).match(text) if text else None
        if match is None or (self.id_pattern is not None and not re.search(self.id_pattern, match["id"])):
            return self._split_written(text)
        return match["body"].rstrip() or None, match["ending"]

    def _split_written(self, text: str | None) -> tuple[str | None, str | None]:
        """An ending Countersign wrote under an earlier template: the last words of the last line, by their hash."""
        whole = (text or "").rstrip()
        if not self.written or not whole:
            return text, None
        line = whole.rfind("\n") + 1
        for start in (line + m.start() for m in re.finditer(r"\S+", whole[line:])):
            if sha256_text(one_line(whole[start:])) in self.written:
                return whole[:start].rstrip() or None, whole[start:]
        return text, None

    def ends_like(self, text: str | None) -> bool:
        return self.split(text)[1] is not None

    def build(self, name: str, metric_id: str) -> tuple[str | None, str | None]:
        if _control(name) or _control(metric_id):
            return None, "the metric's name or ID has a line break or an invisible character"
        # one pass over the template, so a name that holds "{id}" is left as it is
        ending = _PLACE.sub(lambda m: one_line(name) if m[0] == "{name}" else metric_id, self.template)
        if EndingRule(self.template, self.id_pattern).split(f"Text.\n\n{ending}") != ("Text.", ending):
            return None, "the metric's name or ID can't be told apart from a description's own text"
        return ending, None


def rule_from(block: Mapping[str, Any], written: Iterable[str] = ()) -> EndingRule:
    """From the catalog: block of organization.yml. written: model_write_log.endings_written()."""
    return EndingRule(block["ending"], block["metric_id"]["pattern"], frozenset(written))


def template_problem(template: Any) -> str | None:
    """Why a catalog.ending can't be used."""
    if not isinstance(template, str) or not template or len(template) > MAX_TEMPLATE:
        return f"must be text of up to {MAX_TEMPLATE} characters"
    if template.count("{name}") != 1 or template.count("{id}") != 1 or re.search(r"[{}]", _PLACE.sub("", template)):
        return "must hold {name} and {id} exactly once each, and no other braces"
    if _control(template) or template != one_line(template):
        return "must be one line, with no double spaces and no space at either end"
    start = template[:min(template.index("{name}"), template.index("{id}"))]
    if len(re.findall(r"[^\W\d_]", start)) < 2:
        return "must start with a word, such as Metric:, so an ending can be told apart from a description"
    if "}{" in template or EndingRule(template).build("Net revenue", "MET-0101")[0] is None:
        return "must keep {name} and {id} apart, as in \"Metric: {name} ({id})\""
    return None


def add_to(body: str | None, ending: str | None) -> str | None:
    """A whole description: the body, one blank line, the ending."""
    return "\n\n".join(x for x in (body, ending) if x) or None
