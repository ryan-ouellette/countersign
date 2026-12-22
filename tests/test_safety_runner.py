"""check_ai_safety.py --only and --list: part of the checks can run on their own, and a partial run changes no file under
governance/. Each test starts the script as its own program, because its checks run as the file loads."""

from __future__ import annotations

import os
import subprocess
import sys
import unittest

from tests.support import ROOT

SCRIPT = ROOT / "scripts" / "check_ai_safety.py"
CARD = "card number is blocked; ordinary FEC numbers are not"
AUDIT = "the audit log records each block without repeating the sensitive value"
REPORTS = "generated reports aren't rewritten when only their time would change, and a real change is written"
NOT_REWRITTEN = "governance/ai_safety_report.json was not rewritten."

# Runs the script with the gateway's detectors switched off, so the card number check has to fail.
BROKEN = """
import runpy, sys
script = sys.argv[1]
sys.path.insert(0, sys.argv[2])
import ai_gateway
ai_gateway.Gateway.detect = lambda *args, **kwargs: []
sys.argv = [script, *sys.argv[3:]]
runpy.run_path(script, run_name="__main__")
"""


def governance_files() -> dict[str, tuple[int, int]]:
    """Every file under governance/, the git-ignored audit log included, by size and time. Nothing is opened."""
    return {p.relative_to(ROOT).as_posix(): (p.stat().st_size, p.stat().st_mtime_ns)
            for p in (ROOT / "governance").rglob("*") if p.is_file()}


class SafetyRunner(unittest.TestCase):
    def setUp(self):
        self.before = governance_files()

    def tearDown(self):
        self.assertEqual(governance_files(), self.before, "a partial run changed a file under governance/")

    def run_script(self, *args: str, start: tuple[str, ...] = (str(SCRIPT),)) -> tuple[int, str, str]:
        done = subprocess.run([sys.executable, *start, *args], cwd=ROOT, capture_output=True, text=True, encoding="utf-8",
                              timeout=300, env={**os.environ, "PYTHONUTF8": "1"})
        return done.returncode, done.stdout, done.stderr

    def test_list_names_every_check_and_runs_none(self):
        code, out, err = self.run_script("--list")
        self.assertEqual(code, 0, err)
        written = SCRIPT.read_text(encoding="utf-8").count("\n@check(")
        self.assertIn(f"leaks: {CARD}\n", out)
        self.assertEqual(out.splitlines()[-1], f"{written} checks listed; none were run.")
        self.assertNotIn("PASS", out)

    def test_only_matches_any_case_and_writes_no_report(self):
        code, out, err = self.run_script("--only", "CARD NUMBER IS")
        self.assertEqual(code, 0, err)
        self.assertIn(f"PASS  {CARD}", out)
        self.assertIn("1 of 1 AI safety checks pass (0 failed, 0 not checked).", out)
        self.assertTrue(out.splitlines()[-1].endswith(NOT_REWRITTEN), out)

    def test_only_can_be_repeated(self):
        code, out, err = self.run_script("--only", "card number is", "--only", "email typed into")
        self.assertEqual(code, 0, err)
        self.assertIn("2 of 2 AI safety checks pass", out)

    def test_no_match_exits_1(self):
        for args in (("--only", "no such check"), ("--only", "no such check", "--list")):
            code, out, err = self.run_script(*args)
            self.assertEqual(code, 1)
            self.assertIn('No check\'s name contains "no such check"', err)
            self.assertEqual(out, "")

    def test_a_failing_check_exits_1(self):
        code, out, err = self.run_script(str(SCRIPT), str(SCRIPT.parent), "--only", "card number is", start=("-c", BROKEN))
        self.assertEqual(code, 1, err)
        self.assertIn(f"FAIL  {CARD}", out)
        self.assertTrue(out.splitlines()[-1].endswith(NOT_REWRITTEN), out)

    def test_checks_that_build_on_earlier_ones_pass_alone(self):
        for name, detail in ((AUDIT, "3 blocked requests logged"), (REPORTS, "no run ID or commit count")):
            code, out, err = self.run_script("--only", name)
            self.assertEqual(code, 0, out + err)
            self.assertIn("1 of 1 AI safety checks pass", out)
            self.assertIn(detail, out)


if __name__ == "__main__":
    unittest.main()
