"""Draws the lineage view (lineage step L1, commit 4): one self-contained HTML page, and one picture for the README.

    page(view, public)     the whole HTML file
    picture(p, ...)        one SVG

The page asks for nothing: its styles and its one script are inside it, and a content policy names them by hash and refuses
everything else, so a mistake can't reach out and a name that looks like code can't run. Every name goes through esc(), and none
ever enters the script: the script only shows and hides what is already there.

Every color is in PALETTE, once (a dark mode comes later). Every status has an icon and its name in words, and every gap has a
dashed border, so nothing depends on color. PAIRS lists each text color with what it sits on, and a test holds them to 4.5 to 1.
The same view gives the same bytes.
"""

from __future__ import annotations

import base64
import hashlib
import math
import unicodedata
from html import escape
from string import Template

from .lineage_graph import BROKEN, COULDNT, DECLARED, NO_SOURCE, PARTLY, STATUSES, TRACED
from .lineage_layout import BETWEEN, BOX, lay_out
from .lineage_rules import EXCEPTION
from .lineage_usage import AT_RISK, NO_RISK, POSSIBLY, Usage
from .lineage_view import DASHED, WAVY, ModelView, Picture, TableView, View, plural

# The owner's palette (docs/plans/lineage.md, section 13, answer 7), then the shades picked to fit it
PALETTE = {
    "teal": "#3f6a76", "sage": "#5f8a6e", "lightsage": "#b3d3be", "clay": "#b8715a", "lightclay": "#f2c9b4",
    "text": "#24343a", "muted": "#56676c", "panel": "#eef2f1", "amber": "#87501f", "lightamber": "#f7ebdf",
    "white": "#ffffff", "border": "#cdd8d7", "line": "#8a9a9e", "lightteal": "#dcebee", "darkteal": "#2f5560",
    "darksage": "#35604a", "palesage": "#dfeee4", "darkclay": "#8a4630", "paleclay": "#fae6db",
    "brick": "#96302a", "palebrick": "#f8dedb", "slate": "#4b565f", "paleslate": "#e6eaec",
}
# status -> (its class, text, fill)
LOOKS = {TRACED: ("traced", "darksage", "palesage"), PARTLY: ("partly", "darkclay", "paleclay"),
         DECLARED: ("declared", "darkteal", "lightteal"), BROKEN: ("broken", "brick", "palebrick"),
         NO_SOURCE: ("none", "slate", "paleslate"), COULDNT: ("unknown", "amber", "lightamber")}
# every text color and what it is drawn on
PAIRS = [(text, fill) for _, text, fill in LOOKS.values()] + [
    ("text", "white"), ("text", "panel"), ("muted", "white"), ("muted", "panel"), ("teal", "white"), ("teal", "panel"),
    ("white", "teal"), ("text", "lightteal"), ("muted", "lightteal"), ("text", "palebrick"), ("text", "lightamber"),
    ("text", "paleslate"), ("text", "paleclay"), ("darkclay", "white"), ("brick", "white"), ("darksage", "white"),
    ("amber", "white"), ("slate", "white"), ("darkteal", "white")]
# each icon in a 12 by 12 square
ICONS = {TRACED: "M2.5 6.5 5 9 9.5 3.5", PARTLY: "M2.5 9.5 9.5 2.5", DECLARED: "M1.5 7q2.25-4 4.5-1t4.5-1", BROKEN: "M3 3 9 9M9 3 3 9",
         NO_SOURCE: "M2.5 6H9.5", COULDNT: "M4 4.4a2 2 0 1 1 2.8 1.8Q6 6.6 6 7.6M6 9.6V9.7"}
WORDS = {TRACED: "to a recorded original source", PARTLY: "one branch ends badly", DECLARED: "a source your settings declare",
         BROKEN: "nothing builds what it reached", NO_SOURCE: "typed in or generated", COULDNT: "never counts as passing"}
FONT = "'Segoe UI',system-ui,-apple-system,Roboto,Helvetica,Arial,sans-serif"
NAME_CHARS, SUB_CHARS = 36, 40                           # what fits in a box; the tooltip has the rest
PILL = 124

