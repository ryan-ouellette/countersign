"""The lineage view (lineage step L1, commit 4): the layout, what each picture shows, the page and the committed picture. Made-up
models in throwaway projects, and the demo in a temporary copy."""

from __future__ import annotations

import base64
import contextlib
import hashlib
import html.parser
import io
import random
import re
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest import mock

from tests import fake_lineage as fl
from tests.support import HAS_MANIFEST, ROOT, demo_copy
from tests.test_lineage import BAD, FEED, GOOD, TYPED, UNKNOWN, WEB, both
from tests.test_lineage_downstream import CONSUMER, NOW, Downstream, other_model, work

import scan_lineage
from countersign_core import (lineage_draw as ld, lineage_graph as lg, lineage_rules as lr, lineage_store as ls,
                              lineage_view as lv, status)
from countersign_core.lineage_layout import SPACE, lay_out

PERSONAL = r'Excel.Workbook(File.Contents("C:\Users\made.up\budget.xlsx"))'
CORE = ROOT / "scripts" / "countersign_core"


class Layout(unittest.TestCase):
    @staticmethod
    def some(seed: int):
        r = random.Random(seed)
        keys = [f"n{i}" for i in range(30)]
        lines = [(a, b) for i, a in enumerate(keys) for b in r.sample(keys[i + 1:], min(2, len(keys) - i - 1))]
        return {k: r.choice((30, 46, 80)) for k in keys}, lines

    def test_boxes_never_overlap_and_lines_run_left_to_right_around_them(self):
        for seed in range(12):
            heights, lines = self.some(seed)
            p = lay_out(heights, lines)
            spans: dict[int, list] = {}
            for k in heights:
                spans.setdefault(p.column[k], []).append((p.y[k], p.y[k] + heights[k]))
            for column in spans.values():
                column.sort()
                self.assertTrue(all(b[0] - a[1] >= SPACE - 2 for a, b in zip(column, column[1:])), seed)
            for a, b in lines:
                self.assertLess(p.column[a], p.column[b])
                self.assertEqual([c for c, _, _ in p.routes[(a, b)]], list(range(p.column[a] + 1, p.column[b])))
                for c, y, _ in p.routes[(a, b)]:
                    self.assertFalse(any(top <= y <= bottom for top, bottom in spans.get(c, ())), f"a line crosses a box ({seed})")
            self.assertGreaterEqual(min(p.y.values()), 0)

    def test_the_order_things_are_given_in_changes_nothing(self):
        heights, lines = self.some(3)
        first = lay_out(heights, lines)
        items = list(heights.items())
        random.Random(1).shuffle(items)
        self.assertEqual(vars(lay_out(dict(items), lines[::-1])), vars(first))

    def test_a_loop_is_drawn_and_doesnt_hang(self):
        p = lay_out(dict.fromkeys("abc", 40), [("a", "b"), ("b", "a"), ("b", "c")])
        self.assertEqual(len(p.y), 3)
        self.assertEqual(len(p.beside) + len(p.routes), 3)

    def test_two_tables_of_the_main_column_stay_in_it(self):
        p = lay_out(dict.fromkeys(("s", "t", "u", "m"), 40), [("s", "t"), ("t", "u"), ("u", "m")], {"t", "u"}, {"m"})
        self.assertEqual((p.column, p.beside), ({"s": 0, "t": 1, "u": 1, "m": 2}, {("t", "u")}))

    def test_nothing_and_a_long_chain(self):
        self.assertEqual(lay_out({}, []).height, 0)
        keys = [f"k{i:04}" for i in range(2000)]
        self.assertEqual(lay_out(dict.fromkeys(keys, 20), list(zip(keys, keys[1:]))).columns, 2000)


class Viewed(Downstream):
    def view(self, only=None) -> lv.View:
        return lv.build(self.report(), only)

    def table(self, name: str, model: int = 0) -> lv.TableView:
        return next(t for t in self.view().models[model].tables if t.row.table == name)

    @staticmethod
    def looks(p: lv.Picture) -> list[str]:
        return sorted(b.look for b in p.boxes.values())


