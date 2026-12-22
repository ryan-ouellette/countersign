"""Step 7, part 1: the Status screen (with Streamlit's built-in test runner, no browser) and its read-only core."""

from __future__ import annotations

import datetime as dt
import hashlib
import os
import re
import shutil
import tempfile
import unittest
from pathlib import Path

from tests.support import FACT_YML, IDENTITY, ROOT, SIGNER, TempProject, needs_dbt_state, write_safety_report

from countersign_core import ledger
from countersign_core.app_settings import write_problems
from countersign_core.identity import GitIdentity
from countersign_core.project import DEFAULT_ROOT, ROOT_VARIABLE, Project
from countersign_core.status import _without_title, build_status, friendly_time, friendly_timestamps

try:
    from streamlit.testing.v1 import AppTest
except ImportError:          # the screen tests skip without Streamlit; the core tests still run
    AppTest = None
needs_streamlit = unittest.skipIf(AppTest is None, "Streamlit is not installed")

APP = str(ROOT / "scripts" / "review_app" / "app.py")
CYCLE = "dimension:fct_independent_expenditures.election_cycle"


FRIENDLY = r"[A-Z][a-z]{2} \d{1,2}, \d{4}, \d{1,2}:\d{2} [AP]M"      # e.g. Nov 27, 2026, 11:34 PM
ISO = re.compile(r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}")


class FriendlyTimes(unittest.TestCase):
    def test_one_friendly_local_format(self):
        self.assertEqual(friendly_time("2026-11-27T23:34:10"), "Nov 27, 2026, 11:34 PM")
        self.assertEqual(friendly_time("2026-11-27T00:05:00"), "Nov 27, 2026, 12:05 AM")
        self.assertEqual(friendly_time("2026-11-27T12:00:00"), "Nov 27, 2026, 12:00 PM")
        self.assertEqual(friendly_time("2026-01-03T09:07:00"), "Jan 3, 2026, 9:07 AM")
        aware = dt.datetime(2026, 11, 28, 4, 34, tzinfo=dt.timezone.utc)
        self.assertEqual(friendly_time(aware), friendly_time(aware.astimezone().replace(tzinfo=None)))
        self.assertIsNone(friendly_time(None))
        self.assertEqual(friendly_time("not a time"), "not a time")

    def test_timestamps_inside_text_are_rewritten(self):
        text = "Generated 2026-11-27T23:11:21 from the log; period 2026-11-25T23:33:40 to 2026-11-25 23:34."
        out = friendly_timestamps(text)
        self.assertIsNone(ISO.search(out), out)
        self.assertIn("Generated Nov 27, 2026, 11:11 PM from the log", out)
        self.assertEqual(friendly_timestamps("file 2026-11-27 only"), "file 2026-11-27 only")   # dates alone stay

    def test_the_report_title_is_dropped(self):
        self.assertEqual(_without_title("# AI exposure report\n\nGenerated now.\n## Who"), "Generated now.\n## Who")
        self.assertEqual(_without_title("No title here"), "No title here")


class ProjectRoot(unittest.TestCase):
    def test_countersign_root_points_project_elsewhere(self):
        saved = os.environ.pop(ROOT_VARIABLE, None)
        try:
            self.assertEqual(Project().root, DEFAULT_ROOT)
            with tempfile.TemporaryDirectory() as tmp:
                os.environ[ROOT_VARIABLE] = tmp
                self.assertEqual(Project().root, Path(tmp).resolve())
                self.assertEqual(Project(Path("x")).root, Path("x"))     # an explicit root still wins
        finally:
            os.environ.pop(ROOT_VARIABLE, None)
            if saved is not None:
                os.environ[ROOT_VARIABLE] = saved


class WriteDetection(unittest.TestCase):
    def check(self, code: str) -> list[str]:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "screen.py"
            path.write_text(code, encoding="utf-8")
            return write_problems(path)

    def test_reading_is_allowed(self):
        self.assertEqual(self.check("import json\nrows = []\nrows.append(1)\ntext = open('x').read()\n"
                                    "data = open('y', 'rb').read()\n"), [])

    def test_signing_writing_and_running_are_caught(self):
        for code in ("from countersign_core.signing import commit\n", "signing.sign_reviewed(p, [], {}, confirmed=True)\n",
                     "drafts.reject_draft('x', 'y')\n", "import subprocess\n", "Path('x').write_text('y')\n",
                     "open('x', 'w')\n", "ledger.append(path, [])\n", "import shutil\n"):
            self.assertTrue(self.check(code), code)


