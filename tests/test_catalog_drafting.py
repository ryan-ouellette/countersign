"""AI drafts of a catalog metric's empty fields (Connectors C8d, commit 3): what is asked, what may be sent and cited, the checks on an
answer, the draft log, and signing a draft. The AI is a stand-in, the gateway and its policy are the real ones, and nothing leaves the
machine."""

from __future__ import annotations

import contextlib
import io
import json
import re
import unittest
from unittest import mock

import yaml

from tests.test_catalog_entries import ENTRIES, KEY, NET, EntryProject
from tests.test_model_signing import SAM
from tests.fake_drafter import evidence_ids, gateway_for

import draft_catalog
from ai_gateway import RateLimited
from countersign_core import catalog_drafting as cd, catalog_entries as ce, catalog_entry, snapshots
from countersign_core.catalog_entry_file import entry_path, read_entry
from countersign_core.signing import commit, plan_batch, plan_catalog, revoke

EXCLUDED = "Orders cancelled before they shipped are left out."
SOURCE = "The made-up order system, read from the Sales table."
CATALOG = "catalog:MET-0101"


class Answers:
    """A stand-in AI. fields: attribute -> what replaces the default entry's fields, or None to leave the field out."""

    def __init__(self, raw=None, error=None, meanwhile=None, **fields):
        self.fields, self.raw, self.error, self.meanwhile = fields, raw, error, meanwhile
        self.prompts, self.systems = [], []

    def __call__(self, system, prompt, model):
        self.systems.append(system)
        self.prompts.append(prompt)
        if self.meanwhile:
            self.meanwhile()
        if self.error:
            raise self.error
        if self.raw is not None:
            return self.raw
        entries = []
        for attribute in re.findall(r"^- (\w+): ", prompt.split("## ")[1], re.MULTILINE):
            if attribute in self.fields and self.fields[attribute] is None:
                continue
            entries.append({"field": attribute, "text": SOURCE if attribute == "data_source" else EXCLUDED, "best_guess": False,
                            "evidence": [{"id": CATALOG, "used_for": "what it says"}], "conflicts": []} | self.fields.get(attribute, {}))
        return "```yaml\n" + yaml.safe_dump(entries, sort_keys=False) + "```"


class DraftProject(EntryProject):
    """MET-0101 without its exclusions and data source, linked from Net Revenue."""

    def setUp(self):
        super().setUp()

        def empty(saved):
            metric = next(m for m in saved["read"]["metrics"] if m["uid"] == NET)
            for attribute in ("exclusion_rules", "data_source"):
                metric["attributes"].pop(attribute, None)
        self.edit_read(empty)

    def draft(self, *argv, where="MET-0101", answers=None, **fields):
        self.ai = answers or Answers(**fields)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = draft_catalog.main(["draft", "--where", where, "--provider", "claude", *argv], self.project,
                                      gateway_for(self.project.root, self.ai))
        return code, out.getvalue()

    @property
    def path(self):
        return entry_path(self.project, KEY, NET)

    def waiting(self):
        found = read_entry(self.path)
        return found["fields"] if found else {}

    def edit_file(self, change):
        data = yaml.safe_load(self.path.read_text(encoding="utf-8"))
        change(data["fields"])
        self.path.write_text(yaml.safe_dump(data), encoding="utf-8")

    def logged(self):
        log = self.project.draft_log
        return [e for e in map(json.loads, log.read_text(encoding="utf-8").splitlines()) if e.get("source") == "catalog"] if log.exists() else []

    def plan_it(self, **kw):
        return plan_catalog(self.project, ["MET-0101"], "sam-sample", identity=SAM, **kw)


