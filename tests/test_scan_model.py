"""scan_model.py (Connectors C5): counts only, never a person or a planted data value; the guard against a tracked or
staged Power BI data file; adapter none and the pipeline's --if-configured; and the settings it reads. All offline, in
a throwaway git repository holding the made-up model."""

from __future__ import annotations

import contextlib
import io
import subprocess

from tests.support import MODEL_FIXTURE_REL, ModelCopy, ScanProject, TempProject

import scan_model
from countersign_core import settings as S
from countersign_core import settings_edit
from countersign_core.settings import SettingsError, load_settings

PLANTED = ("jordan", "Users\\", "personal/", "contoso_example")


class Command(ScanProject):
    def run_command(self, where=None, if_configured=False) -> tuple[int, str]:
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = scan_model.run(self.project, where, if_configured)
        return code, out.getvalue()

    @property
    def model_dir(self):
        return self.project.root / MODEL_FIXTURE_REL

    def test_counts_only_and_no_person(self):
        code, text = self.run_command()
        self.assertEqual(code, 0, text)
        for line in ("Model: Contoso Sales.SemanticModel  (TMDL, 21 files read, 0 not read)",
                     "  Tables: 10 (6 Power Query, 2 calculated, 1 entered data, 1 calculation group)",
                     "  Columns: 24 (18 visible, 6 hidden); described 13, not described 11",
                     "  Measures: 5; described 3, not described 2; in display folders 4",
                     "  Relationships: 4",
                     "  Synonyms: 9 on 3 tables and 4 columns and measures (1 culture)",
                     "  Roles: 1 (1 table permission; filter text restricted)",
                     "  Tables by source: database table 1, native SQL 2, file 1, calculated table 3, entered data 1, "
                     "couldn't check 2",
                     "  Values with a person inside text: 4, classified restricted (expression DataFolder, measure "
                     "Sales[Notes Link] expression, partition Targets source, role Region Managers)",
                     "  Files left alone on purpose: diagramLayout.json"):
            self.assertIn(line, text.splitlines())
        for planted in PLANTED:
            self.assertNotIn(planted, text)
        self.assertNotIn("SELECT", text)
        self.assertNotIn("sql.contoso.example", text)

    def test_the_same_output_twice(self):
        self.assertEqual(self.run_command(), self.run_command())

    def test_planted_data_cache_is_left_alone_and_never_printed(self):
        marker = ModelCopy.MARKER
        pbi = self.model_dir / ".pbi"
        pbi.mkdir()
        (pbi / "cache.abf").write_text(marker, encoding="utf-8")
        (pbi / "localSettings.json").write_text('{"x": "%s"}' % marker, encoding="utf-8")
        code, text = self.run_command()
        self.assertEqual(code, 0, text)
        self.assertNotIn(marker, text)
        self.assertIn(".pbi/ (data cache and local settings)", text)

    def test_a_staged_data_file_stops_the_command(self):
        cache = self.model_dir / ".pbi" / "cache.abf"
        cache.parent.mkdir()
        cache.write_bytes(b"data")
        subprocess.run(["git", "add", "-f", str(cache.relative_to(self.project.root))], cwd=self.project.root,
                       check=True, capture_output=True, timeout=60)
        code, text = self.run_command()
        self.assertEqual(code, 4)
        self.assertIn("A Power BI data file is tracked or staged for commit", text)
        self.assertIn("git restore --staged PATH", text)
        self.assertNotIn("Tables:", text)

    def test_adapter_none(self):
        settings_edit.set_value(self.project.settings, "adapters.model_source", "none")
        code, text = self.run_command()
        self.assertEqual(code, 1)
        self.assertIn("Not checked: adapters.model_source is none: no Power BI model files are read", text)
        self.assertEqual(self.run_command(if_configured=True)[0], 0)

    def test_where(self):
        self.assertEqual(self.run_command(where="Contoso Sales")[0], 0)
        self.assertEqual(self.run_command(where="Contoso Sales.SemanticModel")[0], 0)
        code, text = self.run_command(where="Nope")
        self.assertEqual(code, 1)
        self.assertIn("No configured model folder is named Nope", text)

    def test_a_broken_file_or_missing_folder_fails_the_command(self):
        (self.model_dir / "definition" / "tables" / "Broken.tmdl").write_text("table B\n\t\t\tcolumn C\n",
                                                                                 encoding="utf-8")
        code, text = self.run_command()
        self.assertEqual(code, 1)
        self.assertIn("  Not checked: definition/tables/Broken.tmdl: definition/tables/Broken.tmdl line 2: indented "
                      "deeper than the object it belongs to", text)
        self.assertIn("Not checked never counts as passing", text)
        settings_edit.set_value(self.project.settings, "model_source.folders", ["models/Gone.SemanticModel"])
        code, text = self.run_command()
        self.assertEqual(code, 1)
        self.assertIn("Model: models/Gone.SemanticModel  not checked: folder not found: models/Gone.SemanticModel",
                      text)

    def test_a_bad_setting_reads_nothing(self):
        settings_edit.set_value(self.project.settings, "model_source.max_file_kb", 1)
        code, text = self.run_command()
        self.assertEqual(code, 1)
        self.assertIn("Settings problem, nothing read", text)


