"""The Inbox and Review core (step 5), signer_for and sign_reviewed."""

from __future__ import annotations

import copy
import json
import unittest

from tests.support import FACT_YML, IDENTITY, SIGNER, TempProject, needs_dbt_state

from countersign_core import drafts, ledger, snapshots
from countersign_core.identity import GitIdentity
from countersign_core.inbox import DRAFT, EDITED, OLDER_RUBRIC, REVOKED, RUBRIC, UNSIGNED, build_inbox
from countersign_core.review import NOT_STORED, diff, review_draft, review_item, signed_definition
from countersign_core.signing import item_statuses, plan_sign, revoke, sign_reviewed, signer_for

FACT = "model:fct_independent_expenditures"
METRIC = "metric:total_independent_expenditures"
OPPOSING = "metric:independent_expenditures_opposing"
CYCLE = "dimension:fct_independent_expenditures.election_cycle"
REVIEWS = "fec_semantic/seeds/filing_reviews.csv"
EVIDENCE = {"dbt:fct_independent_expenditures.amount": {
    "kind": "dbt column description", "location": FACT_YML, "text": "Amount in US dollars."}}


class SignerFor(TempProject):
    def test_maps_the_git_identity_to_the_listed_signer(self):
        signer = signer_for(IDENTITY, self.project)
        self.assertEqual((signer.id, signer.role), (SIGNER, "Business Owner"))
        self.assertEqual(signer_for(GitIdentity(IDENTITY.name, IDENTITY.email.upper()), self.project).id, SIGNER)

    def test_returns_nothing_for_an_unknown_identity(self):
        for stranger in (GitIdentity("Someone Else", IDENTITY.email), GitIdentity(IDENTITY.name, "x@example.com"),
                         GitIdentity("", "")):
            self.assertIsNone(signer_for(stranger, self.project))


class Diff(unittest.TestCase):
    def test_named_blocks_are_matched_by_name_and_code_files_are_named(self):
        old = {"columns": [{"name": "a", "description": "one"}], "code": {"x.sql": "sha256:1"}}
        new = {"columns": [{"name": "a", "description": "two"}, {"name": "b"}], "code": {"x.sql": "sha256:2"}}
        changes = {(c.kind, c.path) for c in diff(old, new)}
        self.assertEqual(changes, {("changed", "columns[a].description"), ("added", "columns[b]"),
                                   ("changed", "code.x.sql")})
        self.assertEqual([c.summary for c in diff(old, new) if c.path.startswith("code.")], ["x.sql changed since signing"])
        self.assertEqual(diff(old, copy.deepcopy(old)), [])


