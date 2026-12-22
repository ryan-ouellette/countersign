"""Catalog definitions as evidence for Power BI drafts (R-024, Connectors C8c, commit 3): which texts, in what order, at which
level, when there is none and why, a saved draft that cites one, and the review screen's word on the link. Throwaway projects,
a stand-in model and the made-up catalog."""

from __future__ import annotations

import contextlib
import datetime as dt
import io
import unittest
from unittest import mock

from tests.fake_drafter import StandIn, evidence_ids, gateway_for
from tests.test_metric_links import A, REVENUE, LinkProject
from tests.test_model_signing import MARGIN, ORDERS

import draft_model as dm
from countersign_core import catalog_evidence as E, dbt_state, model_drafting as md, pbi_items as pi, pbi_review

ID = "catalog:MET-0109"
TEXT = ("Distinct orders. Description: Number of distinct completed orders placed by customers, counted by order ID. Excludes "
        "cancelled and test orders. Calculation: COUNT(DISTINCT order_id) Exclusions: Cancelled and test orders.")
SAID = "Number of distinct completed orders customers placed, counted once by order ID. Leaves out cancelled and test orders."
CITES = {ORDERS: {"description": SAID, "best_guess": False, "evidence": [{"id": ID, "used_for": "what is counted"}]}}


class EvidenceProject(LinkProject):
    def context(self):
        return md.load_run(self.project, include_passing=True)[0][0].context

    def request(self, key=ORDERS):
        run = md.load_run(self.project, include_passing=True)[0][0]
        target = next(t for t in run.targets if t.key == key)
        return md.build_request(run.context, [target], "strip_literals_and_comments")

    def catalog_ids(self, key=ORDERS):
        return [e for e in self.request(key).evidence if e.startswith("catalog:")]

    def dry_run(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            dm.dry_run(gateway_for(self.project.root, StandIn()), "claude", md.load_run(self.project, include_passing=True)[0])
        return out.getvalue()


class Which(EvidenceProject):
    def test_a_linked_metrics_three_texts_come_first_and_count_as_the_items_own(self):
        request = self.request()
        self.assertEqual(next(iter(request.evidence)), ID)
        self.assertEqual(request.evidence[ID]["text"], TEXT)
        self.assertEqual(request.evidence[ID]["sensitivity"], "public")
        self.assertEqual(request.own[ORDERS], [ID])
        piece = next(p for p in request.pieces if p.source == ID)
        self.assertEqual((piece.kind, piece.sensitivity), ("evidence", "public"))          # no new content kind
        self.assertEqual(md.may_cite(request, request.targets[0], {ID}), "own")

    def test_only_the_linked_measure_gets_it(self):
        self.annotate(2, None)
        self.assertEqual(self.catalog_ids(), [])
        self.assertEqual(self.catalog_ids(MARGIN), ["catalog:MET-0101"])

    def test_a_supporting_measure_gets_none_and_it_is_no_problem(self):
        self.annotate(2, {"v": 1, "classification": "supporting_measure", "signed": None})
        self.assertEqual(self.catalog_ids(), [])
        self.assertNotIn("isn't valid", self.dry_run())

    def test_without_a_display_id_or_with_a_shared_one_the_stable_id_is_used(self):
        self.metric(2, display_id=None)
        self.assertEqual(self.catalog_ids(), ["catalog:" + A + "2"])
        self.metric(2, display_id="MET-0101")
        self.assertEqual(self.catalog_ids(), ["catalog:" + A + "2"])
        self.metric(2, display_id="] [ref:x")
        self.assertEqual(self.catalog_ids(), ["catalog:" + A + "2"])

    def test_a_long_description_never_pushes_the_exclusions_out(self):
        self.metric(2, description="Orders. " * 200)
        text = self.request().evidence[ID]["text"]
        self.assertTrue(text.endswith("Exclusions: Cancelled and test orders."), text[-80:])
        self.assertLess(len(text), 3 * E.TEXT_CHARS)

    def test_a_withheld_text_is_left_out(self):
        self.metric(2, withheld={"exclusion_rules": "a person is inside it"})
        self.assertNotIn("Exclusions", self.request().evidence[ID]["text"])

    def test_nothing_but_the_three_texts_and_the_name(self):
        self.metric(2, attributes={"notes": "PLANTED", "business_owner": ["user:0123456789ab"], "domain": "PLANTED"},
                    status="PLANTED", description=None)
        self.assertEqual(self.catalog_ids(), [])
        self.assertIn("none for 1 (the linked metric has no definition in the catalog)", self.dry_run())


class Levels(EvidenceProject):
    def test_a_catalog_that_is_not_public_is_held_back_and_listed(self):
        self.set("catalog.sensitivity", "internal")
        request = self.request()
        self.assertNotIn(ID, request.evidence)
        self.assertIn((ID, "internal"), request.held_back)
        self.assertFalse(any(p.source == ID or TEXT[:40] in p.text for p in request.pieces))
        self.assertIn(f"{ID}  internal", self.dry_run())

    def test_a_model_that_is_not_public_never_gets_catalog_text(self):
        self.set("model_source.folders", [{**self.folder_entry(), "sensitivity": "internal"}])
        self.assertEqual(self.catalog_ids(), [])
        self.assertNotIn("Catalog evidence", self.dry_run())

    def folder_entry(self):
        from countersign_core.settings import load_setting
        return load_setting(self.project, "model_source.folders")[0]

    def test_a_person_inside_a_text_restricts_it(self):
        def plant(saved):
            m = next(m for m in saved["read"]["metrics"] if m["uid"] == A + "2")
            m["attributes"]["exclusion_rules"] = "Ask jordan.sample@contoso.example first."
        self.edit_read(plant)
        request = self.request()
        self.assertNotIn(ID, request.evidence)
        self.assertIn((ID, "restricted"), request.held_back)


class NoEvidence(EvidenceProject):
    def none(self, why):
        self.assertEqual(self.catalog_ids(), [])
        self.assertIn(why, self.dry_run())

    def test_an_incomplete_read(self):
        self.edit_read(lambda saved: saved.update(complete=False))
        self.none("is incomplete)")

    def test_an_old_read(self):
        old = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=3)).strftime("%Y-%m-%dT%H:%M:%SZ")
        self.edit_read(lambda saved: saved.update(finished_at=old))
        self.none("no catalog read in the last 24 hours")

    def test_no_read_and_no_catalog(self):
        for path in (self.project.root / "scans" / "catalog").glob("*.json"):
            path.unlink()
        self.none("no catalog read yet")
        self.set("adapters.governance_catalog", "none")
        self.none("no catalog is configured")

    def test_the_made_up_catalog_counts_only_in_a_test_run(self):
        with mock.patch.object(dbt_state, "_test_run", False):
            found = E.load(self.project)
        self.assertIn("made-up one, which is never evidence", found.problem)
        self.assertEqual(found.metrics, {})

    def test_another_catalog_id(self):
        self.set("catalog.id", "other")
        self.none("saved under another catalog.id")

    def test_a_link_that_cannot_be_used(self):
        good = {"v": 1, "catalog": "adce0b99", "metric": A + "2", "signed": None}
        for change, why in (({"catalog": "01234567"}, "the link names another catalog"),
                            ({"metric": "gone"}, "the linked metric is no longer in the catalog"),
                            ({"v": 2}, "the measure's link annotation isn't valid")):
            self.annotate(2, {**good, **change})
            self.none(why)


