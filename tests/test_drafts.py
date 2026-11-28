"""Drafts in the core: check, save, apply and reject, on a temporary copy of the project."""

from __future__ import annotations

import copy
import json
import sys
import unittest

import yaml

from tests.support import FACT_YML, IDENTITY, ROOT, TempProject, needs_dbt_state

from countersign_core.identity import GitIdentity  # noqa: E402

from countersign_core import drafts  # noqa: E402

EVIDENCE = {"dbt:fct_independent_expenditures.amount": {
    "kind": "dbt column description", "location": FACT_YML, "text": "Amount in US dollars."}}


@needs_dbt_state
class DraftTests(TempProject):
    def setUp(self):
        super().setUp()
        self.layer = drafts.load_layer(self.project)
        self.fact_before = self.project.fact_yaml.read_text(encoding="utf-8")

    def good_metric(self, name: str = "test_total_spending") -> dict:
        """A signed metric copied under a new name, stamped the way process_draft stamps a draft."""
        base = copy.deepcopy(self.layer["metrics"]["total_independent_expenditures"])
        base["name"] = name
        base["config"]["meta"]["evidence"] = [
            {"id": "dbt:fct_independent_expenditures.amount", "used_for": "The amount summed."}]
        return drafts.stamp_governance(base, self.layer, "agent", "test-model", EVIDENCE)

    def write_draft(self, metric: dict) -> str:
        return drafts.save_draft(metric["name"], "# a draft\n" + drafts.metric_to_yaml(metric), self.project)

    def log_lines(self) -> list[dict]:
        log = self.project.draft_log
        return [json.loads(x) for x in log.read_text(encoding="utf-8").splitlines()] if log.exists() else []

    # ---- check ----
    def test_good_draft_passes(self):
        result = drafts.check_draft(drafts.metric_to_yaml(self.good_metric()), self.project)
        self.assertEqual(result["errors"], [])
        meta = result["metric"]["config"]["meta"]
        self.assertEqual((meta["owner"], meta["drafted_by"], meta["drafted_model"]),
                         ("ryan-ouellette", "agent", "test-model"))
        for field in ("certified", "certified_by", "certified_on"):
            self.assertNotIn(field, meta)   # signatures live only in the ledger

    def test_check_catches_problems(self):
        m = self.good_metric("total_independent_expenditures")   # name already taken
        m["config"]["meta"]["evidence"][0].pop("excerpt")       # hand-edited evidence
        m["config"]["meta"]["tests"] = ["no_such_test"]
        errors = drafts.check_draft(drafts.metric_to_yaml(m), self.project)["errors"]
        self.assertTrue(any("already exists" in e for e in errors), errors)
        self.assertTrue(any("no excerpt" in e for e in errors), errors)
        self.assertTrue(any("do not exist" in e for e in errors), errors)

    def test_check_reports_bad_yaml_without_raising(self):
        result = drafts.check_draft("- name: [unclosed", self.project)
        self.assertIsNone(result["metric"])
        self.assertIn("not valid YAML", result["errors"][0])

    def test_check_refuses_signature_fields(self):
        for field, value in (("certified", True), ("certified", False), ("certified_by", "someone")):
            m = self.good_metric()
            m["config"]["meta"][field] = value
            errors = drafts.check_draft(drafts.metric_to_yaml(m), self.project)["errors"]
            self.assertTrue(any("sign-off ledger" in e for e in errors), (field, errors))

    def test_stamping_drops_signature_fields_the_ai_supplied(self):
        m = self.good_metric()
        m["config"]["meta"].update(certified=True, certified_by="agent", certified_on="2026-01-01")
        stamped = drafts.stamp_governance(m, self.layer, "agent", "test-model")
        self.assertEqual(drafts.signature_field_errors(stamped), [])

    def test_invented_evidence_is_an_error(self):
        m = self.good_metric()
        self.assertTrue(drafts.check_evidence(m, {}))   # cites an ID that was not supplied

    # ---- save, list, load ----
    def test_save_list_load(self):
        m = self.good_metric()
        rel = self.write_draft(m)
        self.assertEqual(rel, f"drafts/{m['name']}.yml")
        self.assertEqual(drafts.list_drafts(self.project), [m["name"]])
        self.assertIn(m["name"], drafts.load_draft(m["name"], self.project))

    def test_save_refuses_unsafe_names(self):
        for bad in ("../escape", "drafts/x", "Bad-Name", ""):
            with self.assertRaises(drafts.DraftError):
                drafts.save_draft(bad, "x", self.project)
        self.assertFalse((self.project.root / "escape.yml").exists())

    # ---- apply ----
    def test_apply_adds_metric_unsigned(self):
        m = self.good_metric()
        self.write_draft(m)
        message = drafts.apply_draft(m["name"], self.project)
        self.assertIn(f"Added {m['name']} to {FACT_YML} (unsigned).", message)
        doc = yaml.safe_load(self.project.fact_yaml.read_text(encoding="utf-8"))
        fact = next(x for x in doc["models"] if x["name"] == drafts.FACT_MODEL)
        names = [x["name"] for x in fact["metrics"]]
        self.assertIn(m["name"], names)
        self.assertEqual(len(names), len(self.layer["metrics"]) + 1)
        added = next(x for x in fact["metrics"] if x["name"] == m["name"])
        self.assertNotIn("certified", added["config"]["meta"])
        self.assertTrue(self.project.fact_yaml.read_text(encoding="utf-8").startswith(self.fact_before.rstrip("\n")))
        self.assertFalse(self.project.fact_yaml.with_suffix(".yml.bak").exists())

    def test_apply_accepts_a_path_like_the_cli(self):
        m = self.good_metric()
        rel = self.write_draft(m)
        self.assertIn("Added", drafts.apply_draft(rel, self.project))

    def test_apply_refuses_failing_draft_and_leaves_file(self):
        m = self.good_metric()
        m["description"] = "too short"
        self.write_draft(m)
        with self.assertRaises(drafts.DraftError) as ctx:
            drafts.apply_draft(m["name"], self.project)
        self.assertIn("Not applied", str(ctx.exception))
        self.assertEqual(self.project.fact_yaml.read_text(encoding="utf-8"), self.fact_before)

    def test_apply_refuses_draft_with_signature_fields_and_leaves_file(self):
        m = self.good_metric()
        m["config"]["meta"]["certified"] = False      # even an honest "false" is refused
        self.write_draft(m)
        with self.assertRaises(drafts.DraftError) as ctx:
            drafts.apply_draft(m["name"], self.project)
        self.assertIn("sign-off ledger", str(ctx.exception))
        self.assertEqual(self.project.fact_yaml.read_text(encoding="utf-8"), self.fact_before)

    # ---- reject ----
    def test_reject_moves_and_logs(self):
        m = self.good_metric()
        self.write_draft(m)
        moved = drafts.reject_draft(m["name"], "Counts the wrong thing", self.project, identity=IDENTITY)
        self.assertEqual(moved, f"drafts/rejected/{m['name']}.yml")
        self.assertFalse((self.project.drafts_dir / f"{m['name']}.yml").exists())
        self.assertTrue((self.project.root / moved).exists())
        self.assertEqual(drafts.list_drafts(self.project), [])
        entry = self.log_lines()[-1]
        self.assertEqual((entry["event"], entry["metric"], entry["reason"], entry["rejected_by"], entry["moved_to"]),
                         ("rejected", m["name"], "Counts the wrong thing", "ryan-ouellette", moved))
        # who comes from the git identity, never typed text
        self.assertEqual((entry["signer_role"], entry["git_name"], entry["git_email"]),
                         ("Business Owner", IDENTITY.name, IDENTITY.email))

    def test_reject_keeps_an_earlier_rejection(self):
        m = self.good_metric()
        self.write_draft(m)
        first = drafts.reject_draft(m["name"], "first", self.project, identity=IDENTITY)
        self.write_draft(m)
        second = drafts.reject_draft(m["name"], "second", self.project, identity=IDENTITY)
        self.assertNotEqual(first, second)
        self.assertTrue((self.project.root / first).exists() and (self.project.root / second).exists())
        self.assertEqual(len(self.log_lines()), 2)

    def test_reject_needs_a_reason_a_listed_signer_and_an_existing_draft(self):
        m = self.good_metric()
        self.write_draft(m)
        with self.assertRaises(drafts.DraftError):
            drafts.reject_draft(m["name"], "  ", self.project, identity=IDENTITY)
        for stranger in (GitIdentity("Someone Else", "else@example.com"), GitIdentity(IDENTITY.name, "other@example.com"),
                         GitIdentity("", "")):
            with self.assertRaises(drafts.DraftError) as ctx:
                drafts.reject_draft(m["name"], "why", self.project, identity=stranger)
            self.assertIn("does not match anyone listed", str(ctx.exception))
        with self.assertRaises(drafts.DraftError):
            drafts.reject_draft("no_such_draft", "why", self.project, identity=IDENTITY)
        self.assertEqual(drafts.list_drafts(self.project), [m["name"]])
        self.assertEqual(self.log_lines(), [])

    # ---- process_draft (the path the CLI and MCP server use) ----
    def test_process_draft_writes_only_inside_the_project(self):
        real_log = ROOT / "governance" / "draft_log.jsonl"
        real_before = real_log.read_bytes() if real_log.exists() else None
        m = self.good_metric()
        response = "```yaml\n" + drafts.metric_to_yaml(m) + "```"
        result = drafts.process_draft(response, "test request", self.layer, EVIDENCE, "agent", "test-model",
                                      self.project)
        self.assertEqual(result["errors"], [])
        self.assertEqual(result["draft_file"], f"drafts/{m['name']}.yml")
        saved = drafts.load_draft(m["name"], self.project)
        self.assertTrue(saved.startswith("# DRAFT"))
        self.assertIn("# Check result: PASS", saved)
        self.assertEqual(self.log_lines()[-1]["metric"], m["name"])
        self.assertEqual(real_log.read_bytes() if real_log.exists() else None, real_before)
        self.assertEqual(drafts.check_draft(saved, self.project)["errors"], [])

    def test_a_submitted_signer_role_or_signature_is_rejected_and_stripped(self):
        # what the MCP server's submit_metric_draft passes on: the agent's YAML, checked by process_draft
        cases = [("config", {"signer_role": "Business Owner"}), ("top", {"signer_role": "Product Owner"}),
                 ("config", {"certified": True}), ("config", {"certified": False, "certified_by": "agent"})]
        for where, fields in cases:
            with self.subTest(where=where, fields=fields):
                m = self.good_metric()
                (m["config"]["meta"] if where == "config" else m).update(fields)
                response = "```yaml\n" + drafts.metric_to_yaml(m) + "```"
                result = drafts.process_draft(response, "test request", self.layer, EVIDENCE, "agent", "mcp-client",
                                              self.project)
                self.assertTrue(any("sign-off ledger" in e for e in result["errors"]), result["errors"])
                saved = drafts.load_draft(m["name"], self.project)
                self.assertIn("# Check result: FAIL", saved)
                body = "\n".join(line for line in saved.splitlines() if not line.startswith("#"))
                for field in fields:
                    self.assertNotIn(f"{field}:", body)         # stripped: never saved in the draft itself
                self.assertEqual(drafts.signature_field_errors(result["metric"]), [])
                self.assertFalse(self.log_lines()[-1]["passed_checks"])

    def test_check_and_apply_refuse_a_saved_draft_with_a_signer_role(self):
        m = self.good_metric()
        m["config"]["meta"]["signer_role"] = "Business Owner"
        self.write_draft(m)
        self.assertTrue(any("signer_role" in e for e in drafts.check_draft(drafts.load_draft(m["name"], self.project),
                                                                            self.project)["errors"]))
        with self.assertRaises(drafts.DraftError):
            drafts.apply_draft(m["name"], self.project)
        self.assertEqual(self.project.fact_yaml.read_text(encoding="utf-8"), self.fact_before)


class CoreHasNoAiTests(unittest.TestCase):
    def test_drafts_module_does_not_load_the_gateway(self):
        import subprocess
        probe = (f"import sys; sys.path.insert(0, {str(ROOT / 'scripts')!r}); import countersign_core.drafts; "
                 "print('ai_gateway' in sys.modules)")
        out = subprocess.run([sys.executable, "-I", "-c", probe], capture_output=True, text=True, check=True)
        self.assertEqual(out.stdout.strip(), "False")


if __name__ == "__main__":
    unittest.main()