class Asking(DraftProject):
    def test_it_drafts_the_empty_fields_and_nothing_else(self):
        before = len(self.entries())
        code, out = self.draft()
        self.assertEqual(code, 0, out)
        self.assertIn("2 fields to draft: exclusion_rules, data_source", out)
        self.assertIn("not description: the catalog holds a text", out)
        self.assertIn("not numerator: only for ratios", out)
        self.assertEqual({a: (f["from"], f["value"]) for a, f in self.waiting().items()},
                         {"exclusion_rules": ("ai_draft", EXCLUDED), "data_source": ("ai_draft", SOURCE)})
        self.assertEqual([(e["event"], e["field"], e["evidence_cited"]) for e in self.logged()],
                         [("drafted", "exclusion_rules", [CATALOG]), ("drafted", "data_source", [CATALOG])])
        self.assertEqual(len(self.entries()), before)                # nothing is signed
        self.assertIn("review_catalog.py review MET-0101", out)

    def test_what_is_sent(self):
        self.draft()
        prompt = self.ai.prompts[0]
        for said in ("SUM(Sales[Amount])", "Net revenue", "- exclusion_rules:", "calculation type: SUM"):
            self.assertIn(said, prompt)
        for never in ("jordan", "user:", "team:", "Approved", "lineageTag", "contoso.example"):
            self.assertNotIn(never, prompt)
        self.assertIn(CATALOG, evidence_ids(prompt))
        audit = [json.loads(x) for x in (self.project.root / "audit.jsonl").read_text(encoding="utf-8").splitlines()]
        self.assertEqual([(a["purpose"], a["model_levels"]) for a in audit], [("draft_catalog", {"contoso-sales": "public"})])

    def test_a_dry_run_counts_and_leaves_nothing(self):
        code, out = self.draft("--dry-run")
        self.assertEqual(code, 0, out)
        self.assertIn("Would send: ", out)
        self.assertNotIn("SUM(", out)
        self.assertEqual((self.ai.prompts, self.waiting(), self.logged()), ([], {}, []))

    def test_evidence_that_isnt_public_is_never_sent(self):
        self.reference.write_text("# Orders\n\nSource: made up\nSensitivity: internal\n\nNet revenue secret passage about orders.\n", encoding="utf-8")
        code, out = self.draft()
        self.assertEqual(code, 0, out)
        self.assertNotIn("secret passage", self.ai.prompts[0])
        self.assertIn("evidence that isn't public", out)

    def test_what_is_refused_before_anything_is_sent(self):
        cases = {"no measure linked to it": lambda: self.annotate(1, None) or self.annotate(3, None),
                 "is internal: only a public model": lambda: self.set("model_source.folders", [
                     {"folder": "fixtures/powerbi_model/contoso/Contoso Sales.SemanticModel", "sensitivity": "internal",
                      "lowered_because": "Made-up sales data with no real customers in it", "owner": "sam-sample"}]),
                 "the catalog's level is internal": lambda: self.set("catalog.sensitivity", "internal"),
                 "is incomplete": lambda: self.edit_read(lambda s: s.update(complete=False)),
                 "model_drafting.enabled is false": lambda: self.set("model_drafting.enabled", False)}
        for why, change in cases.items():                            # each on top of the ones before: the newest reason shows first
            with self.subTest(why):
                change()
                code, out = self.draft()
                self.assertEqual((code, why in out, self.ai.prompts), (1, True, []), out)

    def test_an_unknown_metric_and_a_metric_no_model_covers(self):
        for where, why in (("MET-9999", "has no metric with this ID"), ("MET-0107", "nothing to draft from")):
            code, out = self.draft(where=where)
            self.assertEqual((code, why in out, self.ai.prompts), (1, True, []), out)

    def test_a_provider_that_isnt_allowed(self):
        self.ai = Answers()
        gateway = gateway_for(self.project.root, self.ai)
        with mock.patch.object(gateway, "allowed_providers", lambda: ["gemini"]), contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaises(SystemExit):
                draft_catalog.main(["draft", "--where", "MET-0101", "--provider", "claude"], self.project, gateway)
        self.assertEqual(self.ai.prompts, [])

    def test_a_rate_limit_leaves_the_file_alone(self):
        code, out = self.draft(answers=Answers(error=RateLimited("HTTP 429", [])))
        self.assertEqual((code, self.waiting(), [e["event"] for e in self.logged()]), (1, {}, ["rate_limited"]), out)