@needs_dbt_state
class WithEverythingSigned(TempProject):
    def setUp(self):
        super().setUp()
        self.sign_everything()

    def draft(self, name="test_total_spending", **meta) -> str:
        layer = drafts.load_layer(self.project)
        base = copy.deepcopy(layer["metrics"]["total_independent_expenditures"])
        base["name"] = name
        base["config"]["meta"]["evidence"] = [
            {"id": "dbt:fct_independent_expenditures.amount", "used_for": "The amount summed."}]
        stamped = drafts.stamp_governance(base, layer, "agent", "test-model", EVIDENCE)
        stamped["config"]["meta"].update(meta)
        header = "# DRAFT\n# Drafted by agent (test-model) on 2026-11-25\n"
        drafts.save_draft(name, header + drafts.metric_to_yaml(stamped), self.project)
        return name

    def kinds(self) -> dict[str, set[str]]:
        inbox = build_inbox(self.project)
        return {k: {r.ref for r in inbox.of(k)} for k in (DRAFT, EDITED, RUBRIC, UNSIGNED, REVOKED, OLDER_RUBRIC)}

    # ---- the Inbox ----
    def test_a_clean_project_has_an_empty_inbox(self):
        inbox = build_inbox(self.project)
        self.assertEqual((inbox.rows, inbox.banners), ([], []))

    def test_the_inbox_finds_each_kind(self):
        self.draft("passing_draft")
        self.draft("old_style_draft", certified=False, certified_by=None, certified_on=None)
        self.edit(FACT_YML, "Two-year FEC election cycle, for example 2024.",
                  "Two-year FEC election cycle, for example 2026.")
        with self.path(REVIEWS).open("a", encoding="utf-8", newline="") as f:
            f.write('1700000,,keep,"Checked: the amount is real",claude\n')
        revoke(self.project, OPPOSING, SIGNER, "under review", identity=IDENTITY)
        self.edit("governance/rubric.yml", "version: 1", "version: 2")
        manifest = json.loads(self.project.manifest.read_text(encoding="utf-8"))
        next(m for m in manifest["metrics"].values() if m["name"] == "candidates_targeted")["label"] = ""
        self.project.manifest.write_text(json.dumps(manifest), encoding="utf-8")

        kinds = self.kinds()
        self.assertEqual(kinds[DRAFT], {"passing_draft", "old_style_draft"})
        self.assertEqual(kinds[EDITED], {CYCLE})
        self.assertEqual(kinds[UNSIGNED], {"review:1700000"})
        self.assertEqual(kinds[REVOKED], {OPPOSING})
        self.assertIn(METRIC, kinds[OLDER_RUBRIC])                  # every other signature is now older
        self.assertEqual(kinds[RUBRIC], {"metric:candidates_targeted"})

        rows = {r.ref: r for r in build_inbox(self.project).of(DRAFT)}
        self.assertIn("check passes", rows["passing_draft"].reason)
        self.assertIn("check fails, so it can't be approved yet: remove certified", rows["old_style_draft"].reason)
        self.assertEqual(rows["old_style_draft"].date, "2026-11-25")

    def test_banners(self):
        snap = next(self.project.signed_dir.glob("*.json"))
        snap.write_bytes(snap.read_bytes().replace(b"{", b"{ ", 1))
        self.edit(FACT_YML, "Two-year FEC election cycle, for example 2024.",
                  "Two-year FEC election cycle, for example 2026.")          # newer than the build
        lines = self.ledger_path.read_text(encoding="utf-8").splitlines()
        lines[0] = lines[0].replace('"sign"', '"sign "', 1)
        self.ledger_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        banners = " | ".join(build_inbox(self.project).banners)
        self.assertIn("chain is broken", banners)
        self.assertIn("no longer matches its name", banners)
        self.assertIn("dbt build results are older than the files", banners)

    def test_after_approving_a_draft_it_shows_unsigned_and_signing_waits_for_a_build(self):
        name = self.draft()
        drafts.apply_draft(name, self.project)
        self.assertIn(f"metric:{name}", self.kinds()[UNSIGNED])
        plan = plan_sign(self.project, [f"metric:{name}"], SIGNER, identity=IDENTITY)
        self.assertFalse(plan.ok)
        problems = plan.problems + [p for c in plan.checks for p in c.problems + c.not_checked]
        self.assertTrue(any("run dbt" in p for p in problems), problems)
        self.assertTrue(plan.checks[0].not_checked, "a metric the manifest doesn't have yet is not checked")

    # ---- Review: a governed item ----
    def test_review_of_an_edited_item_shows_the_diff_from_its_snapshot(self):
        self.edit(FACT_YML, "Two-year FEC election cycle, for example 2024.",
                  "Two-year FEC election cycle, for example 2026.")
        r = review_item(self.project, CYCLE)
        self.assertEqual(r.status, ledger.EDITED)
        self.assertEqual([(c.kind, c.path) for c in r.changes], [("changed", "column.description")])
        self.assertIn("2024", r.changes[0].old)
        self.assertIn("2026", r.changes[0].new)
        self.assertTrue(r.stale_files)                                # edited after the build

    def test_a_missing_snapshot_says_not_stored(self):
        entry = item_statuses(self.project)[METRIC].entry
        snapshots.snapshot_path(self.project, entry["fingerprint"]).unlink()
        self.assertEqual(signed_definition(self.project, METRIC), (None, NOT_STORED))
        self.assertEqual(review_item(self.project, METRIC).signed_note, NOT_STORED)

    def test_review_of_the_fact_model(self):
        r = review_item(self.project, FACT)
        self.assertEqual(r.status, ledger.SIGNED)
        parts = dict(r.parts)
        self.assertEqual(parts[CYCLE], ledger.SIGNED)
        self.assertEqual(parts["entity:fct_independent_expenditures.committee"], ledger.SIGNED)
        self.assertEqual(parts["review:1778759"], ledger.SIGNED)
        tests = {t.name: t.status for t in r.tests}
        self.assertEqual(tests["assert_large_expenditures_reviewed"], "pass")
        self.assertEqual(r.rubric_problems, [])
        self.assertEqual(r.history[-1]["role"], "Business Owner")
        self.assertEqual(r.history[-1]["signer"], SIGNER)
        self.assertEqual(r.displayed, {FACT: item_statuses(self.project)[FACT].item.fingerprint})

    def test_pre_role_entries_show_role_not_recorded(self):
        lines = self.ledger_path.read_text(encoding="utf-8").splitlines()
        old = [json.loads(x) for x in lines]
        for e in old:
            e.pop("schema"), e.pop("signer_role"), e.pop("prev")
        raws, _ = ledger.chained_lines(ledger.GENESIS, old)            # the same entries, written before roles
        self.ledger_path.write_bytes("".join(r + "\n" for r in raws).encode("utf-8"))
        self.assertEqual(review_item(self.project, METRIC).history[-1]["role"], "role not recorded")

    # ---- Review: a draft ----
    def test_review_of_a_draft_groups_evidence_and_says_whether_it_can_be_applied(self):
        good = review_draft(self.project, self.draft("passing_draft"))
        self.assertTrue(good.can_apply)
        self.assertEqual(list(good.evidence), ["The amount summed."])
        self.assertEqual(good.evidence["The amount summed."][0]["excerpt"], "Amount in US dollars.")
        self.assertEqual(good.drafted, "Drafted by agent (test-model) on 2026-11-25")
        old = review_draft(self.project, self.draft("old_style_draft", certified=False))
        self.assertFalse(old.can_apply)
        self.assertTrue(any("remove certified" in e for e in old.errors))
        self.assertEqual(list(old.evidence), ["The amount summed."])  # still readable in full

    # ---- sign_reviewed: what you saw is what you sign ----
    def test_sign_reviewed_signs_what_was_displayed(self):
        revoke(self.project, METRIC, SIGNER, "re-check", identity=IDENTITY)
        shown = review_item(self.project, METRIC).displayed
        [entry] = sign_reviewed(self.project, [METRIC], shown, confirmed=True, identity=IDENTITY)
        self.assertEqual((entry["item"], entry["signer"], entry["signer_role"]), (METRIC, SIGNER, "Business Owner"))

    def test_sign_reviewed_needs_confirmation(self):
        revoke(self.project, METRIC, SIGNER, "re-check", identity=IDENTITY)
        shown = review_item(self.project, METRIC).displayed
        with self.assertRaises(ledger.LedgerError) as ctx:
            sign_reviewed(self.project, [METRIC], shown, confirmed=False, identity=IDENTITY)
        self.assertIn("confirm", str(ctx.exception))

    def test_sign_reviewed_refuses_a_change_after_display(self):
        revoke(self.project, METRIC, SIGNER, "re-check", identity=IDENTITY)
        shown = review_item(self.project, METRIC).displayed
        self.edit(FACT_YML, "Each transaction counts once", "Each transaction counts exactly once")
        self.age_sources()
        before = self.ledger_path.read_bytes()
        with self.assertRaises(ledger.LedgerError) as ctx:
            sign_reviewed(self.project, [METRIC], shown, confirmed=True, identity=IDENTITY)
        self.assertIn("changed while you were reviewing; reload", str(ctx.exception))
        self.assertEqual(self.ledger_path.read_bytes(), before)

    def test_sign_reviewed_refuses_an_item_that_was_not_displayed(self):
        revoke(self.project, FACT, SIGNER, "re-check", identity=IDENTITY)
        revoke(self.project, CYCLE, SIGNER, "re-check", identity=IDENTITY)
        shown = {FACT: item_statuses(self.project)[FACT].item.fingerprint}    # the screen left out the dimension
        with self.assertRaises(ledger.LedgerError) as ctx:
            sign_reviewed(self.project, [FACT], shown, confirmed=True, identity=IDENTITY)
        self.assertIn(CYCLE, str(ctx.exception))
        self.assertEqual(sign_reviewed(self.project, [FACT], review_item(self.project, FACT).displayed,
                                       confirmed=True, identity=IDENTITY)[0]["item"], FACT)

    def test_sign_reviewed_refuses_an_unknown_identity(self):
        revoke(self.project, METRIC, SIGNER, "re-check", identity=IDENTITY)
        shown = review_item(self.project, METRIC).displayed
        with self.assertRaises(ledger.LedgerError) as ctx:
            sign_reviewed(self.project, [METRIC], shown, confirmed=True,
                          identity=GitIdentity("Someone Else", "else@example.com"))
        self.assertIn("is not a listed signer", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
