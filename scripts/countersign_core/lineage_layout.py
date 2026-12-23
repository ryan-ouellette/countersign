"""Where each box and line of a lineage picture goes (lineage step L1, commit 4). Plain arithmetic: no file, no name read.

    lay_out(heights, lines, zero, down)    columns from right to left, an order in each column that reduces crossings, and a
                                           height for every box: Placed

A box sits one column further left than everything it leads to; the ones nothing leads to are moved to the leftmost column.
A line that passes a column gets a place of its own there, so it never runs through a box. The order is found by a fixed number
of sweeps, with ties settled by the key, so the same picture always gives the same numbers. A web front end can use them as
they are.
"""

from __future__ import annotations

from dataclasses import dataclass

BOX, BETWEEN, SPACE, THIN = 212, 38, 14, 10               # a box's width, the room between columns and between boxes, a passing line
SWEEPS = 8


@dataclass
class Placed:
    column: dict[str, int]                                # box -> its column, 0 at the left
    y: dict[str, int]                                     # box -> its top
    routes: dict[tuple[str, str], list[tuple[int, int, int]]]      # line -> (column, y, y) of each column it passes
    columns: int
    height: int
    beside: set[tuple[str, str]]                          # lines that don't run left to right: drawn around the side


def _ranks(keys: list[str], out: dict[str, list[str]], zero: set[str]) -> dict[str, int]:
    """Each box's distance from the right: one more than the furthest box it leads to. A line that closes a loop is left out."""
    rank: dict[str, int] = {}
    for start in keys:
        stack, open_now = [(start, iter(out[start]))] if start not in rank else [], {start}
        while stack:
            here, rest = stack[-1]
            after = None if here in zero else next(rest, None)
            if after is None:
                rank[here] = 0 if here in zero else max((rank[t] + 1 for t in out[here] if t in rank and t not in open_now),
                                                        default=0)
                open_now.discard(here)
                stack.pop()
            elif after not in rank and after not in open_now:
                open_now.add(after)
                stack.append((after, iter(out[after])))
    return rank


def _settle(order: list, wanted: dict, height: dict) -> dict:
    """The places nearest to the wanted middles that keep the order and the room between boxes (least squares)."""
    offset, at = 0.0, {}
    blocks: list[list[float]] = []                        # [sum, how many]
    for k in order:
        at[k] = offset + height[k] / 2
        blocks.append([wanted[k] - at[k], 1])
        while len(blocks) > 1 and blocks[-2][0] / blocks[-2][1] > blocks[-1][0] / blocks[-1][1]:
            total, n = blocks.pop()
            blocks[-1][0] += total
            blocks[-1][1] += n
        offset += height[k] + SPACE
    shifts = [total / n for total, n in blocks for _ in range(int(n))]
    return {k: at[k] + s for k, s in zip(order, shifts)}


def _straighten(places: list[list], middle: dict, height: dict, lanes: list[list[str]], before: dict, after: dict) -> None:
    """Each lane is as tall as its tallest column needs, and what is in it sits around its middle. Anything else goes beside what
    it is joined to. Boxes that would meet still make room for each other."""
    lane = {k: i for i, keys in enumerate(lanes) for k in keys}
    for column_places in places:                          # a line that stays inside a lane
        lane.update({k: lane[k[0]] for k in column_places if isinstance(k, tuple) and k[0] in lane and lane.get(k[1]) == lane[k[0]]})
    groups = [[[k for k in column_places if lane.get(k) == i] for i in range(len(lanes))] for column_places in places]

    def tall(keys: list) -> int:
        return sum(height[k] for k in keys) + SPACE * (len(keys) - 1) if keys else 0
    wanted, start = {}, 0.0
    for i in range(len(lanes)):
        room = max((tall(column[i]) for column in groups), default=0)
        for column in groups:
            here = start + (room - tall(column[i])) / 2
            for k in column[i]:
                wanted[k] = here + height[k] / 2
                here += height[k] + SPACE
        start += room + 2 * SPACE
    for _ in range(3):
        for column_places in places:
            for k in column_places:
                joined = [wanted[n] for n in before[k] + after[k] if n in wanted]
                if k not in lane:
                    wanted[k] = sum(joined) / len(joined) if joined else start / 2
    for column_places in places:
        middle.update(_settle(column_places, wanted, height))