SVG_CSS = Template(f"""
.lin{{font-family:{FONT};fill:$text}}
.lin .bg{{fill:$white}}
.lin .h{{font-size:11px;font-weight:600;letter-spacing:.06em;fill:$muted}}
.lin .n{{font-size:12.5px;font-weight:600}}
.lin .s{{font-size:11.5px;fill:$muted}}
.lin .q{{font-size:11.5px;font-weight:600;fill:$teal}}
.lin .p{{font-size:11.5px;font-weight:600}}
.lin rect{{fill:$white;stroke:$border;stroke-width:1.2}}
.lin .table rect{{stroke:$teal;stroke-width:1.8}}
.lin .focus rect{{fill:$lightteal;stroke:$teal;stroke-width:2.4}}
.lin .risk rect{{stroke:$clay;stroke-width:2}}
.lin .broken rect{{fill:$palebrick;stroke:$brick;stroke-width:1.6;stroke-dasharray:6 4}}
.lin .none rect{{fill:$paleslate;stroke:$slate;stroke-width:1.6;stroke-dasharray:6 4}}
.lin .unknown rect{{fill:$lightamber;stroke:$amber;stroke-width:1.6;stroke-dasharray:6 4}}
.lin .gap .s{{fill:$text}}
.lin .e{{fill:none;stroke:$line;stroke-width:1.5}}
.lin .e.dashed{{stroke:$slate;stroke-dasharray:6 4}}
.lin .e.wavy{{stroke:$teal}}
.lin .a{{fill:$line}}
.lin .a.dashed{{fill:$slate}}
.lin .a.wavy{{fill:$teal}}
.lin .i{{fill:none;stroke-width:1.7;stroke-linecap:round;stroke-linejoin:round}}
""" + "".join(f".lin .st-{c} rect{{fill:${fill};stroke:none}}.lin .st-{c} text{{fill:${text}}}.lin .st-{c} .i{{stroke:${text}}}\n"
              for c, text, fill in LOOKS.values())).substitute(PALETTE)

PAGE_CSS = SVG_CSS + Template(f"""
*{{box-sizing:border-box}}
[hidden]{{display:none!important}}
body{{margin:0;background:$panel;color:$text;font:15px/1.45 {FONT}}}
main{{max-width:1500px;margin:0 auto;padding:28px 32px 60px}}
h1{{font-size:28px;line-height:1.2;margin:4px 0}}
h2{{font-size:26px;line-height:1.2;margin:0 0 4px;overflow-wrap:anywhere}}
h3{{font-size:13px;color:$muted;margin:18px 0 6px}}
p{{margin:4px 0}}
.eyebrow{{color:$teal;font-size:12.5px;font-weight:600;letter-spacing:.07em;text-transform:uppercase}}
.muted{{color:$muted}}
.small{{font-size:13px}}
.notice{{background:$lightamber;color:$text;border-left:4px solid $amber;padding:9px 13px;margin:14px 0;border-radius:4px}}
.bar{{display:flex;flex-wrap:wrap;gap:10px 14px;align-items:center;margin:18px 0}}
.switch{{display:inline-flex;border:1px solid $border;border-radius:8px;overflow:hidden}}
.switch button{{border:0;border-radius:0}}
button,select,input{{font:inherit;color:$text;background:$white;border:1px solid $border;border-radius:8px;padding:8px 14px}}
select{{max-width:420px}}
button{{cursor:pointer}}
button[aria-pressed=true]{{background:$teal;color:$white;font-weight:600}}
:focus-visible{{outline:3px solid $clay;outline-offset:2px}}
label{{display:inline-flex;gap:8px;align-items:center;color:$muted;font-size:13.5px}}
.tiles{{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:12px;margin:16px 0}}
.tile,.card{{background:$white;border:1px solid $border;border-radius:10px;padding:14px 16px}}
.tile b{{display:block;font-size:30px;line-height:1.1}}
.tile span{{display:flex;gap:6px;align-items:center;font-weight:600}}
.split{{display:grid;grid-template-columns:minmax(0,1fr) 350px;gap:20px;align-items:start}}
.side{{position:sticky;top:16px;border:2px solid $teal}}
.scroll{{overflow-x:auto;background:$white;border:1px solid $border;border-radius:10px}}
.pic{{padding:18px}}
table{{border-collapse:collapse;width:100%;background:$white}}
th{{text-align:left;font-size:13px;color:$muted;font-weight:600;padding:11px 14px;border-bottom:1px solid $line;white-space:nowrap}}
td{{padding:10px 14px;border-bottom:1px solid $border;vertical-align:top;overflow-wrap:break-word}}
td small,li small{{display:block;color:$muted;font-size:13px}}
tr.on td{{background:$lightteal}}
td button{{border:0;background:none;padding:0;font-weight:600;text-align:left;color:$text;text-decoration:underline;text-decoration-color:$line;text-underline-offset:3px}}
.pill{{display:inline-flex;align-items:center;gap:5px;border-radius:999px;padding:2px 10px 2px 7px;font-size:13px;font-weight:600;white-space:nowrap}}
.mark{{display:inline-block;border:1px dashed $brick;color:$brick;border-radius:4px;padding:0 5px;font-size:12px;font-weight:600;margin-top:4px}}
.sql{{color:$teal;font-weight:600}}
.risky{{color:$darkclay;font-weight:600}}
.ic{{width:13px;height:13px;flex:none;fill:none;stroke:currentColor;stroke-width:1.8;stroke-linecap:round;stroke-linejoin:round}}
.way{{list-style:none;margin:0 0 12px;padding:0}}
.way li{{border:1px solid $border;border-radius:8px;padding:7px 11px;font-weight:600;overflow-wrap:anywhere}}
.way li+li{{margin-top:19px;position:relative}}
.way li+li::before{{content:"\\2193";position:absolute;top:-20px;left:14px;color:$muted;font-weight:400}}
.way .broken{{background:$palebrick;border:1.6px dashed $brick}}
.way .unknown{{background:$lightamber;border:1.6px dashed $amber}}
.way .none{{background:$paleslate;border:1.6px dashed $slate}}
.way .broken small,.way .unknown small,.way .none small{{color:$text}}
.way .focus{{background:$lightteal;border:2px solid $teal}}
.asked{{margin:0;display:grid;grid-template-columns:auto 1fr;gap:6px 12px}}
.asked dt{{font-weight:600}}
.asked dd{{margin:0}}
.Yes{{color:$darksage}}.No{{color:$brick}}.Not{{color:$amber}}
.cards{{display:grid;grid-template-columns:repeat(auto-fit,minmax(300px,1fr));gap:16px;margin-top:18px}}
.card h3{{margin-top:0}}
.todo{{white-space:pre-wrap;overflow-wrap:anywhere;font-family:inherit;margin:0 0 10px}}
ul{{margin:4px 0;padding-left:20px}}
.legend{{display:flex;flex-wrap:wrap;gap:8px 22px;margin:12px 2px;font-size:13px;color:$muted;align-items:center}}
.legend svg{{vertical-align:middle;margin-right:7px}}
[data-open]{{cursor:pointer}}
@media(max-width:1000px){{.split{{grid-template-columns:minmax(0,1fr)}}.side{{position:static}}main{{padding:20px 16px}}}}
""" + "".join(f".t-{c}{{background:${fill};color:${text}}}.n-{c}{{color:${text}}}\n" for c, text, fill in LOOKS.values())
).substitute(PALETTE)