class Drafted(EvidenceProject):
    def draft_from_catalog(self):
        stand_in = self.draft(CITES)
        self.assertIn(ID, evidence_ids("\n".join(stand_in.prompts)))
        return md.load_saved(self.draft_file())

    def test_a_draft_citing_the_catalog_passes_and_says_so(self):
        saved = self.draft_from_catalog()
        self.assertEqual((saved["check"], saved["basis"], saved["evidence"][0]["excerpt"]), ("pass", "cited", TEXT))
        self.assertIn("# Catalog: cites the definition of MET-0109", self.draft_file().read_text(encoding="utf-8"))
        self.assertTrue(pi.check_draft(*self.item()).ok)

    def item(self):
        run, target = pi.load(self.project).items[ORDERS]
        return run.context, target

    def test_a_definition_that_changed_or_went_means_drafting_again(self):
        self.draft_from_catalog()
        self.metric(2, description="Something else now.")
        self.assertIn("changed since it was drafted", "; ".join(pi.check_draft(*self.item()).problems))
        self.edit_read(lambda saved: saved["read"].update(metrics=[]))
        self.assertIn("changed since it was drafted", "; ".join(pi.check_draft(*self.item()).problems))

    def test_a_new_display_id_is_still_checked_against_the_same_text(self):
        self.metric(2, display_id=None)
        self.draft({ORDERS: {**CITES[ORDERS], "evidence": [{"id": f"catalog:{A}2", "used_for": "what is counted"}]}})
        self.metric(2, display_id="MET-0109")
        self.assertTrue(pi.check_draft(*self.item()).ok)

    def test_no_fresh_read_is_not_checked_and_a_catalog_no_longer_public_cannot_be_signed(self):
        self.draft_from_catalog()
        self.set("catalog.sensitivity", "internal")
        self.assertIn(f"{ID}, internal", pi.check_draft(*self.item()).cant_sign)
        self.set("catalog.sensitivity", "public")
        self.edit_read(lambda saved: saved.update(complete=False))
        check = pi.check_draft(*self.item())
        self.assertFalse(check.ok)
        self.assertIn("couldn't be checked: catalog read", "; ".join(check.not_checked))

    def test_the_review_screen_says_whether_the_link_is_signed(self):
        self.draft_from_catalog()
        self.assertEqual(pbi_review.review(self.project, ORDERS).sources[0].signed, "link not signed")
        entry = self.sign_link(ORDERS, "MET-0109")
        self.assertEqual(pbi_review.review(self.project, ORDERS).sources[0].signed, "link not signed")    # not in the model
        self.annotate_signed(2, entry, A + "2")
        self.assertEqual(pbi_review.review(self.project, ORDERS).sources[0].signed, "link signed")
        self.edit_read(lambda saved: saved.update(complete=False))
        self.assertEqual(pbi_review.review(self.project, ORDERS).sources[0].signed, "link not checked")

    def test_a_link_signed_to_another_metric_does_not_vouch_for_this_one(self):
        self.draft_from_catalog()
        entry = self.sign_link(ORDERS, "MET-0101")
        self.annotate_signed(2, entry, A + "1")
        self.assertEqual(pbi_review.review(self.project, ORDERS).sources[0].signed, "link not signed")


if __name__ == "__main__":
    unittest.main()