class Pictures(Viewed):
    def test_every_bad_branch_has_a_gap_box_and_a_dashed_line(self):
        self.set_up({"Good": GOOD, "Part": both(GOOD, BAD), "Broken": BAD, "Typed": TYPED, "Odd": UNKNOWN, "Mine": PERSONAL, "Web": WEB})
        view = self.view()
        wanted = {"Good": None, "Part": "broken", "Broken": "broken", "Typed": "none", "Odd": "unknown", "Mine": "broken", "Web": "broken"}
        for t in view.models[0].tables:
            gaps = {b.look for b in t.picture.boxes.values()} & {"broken", "none", "unknown"}
            self.assertEqual(gaps, {wanted[t.row.table]} - {None}, t.row.table)
            dashed = {a for (a, _), look in t.picture.lines.items() if look == lv.DASHED}
            self.assertEqual(dashed, {k for k in t.picture.boxes if k.startswith("gap:")})
        whole = view.models[0].picture
        self.assertEqual({k for k in whole.boxes if whole.boxes[k].status}, whole.zero)
        self.assertEqual(sum(look == "broken" for look in self.looks(whole)), 3, "BAD is one box, read by two tables; one web, one personal")

    def test_a_loop_and_too_many_steps_show_as_gaps_too(self):
        self.set_up({"T": GOOD})
        self.set("lineage.max_hops", 1)
        t = self.table("T")
        self.assertEqual((t.row.lineage, [b.lines[0] for b in t.picture.boxes.values() if b.look == "unknown"]),
                         (lg.COULDNT, ["Couldn't be followed"]))

    def test_declared_lines_are_wavy(self):
        self.set_up({"T": WEB}, declared_sources=[FEED])
        t = self.table("T")
        self.assertEqual({look for (a, _), look in t.picture.lines.items() if a == "declared:feed"}, {lv.WAVY})
        self.assertEqual(t.traced_to, "Rates feed")

    def test_folding_keeps_every_name_and_never_hides_a_gap(self):
        self.set_up({"T": GOOD, "B": BAD})
        t, whole = self.table("T"), self.view().models[0].picture
        folded = [b for b in whole.boxes.values() if len(b.lines) > 1]
        self.assertEqual([b.lines for b in folded], [["good.csv", "raw.good", "Good"]])
        self.assertEqual(len(t.picture.boxes), 4)                          # its own page shows each step alone
        self.assertIn("broken", self.looks(whole))

    def test_a_personal_place_is_never_named(self):
        self.set_up({"T": PERSONAL})
        text = ld.page(self.view())
        for hidden in ("made.up", "budget", "Users"):
            self.assertNotIn(hidden, text)
        self.assertIn("A personal location, masked", text)

    def test_from_one_source_to_every_table_across_models(self):
        self.set_up({"T": BAD, "U": GOOD})
        self.set("lineage.extra_folders", [fl.write_model(self.project.root, "Other", {"X": other_model("W", "Test", "T")})])
        sources = {label: p for label, p in self.view().sources}
        p = next(p for label, p in sources.items() if label.startswith("dbo.Nowhere"))
        self.assertEqual({b.lines[0] for b in p.boxes.values() if b.status}, {"T", "X"})

    def test_one_model_only_still_shows_the_whole_chain(self):
        self.set_up({"T": BAD})
        self.set("lineage.extra_folders", [fl.write_model(self.project.root, "Other", {"X": other_model("W", "Test", "T")})])
        view = self.view("other")
        self.assertEqual([m.name for m in view.models], ["Other"])
        self.assertIn("broken", self.looks(view.models[0].tables[0].picture))
        self.assertIn("Only the pages of other", view.left_out[0])
        self.assertEqual(self.view("nothing").models, [])

    def test_too_many_pictures_are_left_out_out_loud(self):
        self.set_up({"T": GOOD, "U": GOOD, "V": GOOD})
        with mock.patch.object(lv, "MAX_PICTURES", 2):
            view = self.view()
        self.assertEqual([t.picture is None for t in view.models[0].tables], [False, False, True])
        self.assertIn("Pictures of 1 tables", view.left_out[0])
        self.assertIn("No picture in this file", ld.page(view))