# Shows and hides what is in the page. No name is ever in here: it reads ids and data- attributes only.
SCRIPT = """
(function () {
  'use strict';
  var state = {screen: 'coverage', by: 'model', model: '', source: '', consumer: '', table: ''};
  var all = function (q, from) { return Array.prototype.slice.call((from || document).querySelectorAll(q)); };
  var one = function (id) { return document.getElementById(id); };
  ['model', 'source', 'consumer', 'table'].forEach(function (name) {
    var box = one('pick-' + name);
    if (!box) { return; }
    state[name] = box.value;
    box.addEventListener('change', function () { state[name] = box.value; show(); });
  });
  function show() {
    var pane = state.screen === 'coverage' ? 'cov-' + state.model :
      state.screen === 'table' ? 'tab-' + state.table :
      state.by === 'model' ? 'map-' + state.model : state.by === 'source' ? 'src-' + state.source : 'con-' + state.consumer;
    all('[data-pane]').forEach(function (x) { x.hidden = x.id !== pane; });
    all('[data-screen]').forEach(function (x) { x.setAttribute('aria-pressed', String(x.dataset.screen === state.screen)); });
    all('[data-by]').forEach(function (x) { x.setAttribute('aria-pressed', String(x.dataset.by === state.by)); });
    all('[data-for]').forEach(function (x) {
      x.hidden = x.dataset.for.split(' ').indexOf(state.screen === 'map' ? 'map-' + state.by : state.screen) < 0 &&
        x.dataset.for.split(' ').indexOf(state.screen) < 0;
    });
  }
  function open(id) { state.table = id; one('pick-table').value = id; state.screen = 'table'; show(); window.scrollTo(0, 0); }
  function side(id) {
    var row = one('row-' + id), pane = row.closest('[data-pane]');
    all('tr.on', pane).forEach(function (x) { x.classList.remove('on'); });
    row.classList.add('on');
    all('[data-side]', pane).forEach(function (x) { x.hidden = x.dataset.side !== id; });
  }
  all('[data-screen]').forEach(function (x) { x.addEventListener('click', function () { state.screen = x.dataset.screen; show(); }); });
  all('[data-by]').forEach(function (x) { x.addEventListener('click', function () { state.by = x.dataset.by; show(); }); });
  all('[data-pick]').forEach(function (x) { x.addEventListener('click', function () { side(x.dataset.pick); }); });
  all('[data-open]').forEach(function (x) { x.addEventListener('click', function () { open(x.dataset.open); }); });
  all('[data-model]').forEach(function (x) {
    x.addEventListener('click', function () { state.model = x.dataset.model; one('pick-model').value = state.model; show(); });
  });
  all('[data-filter]').forEach(function (form) {
    var fields = all('select,input', form), pane = form.closest('[data-pane]');
    function filter() {
      var shown = 0;
      all('tbody tr', pane).forEach(function (row) {
        var ok = fields.every(function (f) {
          var v = f.value.trim().toLowerCase();
          if (!v) { return true; }
          return f.name === 'search' ? row.textContent.toLowerCase().indexOf(v) >= 0 :
            row.dataset[f.name].split('|').indexOf(f.value) >= 0;
        });
        row.hidden = !ok;
        shown += ok ? 1 : 0;
      });
      pane.querySelector('[data-shown]').textContent = shown + ' shown';
    }
    fields.forEach(function (f) { f.addEventListener('input', filter); });
  });
  show();
}());
"""


