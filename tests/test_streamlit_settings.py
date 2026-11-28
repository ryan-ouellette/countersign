"""Step 6: Streamlit is pinned exactly, and the review app's settings keep it local with usage statistics off."""

from __future__ import annotations

import re
import shutil
import tempfile
import unittest
from importlib import metadata
from pathlib import Path

from tests.support import ROOT

from countersign_core.app_settings import config_path, import_problems, settings_problems
from countersign_core.project import Project

PINNED = "1.67.0"
GOOD = (ROOT / ".streamlit" / "config.toml").read_text(encoding="utf-8")


class Pin(unittest.TestCase):
    def test_requirements_pin_streamlit_exactly(self):
        lines = [line.strip() for line in (ROOT / "requirements.txt").read_text(encoding="utf-8").splitlines()]
        pins = [line for line in lines if re.match(r"streamlit\b", line)]
        self.assertEqual(pins, [f"streamlit=={PINNED}"])

    def test_the_installed_version_matches_the_pin(self):
        try:
            installed = metadata.version("streamlit")
        except metadata.PackageNotFoundError:
            self.skipTest("Streamlit is not installed")
        self.assertEqual(installed, PINNED)


class Settings(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.project = Project(Path(self._tmp.name))
        config_path(self.project).parent.mkdir()

    def tearDown(self):
        self._tmp.cleanup()

    def write(self, text: str) -> None:
        config_path(self.project).write_text(text, encoding="utf-8")

    def test_the_committed_config_passes(self):
        self.assertEqual(settings_problems(Project()), [])

    def test_listening_on_the_network_is_refused(self):
        self.write(GOOD.replace('address = "127.0.0.1"', 'address = "0.0.0.0"'))
        self.assertEqual(settings_problems(self.project), ["server.address is '0.0.0.0', must be '127.0.0.1'"])

    def test_usage_statistics_on_is_refused(self):
        self.write(GOOD.replace("gatherUsageStats = false", "gatherUsageStats = true"))
        self.assertEqual(settings_problems(self.project), ["browser.gatherUsageStats is True, must be False"])

    def test_a_missing_setting_or_file_is_refused(self):
        self.write(GOOD.replace("enableXsrfProtection = true\n", ""))
        self.assertEqual(settings_problems(self.project),
                         ["server.enableXsrfProtection is '(not set)', must be True"])
        config_path(self.project).unlink()
        self.assertEqual(settings_problems(self.project), [".streamlit/config.toml is missing"])

    def test_a_launcher_must_pass_the_same_settings(self):
        self.write(GOOD)
        launcher = self.project.root / "run_app.ps1"
        launcher.write_text("streamlit run scripts/review_app/app.py --server.address 127.0.0.1\n", encoding="utf-8")
        problems = settings_problems(self.project)
        self.assertEqual(len(problems), 3)
        self.assertTrue(all("does not pass" in p for p in problems))
        launcher.write_text("streamlit run scripts/review_app/app.py --server.address 127.0.0.1 `\n"
                            "  --browser.gatherUsageStats false --server.headless true\n", encoding="utf-8")
        self.assertEqual(settings_problems(self.project), ["run_app.ps1 does not pass --client.toolbarMode minimal"])
        launcher.write_text("streamlit run scripts/review_app/app.py --server.address 127.0.0.1 `\n"
                            "  --browser.gatherUsageStats false --server.headless true --client.toolbarMode minimal\n",
                            encoding="utf-8")
        self.assertEqual(settings_problems(self.project), [])

    def test_the_deploy_button_must_stay_hidden(self):
        for toolbar in ('toolbarMode = "auto"', 'toolbarMode = "developer"'):
            self.write(GOOD.replace('toolbarMode = "minimal"', toolbar))
            self.assertEqual(settings_problems(self.project),
                             [f"client.toolbarMode is {toolbar.split(' = ')[1].strip(chr(34))!r}, must be 'minimal'"])
        self.write(GOOD.replace('[client]\ntoolbarMode = "minimal"', "[client]"))
        self.assertEqual(settings_problems(self.project), ["client.toolbarMode is '(not set)', must be 'minimal'"])

    def test_the_real_launcher_passes_every_flag(self):
        text = " ".join((ROOT / "run_app.ps1").read_text(encoding="utf-8").split())
        for flag in ("--server.address 127.0.0.1", "--browser.gatherUsageStats false", "--server.headless true",
                     "--client.toolbarMode minimal"):
            self.assertIn(flag, text)


class Imports(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.scripts = Path(self._tmp.name) / "scripts"
        shutil.copytree(ROOT / "scripts", self.scripts, ignore=shutil.ignore_patterns("__pycache__"))

    def tearDown(self):
        self._tmp.cleanup()

    def test_the_real_scripts_pass(self):
        self.assertEqual(import_problems(ROOT / "scripts"), [])

    def test_streamlit_in_the_core_is_caught(self):
        (self.scripts / "countersign_core" / "scratch.py").write_text("import streamlit as st\n", encoding="utf-8")
        (self.scripts / "sign_extra.py").write_text("from streamlit import session_state\n", encoding="utf-8")
        problems = import_problems(self.scripts)
        self.assertEqual(len(problems), 2)
        self.assertTrue(any(p.startswith("countersign_core/scratch.py imports streamlit") for p in problems))

    def test_the_app_may_import_streamlit_but_not_the_ai_side(self):
        app = self.scripts / "review_app"          # a copy of the real app folder (it exists since step 7)
        app.mkdir(exist_ok=True)
        (app / "scratch_screen.py").write_text("import streamlit as st\nfrom countersign_core import inbox\n",
                                               encoding="utf-8")
        self.assertEqual(import_problems(self.scripts), [])
        (app / "bad.py").write_text("import draft_metric\nfrom ai_gateway import Gateway\n", encoding="utf-8")
        problems = import_problems(self.scripts)
        self.assertEqual(len(problems), 2)
        self.assertTrue(all("must not load the AI side" in p for p in problems))


if __name__ == "__main__":
    unittest.main()
