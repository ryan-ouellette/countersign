"""Draws the lineage view (lineage step L1, commit 4): one self-contained HTML page, and one picture for the README.

    page(view, public)     the whole HTML file
    picture(p)             one map in it, left to right
    story(s)               the picture for the README, top to bottom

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
from .lineage_layout import BETWEEN, BOX, Placed, lay_out
from .lineage_rules import EXCEPTION, IN_CATALOG
from .lineage_usage import AT_RISK, NO_RISK, POSSIBLY, Usage
from .lineage_view import DASHED, GAP, GAPS, STEPS, WAVY, Box, ModelView, Picture, Story, TableView, View, plural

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
PILL = 124
GAP_LOOKS = tuple(GAPS.values())

SVG_CSS = Template(f"""
.lin{{font-family:{FONT};fill:$text}}
.lin .bg{{fill:$white}}
.lin .h{{font-size:11px;font-weight:600;letter-spacing:.06em;fill:$muted}}
.lin .n{{font-size:12.5px;font-weight:600}}
.lin .s{{font-size:11.5px;fill:$muted}}
.lin .big{{font-size:18px;font-weight:600}}
.lin .sum{{font-size:13px;fill:$muted}}
.lin .hh{{font-size:12px;font-weight:600;letter-spacing:.03em;fill:$muted}}
.lin .w{{font-size:12px;fill:$muted}}
.lin .m,.lin .l{{font-size:12px}}
.lin .l{{font-weight:600}}
.lin .q{{font-size:11.5px;font-weight:600;fill:$teal}}
.lin .p{{font-size:12px;font-weight:600}}
.lin rect{{fill:$white;stroke:$border;stroke-width:1.2}}
.lin .table rect{{stroke:$teal;stroke-width:1.8}}
.lin .focus rect{{fill:$lightteal;stroke:$teal;stroke-width:2.4}}
.lin .risk rect{{stroke:$clay;stroke-width:2}}
.lin .broken rect{{fill:$palebrick;stroke:$brick;stroke-width:1.6;stroke-dasharray:6 4}}
.lin .none rect{{fill:$paleslate;stroke:$slate;stroke-width:1.6;stroke-dasharray:6 4}}
.lin .unknown rect{{fill:$lightamber;stroke:$amber;stroke-width:1.6;stroke-dasharray:6 4}}
.lin .gap .s,.lin .gap .w{{fill:$text}}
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
.map{{background:$white;border:1px solid $border;border-radius:10px;overflow:hidden}}
.tools{{display:flex;flex-wrap:wrap;gap:6px;align-items:center;justify-content:flex-end;padding:8px 10px;border-bottom:1px solid $border}}
.tools .muted{{margin-right:auto}}
.tools button{{padding:4px 11px;min-width:36px}}
.frame{{cursor:grab;overflow:hidden}}
.frame.held{{cursor:grabbing}}
.frame:focus-visible{{outline-offset:-3px}}
.frame svg{{display:block;user-select:none}}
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
.card h3:first-child{{margin-top:0}}
.owner{{margin-top:16px}}
.card .owner:first-child{{margin-top:0}}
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
  var maps = all('[data-map]').map(function (box) {
    var frame = box.querySelector('.frame'), svg = frame.querySelector('svg'), focus = svg.querySelector('.focus rect');
    var w = +svg.getAttribute('width'), h = +svg.getAttribute('height');
    var wide = 0, tall = 0, scale = 0, fitted = true, x = w / 2, y = h / 2, held = null;
    function num(name) { return +focus.getAttribute(name); }
    function centre() {
      x = focus ? num('x') + num('width') / 2 : w / 2;
      y = focus ? num('y') + num('height') / 2 : h / 2;
    }
    function draw() {
      var seenW = wide / scale, seenH = tall / scale;
      x = seenW >= w ? w / 2 : Math.min(w - seenW / 2, Math.max(seenW / 2, x));
      y = seenH >= h ? h / 2 : Math.min(h - seenH / 2, Math.max(seenH / 2, y));
      svg.setAttribute('width', wide);
      svg.setAttribute('height', tall);
      svg.setAttribute('viewBox', [x - seenW / 2, y - seenH / 2, seenW, seenH].join(' '));
      box.querySelector('[data-scale]').textContent = Math.round(scale * 100) + '%';
    }
    function lowest() { return Math.min(0.25, wide / w); }
    function fit() {
      var most = focus ? Math.max(360, window.innerHeight * 0.75) : Infinity;
      scale = Math.min(1, wide / w);
      if (h * scale > most) { scale = Math.max(most / h, Math.min(scale, 0.6)); }
      tall = Math.round(Math.max(120, Math.min(most, h * scale)));
      fitted = true;
      centre();
      draw();
    }
    function zoom(to, px, py) {
      to = Math.min(3, Math.max(lowest(), to));
      if (px === undefined) {
        if (fitted) { centre(); }
      } else {
        x += (px - wide / 2) * (1 / scale - 1 / to);
        y += (py - tall / 2) * (1 / scale - 1 / to);
      }
      scale = to;
      fitted = false;
      draw();
    }
    var does = {out: function () { zoom(scale / 1.25); }, in: function () { zoom(scale * 1.25); }, fit: fit, full: function () { zoom(1); }};
    all('[data-zoom]', box).forEach(function (b) { b.addEventListener('click', does[b.dataset.zoom]); });
    frame.addEventListener('wheel', function (e) {
      if (!e.ctrlKey) { return; }
      e.preventDefault();
      var at = frame.getBoundingClientRect(), by = Math.max(-50, Math.min(50, e.deltaY * (e.deltaMode ? 20 : 1)));
      zoom(scale * Math.exp(-by * 0.006), e.clientX - at.left, e.clientY - at.top);
    }, {passive: false});
    frame.addEventListener('keydown', function (e) {
      var step = 60 / scale, moves = {ArrowLeft: [-step, 0], ArrowRight: [step, 0], ArrowUp: [0, -step], ArrowDown: [0, step]}[e.key];
      if (e.ctrlKey || e.metaKey || e.altKey) { return; }
      if (e.key === '+' || e.key === '=') { does.in(); } else if (e.key === '-') { does.out(); } else if (e.key === '0') { fit(); } else if (moves) {
        x += moves[0]; y += moves[1]; fitted = false; draw();
      } else { return; }
      e.preventDefault();
    });
    frame.addEventListener('pointerdown', function (e) {
      if (e.button !== 0 || e.pointerType === 'touch' || e.target.closest('g')) { return; }
      held = [e.clientX, e.clientY];
      frame.setPointerCapture(e.pointerId);
      frame.classList.add('held');
    });
    frame.addEventListener('pointermove', function (e) {
      if (!held) { return; }
      x -= (e.clientX - held[0]) / scale; y -= (e.clientY - held[1]) / scale;
      held = [e.clientX, e.clientY];
      fitted = false;
      draw();
    });
    ['pointerup', 'pointercancel'].forEach(function (name) {
      frame.addEventListener(name, function () { held = null; frame.classList.remove('held'); });
    });
    return function () {                                 /* it is on the screen: a first look fits, a later one keeps its zoom */
      var now = frame.clientWidth;
      if (!now || now === wide) { return; }
      wide = now;
      if (fitted) { fit(); } else { scale = Math.max(scale, lowest()); draw(); }
    };
  });
  window.addEventListener('resize', function () { maps.forEach(function (wake) { wake(); }); });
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
    maps.forEach(function (wake) { wake(); });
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