def esc(text: object) -> str:
    """Safe inside HTML and SVG, in text and in attributes: markup escaped, control and direction characters taken out."""
    return escape("".join(c if c == "\n" or unicodedata.category(c) not in ("Cc", "Cf", "Cs", "Co", "Cn") else " " for c in str(text)), quote=True)


def _short(text: str, most: int) -> str:
    return text if len(text) <= most else text[:most - 3] + "..."


def _hash(text: str) -> str:
    return "sha256-" + base64.b64encode(hashlib.sha256(text.encode("utf-8")).digest()).decode("ascii")


# ---------------------------------------------------------------- one picture

HEAD, EDGE, LINE_HEIGHT = 34, 22, 17


def _tall(lines: int, sub: bool) -> int:
    return 15 + LINE_HEIGHT * lines + (15 if sub else 4)


def _icon(status: str, x: float = 0, y: float = 0) -> str:
    return f'<path class="i" transform="translate({x:g} {y:g})" d="{ICONS[status]}"/>'


def _pill(status: str, x: int, y: int) -> str:
    return (f'<g class="st-{LOOKS[status][0]}"><rect x="{x}" y="{y}" width="{PILL}" height="20" rx="10"/>{_icon(status, x + 6, y + 4)}'
            f'<text class="p" x="{x + 22}" y="{y + 14}">{esc(status)}</text></g>')


def _curve(points: list[tuple[int, int]]) -> list[tuple[int, int, int, int, int, int, int, int]]:
    """Level where it leaves and arrives, one curve per step."""
    out = []
    for (x0, y0), (x1, y1) in zip(points, points[1:]):
        half = (x1 - x0) // 2
        out.append((x0, y0, x0 + half, y0, x1 - half, y1, x1, y1))
    return out


