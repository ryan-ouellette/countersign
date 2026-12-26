"""The lineage graph (lineage step L1, R-051): nodes, edges, and the walk from a table back to where its data comes from.

    Graph              nodes and edges. An edge goes from a source to what is built on it. Adding the same thing twice, in any
                       order, gives the same graph, and as_dict() sorts everything, so the same inputs give the same bytes
    trace(...)         every branch of one table, followed back to its end
    status_of(...)     one of the six statuses, from those ends

A branch ends in one of five ways: recorded (a loaded file, or a file kept in git), declared (a source an organization
declared, with no record behind it), broken (Countersign looked and nothing builds it), unknown (Countersign couldn't look)
or typed (typed in, or calculated from nothing else). A loop, a branch longer than max_hops, and a node nothing is known
about are all unknown, so none of them can end well.

Plain values only: no file, no network, nothing from the AI side. What a node may be called is decided by lineage_readers.py;
nothing here adds an address.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Iterable

RECORDED, DECLARED_END, BROKEN_END, UNKNOWN_END, TYPED = "recorded", "declared", "broken", "unknown", "typed"

TRACED, DECLARED, PARTLY = "Traced", "Declared source", "Partly traced"
BROKEN, NO_SOURCE, COULDNT = "Broken chain", "No source", "Couldn't check"
STATUSES = (TRACED, PARTLY, DECLARED, BROKEN, NO_SOURCE, COULDNT)

# How an edge is known
BY_RECORD, BY_QUERY, BY_DECLARATION = "recorded", "read from the query", "declared"


@dataclass(frozen=True, order=True)
class End:
    """How one branch ends at a node."""
    state: str
    reason: str                        # safe to show
    gap: str = ""                      # what is missing, for the to-do cards: table, file, web, personal, model, reader, read, share, or nothing


@dataclass(frozen=True)
class Node:
    key: str
    kind: str                          # "Power BI table", "dbt model", "warehouse table", "file", "web", "declared source"...
    label: str                         # safe to show
    ends: tuple[End, ...] = ()
    fingerprint: str | None = None     # of its definition, for telling what changed between two graphs (R-064, later)
    source: str | None = None          # the organization's word for this kind of source (lineage.labels)
    owner: str | None = None           # a role or team
    personal: bool = False             # in a personal location: never named, never declared
    native: bool = False               # a Power BI table read through native SQL

    def as_dict(self) -> dict:
        out = {"key": self.key, "kind": self.kind, "label": self.label,
               "ends": [{"state": e.state, "reason": e.reason, **({"gap": e.gap} if e.gap else {})} for e in self.ends]}
        for name in ("fingerprint", "source", "owner"):
            if getattr(self, name):
                out[name] = getattr(self, name)
        for name in ("personal", "native"):
            if getattr(self, name):
                out[name] = True
        return out


@dataclass(frozen=True, order=True)
class Edge:
    source: str
    target: str
    kind: str                          # reads, writes, builds, loads, exports, declares, calculated from
    evidence: str                      # BY_RECORD, BY_QUERY or BY_DECLARATION
    reader: str                        # which reader found it


def _first(a: str | None, b: str | None) -> str | None:
    """The same choice whichever is added first."""
    return min(a, b) if a and b else a or b


class Graph:
    def __init__(self) -> None:
        self.nodes: dict[str, Node] = {}
        self.edges: set[Edge] = set()
        self._up: dict[str, set[str]] = {}

    def add(self, node: Node) -> str:
        have = self.nodes.get(node.key)
        if have is not None and have != node:
            node = Node(node.key, _first(have.kind, node.kind), _first(have.label, node.label),
                        tuple(sorted(set(have.ends) | set(node.ends))), _first(have.fingerprint, node.fingerprint),
                        _first(have.source, node.source), _first(have.owner, node.owner), have.personal or node.personal,
                        have.native or node.native)
        self.nodes[node.key] = replace(node, ends=tuple(sorted(set(node.ends))))
        return node.key

    def end(self, key: str, *ends: End) -> None:
        self.add(replace(self.nodes[key], ends=self.nodes[key].ends + ends))

    def link(self, source: str, target: str, kind: str, evidence: str, reader: str) -> None:
        self.edges.add(Edge(source, target, kind, evidence, reader))
        self._up.setdefault(target, set()).add(source)

    def upstream(self, key: str) -> list[str]:
        return sorted(self._up.get(key, ()))

    def as_dict(self) -> dict:
        return {"nodes": [self.nodes[k].as_dict() for k in sorted(self.nodes)],
                "edges": [{"from": e.source, "to": e.target, "kind": e.kind, "evidence": e.evidence, "reader": e.reader}
                          for e in sorted(self.edges)]}


@dataclass(frozen=True)
class Reached:
    """One branch's end, and the node it ends at."""
    end: End
    node: Node