# About how wide a letter is, as a part of the font's size. A little generous, so the words fit whichever font is there
THIN_LETTERS, WIDE_LETTERS = set("ijlItf.,:;'|!()[] "), set("mwMWQO@%")


def _long(text: str, size: float) -> int:
    parts = sum(3 if c in THIN_LETTERS else 9 if c in WIDE_LETTERS else 7 if c.isupper() else 6 for c in text)     # tenths
    return math.ceil(parts * size / 10)


def _wrap(text: str | list[str], room: int, size: float) -> list[str]:
    """Lines that fit, broken after a space, an underscore, a dot, a slash or a dash, and inside a word only when it has none.
    A list: each part stays whole when a line can hold it."""
    if isinstance(text, list):
        out: list[str] = []
        for part in text:
            if out and _long(f"{out[-1]} {part}", size) <= room:
                out[-1] += f" {part}"
            else:
                *most, last = _wrap(part, room, size)
                if last == "\u2192" and most and _long(most[-1], size) <= room:
                    last = f"{most.pop()} {last}"        # an arrow may use the margin rather than stand alone
                out += [*most, last]
        return out
    words, word = [], ""
    for c in " ".join(text.split()):
        word += c
        if c in " _./-" or _long(word, size) > room - size:
            words.append(word)
            word = ""
    lines = [""]
    for w in words + [word]:
        if lines[-1] and _long(lines[-1] + w.rstrip(), size) > room:
            lines.append("")
        lines[-1] += w
    return [line.strip() for line in lines if line.strip()] or [""]