class Settings(TempProject):
    def problems(self) -> list[str]:
        try:
            load_settings(self.project)
        except SettingsError as e:
            return e.problems
        return []

    def test_demo_reads_the_fixture_and_template_reads_nothing(self):
        s = load_settings(self.project)
        self.assertEqual(s.get("adapters.model_source"), "pbip_folder")
        demo = S.load_setting(self.project, "model_source")
        self.assertEqual(demo["max_file_kb"], 2048)
        template = self.project.root / "governance" / "templates" / "organization.yml"
        self.project.settings.write_text(template.read_text(encoding="utf-8"), encoding="utf-8")
        s = load_settings(self.project)
        self.assertEqual(s.get("adapters.model_source"), "none")
        self.assertEqual(s.get("model_source.folders"), [])

    def test_adapter_values(self):
        for value, words in (("repo_api", "repo_api isn't built yet"),
                             ("powerbi_modeling_mcp", "powerbi_modeling_mcp isn't built yet"),
                             ("fabric_definition", "fabric_definition is not allowed: Fabric's Get Semantic Model "
                                                   "Definition call needs read and write permission"),
                             ("github", 'unknown adapter "github"')):
            with self.subTest(value=value):
                settings_edit.set_value(self.project.settings, "adapters.model_source", value)
                self.assertTrue(any(words in p for p in self.problems()), self.problems())
        settings_edit.set_value(self.project.settings, "adapters.model_source", "none")
        self.assertEqual(self.problems(), [])

    def test_folder_rules(self):
        cases = (
            ("not a list", "must be a list of *.SemanticModel folders"),
            (["models/Sales"], "whose name ends in .SemanticModel"),
            (["models\\Sales.SemanticModel"], "a relative path uses forward slashes"),
            (["../Sales.SemanticModel"], "may not contain . or .. parts"),
            (["x/.pbi/Sales.SemanticModel"], "may not be inside a .pbi folder"),
            (["a/B.SemanticModel", "a/B.SemanticModel"], "listed twice"),
            (["a/B.SemanticModel", "a/B.SemanticModel/c/D.SemanticModel"], "inside another listed folder"),
            ([3], "must be a folder path"),
        )
        for value, words in cases:
            with self.subTest(value=value):
                settings_edit.set_value(self.project.settings, "model_source.folders", value)
                self.assertTrue(any(words in p for p in self.problems()), self.problems())
        for good in (["C:\\repos\\models\\Sales.SemanticModel"], ["C:/repos/Sales.SemanticModel"],
                     ["powerbi/FEC.SemanticModel", MODEL_FIXTURE_REL], []):
            with self.subTest(good=good):
                settings_edit.set_value(self.project.settings, "model_source.folders", good)
                self.assertEqual(self.problems(), [])

    def test_max_file_kb(self):
        for bad in (15, 10241, "big", True):
            with self.subTest(bad=bad):
                settings_edit.set_value(self.project.settings, "model_source.max_file_kb", bad)
                self.assertTrue(any(p.startswith("model_source.max_file_kb: must be a whole number from 16 to 10240")
                                    for p in self.problems()))
        settings_edit.remove_key(self.project.settings, "model_source.max_file_kb")
        self.assertIn("model_source.max_file_kb: missing", self.problems())



class SavedResults(ScanProject):
    """Model check results saved in one second (the clock frozen) keep their order: the newest is compared and kept,
    and pruning removes only older ones. The old names ("Z.json", "Z-1.json") sorted the plain name last, so it was
    taken as the newest and pruning deleted the real newest."""

    def test_results_saved_in_one_second_keep_their_order_after_pruning(self):
        import json
        from types import SimpleNamespace
        from countersign_core import model_results
        reports = [SimpleNamespace(checked_at="2026-12-19T10:00:00+0000",
                                   as_dict=lambda n=n: {"checked_at": "2026-12-19T10:00:00+0000", "run": n})
                   for n in range(5)]
        names = [model_results.save_results(self.project, r, keep_runs=2).stem for r in reports]
        self.assertEqual(names, ["20261219T100000Z"] + [f"20261219T100000Z-{n:03d}" for n in range(2, 6)])
        folder = model_results.results_dir(self.project)
        kept = [json.loads(p.read_text(encoding="utf-8"))["run"] for p in model_results._saved(folder)]
        self.assertEqual(kept, [3, 4])
        self.assertIsNone(model_results.save_results(self.project, reports[4], keep_runs=2))   # same as the newest
        (folder / "20261219T100000Z-10.json").write_text("{}", encoding="utf-8")   # an old unpadded name
        self.assertEqual(model_results._saved(folder)[-1].stem, "20261219T100000Z-10")
        self.assertEqual(model_results._new_name(model_results._saved(folder), "20261219T095959Z"), "20261219T100000Z-011")
