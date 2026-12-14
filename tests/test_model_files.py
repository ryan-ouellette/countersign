"""Which Power BI model files Countersign may open (Connectors C5): the allow-list, every refusal, links never
followed, .pbi/ never opened, and the guard against committing a data file. All offline, on a copy of the made-up model."""

from __future__ import annotations

import builtins
import io
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests.support import ROOT, ModelCopy, make_directory_link

from countersign_core import model_files as mf

MAX = 2048 * 1024


class AllowList(unittest.TestCase):
    def test_allowed_paths(self):
        for rel in ("definition.pbism", ".platform", "definition/model.tmdl", "definition/tables/Sales.tmdl",
                    "definition/cultures/en-US.tmdl", "DEFINITION/Tables/Sales.TMDL",
                    "Copilot/Instructions/instructions.md", "Copilot/Instructions/version.json",
                    "Copilot/schema.json", "Copilot/VerifiedAnswers/version.json",
                    "Copilot/VerifiedAnswers/definitions/a.json", "Copilot/VerifiedAnswers/definitions/x/y.json"):
            with self.subTest(rel=rel):
                self.assertTrue(mf.allowed(rel))

    def test_refused_paths(self):
        for rel in (".pbi/cache.abf", ".pbi/localSettings.json", "model.bim", "diagramLayout.json",
                    "definition/tables/Sales.tmdl.bak", "definition.pbism/x", "tables/Sales.tmdl",
                    "Copilot/other.md", "Copilot/Instructions/notes.md", "data.parquet", "x.csv",
                    "definition/../.pbi/cache.abf"):
            with self.subTest(rel=rel):
                self.assertFalse(mf.allowed(rel) and ".." not in rel)


class Reading(ModelCopy):
    def test_walk_lists_allowed_files_and_leaves_pbi_alone_without_entering_it(self):
        self.plant_data_cache()
        listing = mf.walk(self.folder)
        self.assertIn("definition/tables/Sales.tmdl", listing.files)
        self.assertIn("definition.pbism", listing.files)
        self.assertIn(".pbi/", listing.left_alone)
        self.assertIn("diagramLayout.json", listing.left_alone)
        self.assertFalse(any(".pbi" in f.split("/") for f in listing.files))
        self.assertFalse(any(f.startswith(".pbi/") and f != ".pbi/" for f in listing.left_alone))

    def test_read_one_file(self):
        text = mf.read_model_file(self.folder, "definition/tables/Sales.tmdl", MAX)
        self.assertTrue(text.startswith("/// Completed orders"))

    def test_every_refusal_says_why(self):
        self.plant_data_cache()
        self.write("model.bim", "{}")
        self.write("definition/big.tmdl", "table T\n" + "x" * 3000)
        (self.folder / "definition" / "latin1.tmdl").write_bytes(b"table Caf\xe9\n")
        cases = {
            ".pbi/cache.abf": ".pbi/ holds the model's data cache",
            ".pbi/localSettings.json": ".pbi/ holds the model's data cache",
            "model.bim": "not on the model file allow-list",
            "diagramLayout.json": "not on the model file allow-list",
            "../outside.tmdl": "a path with . or .. isn't read",
            "C:/Windows/win.ini": "only a path inside the model folder",
            "/etc/passwd": "only a path inside the model folder",
            "definition/missing.tmdl": "not found",
            "definition/latin1.tmdl": "not UTF-8 text",
        }
        for rel, words in cases.items():
            with self.subTest(rel=rel):
                with self.assertRaises(mf.ModelFileRefused) as raised:
                    mf.read_model_file(self.folder, rel, MAX)
                self.assertIn(words, str(raised.exception))
        with self.assertRaises(mf.ModelFileRefused) as raised:
            mf.read_model_file(self.folder, "definition/big.tmdl", 1024)
        self.assertIn("too big to be a model file", str(raised.exception))

    def test_only_allowed_files_are_ever_opened(self):
        """Every path passed to open while the whole model is read: allow-listed, inside the folder, never .pbi/."""
        from countersign_core import pbip_model as pm
        from countersign_core.service_scan import identity_patterns
        self.plant_data_cache()
        opened: list[str] = []
        real_open, real_io_open = builtins.open, io.open

        def spy(file, *args, **kwargs):
            opened.append(str(file))
            return real_open(file, *args, **kwargs)

        with mock.patch("builtins.open", spy), mock.patch("io.open", spy):
            model = pm.read_model("copy", self.folder, MAX, identity_patterns())
        self.assertIsNone(model.problem)
        self.assertTrue(opened)
        root = self.folder.resolve()
        for path in opened:
            p = Path(path).resolve()
            rel = p.relative_to(root).as_posix()            # raises when outside the folder
            self.assertTrue(mf.allowed(rel), rel)
            self.assertNotIn(".pbi", Path(rel).parts)
        self.assertIs(io.open, real_io_open)

    def test_a_link_inside_the_folder_is_never_followed(self):
        outside = self.base / "outside"
        outside.mkdir()
        (outside / "planted.tmdl").write_text(f"table Planted\n\t/// {self.MARKER}\n\tcolumn C\n", encoding="utf-8")
        link = self.folder / "definition" / "tables" / "linked"
        make_directory_link(link, outside)
        self.assertTrue(mf.is_link(link))
        listing = mf.walk(self.folder)
        self.assertIn("definition/tables/linked", listing.links)
        self.assertFalse(any("planted" in f for f in listing.files))
        with self.assertRaises(mf.ModelFileRefused) as raised:
            mf.read_model_file(self.folder, "definition/tables/linked/planted.tmdl", MAX)
        self.assertIn("a link isn't followed", str(raised.exception))

    def test_the_model_folder_itself_may_not_be_a_link(self):
        link = self.base / "Linked.SemanticModel"
        make_directory_link(link, self.folder)
        with self.assertRaises(mf.ModelFileRefused) as raised:
            mf.read_model_file(link, "definition.pbism", MAX)
        self.assertIn("the model folder itself is a link", str(raised.exception))


