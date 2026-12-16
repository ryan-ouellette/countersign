"""Rule access levels and "not checked" (step 3, R-072): a check that can't run never counts as passed."""

from __future__ import annotations

import contextlib
import datetime as dt
import io
import json
import os
import shutil
import unittest
from unittest import mock

from tests.support import FACT_YML, IDENTITY, SIGNER, TempProject, needs_dbt_state

from countersign_core import ledger, rules
from countersign_core.dbt_state import dbt_access
from countersign_core.governance import evaluate
from countersign_core.items import load_items
from countersign_core.project import ROOT_VARIABLE
from countersign_core.rubric import apply, build_ctx, governed_objects, load_rubric, object_result, rubric_rule, rules_problems
from countersign_core.rules import Access, Kind, Rule
from countersign_core.signing import commit, plan_sign, sign_reviewed

METRIC = "metric:total_independent_expenditures"
SUPER_PAC = "super_pac_independent_expenditures"
DIM_COMMITTEES_YML = "fec_semantic/models/marts/dim_committees.yml"
MANIFEST_ONLY = rules.AccessReport(frozenset({Access.PROJECT_FILES, Access.MANIFEST}))
EVERYTHING = rules.AccessReport(frozenset(Access))


class Engine(unittest.TestCase):
    def test_missing_access_is_not_checked_with_what_to_do(self):
        rule = Rule("signoff.tests", frozenset({Access.MANIFEST, Access.BUILD_RESULTS}), lambda _: [])
        result = rules.run(rule, MANIFEST_ONLY)
        self.assertEqual(result.status, rules.NOT_CHECKED)
        self.assertEqual(result.not_checked, ("needs dbt build results: run dbt build inside fec_semantic",))
        self.assertFalse(result.passed)
        self.assertEqual(rules.run(rule, EVERYTHING).status, rules.PASSED)

    def test_ai_assisted_and_attestation_rules_are_always_not_checked(self):
        for kind in (Kind.AI_ASSISTED, Kind.ATTESTATION):
            result = rules.run(Rule("judgment", frozenset(), lambda _: [], kind), EVERYTHING)
            self.assertEqual(result.status, rules.NOT_CHECKED, kind)
        self.assertIn("never pass anything", rules.run(Rule("j", frozenset(), None, Kind.AI_ASSISTED), EVERYTHING).not_checked[0])

    def test_a_result_is_never_true_or_false_and_nothing_is_not_checked(self):
        with self.assertRaises(TypeError):
            bool(rules.passed())
        with self.assertRaises(TypeError):
            bool(rules.not_checked("no manifest"))
        self.assertEqual(rules.combine([]).status, rules.NOT_CHECKED)
        mixed = rules.combine([rules.passed(), rules.not_checked("a"), rules.failed("b"), rules.not_checked("a")])
        self.assertEqual((mixed.status, mixed.problems, mixed.not_checked), (rules.FAILED, ("b",), ("a",)))
        self.assertEqual(rules.combine([rules.passed(), rules.not_checked("a")]).status, rules.NOT_CHECKED)
        with self.assertRaises(ValueError):
            rules.Result(rules.PASSED, (), ("skipped",))           # passed can't carry anything not checked

    def test_a_check_that_crashes_fails(self):
        result = rules.run(Rule("broken", frozenset(), lambda _: 1 / 0), EVERYTHING)
        self.assertEqual(result.status, rules.FAILED)
        self.assertIn("ZeroDivisionError", result.problems[0])

    def test_reserved_access_is_not_checked_until_built(self):
        for access in (Access.CATALOG_READ, Access.WAREHOUSE_METADATA, Access.DEEP_MODEL_READ, Access.PERSON):
            result = rules.run(Rule("later.rule", frozenset({access}), lambda _: []), MANIFEST_ONLY)
            self.assertEqual(result.status, rules.NOT_CHECKED, access)
            self.assertIn("can't read yet", result.not_checked[0])
        # The Service scan is built (C1a), but a report without it (here the dbt project's) still can't pass a
        # Service rule: it is not checked and says how to get a scan.
        result = rules.run(Rule("service.rule", frozenset({Access.SERVICE_ADMIN_SCAN}), lambda _: []), MANIFEST_ONLY)
        self.assertEqual(result.status, rules.NOT_CHECKED)
        self.assertIn("scan_service.py", result.not_checked[0])

    def test_an_unknown_rubric_check_type_is_not_checked(self):
        rule = rubric_rule("metrics", "label", {"required": True, "must_rhyme": True})
        result = rules.run(rule, MANIFEST_ONLY, ({"label": "Total"}, {}))
        self.assertEqual(result.status, rules.NOT_CHECKED)
        self.assertIn("must_rhyme", result.not_checked[0])

    def test_the_rubric_needs_the_manifest(self):
        rubric = {"metrics": {"rules": {"label": {"required": True}}}}
        result = object_result("metrics", rubric, {"label": ""}, {}, rules.project_files_only())
        self.assertEqual(result.status, rules.NOT_CHECKED)
        self.assertIn("run dbt parse", result.not_checked[0])
        self.assertEqual(object_result("metrics", rubric, {"label": ""}, {}, MANIFEST_ONLY).problems, ("label is missing",))
        self.assertEqual(object_result("models", rubric, {}, {}, MANIFEST_ONLY).status, rules.NOT_CHECKED)