class Words(Viewed):
    def test_what_built_it_says_no_only_where_it_looked(self):
        self.set_up({"T": BAD})
        (name, answers), = self.table("T").asked
        self.assertEqual((name, [a for _, a, _ in answers]), ("dbo.Nowhere", ["No", "Not checked", "No"]))
        self.set("lineage.warehouses", [{**fl.WAREHOUSE, "load_records": []}])
        self.assertEqual([a for _, a, _ in self.table("T").asked[0][1]], ["No", "Not checked", "Not checked"])
        self.set("lineage.warehouses", [])
        self.assertEqual([a for _, a, _ in self.table("T").asked[0][1]], ["Not checked"] * 3)

    def test_a_missing_manifest_is_not_checked_never_no(self):
        self.set_up({"T": BAD})
        (self.project.root / "records" / "manifest.json").unlink()
        answers = {q: a for q, a, _ in self.table("T").asked[0][1]}
        self.assertEqual(answers["Built by a dbt model?"], "Not checked")

    def test_who_uses_a_table_and_who_only_uses_the_model(self):
        self.set_up({"T": GOOD})
        self.scan(*self.spaces())
        model = self.view().models[1]
        self.assertTrue(model.scanned)
        a, b = model.tables
        self.assertEqual((a.users, b.users), ({}, {"measure": 1}))
        self.assertEqual(len(a.loose), 4)                                  # two reports, a dashboard and an app
        self.assertIn("1 measure is at risk", b.why)
        self.assertIn("4 more use the model, but which tables isn't known", a.why)
        self.assertNotIn("at risk", a.why)

    def test_a_report_whose_page_is_read_isnt_listed_as_unknown(self):
        self.set_up({"T": GOOD, "U": GOOD})
        fl.add_formulas(self.project.root, 0, "column k")
        self.set("lineage.report_folders", [fl.write_report(self.project.root, "R", {"P": [fl.fld("Column", "T", "k")]})])
        view = self.view()
        t, u = view.models[0].tables
        self.assertEqual((t.loose, u.loose, u.users), ([], [], {}))

    def test_many_users_become_one_box_with_a_count_and_keep_the_risk(self):
        self.set_up({"T": BAD})
        fl.add_formulas(self.project.root, 0, *[f"measure M{i:02} = COUNTROWS(T)" for i in range(20)])
        t = self.table("T")
        self.assertEqual(t.users, {"measure": 20})
        more, = [b for b in t.picture.boxes.values() if b.key.startswith("more:")]
        self.assertEqual((more.lines, more.look, len(t.picture.down)), (["13 more"], "risk", lv.MAX_USERS))

    def test_a_declared_consumer_is_followed_back(self):
        self.set_up({"T": BAD}, consumers=[CONSUMER])
        (label, p), = self.view().consumers
        self.assertIn("Planning tool", label)
        self.assertIn(lv.WAVY, p.lines.values())
        self.assertIn("broken", self.looks(p))

    def test_a_model_that_cant_be_read_has_words_and_no_picture(self):
        self.set_up({"T": GOOD})
        self.scan(work(1, "Sales", [fl.scan_model(10, "M", {"A": GOOD}, schemaRetrievalError="made up")]))
        model = self.view().models[1]
        self.assertEqual((model.picture, model.tables[0].picture, model.attention), (None, None, 1))
        self.assertIn("No map: the model couldn&#x27;t be read", ld.page(self.view()))


class Tags(html.parser.HTMLParser):
    def __init__(self, text: str):
        super().__init__(convert_charrefs=True)
        self.tags: list[tuple[str, dict]] = []
        self.blocks: dict[str, str] = {}
        self.inside = ""
        self.feed(text)

    def handle_starttag(self, tag, attrs):
        self.tags.append((tag, dict(attrs)))
        self.inside = tag

    def handle_data(self, data):
        if self.inside in ("script", "style"):
            self.blocks[self.inside] = self.blocks.get(self.inside, "") + data

    def handle_endtag(self, tag):
        self.inside = ""