class Checking(DraftProject):
    def reasons(self, **fields):
        code, out = self.draft(**fields)
        self.assertEqual(code, 1, out)
        return out

    def test_a_bad_field_never_sinks_the_other(self):
        for fields, why in (({"text": "It leaves out 300 orders."}, "states a figure (300)"),
                            ({"evidence": [{"id": "dbt:made_up", "used_for": "x"}]}, "wasn't released"),
                            ({"evidence": []}, "either cite evidence or be flagged"),
                            ({"best_guess": True}, "either cite evidence or be flagged"),
                            ({"text": "See https://contoso.example/personal/jordan_contoso_example/Documents/x.xlsx"}, "discarded"),
                            ({"text": "x" * 900}, "at most"), ({"text": ""}, "no text"),
                            ({"text": "Orders. Metric: Net revenue (MET-0101)"}, "ends like a metric ending")):
            with self.subTest(why):
                out = self.reasons(exclusion_rules=fields)
                self.assertIn(why, out)
                self.assertNotIn("jordan", out + self.project.draft_log.read_text(encoding="utf-8"))
                self.assertEqual(set(self.waiting()), {"data_source"})
                self.path.unlink()
        self.assertIn("no entry for it", self.reasons(exclusion_rules=None))
        self.assertEqual(set(self.waiting()), {"data_source"})

    def test_an_answer_that_cant_be_read(self):
        self.assertIn("couldn't be read", self.reasons(raw="Sure! Here you go."))
        self.assertEqual(self.waiting(), {})

    def test_a_person_in_the_answer_is_stopped(self):
        code, out = self.draft(raw="- field: data_source\n  text: \"jordan@" + "contoso.example keeps it\"\n")
        self.assertEqual((code, self.waiting()), (1, {}))
        self.assertNotIn("jordan", out + self.project.draft_log.read_text(encoding="utf-8"))


class Waiting(DraftProject):
    def test_what_a_person_wrote_is_never_touched(self):
        self.typed("MET-0101", exclusion_rules="Typed by a person.")
        code, out = self.draft()
        self.assertIn("not exclusion_rules: a text is waiting", out)
        self.assertEqual({a: f["from"] for a, f in self.waiting().items()}, {"exclusion_rules": "typed", "data_source": "ai_draft"})
        self.edit_file(lambda fields: fields["data_source"].update(value="Changed by hand"))
        code, out = self.draft("--redraft")
        self.assertEqual((code, self.ai.prompts, self.waiting()["data_source"]["value"]), (0, [], "Changed by hand"), out)

    def test_redraft_replaces_only_an_ai_draft(self):
        self.draft()
        self.assertEqual(self.draft()[0], 0)
        self.assertEqual(self.ai.prompts, [])
        self.draft("--redraft", exclusion_rules={"text": "Cancelled orders are left out."})
        self.assertEqual(self.waiting()["exclusion_rules"]["value"], "Cancelled orders are left out.")

    def test_a_named_field_is_drafted_although_the_catalog_holds_one(self):
        text = "Total order value after discounts and returns, in US dollars. Cancelled orders are left out."
        code, out = self.draft("--field", "description", description={"text": text})
        self.assertEqual((code, list(self.waiting())), (0, ["description"]), out)
        self.path.unlink()
        self.assertIn("rubric", self.draft("--field", "description", description={"text": "Revenue."})[1])

    def test_a_file_changed_while_the_ai_answered_is_left_alone(self):
        answers = Answers(meanwhile=lambda: self.typed("MET-0101", numerator="Typed meanwhile"))
        code, out = self.draft(answers=answers)
        self.assertEqual((code, list(self.waiting())), (1, ["numerator"]), out)
        self.assertEqual(self.logged(), [])