@needs_dbt_state
class InTheProject(TempProject):
    def report(self) -> dict:
        dbt = dbt_access(self.project)
        return evaluate(self.project, dbt.manifest, access=dbt.access, manifest_built_at=dbt.manifest_built_at)

    def touch(self, rel: str) -> None:
        """A newer file date without changing the content (so no signature changes)."""
        now = dt.datetime.now().timestamp()
        os.utime(self.path(rel), (now, now))

    def test_without_a_manifest_every_item_is_not_checked(self):
        self.sign_everything()
        shutil.rmtree(self.project.dbt_dir / "target")
        report = self.report()
        self.assertEqual((len(report["models"]), len(report["metrics"])), (3, 5))
        self.assertEqual(report["rubric_counts"], {"passed": 0, "failed": 0, "not checked": 8})
        self.assertFalse(any(m.get("usable_by_ai") or m["passes_rubric"] for m in report["metrics"] + report["models"]))
        self.assertTrue(all("run dbt parse" in m["not_checked"][0] for m in report["models"] + report["metrics"]))

    def test_with_the_real_manifest_results_equal_todays(self):
        self.sign_everything()
        report = self.report()
        self.assertEqual(report["rubric_counts"], {"passed": 8, "failed": 0, "not checked": 0})
        self.assertEqual(sum(m["usable_by_ai"] for m in report["metrics"]), 5)
        manifest = json.loads(self.project.manifest.read_text(encoding="utf-8"))
        rubric, ctx = load_rubric(self.project), build_ctx(manifest)
        before = {i: apply(rubric.get(section, {}), obj, ctx) for i, section, obj, _ in governed_objects(manifest)}
        self.assertEqual(rules_problems(manifest, rubric), before)          # same problem text as before step 3
        # and a failing rule still reads exactly as it did
        for m in manifest["metrics"].values():
            if m["name"] == "total_independent_expenditures":
                m["label"] = ""
        self.assertEqual(rules_problems(manifest, rubric)[METRIC], ["label is missing"])

    def test_a_metric_not_checked_is_never_usable(self):
        self.sign_everything()
        self.touch(DIM_COMMITTEES_YML)            # same content, newer date: dim_committees isn't checked now
        report = self.report()
        self.assertEqual(ledger.SIGNED, next(m for m in report["models"] if m["model"] == "dim_committees")["ledger_status"])
        super_pac = next(m for m in report["metrics"] if m["metric"] == SUPER_PAC)
        self.assertEqual(super_pac["not_checked"], [])                      # the metric itself is fine
        self.assertFalse(super_pac["usable_by_ai"])
        self.assertIn("dim_committees", super_pac["waiting_on_models"])     # a model behind it isn't checked
        self.touch(FACT_YML)
        report = self.report()
        total = next(m for m in report["metrics"] if m["item"] == METRIC)
        self.assertEqual((total["rubric_status"], total["problems"], total["usable_by_ai"]), ("not checked", [], False))

    def test_check_governance_without_a_manifest_exits_1(self):
        import check_governance
        shutil.rmtree(self.project.dbt_dir / "target")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = check_governance.run(self.project)
        self.assertEqual(code, 1)
        self.assertIn("[NOT CHECKED]", out.getvalue())
        self.assertIn("0/8 models and metrics pass the rubric (0 failed, 8 not checked)", out.getvalue())
        report = json.loads((self.project.governance_dir / "report.json").read_text(encoding="utf-8"))
        self.assertFalse(any(m["usable_by_ai"] for m in report["metrics"]))

    def test_no_build_results_block_signing_as_not_checked(self):
        self.project.run_results.unlink()
        plan = plan_sign(self.project, [METRIC], SIGNER, identity=IDENTITY)
        self.assertFalse(plan.ok)
        self.assertEqual(plan.not_checked_count, 1)
        self.assertEqual(plan.checks[0].problems, [])
        self.assertIn("no dbt build results: run dbt build inside fec_semantic", plan.checks[0].not_checked[0])
        with self.assertRaises(ledger.LedgerError):
            commit(plan)
        self.assertFalse(self.ledger_path.exists())

    def test_a_test_that_did_not_run_is_not_checked(self):
        results = json.loads(self.project.run_results.read_text(encoding="utf-8"))
        manifest = json.loads(self.project.manifest.read_text(encoding="utf-8"))
        tests = {uid for uid, n in manifest["nodes"].items()
                 if n["resource_type"] == "test" and n["name"] == "not_null_fct_independent_expenditures_amount"}
        results["results"] = [r for r in results["results"] if r["unique_id"] not in tests]
        self.project.run_results.write_text(json.dumps(results), encoding="utf-8")
        self.age_sources()
        plan = plan_sign(self.project, [METRIC], SIGNER, identity=IDENTITY)
        self.assertFalse(plan.ok)
        self.assertTrue(any("did not run in the last dbt build" in n for n in plan.checks[0].not_checked))

    def test_sign_reviewed_says_not_checked(self):
        item = load_items(self.project)[METRIC]
        self.project.run_results.unlink()
        with self.assertRaises(ledger.LedgerError) as caught:
            sign_reviewed(self.project, [METRIC], {METRIC: item.fingerprint}, confirmed=True, identity=IDENTITY)
        self.assertIn("not checked: no dbt build results", str(caught.exception))
        self.assertFalse(self.ledger_path.exists())

    def test_sign_status_shows_the_access_and_readiness(self):
        import sign

        def status_output() -> str:
            out = io.StringIO()
            with mock.patch.dict(os.environ, {ROOT_VARIABLE: str(self.project.root)}), contextlib.redirect_stdout(out):
                sign.cmd_status(mock.Mock(kind="metric", model=None))
            return out.getvalue()

        text = status_output()
        self.assertIn("Checks this machine can run: project files yes; dbt manifest yes; dbt build results yes", text)
        self.assertIn(f"unsigned   {METRIC}  [ready to sign]", text)
        self.project.run_results.unlink()
        text = status_output()
        self.assertIn("dbt build results no (no dbt build results: run dbt build inside fec_semantic)", text)
        self.assertIn(f"unsigned   {METRIC}  [not checked: no dbt build results: run dbt build inside fec_semantic]", text)


if __name__ == "__main__":
    unittest.main()