@needs_dbt_state
class StatusCore(TempProject):
    def test_everything_signed(self):
        self.sign_everything()
        status = build_status(self.project, IDENTITY)
        self.assertEqual(status.who.label, f"{IDENTITY.name}, Business Owner")
        self.assertEqual((len(status.models), status.usable_metrics, len(status.metrics)), (3, 5, 5))
        self.assertTrue(status.ledger.ok)
        self.assertEqual(status.ledger.counts[ledger.SIGNED], 46)
        self.assertEqual(status.ledger.without_role, 0)                  # new entries all record a role
        self.assertEqual([(s.signer_id, s.role, s.allowed) for s in status.signers],
                         [(SIGNER, "Business Owner", True)])
        self.assertIsNotNone(status.safety.problem)                      # no safety report in a fresh copy

    def test_an_unknown_identity_is_not_a_signer(self):
        status = build_status(self.project, GitIdentity("Someone Else", "else@example.com"))
        self.assertIsNone(status.who.signer_id)
        self.assertIn("not a listed signer", status.who.label)

    def test_allowed_ai_providers_are_shown_and_never_read_as_all_ai_off(self):
        status = build_status(self.project, IDENTITY)
        self.assertEqual(status.safety.ai_providers_line,
                         "AI providers allowed (governance/organization.yml, adapters.ai_providers): claude, gemini, ollama")
        self.assertIn("does not cover agents that connect over MCP", status.safety.MCP_NOTE)
        self.assertIn("An empty list does not mean all AI is off", status.safety.MCP_NOTE)
        self.set_setting("adapters.ai_providers", [])
        self.assertIn(": none. Countersign calls no AI model until an admin adds one",
                      build_status(self.project, IDENTITY).safety.ai_providers_line)
        self.set_setting("adapters.ai_providers", ["azure_openai"])
        line = build_status(self.project, IDENTITY).safety.ai_providers_line
        self.assertIn("can't be read, so no AI provider can be used (adapters.ai_providers: azure_openai isn't built yet", line)

    def test_no_dbt_build_is_a_warning_and_everything_is_not_checked(self):
        self.sign_everything()
        shutil.rmtree(self.project.dbt_dir / "target")
        status = build_status(self.project, IDENTITY)
        self.assertIn("no dbt manifest", status.governance_problem)
        self.assertIn("no dbt build results", status.build.problem)
        self.assertEqual((len(status.models), len(status.metrics)), (3, 5))
        self.assertEqual(status.rubric_counts, {"passed": 0, "failed": 0, "not checked": 8})
        self.assertEqual((status.usable_metrics, status.models_signed_and_passing), (0, 0))