def lay_out(heights: dict[str, int], lines: list[tuple[str, str]], zero: set[str] = frozenset(),
            down: set[str] = frozenset(), stay: set[str] = frozenset(), order: list[str] = (),
            at: dict[str, int] | None = None, lanes: list[list[str]] = ()) -> Placed:
    """heights: every box and how tall it is. lines: (from, to). zero: the boxes that share the main column (none: the ones that
    lead nowhere). down: the boxes to the right of it. stay: boxes that aren't moved to the leftmost column when nothing leads to
    them. order: boxes that keep this order within their column. at: the column of every box, already decided. lanes: boxes that
    belong together across the columns, each group on one straight line."""
    keys = sorted(heights)
    lines = sorted({(a, b) for a, b in lines if a in heights and b in heights and a != b})
    out: dict[str, list[str]] = {k: [] for k in keys}
    into: dict[str, list[str]] = {k: [] for k in keys}
    for a, b in lines:
        out[a].append(b)
        into[b].append(a)
    left = [k for k in keys if k not in down]
    rank = _ranks(left, {k: [t for t in out[k] if t not in down] for k in left}, set(zero))
    right = _ranks(sorted(down), {k: [s for s in into[k] if s in down] for k in down}, set())
    rank.update({k: -1 - r for k, r in right.items()})
    furthest = max(rank.values(), default=0)
    for k in left:
        if not into[k] and k not in zero and k not in stay:
            rank[k] = furthest
    column = {k: furthest - r for k, r in rank.items()} if at is None else {k: at[k] for k in keys}
    columns = max(column.values(), default=0) + 1

    # the places a long line passes
    height: dict = dict(heights)
    places: list[list] = [[] for _ in range(columns)]
    for k in keys:
        places[column[k]].append(k)
    beside, passes, near = set(), {}, []
    for a, b in lines:
        if column[a] >= column[b]:
            beside.add((a, b))
            continue
        steps = [a]
        for c in range(column[a] + 1, column[b]):
            step = (a, b, c)
            height[step] = THIN
            places[c].append(step)
            steps.append(step)
        passes[(a, b)] = steps[1:]
        near += zip(steps, steps[1:] + [b])
    before: dict = {k: [] for k in height}
    after: dict = {k: [] for k in height}
    for a, b in near:
        after[a].append(b)
        before[b].append(a)

    def name(k) -> tuple:
        return (k, "", -1) if isinstance(k, str) else k
    wanted_order = {k: i for i, k in enumerate(order)}

    def keep(column_places: list) -> None:
        """The boxes with an order of their own swap places until they are in it. The others stay where they are."""
        spots = [i for i, k in enumerate(column_places) if k in wanted_order]
        for i, k in zip(spots, sorted((column_places[i] for i in spots), key=wanted_order.__getitem__)):
            column_places[i] = k
    for column_places in places:
        column_places.sort(key=name)
        keep(column_places)
    for sweep in range(SWEEPS):
        forward = sweep % 2 == 0
        for c in (range(1, columns) if forward else range(columns - 2, -1, -1)):
            at = {k: i for i, k in enumerate(places[c - 1 if forward else c + 1])}
            now = {k: i for i, k in enumerate(places[c])}
            side = before if forward else after
            places[c].sort(key=lambda k: (sum(at[n] for n in side[k]) / len(side[k]) if side[k] else now[k], now[k], name(k)))
            keep(places[c])

    middle: dict = {}
    for column_places in places:
        middle.update(_settle(column_places, {k: 0.0 for k in column_places}, height))
    for sweep in range(SWEEPS * 2):
        for c in (range(columns) if sweep % 2 else range(columns - 1, -1, -1)):
            wanted = {}
            for k in places[c]:
                beside_it = before[k] + after[k]
                wanted[k] = sum(middle[n] for n in beside_it) / len(beside_it) if beside_it else middle[k]
            middle.update(_settle(places[c], wanted, height))
    if lanes:
        _straighten(places, middle, height, lanes, before, after)
    top = min((middle[k] - height[k] / 2 for k in height), default=0.0)
    y = {k: round(middle[k] - height[k] / 2 - top) for k in height}
    return Placed(column, {k: y[k] for k in keys},
                  {line: [(s[2], y[s] + THIN // 2, y[s] + THIN // 2) for s in steps] for line, steps in passes.items()},
                  columns, max((y[k] + height[k] for k in height), default=0), beside)