class NeverCommitted(unittest.TestCase):
    def test_data_file_reasons(self):
        self.assertIn(".pbi folder", mf.data_file_reason("powerbi/FEC.SemanticModel/.pbi/cache.abf"))
        self.assertIn(".pbi folder", mf.data_file_reason("x/.PBI/localSettings.json"))
        self.assertIn(".abf", mf.data_file_reason("backup/model.ABF"))
        self.assertIn("localSettings.json", mf.data_file_reason("powerbi/FEC.Report/localSettings.json"))
        for fine in ("powerbi/FEC.SemanticModel/definition/model.tmdl", "docs/abf.md", "pbi/x.json"):
            self.assertIsNone(mf.data_file_reason(fine), fine)

    def _repo(self) -> Path:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        subprocess.run(["git", "init", "-q", str(root)], check=True, capture_output=True, timeout=60)
        return root

    def test_staged_data_files_are_found(self):
        root = self._repo()
        cache = root / "A.SemanticModel" / ".pbi" / "cache.abf"
        cache.parent.mkdir(parents=True)
        cache.write_bytes(b"data")
        (root / "ok.txt").write_text("fine", encoding="utf-8")
        subprocess.run(["git", "add", "-f", "ok.txt", "A.SemanticModel/.pbi/cache.abf"], cwd=root, check=True,
                       capture_output=True, timeout=60)
        found, problem = mf.staged_or_tracked_data_files(root)
        self.assertIsNone(problem)
        self.assertEqual(found, ["A.SemanticModel/.pbi/cache.abf"])

    def test_outside_git_the_guard_says_it_couldnt_ask(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        found, problem = mf.staged_or_tracked_data_files(Path(tmp.name))
        self.assertEqual(found, [])
        self.assertIsNotNone(problem)

    def test_the_pre_commit_hook_stops_a_staged_cache_and_lets_a_clean_commit_through(self):
        root = self._repo()
        hooks = (ROOT / ".githooks").as_posix()
        ident = ["-c", "user.name=Test", "-c", "user.email=" + "test" + "@" + "contoso.example", "-c",
                 f"core.hooksPath={hooks}"]
        cache = root / "B.SemanticModel" / ".pbi" / "cache.abf"
        cache.parent.mkdir(parents=True)
        cache.write_bytes(b"data")
        (root / "ok.txt").write_text("fine", encoding="utf-8")
        subprocess.run(["git", "add", "-f", "ok.txt", "B.SemanticModel/.pbi/cache.abf"], cwd=root, check=True,
                       capture_output=True, timeout=60)
        stopped = subprocess.run(["git", *ident, "commit", "-qm", "t"], cwd=root, capture_output=True, timeout=60)
        self.assertNotEqual(stopped.returncode, 0)
        self.assertIn("Commit stopped", stopped.stdout.decode() + stopped.stderr.decode())
        subprocess.run(["git", "rm", "-q", "--cached", "B.SemanticModel/.pbi/cache.abf"], cwd=root, check=True,
                       capture_output=True, timeout=60)
        clean = subprocess.run(["git", *ident, "commit", "-qm", "t"], cwd=root, capture_output=True, timeout=60)
        self.assertEqual(clean.returncode, 0, clean.stderr.decode())


if __name__ == "__main__":
    unittest.main()