@dataclass(frozen=True)
class Trace:
    ends: tuple[Reached, ...]
    declared: tuple[Node, ...] = ()    # every declared source behind it, also behind a recorded file
    personal: bool = False
    hops: int = 0


def _has_loop(graph: Graph, keys: set[str]) -> bool:
    waiting = {k: sum(1 for s in graph.upstream(k) if s in keys) for k in keys}
    down: dict[str, list[str]] = {}
    for k in keys:
        for s in graph.upstream(k):
            if s in keys:
                down.setdefault(s, []).append(k)
    ready = [k for k, n in waiting.items() if n == 0]
    done = 0
    while ready:
        done += 1
        for k in down.get(ready.pop(), ()):
            waiting[k] -= 1
            if waiting[k] == 0:
                ready.append(k)
    return done < len(keys)


def trace(graph: Graph, start: str, max_hops: int) -> Trace:
    """Every end behind `start`. Each node is looked at once, so a loop can't run on."""
    distance = {start: 0}
    queue = [start]
    ends: list[Reached] = []
    finished: set[str] = set()                               # a recorded end: a declared source behind it adds nothing to follow
    for key in queue:
        node = graph.nodes[key]
        ends += [Reached(e, node) for e in node.ends]
        if any(e.state == RECORDED for e in node.ends):
            finished.add(key)
        above = [s for s in graph.upstream(key) if key not in finished or graph.nodes[s].kind != "declared source"]
        if not above and not node.ends:
            ends.append(Reached(End(UNKNOWN_END, "nothing is known about where it comes from"), node))
        if above and distance[key] >= max_hops:
            ends.append(Reached(End(UNKNOWN_END, f"more than {max_hops} steps back (lineage.max_hops)"), node))
            continue
        for s in above:
            if s not in distance:
                distance[s] = distance[key] + 1
                queue.append(s)
    if _has_loop(graph, set(distance)):
        ends.append(Reached(End(UNKNOWN_END, "its sources refer to each other in a loop"), graph.nodes[start]))
    behind = {k for k in distance if graph.nodes[k].kind == "declared source"}
    behind |= {s for k in finished for s in graph.upstream(k) if graph.nodes[s].kind == "declared source"}
    return Trace(tuple(sorted(set(ends), key=lambda r: (r.end, r.node.key))), tuple(graph.nodes[k] for k in sorted(behind)),
                 any(graph.nodes[k].personal for k in distance), max(distance.values()))


def status_of(ends: Iterable[End], typed_is_fine: bool = True) -> str:
    """One status for a table from how its branches end. typed_is_fine: model_checks.lineage.no_source is "note", so a
    typed-in list merged with traced data doesn't spoil it; with "fail" it does."""
    states = {e.state for e in ends}
    if not states:
        return COULDNT
    if states == {TYPED}:
        return NO_SOURCE
    bad = states & {BROKEN_END, UNKNOWN_END}
    if states & {RECORDED, DECLARED_END}:
        if bad or (TYPED in states and not typed_is_fine):
            return PARTLY
        return DECLARED if DECLARED_END in states else TRACED
    return BROKEN if BROKEN_END in states else COULDNT