@needs_streamlit
@needs_dbt_state
class StatusScreen(TempProject):
    def setUp(self):
        super().setUp()
        self.sign_everything()
        self.safety_report = self.project.governance_dir / "ai_safety_report.json"
        write_safety_report(self.safety_report)                          # made up: never the real reports
        now = dt.datetime.now().isoformat(timespec="seconds")
        (self.project.governance_dir / "ai_exposure_report.md").write_text(
            f"# AI exposure report\n\nGenerated {now} from a made-up log.\n\n## Who received content\n\nNobody.\n",
            encoding="utf-8")
        self._saved = os.environ.get(ROOT_VARIABLE)
        os.environ[ROOT_VARIABLE] = str(self.project.root)

    def tearDown(self):
        if self._saved is None:
            os.environ.pop(ROOT_VARIABLE, None)
        else:
            os.environ[ROOT_VARIABLE] = self._saved
        super().tearDown()

    def run_app(self):
        at = AppTest.from_file(APP, default_timeout=120).run()
        self.assertEqual([e.value for e in at.exception], [])
        return at

    def text(self, at) -> str:
        parts = [e.value for kind in ("title", "caption", "markdown", "success", "warning", "error", "subheader")
                 for e in getattr(at, kind)]
        return "\n".join(str(p) for p in parts)

    def file_hashes(self) -> dict[str, str]:
        return {p.relative_to(self.project.root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
                for p in sorted(self.project.root.rglob("*")) if p.is_file()}

    def test_the_status_screen_renders_everything(self):
        at = self.run_app()
        text = self.text(at)
        self.assertIn("Countersign status", text)
        self.assertIn("Signing as:", text)
        self.assertIn("3 of 3 models signed and passing the rubric; 5 of 5 metrics usable by the AI", text)
        self.assertRegex(text, rf"Last build: {FRIENDLY}")
        self.assertRegex(text, rf"Read at {FRIENDLY}\.")
        self.assertIsNone(ISO.search(text), "an ISO timestamp is still shown")
        self.assertIn("Chain intact:", text)
        self.assertIn("46 signed", text)
        self.assertIn("Allowed roles (governance/organization.yml): Business Analyst, Business Owner, Product Owner", text)
        self.assertIn("Identity source: git_signers", text)
        self.assertIn("Business Owner signing: on", text)
        self.assertRegex(text, rf"\d+ of \d+ AI safety checks passed at {FRIENDLY}")
        exposure = [m.value for m in at.markdown if "Who received content" in str(m.value)]
        self.assertEqual(len(exposure), 1)
        self.assertNotIn("# AI exposure report", exposure[0])          # the expander already says it
        self.assertIsNone(ISO.search(exposure[0]))
        self.assertEqual(len(at.dataframe), 6)        # models, metrics, signers, every Power BI model check (C5),
                                                      # every Service rule result (C4b: the
                                                      # tenant settings rules, not checked with no capture), every check
        self.assertIn("AI providers allowed (governance/organization.yml, adapters.ai_providers): claude, gemini, ollama", text)
        self.assertIn("does not cover agents that connect over MCP", text)

    def test_an_edited_item_shows_up(self):
        self.edit(FACT_YML, "Two-year FEC election cycle, for example 2024.",
                  "Two-year FEC election cycle, for example 2026.")
        text = self.text(self.run_app())
        self.assertIn("1 edited since signing", text)
        self.assertIn("2 of 3 models signed and passing the rubric; 0 of 5 metrics usable by the AI", text)
        self.assertIn("Changed since the last build", text)

    def test_no_dbt_build_shows_a_warning(self):
        shutil.rmtree(self.project.dbt_dir / "target")
        self.assertIn("Governance can't be checked", self.text(self.run_app()))

    def test_not_checked_is_counted_next_to_passed_and_failed(self):
        text = self.text(self.run_app())
        self.assertIn("Rubric: 8 passed, 0 failed, 0 not checked.", text)
        self.assertRegex(text, rf"3 of 3 AI safety checks passed at {FRIENDLY} \(0 failed, 0 not checked\)")
        self.assertNotIn("Failing:", text)
        shutil.rmtree(self.project.dbt_dir / "target")
        text = self.text(self.run_app())
        self.assertIn("Rubric: 0 passed, 0 failed, 8 not checked.", text)
        self.assertIn("0 of 3 models signed and passing the rubric; 0 of 5 metrics usable by the AI", text)

    def test_a_failed_safety_check_is_counted_and_named(self):
        write_safety_report(self.safety_report, failing=("made-up check two",))
        text = self.text(self.run_app())
        self.assertRegex(text, rf"2 of 3 AI safety checks passed at {FRIENDLY} \(1 failed, 0 not checked\)")
        self.assertIn("Failing: made-up check two", text)

    def test_refresh_is_the_only_control_and_nothing_changes(self):
        before = self.file_hashes()
        at = self.run_app()
        self.assertEqual([b.label for b in at.button], ["Refresh"])
        for kind in ("checkbox", "text_input", "text_area", "selectbox", "multiselect", "radio", "toggle",
                     "number_input", "date_input", "slider"):
            self.assertEqual(len(getattr(at, kind)), 0, kind)
        at.button[0].click().run()
        self.assertEqual([e.value for e in at.exception], [])
        self.assertEqual(self.file_hashes(), before)


if __name__ == "__main__":
    unittest.main()