class Signing(DraftProject):
    def test_a_draft_is_signed_with_what_it_cites(self):
        self.draft()
        shown = self.review("review", "MET-0101")[1]
        self.assertIn("from an AI draft", shown)
        self.assertIn(f"cites {CATALOG}: ", shown)
        plan = self.plan_it()
        self.assertTrue(plan.ok, self.why(plan))
        entry = commit(plan)[0]
        signed = snapshots.read_snapshot(self.project, entry["fingerprint"])["fields"]
        self.assertEqual([(f["from"], [e["id"] for e in f["evidence"]]) for f in signed.values()], [("ai_draft", [CATALOG])] * 2)
        self.assertNotIn("used_for", json.dumps(signed))
        self.assertNotIn("note", entry)
        self.intact()

    def test_a_best_guess_needs_its_own_confirmation(self):
        self.draft(data_source={"best_guess": True, "evidence": []})
        self.assertIn("--confirm-best-guess", self.why(self.plan_it()))
        batch = plan_batch(self.project, "sam-sample", ENTRIES, identity=SAM)
        self.assertEqual(batch.plan.checks, [])
        plan = self.plan_it(confirm_best_guess=True)
        self.assertTrue(plan.ok, self.why(plan))
        self.assertIn("note", commit(plan)[0])

    def test_an_edited_draft_is_the_persons_own(self):
        self.draft()
        self.edit_file(lambda fields: fields["data_source"].update(value="Changed by hand"))
        self.assertIn("isn't the one the AI drafted", self.why(self.plan_it()))
        self.edit_file(lambda fields: fields["data_source"].update({"from": "typed"}))
        plan = self.plan_it()
        self.assertTrue(plan.ok, self.why(plan))
        self.assertNotIn("evidence", plan.checks[0].item.definition["fields"]["data_source"])

    def test_a_draft_is_what_the_log_says_or_it_isnt_signed(self):
        self.draft()
        kept = self.path.read_bytes()
        self.edit_file(lambda fields: fields["data_source"]["evidence"].clear())
        self.assertIn("never both or neither", self.why(self.plan_it()))
        self.edit_file(lambda fields: fields["data_source"].update({"from": "best_guess"}))
        self.assertIn("isn't what the draft log records", self.why(self.plan_it(confirm_best_guess=True)))
        self.path.write_bytes(kept)
        self.project.draft_log.write_text("", encoding="utf-8")
        plan = self.plan_it()
        self.assertFalse(plan.ok)
        self.assertIn("the draft log has no line", self.why(plan))

    def test_a_source_that_changed_since(self):
        self.draft()
        self.metric(1, description="Something else entirely, about orders and money, that nobody drafted from.")
        self.assertIn(f"{CATALOG} changed since it was drafted", self.why(self.plan_it()))

    def test_a_conflict_is_for_a_person(self):
        self.draft(data_source={"conflicts": ["Two texts disagree."]})
        plan = self.plan_it()
        self.assertTrue(plan.ok, self.why(plan))
        self.assertIn("Two texts disagree", " ".join(plan.checks[0].catalog.attention))
        self.assertEqual(plan_batch(self.project, "sam-sample", ENTRIES, identity=SAM).plan.checks, [])

    def test_the_signed_fields_are_kept_beside_a_new_draft(self):
        self.sign_entry("MET-0101")
        self.path.unlink()
        self.draft()
        ready = ce.to_sign(self.state(), "MET-0101")
        self.assertIn("kept from the signed entry: description", " ".join(ready.notes))
        self.assertEqual(set(ready.item.definition["fields"]), {"description", "exclusion_rules", "data_source"})
        plan = self.plan_it()
        self.assertTrue(plan.ok, self.why(plan))
        commit(plan)
        self.path.unlink()                                           # and an AI draft that was signed is carried over the same way
        self.typed("MET-0101", numerator="Order value")
        plan = self.plan_it()
        self.assertTrue(plan.ok, self.why(plan))
        self.assertEqual(plan.checks[0].item.definition["fields"]["data_source"]["from"], "ai_draft")
        revoke(self.project, catalog_entry.entry_id(KEY, NET), "sam-sample", "start again", identity=SAM)
        self.path.unlink()
        self.typed("MET-0101", numerator="Order value")
        self.assertEqual(set(ce.to_sign(self.state(), "MET-0101").item.definition["fields"]), {"numerator"})

    def test_a_source_that_changed_after_signing_is_a_note(self):
        self.draft()
        commit(self.plan_it())
        self.metric(1, description="Something else entirely, about orders and money, that nobody drafted from.")
        self.assertIn(f"data_source: {CATALOG} changed since signing", self.entry_status().notes)

    def test_writing_the_entry_is_no_change_in_its_own_source(self):
        # the owner's real run (C8e): the exclusions cite the metric's own catalog text, and writing them changes that text
        def hold(**attributes):
            self.edit_read(lambda saved: next(m for m in saved["read"]["metrics"] if m["uid"] == NET)["attributes"].update(attributes))
        self.draft()
        commit(self.plan_it())
        signed = self.entry_status().definition["fields"]
        hold(exclusion_rules=signed["exclusion_rules"]["value"], data_source=signed["data_source"]["value"])
        self.assertEqual((self.entry_status().status, self.entry_status().notes), (ce.IN_CATALOG, []))
        hold(methodology="SUM(something_else)")                      # any other change is still told
        self.assertIn(f"exclusion_rules: {CATALOG} changed since signing", self.entry_status().notes)


if __name__ == "__main__":
    unittest.main()
