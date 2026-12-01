"""Stand-in dbt build results (decision N10): made only in CI, labelled, and refused everywhere else."""

from __future__ import annotations

import json
import os
import unittest
from unittest import mock

from tests.support import (IDENTITY, ROOT, SIGNER, StandInRefused, TempProject, needs_dbt_state,
                           write_stand_in_results)

from countersign_core import dbt_state, runtime
from countersign_core.dbt_state import STAND_IN_LABEL, DbtStateError, load_state
from countersign_core.project import Project
from countersign_core.rules import Access
from countersign_core.signing import plan_sign
from countersign_core.status import build_status

SWITCHES = (*runtime.CI_VARIABLES, runtime.OFFLINE_VARIABLE)
METRIC = "metric:total_independent_expenditures"


def environment(**variables: str) -> mock._patch:
    base = {k: v for k, v in os.environ.items() if k not in SWITCHES}
    return mock.patch.dict(os.environ, {**base, **variables}, clear=True)


def in_ci() -> mock._patch:
    return environment(CI="true", COUNTERSIGN_OFFLINE="1")


@needs_dbt_state
class StandInResults(TempProject):
    def setUp(self):
        super().setUp()
        with in_ci():
            write_stand_in_results(self.project)

    def test_they_are_labelled_and_every_test_passes(self):
        results = json.loads(self.project.run_results.read_text(encoding="utf-8"))
        manifest = json.loads(self.project.manifest.read_text(encoding="utf-8"))
        self.assertIs(results["metadata"][STAND_IN_LABEL], True)
        self.assertEqual(results["metadata"]["invocation_id"], "countersign-stand-in")
        self.assertIn("Not a real dbt build", results["args"]["note"])
        tests = {uid for uid, n in manifest["nodes"].items() if n["resource_type"] == "test"}
        self.assertEqual({r["unique_id"] for r in results["results"] if r["status"] == "pass"}, tests)
        self.assertEqual(results["metadata"]["generated_at"], manifest["metadata"]["generated_at"])
        with in_ci():
            state = load_state(self.project)              # accepted in CI, in a temporary project
        self.assertEqual(state.built_at, dbt_state._parse_time(manifest["metadata"]["generated_at"]))

    def test_load_state_refuses_them_outside_ci(self):
        for variables in ({}, {"COUNTERSIGN_OFFLINE": "1"}, {"CI": "true"}):
            with environment(**variables), self.assertRaises(DbtStateError) as caught:
                load_state(self.project)
            self.assertIn("stand-ins made for CI tests", str(caught.exception))

    def test_load_state_refuses_them_in_the_repository_even_in_ci(self):
        with in_ci(), mock.patch.object(dbt_state, "DEFAULT_ROOT", self.project.root), \
                self.assertRaises(DbtStateError) as caught:
            load_state(self.project)
        self.assertIn("temporary test project", str(caught.exception))

    def test_the_writer_refuses_outside_ci_and_in_the_repository(self):
        for variables in ({}, {"CI": "true"}, {"COUNTERSIGN_OFFLINE": "1"}):
            with environment(**variables), self.assertRaises(StandInRefused):
                write_stand_in_results(self.project)
        before = Project(ROOT).run_results.read_bytes() if Project(ROOT).run_results.exists() else None
        with in_ci(), self.assertRaises(StandInRefused):
            write_stand_in_results(Project(ROOT))
        after = Project(ROOT).run_results.read_bytes() if Project(ROOT).run_results.exists() else None
        self.assertEqual(before, after)

    def test_signing_and_the_review_app_refuse_them_outside_ci(self):
        with environment():
            plan = plan_sign(self.project, [METRIC], SIGNER, identity=IDENTITY)
            status = build_status(self.project, IDENTITY)
        self.assertFalse(plan.ok)
        self.assertTrue(plan.checks and all(any("stand-ins made for CI tests" in n for n in c.not_checked)
                                            for c in plan.checks), [c.not_checked for c in plan.checks])
        self.assertIn("stand-ins made for CI tests", status.build.problem)
        self.assertIn("stand-in", status.governance_problem)
        self.assertTrue(status.models)
        self.assertTrue(all(m["rubric_status"] == "not checked" for m in status.models + status.metrics))
        self.assertEqual(status.usable_metrics, 0)

    def test_no_environment_variable_is_enough_without_the_test_run_switch(self):
        every = {"CI": "true", "GITHUB_ACTIONS": "true", "TF_BUILD": "True", "COUNTERSIGN_OFFLINE": "1"}
        dbt_state.allow_stand_ins_in_tests(False)
        try:
            with environment(**every):
                with self.assertRaises(DbtStateError):
                    load_state(self.project)
                access = dbt_state.dbt_access(self.project)
                plan = plan_sign(self.project, [METRIC], SIGNER, identity=IDENTITY)
        finally:
            dbt_state.allow_stand_ins_in_tests(True)
        self.assertFalse(access.access.has(Access.BUILD_RESULTS))
        self.assertFalse(access.access.has(Access.MANIFEST))          # the manifest beside them isn't trusted
        self.assertIsNone(access.manifest)
        self.assertIn("stand-ins made for CI tests", access.access.why_missing(Access.BUILD_RESULTS))
        self.assertFalse(plan.ok)
        with environment(**every):                                       # with the switch (a test run): accepted
            self.assertTrue(dbt_state.dbt_access(self.project).access.has(Access.BUILD_RESULTS))


if __name__ == "__main__":
    unittest.main()