def luminance(color: str) -> float:
    parts = [int(color[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    r, g, b = (c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in parts)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


class Page(Viewed):
    def test_the_policy_names_the_style_and_the_script_that_are_there(self):
        self.set_up({"T": GOOD})
        found = Tags(ld.page(self.view()))
        policy = next(a["content"] for t, a in found.tags if a.get("http-equiv") == "Content-Security-Policy")
        self.assertTrue(policy.startswith("default-src 'none';"))
        for name in ("style", "script"):
            digest = base64.b64encode(hashlib.sha256(found.blocks[name].encode()).digest()).decode()
            self.assertIn(f"{name}-src 'sha256-{digest}'", policy)
        self.assertNotIn("unsafe", policy)
        self.assertFalse([t for t, a in found.tags if any(k.startswith("on") or k == "style" for k in a)])

    def test_the_same_view_gives_the_same_bytes(self):
        self.set_up({"T": both(GOOD, BAD), "U": WEB}, declared_sources=[FEED])
        self.assertEqual(ld.page(self.view()), ld.page(self.view()))

    def test_every_status_and_every_id(self):
        self.set_up({"A": GOOD, "B": both(GOOD, BAD), "C": BAD, "D": TYPED, "E": UNKNOWN, "F": WEB}, declared_sources=[FEED])
        found = Tags(ld.page(self.view()))
        ids = [a["id"] for _, a in found.tags if "id" in a]
        self.assertEqual(len(ids), len(set(ids)))
        for name, prefix in (("data-pick", "row-"), ("data-open", "tab-"), ("data-model", "cov-")):
            wanted = {prefix + a[name] for _, a in found.tags if name in a}
            self.assertTrue(wanted and wanted <= set(ids), name)
        for m, prefix in (("m0", "map-"), ("m0", "cov-"), ("all", "map-"), ("all", "cov-"), ("0", "src-")):
            self.assertIn(prefix + m, ids)

    def test_no_sources_and_no_consumers_still_have_a_page(self):
        self.set_up({"D": TYPED})
        text = ld.page(self.view())
        self.assertIn('id="src-"', text)
        self.assertIn('id="con-"', text)

    def test_the_steps_to_copy_keep_their_lines(self):
        self.set_up({"T": WEB})
        self.assertIn("\n    - id: &lt;short-name&gt;\n", ld.page(self.view()))

    def test_public_or_not_is_said(self):
        self.set_up({"T": GOOD})
        self.assertIn("Before you share this file", ld.page(self.view()))
        self.assertNotIn("Before you share this file", ld.page(self.view(), public=True))


class Colors(unittest.TestCase):
    def test_text_can_be_read(self):
        for text, fill in ld.PAIRS:
            a, b = sorted((luminance(ld.PALETTE[text]), luminance(ld.PALETTE[fill])), reverse=True)
            self.assertGreaterEqual((a + 0.05) / (b + 0.05), 4.5, f"{text} on {fill}")

    def test_every_color_is_in_one_place(self):
        used = set()
        for name in ("lineage_draw.py", "lineage_view.py", "lineage_layout.py"):
            used |= set(re.findall(r"#[0-9a-fA-F]{6}\b|#[0-9a-fA-F]{3}\b", (CORE / name).read_text(encoding="utf-8")))
        self.assertEqual(used, set(ld.PALETTE.values()))

    def test_every_status_has_its_own_icon_look_and_words(self):
        for table in (ld.ICONS, ld.LOOKS, ld.WORDS):
            self.assertEqual(set(table), set(lg.STATUSES))
            self.assertEqual(len({str(v) for v in table.values()}), len(lg.STATUSES))

    def test_every_gap_has_a_dashed_border(self):
        for look in ("broken", "none", "unknown"):
            self.assertRegex(ld.SVG_CSS, rf"\.lin \.{look} rect\{{[^}}]*stroke-dasharray")


class Command(Viewed):
    def run_it(self, call, *args) -> tuple[int, str]:
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = call(self.project, *args)
        return code, out.getvalue()

    def test_the_view_is_saved_where_git_ignores_it(self):
        self.set_up({"T": GOOD})
        code, out = self.run_it(scan_lineage.view, None)
        path = self.project.root / "scans" / "lineage" / "view.html"
        self.assertEqual((code, path.is_file()), (0, True), out)
        self.assertNotIn(b"\r\n", path.read_bytes())
        self.assertIsNotNone(ls.view_made(self.project))
        self.assertEqual(ls.runs(self.project), [], "a view isn't a saved graph")
        self.assertEqual(self.run_it(scan_lineage.view, "Nobody")[0], 1)

    def test_it_isnt_saved_where_git_would_see_it(self):
        self.set_up({"T": GOOD})
        (self.project.root / ".gitignore").write_text("", encoding="utf-8")
        code, out = self.run_it(scan_lineage.view, None)
        self.assertEqual((code, ls.view_file(self.project).exists()), (1, False))
        self.assertIn("not git-ignored", out)

    def level(self, level: str | None):
        entry = {"folder": self.project_folder(), "sensitivity": level, "lowered_because": "a made-up model with made-up tables"} if level else self.project_folder()
        self.set("model_source.folders", [entry])

    def project_folder(self) -> str:
        return next(p for p in self.project.root.rglob("Test.SemanticModel")).relative_to(self.project.root).as_posix()

    def test_only_a_public_model_may_be_drawn_for_git(self):
        self.set_up({"T": GOOD})
        path = self.project.root / "docs" / "lineage" / "test_lineage.svg"
        for level in (None, "internal", "confidential"):
            self.level(level)
            code, out = self.run_it(scan_lineage.svg, "Test", False)
            self.assertEqual((code, path.exists()), (1, False), out)
            self.assertIn("isn't a public model", out)
        self.level("public")
        self.assertEqual(self.run_it(scan_lineage.svg, "Test", True)[0], 3, "there is none yet")
        self.assertEqual(self.run_it(scan_lineage.svg, "Test", False)[0], 0)
        self.assertEqual(self.run_it(scan_lineage.svg, "Test", True)[0], 0)
        path.write_bytes(path.read_bytes().replace(b"\n", b"\r\n"))
        self.assertEqual(self.run_it(scan_lineage.svg, "Test", True)[0], 0, "git's line endings don't matter")
        path.write_text(path.read_text(encoding="utf-8").replace("Traced", "Tracked"), encoding="utf-8")
        self.assertEqual(self.run_it(scan_lineage.svg, "Test", True)[0], 3)

    def test_a_public_model_that_reads_a_private_one_is_refused(self):
        self.set_up({"T": other_model("W", "Other", "X")})
        self.level("public")
        self.set("lineage.extra_folders", [fl.write_model(self.project.root, "Other", {"X": GOOD})])
        code, out = self.run_it(scan_lineage.svg, "Test", False)
        self.assertEqual(code, 1)
        self.assertIn("reads Other", out)

    def test_the_status_screen_counts_and_names_the_newest_view(self):
        self.set_up({"T": GOOD, "B": BAD})
        section = status._lineage(self.project)
        self.assertEqual((section.overall, section.view), ("failed", None))
        self.assertIn("1 passed, 1 failed", section.rollup_line)
        self.assertIn("not checked", section.scan_line)
        self.run_it(scan_lineage.view, None)
        self.assertIn("scans/lineage/view.html, made ", status._lineage(self.project).view)
        self.set("lineage.enabled", False)
        self.assertIn("lineage.enabled is false", status._lineage(self.project).problem)

    def test_options_that_dont_go_together(self):
        for wrong in (["--view", "--checks"], ["--check"], ["--svg", "X", "--view"]):
            with mock.patch("sys.argv", ["scan_lineage.py", *wrong]), contextlib.redirect_stderr(io.StringIO()), \
                    self.assertRaises(SystemExit) as stopped:
                scan_lineage.main()
            self.assertEqual(stopped.exception.code, 2)


@unittest.skipUnless(HAS_MANIFEST, "needs a dbt manifest")
class Demo(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        cls.addClassCleanup(cls.folder.cleanup)
        cls.report = lr.run(demo_copy(Path(cls.folder.name)), NOW)
        cls.view = lv.build(cls.report)

    def test_the_committed_picture_is_up_to_date(self):
        fresh = ld.picture(lv.committed(self.report, "fec"), alone=True) + "\n"
        self.assertTrue(ls.same_text(ROOT / "docs" / "lineage" / "fec_lineage.svg", fresh),
                        "draw it again: python scripts/scan_lineage.py --svg FEC")

    def test_it_shows_every_hop_and_nothing_from_a_scan_or_the_catalog(self):
        text = (ROOT / "docs" / "lineage" / "fec_lineage.svg").read_text(encoding="utf-8")
        ET.fromstring(text)
        for name in ("FEC bulk downloads", "raw.candidates", "stg_fec__committees", "int_ie__current_filings", "dim_candidates.parquet",
                     "filing_reviews", "Independent Expenditures", "Share of Spending Opposing"):
            self.assertIn(name, text)
        for other in ("MET-", "Metric catalog", "DateTable"):
            self.assertNotIn(other, text)

    def test_the_counts_are_the_checks_counts(self):
        files = [m for m in self.view.models if not m.scanned]
        self.assertEqual({s: sum(m.count(s) for m in files) for s in lg.STATUSES},
                         {lg.TRACED: 6, lg.PARTLY: 3, lg.DECLARED: 2, lg.BROKEN: 3, lg.NO_SOURCE: 4, lg.COULDNT: 3})
        self.assertEqual(sum(m.native for m in files), 4)

    def test_every_table_has_a_picture_and_the_page_is_whole(self):
        self.assertTrue(all(t.picture for m in self.view.models for t in m.tables if t.row.key))
        self.assertTrue(ld.page(self.view).rstrip().endswith("</html>"))


del Viewed, Downstream


if __name__ == "__main__":
    unittest.main()