def _wave(curves: list[tuple]) -> str:
    """A wave along the curves, level again before the arrow."""
    dots = []
    for c in curves:
        steps = max(8, int(math.dist(c[:2], c[6:])) // 3)
        for i in range(steps + 1):
            t = i / steps
            u = 1 - t                                    # products, not powers: the same digits on every system, so CI can compare
            a, b, d, e = u * u * u, 3 * u * u * t, 3 * u * t * t, t * t * t
            dots.append((a * c[0] + b * c[2] + d * c[4] + e * c[6], a * c[1] + b * c[3] + d * c[5] + e * c[7]))
    out, gone = [f"M{dots[0][0]:.1f} {dots[0][1]:.1f}"], 0.0
    long = sum(math.dist(a, b) for a, b in zip(dots, dots[1:]))
    for (ax, ay), (bx, by) in zip(dots, dots[1:]):
        step = math.dist((ax, ay), (bx, by))
        if not step:
            continue
        gone += step
        size = 3.2 * math.sin(gone * 2 * math.pi / 13) * min(1.0, max(0.0, (long - gone) / 10))
        out.append(f"L{bx - (by - ay) / step * size:.1f} {by + (bx - ax) / step * size:.1f}")
    return "".join(out)


def _line(points: list[tuple[int, int]], look: str) -> str:
    x, y = points[-1]
    curves = _curve(points[:-1] + [(x - 6, y)])
    path = _wave(curves) if look == WAVY else f"M{points[0][0]} {points[0][1]}" + "".join(
        f"C{c[2]} {c[3]} {c[4]} {c[5]} {c[6]} {c[7]}" for c in curves)
    return f'<path class="e {look}" d="{path}"/><path class="a {look}" d="M{x} {y}l-8-4v8z"/>'


def picture(p: Picture, alone: bool = False) -> str:
    """One SVG. alone: a file of its own, with its styles, a legend and nothing to click."""
    heights = {k: _tall(len(b.lines), bool(b.sub or b.native or (b.status and not p.aside))) for k, b in p.boxes.items()}
    placed = lay_out(heights, list(p.lines), p.zero, p.down)
    left = [EDGE + 28 * bool(placed.beside) + c * (BOX + BETWEEN) for c in range(placed.columns)]
    main = max((placed.column[k] for k in p.zero), default=placed.columns - 1)
    width = left[-1] + BOX + EDGE + (18 + PILL if p.aside else 0)
    height = HEAD + placed.height + EDGE + (34 if alone else 0)

    def middle(k: str) -> int:
        return HEAD + placed.y[k] + heights[k] // 2
    out = [f'<title>{esc(p.title)}</title>']
    if alone:
        out.append(f'<style>{SVG_CSS}</style><rect class="bg" width="{width}" height="{height}" stroke="none"/>')
    heads = {main: p.heads[2]}
    if main > 0:
        heads[0] = p.heads[0]
    if main > 1:
        heads[1] = p.heads[1]
    if main < placed.columns - 1:
        heads[main + 1] = p.used_by
    out += [f'<text class="h" x="{left[c]}" y="18">{esc(h.upper())}</text>' for c, h in sorted(heads.items())]
    if p.aside:
        out.append(f'<text class="h" x="{left[-1] + BOX + 18}" y="18">STATUS</text>')
    for (a, b), look in sorted(p.lines.items()):
        if (a, b) in placed.beside:                      # between two boxes of one column, or back: around the left side
            xa, xb, ya, yb = left[placed.column[a]], left[placed.column[b]], middle(a), middle(b)
            bend = min(xa, xb) - 30
            out.append(f'<path class="e {look}" d="M{xa} {ya}C{bend} {ya} {bend} {yb} {xb - 6} {yb}"/>'
                       f'<path class="a {look}" d="M{xb} {yb}l-8-4v8z"/>')
            continue
        points = [(left[placed.column[a]] + BOX, middle(a))]
        for c, y, _ in placed.routes[(a, b)]:
            points += [(left[c], HEAD + y), (left[c] + BOX, HEAD + y)]
        out.append(_line(points + [(left[placed.column[b]], middle(b))], look))
    for k in sorted(p.boxes, key=lambda k: (placed.column[k], placed.y[k], k)):
        b, x, y = p.boxes[k], left[placed.column[k]], HEAD + placed.y[k]
        gap = " gap" if b.look in ("broken", "none", "unknown") else ""
        link = f' data-open="{b.row}"' if b.row and not alone else ""
        out.append(f'<g class="{b.look}{gap}"{link}><title>{esc(b.full or b.lines[0])}</title>'
                   f'<rect x="{x}" y="{y}" width="{BOX}" height="{heights[k]}" rx="7"/>')
        for i, name in enumerate(b.lines):
            out.append(f'<text class="n" x="{x + 12}" y="{y + 20 + i * LINE_HEIGHT}">{esc(_short(name, NAME_CHARS))}</text>')
        below = y + 20 + len(b.lines) * LINE_HEIGHT - 2
        if b.status and not p.aside:
            out.append(_pill(b.status, x + 10, below - 13))
            if b.native:
                out.append(f'<text class="q" x="{x + PILL + 18}" y="{below + 1}">Native SQL</text>')
        elif b.native:
            out.append(f'<text class="q" x="{x + 12}" y="{below}">Native SQL</text>')
        elif b.sub:
            risk = "at risk: " if b.look == "risk" else ""
            out.append(f'<text class="s" x="{x + 12}" y="{below}">{esc(_short(risk + b.sub, SUB_CHARS))}</text>')
        out.append("</g>")
        if b.status and p.aside and k in p.zero:
            out.append(_pill(b.status, x + BOX + 18, y + heights[k] // 2 - 10))
    if alone:
        x, y = EDGE, height - 18
        for look, words in LEGEND:
            out.append(f'<g>{_line([(x, y), (x + 44, y)], look)}<text class="s" x="{x + 52}" y="{y + 4}">{words}</text></g>')
            x += 75 + 6 * len(words)
    head = 'xmlns="http://www.w3.org/2000/svg" ' if alone else ""
    return (f'<svg {head}class="lin" role="img" aria-label="{esc(p.title)}" width="{width}" height="{height}" '
            f'viewBox="0 0 {width} {height}">' + "\n".join(out) + "</svg>")


LEGEND = (("solid", "recorded, or read from the query"), (WAVY, "declared in settings"), (DASHED, "a gap"))


# ---------------------------------------------------------------- the page

def _when(at: str) -> str:
    return esc(at[:16].replace("T", " ") + " UTC")


def _html_icon(status: str) -> str:
    return f'<svg class="ic" viewBox="0 0 12 12" aria-hidden="true"><path d="{ICONS[status]}"/></svg>'


def _html_pill(status: str) -> str:
    return f'<span class="pill t-{LOOKS[status][0]}">{_html_icon(status)}{esc(status)}</span>'


def _options(items: list[tuple[str, str]]) -> str:
    return "".join(f'<option value="{esc(v)}">{esc(t)}</option>' for v, t in items)


def _picture_card(p: Picture | None, missing: str) -> str:
    return f'<div class="scroll pic">{picture(p)}</div>' if p is not None else f'<div class="card">{esc(missing)}</div>'


def _legend() -> str:
    lines = "".join(f'<span><svg class="lin" width="50" height="12" aria-hidden="true">{_line([(0, 6), (48, 6)], look)}</svg>{words}</span>'
                    for look, words in LEGEND)
    gaps = "".join(f'<span><svg class="lin" width="30" height="16" aria-hidden="true"><g class="{look}"><rect x="1" y="1" width="28" '
                   f'height="14" rx="3"/></g></svg>{words}</span>' for look, words in
                   (("broken", "gap in the chain"), ("none", "no source at all"), ("unknown", "couldn't be checked"), ("risk", "at risk")))
    return f'<div class="legend">{lines}{gaps}<span><span class="sql">Native SQL</span> logic written inside the model</span></div>'


def _seen(usage: Usage | None) -> str:
    if usage is None:
        return "not checked"
    s = usage.seen
    if s.problem:
        return s.problem
    words = ", ".join(f"{k} {n}" for k, n in {**s.counts, **s.access}.items())
    more = "".join(f", {name} {n} (not mapped)" for name, n in sorted(s.unmapped.items()))
    return (f"the whole model: {words}{more}. {s.complete + s.partial + s.missing} days to {s.until}: {s.complete} captured, {s.partial} "
            f"partly, {s.missing} missing. A missing day is never counted as zero use")


def _todo(row) -> str:
    return "".join(f'<p class="todo">{esc(card)}</p>' for card in row.todo) or "<p>Nothing to do.</p>"


def _side(t: TableView, first: bool) -> str:
    out = [f'<aside class="card side" data-side="{t.id}"{"" if first else " hidden"}><p class="eyebrow">Selected table</p>'
           f'<h2>{esc(t.row.table)}</h2>{_html_pill(t.row.lineage)}']
    if t.branches:
        out.append("<h3>Trace, upstream first</h3>")
        for way in t.branches[:6]:
            out.append('<ol class="way">' + "".join(
                f'<li class="{look}">{esc(name)}<small>{esc(what)}</small></li>' for name, what, look in way) + "</ol>")
        if len(t.branches) > 6:
            out.append(f"<p>{len(t.branches) - 6} more branches: open the table's page.</p>")
    for name, answers in t.asked[:3]:
        out.append(f'<h3>What built {esc(name)}?</h3><dl class="asked">' + "".join(
            f'<dt class="{answer.split()[0]}">{answer}</dt><dd>{esc(question)}<br><span class="muted small">{esc(why)}</span></dd>'
            for question, answer, why in answers) + "</dl>")
    out.append(f"<h3>Owner: {esc(t.row.owner)}. To do</h3>{_todo(t.row)}")
    if t.row.key:
        out.append(f'<button type="button" data-open="{t.id}">Open this table\'s page</button>')
    return "".join(out) + "</aside>"


def _coverage(m: ModelView, view: View) -> str:
    tiles = "".join(f'<div class="tile"><b class="n-{LOOKS[s][0]}">{m.count(s)}</b><span class="n-{LOOKS[s][0]}">{_html_icon(s)}{esc(s)}</span>'
                    f'<small class="muted">{WORDS[s]}</small></div>' for s in STATUSES)
    tiles += (f'<div class="tile"><b class="sql">{m.native}</b><span class="sql">Built on native SQL</span>'
              '<small class="muted">logic lives in the model</small></div>')
    rows = []
    for i, t in enumerate(m.tables):
        r = t.row
        flags = [r.lineage] + (["attention"] if r.status != "passed" else []) + (["native"] if r.native else []) + \
            (["personal"] if r.personal else [])
        rows.append(f'<tr id="row-{t.id}" class="{"on" if i == 0 else ""}" data-status="{esc("|".join(flags))}" data-owner="{esc(r.owner)}">'
                    f'<td><button type="button" data-pick="{t.id}">{esc(r.table)}</button></td><td>{_html_pill(r.lineage)}'
                    + ('<br><span class="mark">personal location</span>' if r.personal else "")
                    + f'</td><td>{esc(t.traced_to)}<small>{esc(t.detail)}</small></td><td{" class=sql" if r.native else ""}>{esc(t.query)}</td>'
                    f"<td>{esc(r.owner)}</td></tr>")
    owners = sorted({t.row.owner for t in m.tables})
    status = [("", "Every status"), ("attention", "Needs attention")] + [(s, s) for s in STATUSES] + \
        [("native", "Native SQL"), ("personal", "Personal location")]
    return (f'<section data-pane id="cov-{m.id}" hidden><h2>{esc(m.name)}: {plural(len(m.tables), "table")}, {m.attention} '
            f'need{"s" if m.attention == 1 else ""} attention</h2>'
            f'<p class="muted">{"From the " + esc(view.scan) if m.scanned else "From the model files on disk"}</p>'
            f'<div class="tiles">{tiles}</div><div class="split"><div><form class="bar" data-filter>'
            f'<label>Status <select name="status">{_options(status)}</select></label>'
            f'<label>Owner <select name="owner">{_options([("", "Every owner")] + [(o, o) for o in owners])}</select></label>'
            '<label>Search <input name="search" type="search" autocomplete="off"></label>'
            f'<span class="muted small" data-shown role="status">{len(m.tables)} shown</span></form><div class="scroll"><table><thead><tr>'
            "<th>Table</th><th>Status</th><th>Traced to</th><th>Query</th><th>Owner</th></tr></thead><tbody>" + "".join(rows)
            + "</tbody></table></div></div><div>" + "".join(_side(t, i == 0) for i, t in enumerate(m.tables)) + "</div></div></section>")


def _overview(view: View) -> str:
    out = ['<section data-pane id="cov-all" hidden><h2>Every model</h2><p class="muted">Model files and scanned models are counted apart. '
           "Couldn't check never counts as passing.</p>"]
    for scanned, title in ((False, "Model files on disk"), (True, "Models in the Service")):
        models = [m for m in view.models if m.scanned == scanned]
        out.append(f"<h3>{title}{': ' + esc(view.scan) if scanned else ''}</h3>")
        if not models:
            out.append("<p>None.</p>")
            continue
        out.append('<div class="scroll"><table><thead><tr><th>Model</th><th>Tables</th><th>Need attention</th>'
                   + "".join(f"<th>{esc(s)}</th>" for s in STATUSES) + "<th>Native SQL</th></tr></thead><tbody>")
        out += [f'<tr><td><button type="button" data-model="{m.id}">{esc(m.name)}</button></td><td>{len(m.tables)}</td><td>{m.attention}</td>'
                + "".join(f"<td>{m.count(s)}</td>" for s in STATUSES) + f"<td>{m.native}</td></tr>" for m in models]
        out.append("</tbody></table></div>")
    return "".join(out) + "</section>"


def _uses(usage: Usage | None, t: TableView) -> str:
    known = sum(t.users.values())
    out = [f'<h3>Used by</h3><p><b>Built on it: {known}</b>' + (" (" + esc(", ".join(plural(n, k) for k, n in t.users.items())) + ")" if known else "")
           + "</p>"]
    if t.loose:
        out.append(f"<p><b>Uses the model: {len(t.loose)}</b>, which tables isn't known</p><ul>" + "".join(
            f"<li>{esc(x)}</li>" for x in t.loose[:12]) + (f"<li>and {len(t.loose) - 12} more</li>" if len(t.loose) > 12 else "") + "</ul>")
    declared = usage.declared if usage else []
    out.append(f"<p><b>Declared for the model: {len(declared)}</b></p>")
    if declared:
        out.append("<ul>" + "".join(f"<li>{esc(u.name)} ({esc(u.kind)}, {esc(u.note)}). Owner: {esc(u.owner)}</li>" for u in declared) + "</ul>")
    out.append(f"<p><b>Seen using it:</b> {esc(_seen(usage))}</p>")
    for line in usage.not_listed if usage else []:
        out.append(f'<p class="muted small">Not in these lists: {esc(line)}</p>')
    if usage and usage.seen_only:
        out.append(f'<p class="muted small">Not in these lists: reports in the activity log but not in the scan: {usage.seen_only}</p>')
    return "".join(out)


def _model_uses(m: ModelView) -> str:
    """Everything built on one model, with what a bad table means for it."""
    if m.usage is None:
        return ""
    risks = m.usage.risks()
    rows = "".join(f"<tr><td>{esc(u.name)}<small>{esc(u.where)}</small></td><td>{esc(u.kind)}</td>"
                   f'<td{" class=risky" if u.risk != NO_RISK else ""}>{esc(u.risk)}</td><td>{esc(u.note)}</td></tr>' for u in m.usage.built)
    return (f"<h3>Built on this model: {len(m.usage.built)}. At risk {risks[AT_RISK]}, possibly at risk {risks[POSSIBLY]}, no known risk "
            f"{risks[NO_RISK]}</h3>" + (f'<div class="scroll"><table><thead><tr><th>Name</th><th>Kind</th><th>Risk</th><th>Why</th></tr></thead>'
                                        f"<tbody>{rows}</tbody></table></div>" if rows else "<p>Nothing found.</p>")
            + "".join(f'<p class="muted small">Not in this list: {esc(x)}</p>' for x in m.usage.not_listed))


def _table_page(m: ModelView, t: TableView) -> str:
    r = t.row
    ends = f" {t.good} of {plural(len(t.branches), 'branch' if len(t.branches) == 1 else 'branche')} end well." if t.branches else ""
    reasons = "".join(f"<li>{esc(x)}</li>" for x in r.reasons + r.notes)
    mine = [card for card in r.todo if card != EXCEPTION]
    return (f'<section data-pane id="tab-{t.id}" hidden><p class="eyebrow">{esc(m.name)}</p><h2>{esc(r.table)}</h2><p>{_html_pill(r.lineage)}{ends}'
            + (' <span class="mark">personal location</span>' if r.personal else "") + "</p>"
            + _picture_card(t.picture, "No picture in this file. " + ("The model couldn't be read." if r.key is None else
                                                                      "See the note at the top of the page."))
            + _legend() + f'<div class="cards"><div class="card"><h3>Status</h3>{_html_pill(r.lineage)}<ul>{reasons}</ul>'
            + (f"<p>Comes from: {esc(', '.join(r.sources))}</p>" if r.sources else "") + f'</div><div class="card"><h3>Why it matters</h3>'
            f'<p>{esc(t.why)}</p>{_uses(m.usage, t)}</div><div class="card"><h3>Owner to do: {esc(r.owner)}</h3>'
            + _todo(r) + ('<p class="muted small">These are words only. Nothing here signs, accepts or changes anything.</p>' if mine else "")
            + "</div></div></section>")


def page(view: View, public: bool = False) -> str:
    """The whole file. public: every model in it is public, so the warning about sharing isn't needed."""
    policy = (f"default-src 'none'; style-src '{_hash(PAGE_CSS)}'; script-src '{_hash(SCRIPT)}'; base-uri 'none'; form-action 'none'")
    models = [("all", "Every model")] + [(m.id, m.name + (" (Service)" if m.scanned else "")) for m in view.models]
    tables = "".join(f'<optgroup label="{esc(m.name + (" (Service)" if m.scanned else ""))}">' + _options([(t.id, t.row.table) for t in m.tables])
                     + "</optgroup>" for m in view.models)
    notes = "".join(f'<p class="notice">{esc(x)}</p>' for x in view.left_out)
    if not public:
        notes = ('<p class="notice"><b>Before you share this file:</b> it can name your organization\'s tables, reports and systems. Git ignores '
                 "it, but it is one file and easy to email.</p>") + notes
    said = "".join(f'<p class="muted small">Note: {esc(n)}</p>' for n in view.notes)
    panes = [_overview(view), '<section data-pane id="map-all" hidden><div class="card">Pick one model to see its map.</div></section>']
    for m in view.models:
        panes.append(_coverage(m, view))
        panes.append(f'<section data-pane id="map-{m.id}" hidden><h2>{esc(m.name)}: where each table comes from</h2><p class="muted">Read left to right. '
                     "Pick a table to open its page.</p>" + _picture_card(m.picture, "No map: the model couldn't be read.") + _legend()
                     + _model_uses(m) + "</section>")
        panes += [_table_page(m, t) for t in m.tables]
    for prefix, items in (("src", view.sources), ("con", view.consumers)):
        panes += [f'<section data-pane id="{prefix}-{i}" hidden><h2>{esc(p.title)}</h2>{_picture_card(p, "")}{_legend()}</section>'
                  for i, (_, p) in enumerate(items)]
        if not items:
            panes.append(f'<section data-pane id="{prefix}-" hidden><div class="card">None found.</div></section>')
    numbered = [[(str(i), label) for i, (label, _) in enumerate(items)] for items in (view.sources, view.consumers)]
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="{policy}">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Countersign lineage</title>
<style>{PAGE_CSS}</style>
</head>
<body>
<main>
<p class="eyebrow">Countersign</p>
<h1>Where each Power BI table comes from</h1>
<p class="muted">Worked out {_when(view.checked_at)} from files on disk. {esc(view.scan[:1].upper() + view.scan[1:])}. Every number is counted by code, never by AI.</p>
{notes}{said}
<div class="bar">
<div class="switch" role="group" aria-label="Screen"><button type="button" data-screen="coverage">Coverage</button><button type="button" data-screen="map">Map</button><button type="button" data-screen="table">Table</button></div>
<div class="switch" role="group" aria-label="Map" data-for="map"><button type="button" data-by="model">By model</button><button type="button" data-by="source">By source</button><button type="button" data-by="consumer">By consumer</button></div>
<label data-for="coverage map-model">Model <select id="pick-model">{_options(models)}</select></label>
<label data-for="map-source">Source <select id="pick-source">{_options(numbered[0])}</select></label>
<label data-for="map-consumer">Consumer <select id="pick-consumer">{_options(numbered[1])}</select></label>
<label data-for="table">Table <select id="pick-table">{tables}</select></label>
</div>
<noscript><p class="notice">This page needs its own script to switch between screens. It loads nothing from the network.</p></noscript>
{"".join(panes)}
</main>
<script>{SCRIPT}</script>
</body>
</html>
"""