def _hash(text: str) -> str:
    return "sha256-" + base64.b64encode(hashlib.sha256(text.encode("utf-8")).digest()).decode("ascii")


# ---------------------------------------------------------------- one picture

HEAD, EDGE, LINE_HEIGHT = 34, 22, 17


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


def _at(letter: str, x: float, y: float, down: bool) -> str:
    return f"{letter}{y:.1f} {x:.1f}" if down else f"{letter}{x:.1f} {y:.1f}"


def _wave(curves: list[tuple], down: bool) -> str:
    """A wave along the curves, level again before the arrow."""
    dots = []
    for c in curves:
        steps = max(8, int(math.dist(c[:2], c[6:])) // 3)
        for i in range(steps + 1):
            t = i / steps
            u = 1 - t                                    # products, not powers: the same digits on every system, so CI can compare
            a, b, d, e = u * u * u, 3 * u * u * t, 3 * u * t * t, t * t * t
            dots.append((a * c[0] + b * c[2] + d * c[4] + e * c[6], a * c[1] + b * c[3] + d * c[5] + e * c[7]))
    out, gone = [_at("M", *dots[0], down)], 0.0
    long = sum(math.dist(a, b) for a, b in zip(dots, dots[1:]))
    for (ax, ay), (bx, by) in zip(dots, dots[1:]):
        step = math.dist((ax, ay), (bx, by))
        if not step:
            continue
        gone += step
        size = 3.2 * math.sin(gone * 2 * math.pi / 13) * min(1.0, max(0.0, (long - gone) / 10))
        out.append(_at("L", bx - (by - ay) / step * size, by + (bx - ax) / step * size, down))
    return "".join(out)


def _line(points: list[tuple[int, int]], look: str, down: bool = False) -> str:
    """down: the line runs top to bottom, and each point is (how far down, how far across)."""
    x, y = points[-1]
    curves = _curve(points[:-1] + [(x - 6, y)])
    if look == WAVY:
        path = _wave(curves, down)
    else:
        pairs = [points[0]] + [c[i:i + 2] for c in curves for i in (2, 4, 6)]
        said = [f"{b} {a}" if down else f"{a} {b}" for a, b in pairs]
        path = f"M{said[0]}" + "".join("C" + " ".join(said[i:i + 3]) for i in range(1, len(said), 3))
    head = f"M{y} {x}l-4-8h8z" if down else f"M{x} {y}l-8-4v8z"
    return f'<path class="e {look}" d="{path}"/><path class="a {look}" d="{head}"/>'


def _words(b: Box, aside: bool) -> tuple[list[str], list[str]]:
    """A box's name and the smaller words under it, wrapped to its width. The steps of a chain have an arrow between them."""
    room = BOX - 22
    names = _wrap([f"{s} \u2192" for s in b.lines[:-1]] + b.lines[-1:], room, 12.5)
    if b.native and not (b.status and not aside):
        return names, ["Native SQL"]
    if b.status and not aside:
        return names, []
    return names, _wrap(("at risk: " if b.look == "risk" else "") + b.sub, room, 11.5) if b.sub else []


def _head(p: Picture, column: int, main: int, kinds: set[str]) -> str:
    """Every column has a heading. A column of one kind of thing is called that."""
    if column == main:
        return p.heads[2]
    if column == 0:
        return p.heads[0]
    if column == main + 1:
        return p.used_by
    kinds = kinds - {GAP}
    return next(iter(kinds)) if len(kinds) == 1 and kinds != {STEPS} else p.heads[1] if column < main else p.used_by


def place(p: Picture) -> tuple[dict, dict[str, int], Placed]:
    """(each box's words, its height, where everything goes)."""
    words = {k: _words(b, p.aside) for k, b in p.boxes.items()}
    heights = {k: 13 + LINE_HEIGHT * len(names) + (14 * len(subs) + 1 if subs else 24 if p.boxes[k].status and not p.aside else 4)
               for k, (names, subs) in words.items()}
    placed = lay_out(heights, list(p.lines), p.zero, p.down, p.stay, p.order)
    main = max((placed.column[k] for k in p.zero), default=placed.columns - 1)
    if p.down:                                           # what feeds the table starts at the top, however much uses it
        over = min([placed.y[k] for k in p.boxes if placed.column[k] <= main] + [y for r in placed.routes.values() for c, y, _ in r if c <= main])
        placed.y.update({k: placed.y[k] - over for k in p.boxes if placed.column[k] <= main})
        placed.routes = {line: [(c, y - over * (c <= main), z) for c, y, z in r] for line, r in placed.routes.items()}
    return words, heights, placed


def picture(p: Picture) -> str:
    """One map of the page, left to right."""
    words, heights, placed = place(p)
    main = max((placed.column[k] for k in p.zero), default=placed.columns - 1)
    left = [EDGE + 28 * bool(placed.beside) + c * (BOX + BETWEEN) for c in range(placed.columns)]
    width = left[-1] + BOX + EDGE + (18 + PILL if p.aside else 0)
    height = HEAD + placed.height + EDGE

    def middle(k: str) -> int:
        return HEAD + placed.y[k] + heights[k] // 2
    out = [f'<title>{esc(p.title)}</title>']
    out += [f'<text class="h" x="{x}" y="18">{esc(_head(p, c, main, {b.kind for k, b in p.boxes.items() if placed.column[k] == c}).upper())}</text>'
            for c, x in enumerate(left)]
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
        names, subs = words[k]
        link = f' data-open="{b.row}"' if b.row else ""
        out.append(f'<g class="{b.look}{" gap" if b.look in GAP_LOOKS else ""}"{link}><title>{esc(b.full or b.lines[0])}</title>'
                   f'<rect x="{x}" y="{y}" width="{BOX}" height="{heights[k]}" rx="7"/>')
        out += [f'<text class="n" x="{x + 11}" y="{y + 19 + i * LINE_HEIGHT}">{esc(s)}</text>' for i, s in enumerate(names)]
        below = y + 17 + len(names) * LINE_HEIGHT
        out += [f'<text class="{"q" if b.native else "s"}" x="{x + 11}" y="{below + i * 14}">{esc(s)}</text>' for i, s in enumerate(subs)]
        if b.status and not p.aside:
            out.append(_pill(b.status, x + 9, below - 11))
            if b.native:
                out.append(f'<text class="q" x="{x + PILL + 15}" y="{below + 3}">Native SQL</text>')
        out.append("</g>")
        if b.status and p.aside and k in p.zero:
            out.append(_pill(b.status, x + BOX + 18, y + heights[k] // 2 - 10))
    return (f'<svg class="lin" role="img" aria-label="{esc(p.title)}" width="{width}" height="{height}" '
            f'viewBox="0 0 {width} {height}">' + "\n".join(out) + "</svg>")


# ---------------------------------------------------------------- the committed picture, top to bottom

SIDE, GUTTER, GAP_DOWN, STEP = 20, 128, 28, 19           # its margin, the room for the row headings, between rows, and a line of a list
MOST = 12                                                # measures named; the rest is a count


def _panel(x: int, y: int, wide: int, tall: int, title: str, lines: list[str]) -> str:
    return (f'<g class="used"><title>{esc(title)}</title><rect x="{x}" y="{y}" width="{wide}" height="{tall}" rx="7"/>'
            f'<text class="n" x="{x + 12}" y="{y + 20}">{esc(title)}</text>{"".join(lines)}</g>')


def story(s: Story) -> str:
    """The one file that may be committed: every step a row, every table a lane, what uses them below, a legend and nothing to click."""
    names = {k: _wrap(b.lines[0], 270, 12.5) for k, b in s.boxes.items()}
    kinds = [{b.kind for k, b in s.boxes.items() if s.at[k] == r} for r in range(len(s.rows))]
    subs = {k: b.sub if b.look in GAP_LOOKS or len(kinds[s.at[k]]) > 1 else "" for k, b in s.boxes.items()}
    wide = {k: max([_long(n, 12.5) for n in names[k]] + [_long(subs[k], 12), PILL - 4 if b.status else 0]) + 24 for k, b in s.boxes.items()}
    for lane in s.lanes():                               # one width per table's own steps, so they stand in one straight lane
        alone = [k for k in lane if sum(s.at[o] == s.at[k] for o in lane) == 1]
        wide.update(dict.fromkeys(alone, max((wide[k] for k in alone), default=0)))
    tall = {k: 13 + LINE_HEIGHT * len(names[k]) + (15 if subs[k] else 24 if b.status else 2) for k, b in s.boxes.items()}
    placed = lay_out(wide, list(s.lines), order=s.order, at=s.at, lanes=s.lanes())
    tops, y = [], 88
    for r in range(len(s.rows)):
        tops.append(y)
        y += max(tall[k] for k in s.boxes if s.at[k] == r) + GAP_DOWN
    y += 16                                              # room for the lines that fan out to what uses the tables
    deep = [max(tall[k] for k in s.boxes if s.at[k] == r) for r in range(len(s.rows))]
    x = {k: SIDE + GUTTER + placed.y[k] for k in s.boxes}

    # what uses the model: its reports, its measures, and the catalog metric of each
    shown = s.measures[:MOST]
    linked = [m for m in shown if m.metric]
    counted = plural(len(s.measures), "measure") + (f", {plural(s.calculated, 'calculated column')}" if s.calculated else "")
    lists = [m.name for m in shown] + ([f"and {len(s.measures) - MOST} more"] if len(s.measures) > MOST else [])
    measures_wide = max([_long(counted, 12.5)] + [_long(n, 12) for n in lists]) + 24
    metrics = plural(len({m.metric for m in s.measures if m.metric}), "catalog metric")
    metric_wide = max([_long(m.metric, 12) for m in linked] + [0])
    metrics_wide = max(_long(metrics, 12.5), metric_wide + 14 + _long("signed link", 12) + 18) + 24
    report_lines = {r.name: ["report on this model,", "no visuals yet"] if r.empty else ["report"] for r in s.reports}
    reports_wide = max([_long(r.name, 12.5) for r in s.reports] + [_long(w, 12) for v in report_lines.values() for w in v] + [0]) + 24
    parts = ([reports_wide] if s.reports else []) + ([measures_wide] if s.measures or s.calculated else []) + ([metrics_wide] if linked else [])
    summary_wide, legend_wide = max(_long(s.title, 18), _long(s.summary, 13)), sum(75 + _long(w, 12) for _, w in LEGEND)
    inner = max(placed.height, sum(parts) + 46 * (len(parts) - 1), summary_wide - GUTTER, legend_wide - GUTTER)
    width = GUTTER + inner + 2 * SIDE
    right = width - SIDE
    lines_tall = 34 + STEP * len(lists)
    y_metrics = right - metrics_wide
    x_measures = (y_metrics - 46 if linked else right) - measures_wide
    height = y + (max(lines_tall, len(s.reports) * 74) if parts else -GAP_DOWN - 16) + 52

    out = [f"<title>{esc(s.title)}</title>", f"<style>{SVG_CSS}</style>",
           f'<rect class="bg" width="{width}" height="{height}" stroke="none"/>',
           f'<text class="big" x="{SIDE}" y="34">{esc(s.title)}</text>', f'<text class="sum" x="{SIDE}" y="57">{esc(s.summary)}</text>']
    for r, heading in enumerate(s.rows + (["Used by"] if parts else [])):
        at = tops[r] + deep[r] // 2 + 4 if r < len(s.rows) else y + 20
        said = _wrap(heading.upper(), GUTTER - 14, 13)
        out += [f'<text class="hh" x="{SIDE}" y="{at - 7 * (len(said) - 1) + 14 * i}">{esc(w)}</text>' for i, w in enumerate(said)]
    for (a, b), look in sorted(s.lines.items()):
        if (a, b) in placed.beside:                      # it closes a loop: around the side
            xa, xb, ya, yb = x[a], x[b], tops[s.at[a]] + tall[a] // 2, tops[s.at[b]] + tall[b] // 2
            bend = min(xa, xb) - 30
            out.append(f'<path class="e {look}" d="M{xa} {ya}C{bend} {ya} {bend} {yb} {xb - 6} {yb}"/>'
                       f'<path class="a {look}" d="M{xb} {yb}l-8-4v8z"/>')
            continue
        points = [(tops[s.at[a]] + tall[a], x[a] + wide[a] // 2)]
        for r, across, _ in placed.routes[(a, b)]:
            points += [(tops[r], SIDE + GUTTER + across), (tops[r] + deep[r], SIDE + GUTTER + across)]
        out.append(_line(points + [(tops[s.at[b]], x[b] + wide[b] // 2)], look, down=True))

    def below(tables: set[str], to: int, top: int) -> None:
        for t in sorted(tables, key=s.order.index):
            under = [(tops[s.at[t]] + tall[t], x[t] + wide[t] // 2)]
            if s.at[t] < len(s.rows) - 1:                # another row of tables is below this one
                under.append((tops[-1] + deep[-1], under[0][1]))
            out.append(_line(under + [(top, to)], "solid", down=True))
    if parts:
        for i, r in enumerate(s.reports):
            below(r.tables, SIDE + GUTTER + reports_wide // 2, y + 74 * i)
        if s.measures or s.calculated:
            below(s.feeds, x_measures + measures_wide // 2, y)
    for k in sorted(s.boxes, key=lambda k: (s.at[k], x[k], k)):
        b, top = s.boxes[k], tops[s.at[k]]
        out.append(f'<g class="{b.look}{" gap" if b.look in GAP_LOOKS else ""}"><title>{esc(b.full or b.lines[0])}</title>'
                   f'<rect x="{x[k]}" y="{top}" width="{wide[k]}" height="{tall[k]}" rx="7"/>')
        out += [f'<text class="n" x="{x[k] + 12}" y="{top + 19 + i * LINE_HEIGHT}">{esc(n)}</text>' for i, n in enumerate(names[k])]
        under = top + 17 + LINE_HEIGHT * len(names[k])
        if subs[k]:
            out.append(f'<text class="w" x="{x[k] + 12}" y="{under}">{esc(subs[k])}</text>')
        elif b.status:
            out.append(_pill(b.status, x[k] + 10, under - 11))
        out.append("</g>")
    for i, r in enumerate(s.reports):
        top, said = y + 74 * i, report_lines[r.name]
        out.append(_panel(SIDE + GUTTER, top, reports_wide, 32 + 15 * len(said), r.name, [
            f'<text class="w" x="{SIDE + GUTTER + 12}" y="{top + 37 + 15 * j}">{esc(w)}</text>' for j, w in enumerate(said)]))
    if s.measures or s.calculated:
        out.append(_panel(x_measures, y, measures_wide, lines_tall, counted, [
            f'<text class="{"m" if i < len(linked) else "w"}" x="{x_measures + 12}" y="{y + 41 + STEP * i}">{esc(n)}</text>'
            for i, n in enumerate(lists)]))
    if linked:
        marks = []
        for i, m in enumerate(linked):
            at = y + 41 + STEP * i
            out.append(_line([(x_measures + measures_wide, at - 4), (y_metrics, at - 4)], "solid"))
            marks.append(f'<text class="m" x="{y_metrics + 12}" y="{at}">{esc(m.metric)}</text>')
            after = y_metrics + 12 + metric_wide + 14
            marks.append(f'<g class="st-{LOOKS[TRACED][0]}">{_icon(TRACED, after, at - 10)}<text class="l" x="{after + 16}" y="{at}">signed link</text></g>'
                         if m.signed else f'<text class="w" x="{after}" y="{at}">not signed</text>')
        out.append(_panel(y_metrics, y, metrics_wide, 34 + STEP * len(linked), metrics, marks))
    at = SIDE
    for look, said in LEGEND:
        out.append(f'<g>{_line([(at, height - 20), (at + 44, height - 20)], look)}<text class="w" x="{at + 52}" y="{height - 16}">{said}</text></g>')
        at += 75 + _long(said, 12)
    return (f'<svg xmlns="http://www.w3.org/2000/svg" class="lin" role="img" aria-label="{esc(s.title + ". " + s.summary)}" width="{width}" '
            f'height="{height}" viewBox="0 0 {width} {height}">' + "\n".join(out) + "</svg>")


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
    if p is None:
        return f'<div class="card">{esc(missing)}</div>'
    tools = "".join(f'<button type="button" data-zoom="{z}" aria-label="{said}" title="{said}">{words}</button>' for z, words, said in (
        ("out", "\u2212", "Zoom out"), ("in", "+", "Zoom in"), ("fit", "Fit", "Fit the whole map"), ("full", "100%", "Actual size")))
    return (f'<div class="map" data-map><div class="tools"><span class="muted small">Drag the background to move. Ctrl and the wheel, or +, - and '
            f'0, to zoom</span><span class="small" data-scale></span>{tools}</div><div class="frame" tabindex="0" role="group" '
            f'aria-label="{esc(p.title)}. Plus and minus zoom, 0 fits, arrow keys move">{picture(p)}</div></div>')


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


SHORT_OWNER = {IN_CATALOG: "Set in catalog"}             # in a column, where the whole sentence would fill every row


def _owner(row) -> str:
    said = IN_CATALOG.removeprefix("An owner is ") if row.owner == IN_CATALOG else row.owner
    return f'<p class="owner"><b>Owner:</b> {esc(said)}</p>'


def _asked(t: TableView, most: int | None = None) -> str:
    """What built each warehouse table a branch stops at or starts from: Yes, No or Not checked, each with why."""
    out = []
    for name, answers in t.asked[:most]:
        out.append(f'<h3>What built {esc(name)}?</h3><dl class="asked">' + "".join(
            f'<dt class="{answer.split()[0]}">{answer}</dt><dd>{esc(question)}<br><span class="muted small">{esc(why)}</span></dd>'
            for question, answer, why in answers) + "</dl>")
        if name in t.maybe:
            out.append(f'<p class="muted small">{esc(t.maybe[name])}</p>')
    if most is not None and len(t.asked) > most:
        out.append(f'<p class="muted small">{len(t.asked) - most} more: open the table\'s page.</p>')
    return "".join(out)


def _remarks(t: TableView) -> str:
    """What the warehouse says beside the branches, such as a write that dbt doesn't have."""
    return "".join(f'<p class="muted small">{esc(line)}</p>' for line in t.row.remarks)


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
    out.append(_asked(t, 3))
    if t.row.remarks:
        out.append(f"<h3>What the warehouse adds</h3>{_remarks(t)}")
    out.append(f"{_owner(t.row)}<h3>To do</h3>{_todo(t.row)}")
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
                    f"<td>{esc(SHORT_OWNER.get(r.owner, r.owner))}</td></tr>")
    owners = sorted({t.row.owner for t in m.tables})
    status = [("", "Every status"), ("attention", "Needs attention")] + [(s, s) for s in STATUSES] + \
        [("native", "Native SQL"), ("personal", "Personal location")]
    return (f'<section data-pane id="cov-{m.id}" hidden><h2>{esc(m.name)}: {plural(len(m.tables), "table")}, {m.attention} '
            f'need{"s" if m.attention == 1 else ""} attention</h2>'
            f'<p class="muted">{"From the " + esc(view.scan) if m.scanned else "From the model files on disk"}</p>'
            f'<div class="tiles">{tiles}</div><div class="split"><div><form class="bar" data-filter>'
            f'<label>Status <select name="status">{_options(status)}</select></label>'
            f'<label>Owner <select name="owner">{_options([("", "Every owner")] + [(o, SHORT_OWNER.get(o, o)) for o in owners])}</select></label>'
            '<label>Search <input name="search" type="search" autocomplete="off"></label>'
            f'<span class="muted small" data-shown role="status">{len(m.tables)} shown</span></form><div class="scroll"><table><thead><tr>'
            "<th>Table</th><th>Status</th><th>Traced to</th><th>Query</th><th>Owner</th></tr></thead><tbody>" + "".join(rows)
            + "</tbody></table></div>" + (f'<p class="muted small">Set in catalog: {esc(IN_CATALOG[0].lower() + IN_CATALOG[1:])}. Countersign keeps no '
                                          "name from a catalog.</p>" if IN_CATALOG in owners else "") + "</div><div>" + "".join(_side(t, i == 0) for i, t in enumerate(m.tables)) + "</div></div></section>")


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
    return "".join(out) + _outside(view) + "</section>"


def _outside(view: View) -> str:
    """Tables built outside dbt, for each warehouse, as the plain lines the commands print."""
    if not view.built:
        return ""
    return ("<h3>Built outside dbt</h3><p class=\"muted\">Every table and view a warehouse lists, counted once. Not checked is never part of "
            'nothing recorded, and a possible builder is only a note.</p><div class="cards">' + "".join(
                f'<div class="card"><h3>{esc(c.title())}</h3>' + "".join(f"<p>{esc(line.strip())}</p>" for line in c.lines()[1:]) + "</div>"
                for c in view.built) + "</div>")


def _uses(usage: Usage | None, t: TableView) -> str:
    known = sum(t.users.values())
    out = [f'<h3>Used by</h3><p><b>Built on it: {known}</b>' + (" (" + esc(", ".join(plural(n, k) for k, n in t.users.items())) + ")" if known else "")
           + "</p>"]
    if t.empty:
        out.append(f'<p><b>Built on the model: {sum(t.empty.values())}</b> ({esc(", ".join(plural(n, k) for k, n in sorted(t.empty.items())))}), '
                   "no visuals yet</p>")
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
            + (f"<p>Comes from: {esc(', '.join(r.sources))}</p>" if r.sources else "") + _remarks(t) + "</div>"
            + (f'<div class="card">{_asked(t)}</div>' if t.asked else "") + f'<div class="card"><h3>Why it matters</h3>'
            f'<p>{esc(t.why)}</p>{_uses(m.usage, t)}</div><div class="card">{_owner(r)}<h3>To do</h3>'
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
