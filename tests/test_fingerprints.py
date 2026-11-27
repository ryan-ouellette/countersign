"""Fingerprints change when what an item says or does changes, and never otherwise."""

from __future__ import annotations

import unittest

from tests.support import FACT_YML, INT_SQL, MACRO_SQL, REVIEWS, TempProject

from countersign_core.fingerprint import fingerprint
from countersign_core.items import load_items, resolve

METRIC = "metric:total_independent_expenditures"
FACT = "model:fct_independent_expenditures"
CYCLE = "dimension:fct_independent_expenditures.election_cycle"


class FingerprintBasics(unittest.TestCase):
    def test_key_order_and_surrounding_spaces_do_not_count(self):
        self.assertEqual(fingerprint({"a": 1, "b": " text\r\n"}), fingerprint({"b": "text", "a": 1}))

    def test_content_counts(self):
        self.assertNotEqual(fingerprint({"a": "one"}), fingerprint({"a": "two"}))


class ItemFingerprints(TempProject):
    def fingerprints(self) -> dict[str, str]:
        return {i: it.fingerprint for i, it in load_items(self.project).items()}

    def changed_after(self, rel, old, new) -> set[str]:
        before = self.fingerprints()
        self.edit(rel, old, new)
        after = self.fingerprints()
        self.assertEqual(before.keys(), after.keys())
        return {i for i in before if before[i] != after[i]}

    def test_every_governed_kind_is_found(self):
        kinds = {it.kind for it in load_items(self.project).values()}
        self.assertEqual(kinds, {"model", "dimension", "entity", "metric", "review"})

    def test_yaml_comment_changes_nothing(self):
        self.assertEqual(self.changed_after(FACT_YML, "# ---- columns used by metrics ----", "# ---- metric columns ----"),
                         set())

    def test_old_signature_fields_change_nothing(self):
        # they no longer exist, but if one reappears it must never count toward a fingerprint
        self.assertEqual(self.changed_after(FACT_YML, "        drafted_by: claude\n        source_data: FEC bulk file",
                                            "        drafted_by: claude\n        certified: true\n"
                                            "        certified_by: someone\n        source_data: FEC bulk file"), set())

    def test_metric_description_changes_only_that_metric(self):
        changed = self.changed_after(FACT_YML, "Each transaction counts once", "Each transaction counts exactly once")
        self.assertEqual(changed, {METRIC})

    def test_editing_one_dimension_changes_only_that_dimension(self):
        changed = self.changed_after(FACT_YML, "Two-year FEC election cycle, for example 2024.",
                                     "Two-year FEC election cycle, for example 2026.")
        self.assertEqual(changed, {CYCLE})

    def test_upstream_model_sql_changes_the_downstream_model(self):
        # the amendment rule: changing the tie-breaker must void fct_independent_expenditures
        changed = self.changed_after(INT_SQL, "order by f.filing_received_date desc nulls last, r.file_num desc",
                                     "order by f.filing_received_date desc nulls last, r.file_num asc")
        self.assertEqual(changed, {FACT})

    def test_macro_change_voids_only_models_that_use_it(self):
        changed = self.changed_after(MACRO_SQL, "{%", "{%-")
        self.assertEqual(changed, {FACT})

    def test_line_endings_in_sql_do_not_count(self):
        p = self.path(INT_SQL)
        before = self.fingerprints()
        p.write_bytes(p.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"))
        self.assertEqual(before, self.fingerprints())

    def test_converting_every_hashed_file_to_crlf_changes_no_fingerprint(self):
        from countersign_core.rubric import load_rubric, rubric_hash
        items = load_items(self.project)
        hashed = {p for it in items.values() for p in it.source_files} | {self.project.rubric}
        self.assertTrue({".yml", ".sql", ".csv"} <= {p.suffix for p in hashed})
        before = self.fingerprints()
        rubric_before = rubric_hash(load_rubric(self.project))
        for p in hashed:
            data = p.read_bytes().replace(b"\r\n", b"\n")
            p.write_bytes(data.replace(b"\n", b"\r\n"))
            self.assertIn(b"\r\n", p.read_bytes(), p)
        self.assertEqual(before, self.fingerprints())
        self.assertEqual(rubric_before, rubric_hash(load_rubric(self.project)))

    def test_review_signature_columns_do_not_count_but_reason_does(self):
        review = "review:1778759"
        self.assertIn(review, load_items(self.project))
        # the old signature columns are gone; if they come back, they still don't count
        self.assertEqual(self.changed_after(REVIEWS, "reason,proposed_by\n", "reason,proposed_by,reviewed_by,reviewed_on\n"),
                         set())
        changed = self.changed_after(REVIEWS, "Implausible single expenditure of $9,978,412,568",
                                     "Implausible single expenditure of $9,978,412,569")
        self.assertEqual(changed, {review})

    # ---- tests are part of the definition ----
    def covered_by(self, test_name: str) -> set[str]:
        return {i for i, it in load_items(self.project).items()
                if any(t.get("name") == test_name or
                       (t["type"] == "generic" and test_name.startswith(f"{t['test']}_{t['on']}_{t['column']}"))
                       for t in it.definition["tests"])}

    def test_every_metric_test_resolves(self):
        for item in load_items(self.project).values():
            if item.kind == "metric":
                self.assertEqual(item.definition["unresolved_tests"], [], item.id)

    SUPPORT_OPPOSE_TEST = "accepted_values_fct_independent_expenditures_support_oppose__support__oppose"

    def test_column_test_severity_voids_the_dimension_and_metrics_listing_it(self):
        covered = self.covered_by(self.SUPPORT_OPPOSE_TEST)
        self.assertIn("dimension:fct_independent_expenditures.support_oppose", covered)
        self.assertIn("metric:independent_expenditures_opposing", covered)
        self.assertNotIn(FACT, covered)
        changed = self.changed_after(FACT_YML, 'values: ["support", "oppose"]',
                                     'values: ["support", "oppose"]\n              config:\n                severity: warn')
        self.assertEqual(changed, covered)

    def test_column_test_arguments_count(self):
        covered = self.covered_by(self.SUPPORT_OPPOSE_TEST)
        changed = self.changed_after(FACT_YML, 'values: ["support", "oppose"]', 'values: ["support", "oppose", "other"]')
        self.assertEqual(changed, covered)

    def test_plain_column_test_severity_voids_the_model_and_metrics_listing_it(self):
        covered = self.covered_by("not_null_fct_independent_expenditures_amount")
        self.assertIn(FACT, covered)
        self.assertIn(METRIC, covered)
        changed = self.changed_after(
            FACT_YML, "description: Dollar amount of this expenditure.\n        data_tests: [not_null]",
            "description: Dollar amount of this expenditure.\n        data_tests:\n"
            "          - not_null:\n              config:\n                severity: warn")
        self.assertEqual(changed, covered)

    def test_singular_test_severity_voids_every_item_it_covers(self):
        covered = self.covered_by("assert_ie_spenders_in_committee_file")
        self.assertTrue({FACT, "model:dim_committees", "metric:super_pac_independent_expenditures"} <= covered)
        changed = self.changed_after("fec_semantic/tests/assert_ie_spenders_in_committee_file.sql",
                                     "{{ config(severity = 'warn') }}", "{{ config(severity = 'error') }}")
        self.assertEqual(changed, covered)

    def test_singular_test_sql_counts(self):
        covered = self.covered_by("assert_large_expenditures_reviewed")
        self.assertIn("review:1778759", covered)
        text = self.path("fec_semantic/tests/assert_large_expenditures_reviewed.sql").read_text(encoding="utf-8")
        self.path("fec_semantic/tests/assert_large_expenditures_reviewed.sql").write_text(
            text + "\n-- an extra line\n", encoding="utf-8")
        before = self.fingerprints()
        self.assertTrue(before)  # recomputed below against the edited file
        self.path("fec_semantic/tests/assert_large_expenditures_reviewed.sql").write_text(text, encoding="utf-8")
        self.assertEqual({i for i in before if before[i] != self.fingerprints()[i]}, covered)

    def test_var_read_by_a_test_counts(self):
        covered = self.covered_by("assert_large_expenditures_reviewed")
        changed = self.changed_after("fec_semantic/dbt_project.yml", "large_expenditure_review_threshold: 50000000",
                                     "large_expenditure_review_threshold: 90000000")
        self.assertEqual(changed, covered)

    def test_resolve_accepts_unique_bare_names(self):
        items = load_items(self.project)
        self.assertEqual(resolve(items, "total_independent_expenditures"), METRIC)
        self.assertEqual(resolve(items, "fct_independent_expenditures.election_cycle"), CYCLE)
        with self.assertRaises(KeyError):
            resolve(items, "no_such_item")


if __name__ == "__main__":
    unittest.main()
