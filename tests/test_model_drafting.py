"""The Power BI drafter (Connectors C6, commit 2): evidence, requests, the answer's checks, saved and stale drafts, pacing
and the rate-limit stop, the draft log and the audit log. All offline, with a stand-in model."""

from __future__ import annotations

import argparse
import contextlib
import http.client
import io
import json
import os
import shutil
import unittest
import urllib.error
from unittest import mock

import yaml

from tests.fake_drafter import GOOD, StandIn, evidence_ids, gateway_for, use_contoso
from tests.support import HAS_MANIFEST, ROOT, ScanProject, TempProject

import ai_gateway
import draft_metric
import draft_model as dm
from countersign_core import model_drafting as md, model_pieces as mp, model_rules, settings_edit, settings as org
from countersign_core.pbip_model import is_date_only
from countersign_core.project import Project
from countersign_core.rubric import load_rubric
from countersign_core.settings import SettingsError

SALES = "pbi:contoso-sales:measure:Sales:"


class DraftingProject(ScanProject):
    """The made-up model at level internal, a stand-in model, and logs in a temporary project."""

    level = "internal"

    def setUp(self):
        super().setUp()
        use_contoso(self.project, self.level)
        self.slept: list[float] = []

    def set(self, key, value):
        settings_edit.set_value(self.project.settings, key, value)

    def draft(self, stand_in=None, provider="claude", table=None, kinds=None, include_passing=False, **options):
        self.stand_in = stand_in or StandIn()
        gateway = gateway_for(self.project.root, self.stand_in)
        runs, problem = md.load_run(self.project, None, table, kinds, include_passing)
        self.assertIsNone(problem)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.code = dm.draft(self.project, gateway, provider, runs, sleep=self.slept.append, clock=lambda: 0.0,
                                 **options)
        self.out = out.getvalue()

    def model_run(self):
        return md.load_run(self.project)[0][0]

    def first(self):
        return self.model_run().targets[0].key

    @staticmethod
    def lines(path):
        return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []

    @property
    def log(self):
        return self.lines(self.project.draft_log)

    @property
    def audit(self):
        return self.lines(self.project.root / "audit.jsonl")

    def files(self):
        root = md.drafts_root(self.project)
        return sorted(root.glob("*/pbi-*.yml")) if root.exists() else []

    def saved(self, key):
        return md.load_saved(md.draft_path(self.project, "contoso-sales", key))


class Settings(ScanProject):
    def bad(self, key, value, text):
        settings_edit.set_value(self.project.settings, key, value)
        with self.assertRaises(SettingsError) as e:
            org.load_settings(self.project)
        self.assertIn(text, str(e.exception))

    def test_numbers_have_limits(self):
        self.bad("model_drafting.requests_per_minute", 0, "from 1 to 60")

    def test_kinds_are_known(self):
        self.bad("model_drafting.kinds", ["table", "page"], "unknown item kind")

    def test_dbt_choice(self):
        self.bad("model_drafting.evidence.dbt", "catalog", "must be one of by_lineage, off")

    def test_the_first_sentence_fits_in_the_description(self):
        self.bad("model_drafting.description.first_sentence_max_chars", 900, "may not be above")

    def test_the_template_starts_switched_off(self):
        template = yaml.safe_load((ROOT / "governance/templates/organization.yml").read_text(encoding="utf-8"))
        demo = yaml.safe_load((ROOT / "governance/organization.yml").read_text(encoding="utf-8"))
        self.assertIs(template["model_drafting"]["enabled"], False)
        self.assertEqual({**template["model_drafting"], "enabled": True}, demo["model_drafting"])


class DraftRules(unittest.TestCase):
    def test_the_rubric_section_is_complete_or_refused(self):
        rubric = load_rubric(Project(ROOT))
        self.assertEqual(md.load_draft_rules(rubric), (md.DraftRules(True), None))
        evidence = {"required": True, "best_guess_instead": True}
        for change in (None, {}, {"evidence": {"required": True}, "best_guess": {"confirm_at_sign_off": True}},
                       {"evidence": {**evidence, "required": False}, "best_guess": {"confirm_at_sign_off": True}},
                       {"evidence": evidence, "best_guess": {"confirm_at_sign_off": False}}):
            found, problem = md.load_draft_rules({**rubric, "power_bi_drafts": change})
            self.assertIsNone(found, change)
            self.assertIn("power_bi_drafts", problem)


class Figures(unittest.TestCase):
    def left(self, text, excerpts=(), names=()):
        return md.unsupported_figures(text, list(excerpts), list(names))

    def test_a_cited_year_is_allowed_and_an_uncited_one_is_not(self):
        self.assertEqual(self.left("Filed in the 2024 cycle.", ["Covers the 2024 election cycle."]), [])
        self.assertEqual(self.left("Filed in the 2024 cycle."), ["2024"])

    def test_the_items_own_name_may_hold_a_figure(self):
        self.assertEqual(self.left("Sales in 2023.", names=["Sales2023"]), [])

    def test_commas_do_not_matter_but_the_rest_is_written_the_same_way(self):
        self.assertEqual(self.left("Over 1,000 committees", ["1000 committees"]), [])
        self.assertEqual(self.left("Over 1,000 committees"), ["1000"])
        self.assertEqual(self.left("Above $500", ["above 500"]), ["$500"])
        self.assertEqual(self.left("About 12.5% of it", ["12.5 of it"]), ["12.5%"])

    def test_scale_words_count_as_figures(self):
        self.assertEqual(self.left("Several millions of dollars"), ["million"])
        self.assertEqual(self.left("The amount in US dollars"), [])

    def test_a_form_name_is_not_a_figure(self):
        self.assertEqual(self.left("Reported on form F24."), [])


class Parsing(unittest.TestCase):
    def test_first_sentence(self):
        self.assertEqual(md.first_sentence("One thing. Another."), "One thing.")
        self.assertEqual(md.first_sentence("No end"), "No end")

    def test_unreadable_answers(self):
        for text in ("", "Sorry, I can't.", "```yaml\n- item: [\n```", "```yaml\nitem: x\n```", "```yaml\n- a\n```"):
            with self.assertRaises(md.AnswerError, msg=text):
                md.parse_answer(text)

    def test_word_stems_split_names(self):
        self.assertEqual(md.word_stems("CustomerSegment"), md.word_stems("customer_segment"))


class Drafting(DraftingProject):
    def test_the_failing_items_are_drafted_and_the_counts_are_pinned(self):
        self.draft()
        failing = [f for f in model_rules.run(self.project).models[0].findings
                   if f.status == "failed" and f.rule_id.endswith(".description")]
        self.assertEqual(len(self.files()), len(failing))
        self.assertEqual((self.code, len(failing), len(self.stand_in.prompts)), (0, 12, 5))   # one request per table
        self.assertIn("12 drafted and passing, 0 drafted but failing their check, 0 not drafted", self.out)

    def test_a_request_holds_one_table_and_splits_when_it_is_big(self):
        self.set("model_drafting.max_items_per_request", 2)
        self.draft()
        self.assertEqual(sum(map(len, self.stand_in.asked)), 12)
        for keys in self.stand_in.asked:
            self.assertLessEqual(len(keys), 2)
            self.assertEqual(len({k.split(":")[3] for k in keys}), 1)

    def test_a_draft_file_records_the_item_the_level_and_the_drafter(self):
        self.draft()
        key = self.first()
        saved = self.saved(key)
        item = next(i for _, i in mp.model_items(self.model_run().context.model) if i.key == key)
        self.assertEqual((saved["item"], saved["item_fingerprint"]), (key, item.fingerprint))
        self.assertEqual((saved["model_level"], saved["drafted_by"], saved["drafted_model"]),
                         ("internal", "claude", "stand-in"))
        self.assertEqual((saved["description"], saved["basis"], saved["check"]), (GOOD, "best_guess", "pass"))
        text = md.draft_path(self.project, "contoso-sales", key).read_text(encoding="utf-8")
        for expected in ("# DRAFT for a Power BI item. Not signed", "model level internal",
                         "# Catalog: not connected (C8)", "# BEST GUESS"):
            self.assertIn(expected, text)

    def test_options_pick_items(self):
        self.draft(table="customers")
        self.assertEqual({k.split(":")[3] for keys in self.stand_in.asked for k in keys}, {"Customers"})
        self.draft(kinds=["measure"], redraft=True)
        self.assertEqual({k.split(":")[2] for keys in self.stand_in.asked for k in keys}, {"measure"})

    def test_including_passing_items_drafts_more(self):
        self.assertGreater(len(md.load_run(self.project, include_passing=True)[0][0].targets), 12)

    def test_limit_counts_items(self):
        self.draft(limit=3)
        self.assertEqual(sum(map(len, self.stand_in.asked)), 3)

    def test_a_second_run_skips_current_drafts(self):
        self.draft()
        self.draft()
        self.assertEqual((self.stand_in.prompts, self.code), ([], 0))
        self.assertIn("12 skipped", self.out)

    def test_redraft_keeps_the_old_draft(self):
        self.draft(table="Returns")
        before = len(self.files())
        self.assertGreater(before, 0)
        self.draft(table="Returns", redraft=True)
        self.assertEqual(len(self.files()), before)
        self.assertEqual(len(list(md.drafts_root(self.project).glob("*/replaced/*.yml"))), before)

    def test_a_hand_edited_draft_is_left_alone(self):
        self.draft()
        path = self.files()[0]
        path.write_text(path.read_text(encoding="utf-8").replace("made-up", "invented"), encoding="utf-8")
        edited = path.read_bytes()
        self.assertEqual([s for _, s, _, p in md.saved_drafts(self.model_run()) if p == path], [md.EDITED])
        self.draft()
        self.assertEqual((self.stand_in.prompts, path.read_bytes()), ([], edited))
        self.assertIn("1 draft edited by hand kept as is", self.out)

    def test_an_unreadable_draft_file_is_left_alone(self):
        self.draft()
        self.files()[0].write_text("item: [", encoding="utf-8")
        self.draft()
        self.assertEqual(self.stand_in.prompts, [])
        self.assertIn("can't be read, so left alone", self.out)

    def test_a_changed_item_makes_its_draft_stale_and_the_next_run_drafts_it(self):
        self.draft()
        key = next(k for keys in self.stand_in.asked for k in keys if k.startswith(SALES))
        name = key.removeprefix(SALES)
        table = next((self.project.root / "fixtures/powerbi_model/contoso").glob("*/definition/tables/Sales.tmdl"))
        out, done = [], False
        for line in table.read_bytes().decode().split("\n"):
            if not done and line.strip().startswith("measure ") and name in line:
                line, done = line.replace("=", "= 0 +", 1), True
            out.append(line)
        self.assertTrue(done)
        table.write_bytes("\n".join(out).encode())
        run = self.model_run()
        self.assertEqual([k for k, state, _, _ in md.saved_drafts(run) if state == md.STALE], [key])
        self.assertIn("changed since it was drafted", dm.stale_reason(run, key))
        self.draft()
        self.assertEqual(self.stand_in.asked, [[key]])

    def test_a_draft_of_an_item_that_is_gone_is_stale(self):
        self.assertEqual(md.draft_state({"item": "x", "item_fingerprint": "f"}, None), md.STALE)


class AnswerChecks(DraftingProject):
    def one(self, fields, **options):
        """Draft with the given answer fields for the first item; returns its saved draft (None: not drafted)."""
        key = self.first()
        self.draft(StandIn({key: fields}), **options)
        return self.saved(key)

    def errors(self):
        """The problem codes logged for the first item's latest draft."""
        key = self.first()
        return [e["errors"] for e in self.log if e.get("item") == key and e["event"] == "drafted"][-1]

    def released_id(self):
        """An evidence ID released for the first item's request."""
        self.draft()
        return evidence_ids(self.stand_in.prompts[0])[0]

    def test_an_invented_id_fails_only_that_item(self):
        saved = self.one({"best_guess": False, "evidence": [{"id": "dbt:made_up", "used_for": "x"}]})
        self.assertEqual((saved["check"], saved["evidence"], self.errors(), self.code), ("fail", [], ["citation"], 1))
        self.assertIn("11 drafted and passing, 1 drafted but failing", self.out)

    def test_a_failed_draft_is_tried_again(self):
        self.one({"best_guess": False, "evidence": [{"id": "dbt:made_up", "used_for": "x"}]})
        self.draft()
        self.assertEqual(self.stand_in.asked, [[self.first()]])
        self.assertEqual(self.saved(self.first())["check"], "pass")

    def test_cited_or_a_best_guess_never_neither_or_both(self):
        self.one({"best_guess": False, "evidence": []})
        self.assertEqual(self.errors(), ["basis"])
        eid = self.released_id()
        self.one({"best_guess": True, "evidence": [{"id": eid, "used_for": "x"}]}, redraft=True)
        self.assertEqual(self.errors(), ["basis"])
        self.one({"best_guess": "maybe"}, redraft=True)
        self.assertIn("basis", self.errors())

    def test_a_citation_is_copied_in_by_countersign(self):
        eid = self.released_id()
        saved = self.one({"best_guess": False, "evidence": [{"id": eid, "used_for": "x", "excerpt": "invented"}]},
                         redraft=True)
        self.assertEqual((saved["basis"], saved["check"], saved["evidence"][0]["id"]), ("cited", "pass", eid))
        self.assertNotEqual(saved["evidence"][0]["excerpt"], "invented")

    def test_a_citation_needs_used_for(self):
        eid = self.released_id()
        self.one({"best_guess": False, "evidence": [{"id": eid}]}, redraft=True)
        self.assertEqual(self.errors(), ["citation"])

    def test_a_figure_in_a_best_guess_fails(self):
        self.one({"description": GOOD + " Covers 4,200 orders."})
        self.assertEqual(self.errors(), ["figure"])

    def test_short_vague_and_long_descriptions_fail(self):
        for text, code in (("Short", "rubric"), ("TBD", "rubric"), ("A long one. " * 60, "length")):
            self.one({"description": text}, redraft=True)
            self.assertIn(code, self.errors(), text)

    def test_a_long_first_sentence_is_only_a_warning(self):
        saved = self.one({"description": "The " + "very " * 45 + "long first sentence about sales orders."})
        self.assertEqual(saved["check"], "pass")
        self.assertIn("the first sentence runs to", self.out)

    def test_conflicts_are_kept_for_the_owner(self):
        saved = self.one({"conflicts": ["The model says gross, the note says net."]})
        self.assertEqual(saved["conflicts"], ["The model says gross, the note says net."])
        self.assertIn("CONFLICT for the owner to resolve: The model says gross", self.out)

    def test_an_item_left_out_or_empty_is_not_drafted(self):
        self.assertIsNone(self.one(None))
        self.assertIn("the answer had no entry for this item", self.out)
        self.assertIsNone(self.one({"description": "  "}))
        self.assertIn("the answer had no description for this item", self.out)

    def test_two_entries_for_one_item_are_refused(self):
        key = self.first()
        self.draft(StandIn(extra=[{"item": key, "description": GOOD, "best_guess": True}]), table=key.split(":")[3])
        self.assertIsNone(self.saved(key))
        self.assertIn("more than one entry", self.out)

    def test_entries_nobody_asked_for_are_ignored(self):
        self.draft(StandIn(extra=[{"item": "pbi:other:table:X", "description": GOOD}]), table="Returns")
        self.assertIn("ignored 1 in the answer", self.out)
        self.assertNotIn("pbi:other", "".join(p.read_text(encoding="utf-8") for p in self.files()))

    def test_an_unreadable_answer_drafts_nothing(self):
        self.draft(StandIn(raw="I can't help with that."))
        self.assertEqual((self.files(), self.code), ([], 1))
        self.assertIn("the answer couldn't be read", self.out)

    def test_a_person_in_one_entry_refuses_only_that_item(self):
        path = "https://contoso-my.sharepoint.com/personal/" + "jordan_contoso_example" + "/Documents"
        self.assertIsNone(self.one({"description": f"{GOOD} See {path}"}))
        self.assertEqual(len(self.files()), 11)
        self.assertNotIn("jordan", self.project.draft_log.read_text(encoding="utf-8") + self.out)

    def test_an_email_in_an_answer_discards_the_whole_answer(self):
        key = self.first()
        self.draft(StandIn({key: {"description": GOOD + " Ask jordan.sample@contoso.example."}}),
                   table=key.split(":")[3])
        self.assertEqual(self.files(), [])
        self.assertIn("was discarded", self.out)
        self.assertEqual(self.audit[-1]["decision"], "blocked_response")

    def test_best_guesses_can_be_switched_off(self):
        rubric = self.project.rubric
        rubric.write_text(rubric.read_text(encoding="utf-8").replace("best_guess_instead: true",
                                                                     "best_guess_instead: false"), encoding="utf-8")
        self.draft()
        self.assertIn("no released evidence, and best guesses are off", self.out)
        self.assertTrue(all(md.load_saved(p)["check"] == "fail" for p in self.files()))   # the stand-in still guessed


class RateLimitAndStops(DraftingProject):
    def test_requests_are_paced(self):
        self.draft()
        self.assertEqual(self.slept, [12.0] * (len(self.stand_in.prompts) - 1))    # 5 a minute, none before the first

    def test_a_429_stops_keeps_drafts_and_the_next_run_resumes(self):
        self.draft(StandIn(limit_at=3))
        done = sum(map(len, self.stand_in.asked[:2]))
        self.assertEqual((len(self.files()), len(self.stand_in.prompts), self.code), (done, 3, 1))
        self.assertIn(f"rate limit was reached (HTTP 429). {12 - done} items left", self.out)
        self.assertEqual([e["decision"] for e in self.audit], ["sent", "sent", "rate_limited"])
        self.assertEqual(self.log[-1]["event"], "rate_limited")
        self.draft()
        self.assertEqual((sum(map(len, self.stand_in.asked)), len(self.files())), (12 - done, 12))

    def test_max_requests_per_run(self):
        self.set("model_drafting.max_requests_per_run", 2)
        self.draft()
        self.assertEqual((len(self.stand_in.prompts), self.code), (2, 1))
        self.assertIn("max_requests_per_run", self.out)

    def test_a_provider_that_cannot_be_used_stops_and_is_logged(self):
        def no_key(system, prompt, model):
            raise SystemExit("No key in the settings file\nmore")
        self.draft(no_key)
        self.assertEqual((self.code, self.files(), self.audit[-1]["decision"]), (1, [], "call_failed"))
        self.assertIn("No key in the settings file more. 12 items left", self.out)

    def test_a_provider_that_never_answers_is_tried_again_then_stops_with_its_whole_message(self):
        asked = []

        def busy(system, prompt, model):
            asked.append(prompt)
            raise ai_gateway.Unavailable('The provider is busy or down (HTTP 503): high demand {"a": 1}.')
        with contextlib.redirect_stderr(io.StringIO()) as err:
            self.draft(busy)
        self.assertEqual((self.code, self.files(), len(asked), len(set(asked))), (1, [], 4, 1))
        self.assertEqual([(e["decision"], e["attempts"]) for e in self.audit], [("call_failed", 4)])
        self.assertIn('HTTP 503): high demand {"a": 1}. Tried 4 times. Try again later. 12 items left', self.out)
        self.assertEqual([x.split("again in ")[1] for x in err.getvalue().splitlines()],
                         ["15 seconds (1 of 3).", "30 seconds (2 of 3).", "60 seconds (3 of 3)."])

    def test_a_busy_provider_that_recovers_is_one_request(self):
        good, failures = StandIn(), [1, 1]

        def busy_twice(system, prompt, model):
            if failures:
                failures.pop()
                raise ai_gateway.Unavailable("No answer.")
            return good(system, prompt, model)
        with contextlib.redirect_stderr(io.StringIO()):
            self.draft(busy_twice)
        self.assertEqual((len(self.files()), {e["decision"] for e in self.audit}), (12, {"sent"}))
        self.assertEqual([e.get("attempts") for e in self.audit], [3] + [None] * (len(self.audit) - 1))

    def test_a_rate_limit_is_never_tried_again(self):
        self.draft(StandIn(limit_at=1))
        self.assertEqual((len(self.stand_in.prompts), self.audit[0].get("attempts")), (1, None))

    def test_no_double_period(self):
        def no_key(system, prompt, model):
            raise SystemExit("No ANTHROPIC_API_KEY in .env.")
        self.draft(no_key)
        self.assertIn("No ANTHROPIC_API_KEY in .env. 12 items left", self.out)
        self.assertNotIn("..", self.out)

    def test_offline_stops_at_the_first_request(self):
        gateway = gateway_for(self.project.root, None)
        runs, _ = md.load_run(self.project)
        out = io.StringIO()
        with mock.patch.dict(os.environ, {"COUNTERSIGN_OFFLINE": "1"}), contextlib.redirect_stdout(out):
            code = dm.draft(self.project, gateway, "claude", runs, sleep=lambda s: None)
        self.assertEqual(code, 1)
        self.assertIn("Offline mode", out.getvalue())
        self.assertEqual([(e["decision"], e["model_levels"]) for e in self.audit],
                         [("blocked_offline", {"contoso-sales": "internal"})])


class NotDrafted(DraftingProject):
    level = None

    def test_a_model_above_the_ceiling_sends_nothing(self):
        self.draft()
        self.assertEqual((self.stand_in.prompts, self.audit, self.code), ([], [], 1))
        self.assertIn("the model's level confidential is above what may be sent to claude (internal)", self.out)
        self.assertEqual((self.log[0]["event"], self.log[0]["model_level"], self.log[0]["items"]),
                         ("not_drafted", "confidential", 12))

    def test_gemini_is_public_only(self):
        use_contoso(self.project, "internal")
        self.draft(provider="gemini")
        self.assertIn("above what may be sent to gemini (public)", self.out)
        self.assertEqual(self.stand_in.prompts, [])

    def test_a_restricted_model(self):
        use_contoso(self.project, "restricted")
        self.draft()
        self.assertIn("the model's level is restricted", self.out)
        self.assertEqual(self.stand_in.prompts, [])

    def test_whole_run_reasons(self):
        for key, value, why in (("model_drafting.enabled", False, "model_drafting.enabled is false"),
                                ("adapters.model_source", "none", "adapters.model_source is none")):
            before = self.project.settings.read_bytes()
            self.set(key, value)
            runs, problem = md.load_run(self.project)
            self.assertEqual(runs, [])
            self.assertIn(why, problem)
            self.project.settings.write_bytes(before)
        self.assertIn("no configured model folder", md.load_run(self.project, where="Other")[1])

    def test_no_dbt_manifest_is_not_a_quiet_best_guess(self):
        self.set("model_drafting.evidence.dbt", "by_lineage")
        runs, problem = md.load_run(self.project)
        self.assertEqual(runs, [])
        self.assertIn("needs the dbt manifest", problem)

    def test_descriptions_not_checked_are_not_drafted(self):
        self.set("model_checks.descriptions.enabled", False)
        self.assertIn("model_checks.descriptions.enabled is false", self.model_run().refused)

    def test_a_person_in_the_models_own_name_refuses_it(self):
        person = "jordan.sample" + "@contoso.example"
        source = next((self.project.root / "fixtures/powerbi_model/contoso").glob("*.SemanticModel"))
        shutil.copytree(source, self.project.root / "models" / f"{person}.SemanticModel")
        self.set("model_source.folders", [{"folder": f"models/{person}.SemanticModel", "sensitivity": "public",
                                           "lowered_because": "Made-up data only"}])
        run = self.model_run()
        self.assertEqual((run.name, run.key), (md.HIDDEN_ITEM, md.HIDDEN_ITEM))
        self.draft()
        self.assertEqual(self.stand_in.prompts, [])
        self.assertNotIn("jordan", self.out + self.project.draft_log.read_text(encoding="utf-8"))


class Logs(DraftingProject):
    def test_every_audit_line_records_the_models_level(self):
        self.draft()
        self.assertEqual(len(self.audit), len(self.stand_in.prompts))
        for e in self.audit:
            self.assertEqual((e["purpose"], e["model_levels"]), ("draft_model", {"contoso-sales": "internal"}))

    def test_a_refused_providers_line_records_the_levels(self):
        gateway = gateway_for(self.project.root, StandIn())
        with self.assertRaises(ai_gateway.ProviderRefused):
            gateway.check_provider("nobody", "draft_model", model_levels={"contoso-sales": "internal"})
        self.assertEqual(self.audit[-1]["model_levels"], {"contoso-sales": "internal"})

    def test_a_level_must_be_one_of_the_four(self):
        gateway = gateway_for(self.project.root, StandIn())
        with self.assertRaises(ValueError):
            gateway.send("claude", "s", [], "draft_model", model_levels={"m": "secret"})

    def test_other_requests_carry_no_model_level(self):
        gateway_for(self.project.root, StandIn(raw="ok")).send("claude", "s", [], "draft_metric")
        self.assertNotIn("model_levels", self.audit[-1])

    def test_a_model_that_is_not_public_leaves_no_text_in_the_draft_log(self):
        key = self.first()
        self.draft(StandIn({key: {"conflicts": ["Net or gross?"], "description": GOOD + " About 4,277 of them."}}))
        text = self.project.draft_log.read_text(encoding="utf-8")
        for words in ("made-up sales order", "Net or gross", "4,277"):
            self.assertNotIn(words, text)
        line = next(e for e in self.log if e.get("item") == key)
        self.assertEqual(line["description_sha256"], md._sha(GOOD + " About 4,277 of them."))
        self.assertEqual((line["conflicts"], line["errors"]), (1, ["figure"]))
        for e in self.log:
            self.assertEqual(e["model_level"], "internal")
            self.assertFalse({"description", "response"} & set(e))

    def test_a_public_model_keeps_its_text(self):
        use_contoso(self.project, "public")
        self.draft(provider="gemini")
        self.assertEqual({e["description"] for e in self.log if e["event"] == "drafted"}, {GOOD})
        answers = [e for e in self.log if e["event"] == "answer"]
        self.assertTrue(answers and all("What this item records" in e["response"] for e in answers))
        self.assertEqual({e["model_level"] for e in self.log}, {"public"})

    def test_a_public_answer_with_a_person_is_hashed(self):
        use_contoso(self.project, "public")
        key = self.first()
        planted = "C:\\Users\\" + "jordan.sample" + "\\notes"
        self.draft(StandIn({key: {"description": f"{GOOD} {planted}"}}), table=key.split(":")[3])
        self.assertIn("response_sha256", next(e for e in self.log if e["event"] == "answer"))
        self.assertNotIn("jordan", self.project.draft_log.read_text(encoding="utf-8"))


@unittest.skipUnless(HAS_MANIFEST, "needs the dbt manifest (dbt parse)")
class Fec(TempProject):
    """The FEC demo model with its dbt evidence, copied into a temporary project."""

    def setUp(self):
        super().setUp()
        shutil.copytree(ROOT / "powerbi" / "FEC.SemanticModel", self.project.root / "powerbi" / "FEC.SemanticModel",
                        ignore=shutil.ignore_patterns(".pbi"))
        shutil.copytree(ROOT / "reference", self.project.root / "reference")
        settings_edit.set_value(self.project.settings, "model_source.folders",
                                [{"folder": "powerbi/FEC.SemanticModel", "sensitivity": "public"}])
        runs, problem = md.load_run(self.project)
        self.assertIsNone(problem)
        self.fec = runs[0]
        self.assertIsNone(self.fec.refused)
        self.gateway = gateway_for(self.project.root, StandIn())

    def prepared(self):
        return [dm.Prepared(self.gateway, "gemini", self.fec.context, c) for c in md.chunks(self.fec.targets, 20)]

    def test_42_items_3_requests_33_with_their_own_dbt_description(self):
        ready = self.prepared()
        self.assertEqual([(p.request.table.name, len(p.request.targets)) for p in ready],
                         [("Candidates", 12), ("Committees", 13), ("Independent Expenditures", 17)])
        basis = [md.may_cite(p.request, t, p.released) for p in ready for t in p.request.targets]
        self.assertEqual((len(basis), basis.count("own")), (42, 33))

    def test_evidence_by_source(self):
        own = {}
        for p in self.prepared():
            own.update(p.request.own)
            self.assertTrue(all(len(e["text"]) <= md.EVIDENCE_CHARS for e in p.request.evidence.values()))
            self.assertLessEqual(sum(e.startswith("ref:") for e in p.request.evidence), md.MAX_PASSAGES)
        self.assertEqual(own["pbi:fec:table:Candidates"], ["dbt:dim_candidates"])
        self.assertEqual(own["pbi:fec:measure:Independent Expenditures:Independent Expenditures Opposing"],
                         ["dbt:metric.independent_expenditures_opposing"])
        self.assertEqual(own["pbi:fec:column:Independent Expenditures:image_number"], [])

    def test_drafts_cite_dbt_and_everything_sent_is_public(self):
        with contextlib.redirect_stdout(io.StringIO()):
            dm.draft(self.project, self.gateway, "gemini", [self.fec], sleep=lambda s: None, clock=lambda: 0.0)
        saved = [md.load_saved(p) for p in md.drafts_root(self.project).glob("fec/pbi-*.yml")]
        self.assertEqual((len(saved), sum(s["basis"] == "cited" for s in saved)), (42, 29))   # it cites columns only
        for e in DraftingProject.lines(self.project.root / "audit.jsonl"):
            self.assertEqual((e["model_levels"], set(e["sent_by_sensitivity"])), ({"fec": "public"}, {"public"}))

    def test_every_drafted_item_is_printed_with_its_description(self):
        texts = {t.key: {"description": f"{GOOD} Item {'abcdefghijklmnopqrstuvwxyz'[i % 26] * (1 + i // 26)}."}
                 for i, t in enumerate(self.fec.targets)}
        gateway = gateway_for(self.project.root, StandIn(texts))
        with contextlib.redirect_stdout(io.StringIO()) as out:
            dm.draft(self.project, gateway, "gemini", [self.fec], sleep=lambda s: None, clock=lambda: 0.0)
        printed = out.getvalue().splitlines()
        self.assertIn("pbi:fec:column:Candidates:candidate_name", texts)
        for key, entry in texts.items():
            at = [i for i, line in enumerate(printed) if line.startswith("[DRAFTED") and f'] "{key}"  (' in line]
            self.assertEqual(len(at), 1, key)
            self.assertEqual(printed[at[0] + 1], f"  {entry['description']}")

    def test_the_three_date_columns_are_sent_as_dates_without_a_time(self):
        marked = [i.source for p in self.prepared() for i in p.sent if "holds dates only, no time of day" in i.text
                  and i.kind == md.MODEL_METADATA]
        self.assertEqual(marked, [f"pbi:fec:column:Independent Expenditures:{c}" for c in
                                  ("expenditure_date", "dissemination_date", "filing_received_date")])

    def test_evidence_keeps_its_own_level(self):
        for node in self.fec.context.manifest["nodes"].values():
            if node["name"] == "dim_candidates" and node["resource_type"] == "model":
                node["config"]["meta"]["sensitivity"] = "internal"
                for column in node["columns"].values():
                    for meta in (column.get("meta"), (column.get("config") or {}).get("meta")):
                        (meta or {}).pop("sensitivity", None)
        ready = self.prepared()[0]
        self.assertFalse([e for e in ready.released if e.startswith("dbt:dim_candidates")])
        self.assertFalse([i for i in ready.items if i.source.startswith("dbt:dim_candidates")])
        self.assertIn(("dbt:dim_candidates.party", "internal"), ready.request.held_back)
        self.assertFalse(any(ready.request.own.values()))


class PublicEvidenceOnly(DraftingProject):
    """A public model's drafts use public evidence only (C6b, first change); any other model's follow the ceilings."""

    level = "public"
    SECRET = "Sales orders are counted once; the pricing desk voids the rest."

    def documents(self, **levels):
        folder = self.project.root / "reference"
        folder.mkdir(exist_ok=True)
        for name, level in levels.items():
            note = f"Sensitivity: {level}" if level else "Source: made up"
            (folder / f"{name}.md").write_text(f"# Orders\n\n{note}\n\n{self.SECRET} ({name})\n", encoding="utf-8")

    def dry(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            dm.dry_run(gateway_for(self.project.root, StandIn()), "claude", md.load_run(self.project)[0])
        return out.getvalue()

    def test_only_public_evidence_is_sent(self):
        self.documents(open="public", inside="internal", secret="confidential", unmarked=None)
        self.draft()
        sent = "\n".join(self.stand_in.prompts)
        self.assertIn("(open)", sent)
        for name in ("inside", "secret", "unmarked"):
            self.assertNotIn(f"({name})", sent)
            self.assertNotIn(f"{name}.md", sent)
        self.assertIn("evidence that isn't public", self.out)

    def test_the_dry_run_lists_each_source_once_with_its_level_and_no_text(self):
        self.documents(open="public", inside="internal", unmarked=None)
        out = self.dry()
        self.assertIn("Would withhold: 2 (evidence that isn't public", out)
        self.assertEqual(out.count("ref:inside.md#"), 1)
        self.assertRegex(out, r"ref:inside\.md#\d  internal")
        self.assertRegex(out, r"ref:unmarked\.md#\d  unclassified")
        self.assertNotIn("ref:open.md", out)
        self.assertNotIn("pricing desk", out)

    def test_nothing_is_listed_when_all_evidence_is_public(self):
        self.documents(open="public")
        self.assertNotIn("evidence that isn't public", self.dry())

    def test_an_internal_model_still_gets_internal_evidence(self):
        use_contoso(self.project, "internal")
        self.documents(inside="internal")
        self.draft()
        self.assertIn("(inside)", "\n".join(self.stand_in.prompts))

    def test_withheld_passages_never_crowd_out_public_ones(self):
        self.documents(**{f"a{i}": "internal" for i in range(md.MAX_PASSAGES + 2)}, z="public")
        self.draft()
        self.assertIn("(z)", "\n".join(self.stand_in.prompts))

    def test_citing_a_withheld_source_fails_the_check_and_the_log_names_no_source(self):
        self.documents(inside="internal")
        key = self.first()
        self.draft(StandIn({key: {"best_guess": False, "evidence": [{"id": "ref:inside.md#3", "used_for": "x"}]}}))
        line = next(e for e in self.log if e.get("item") == key)
        self.assertFalse(line["passed_checks"])
        self.assertIn("wasn't released", line["errors"][0])
        self.assertNotIn("ref:inside.md#3", line["evidence_released"])
        self.assertTrue(any(e.get("evidence_held_back") for e in self.log if e["event"] == "answer"))

    def test_a_source_name_with_a_person_inside_is_not_shown(self):
        planted = "jordan.sample" + "@contoso.example"
        self.documents(**{planted: "public"})
        out = self.dry()
        self.assertNotIn("jordan", out)
        self.assertIn(md.HIDDEN_EVIDENCE, out)


class CommandLine(DraftingProject):
    def cmd(self, *argv, env=None):
        out = io.StringIO()
        with mock.patch.object(dm, "Project", lambda: self.project), mock.patch("sys.argv", ["draft_model.py", *argv]), \
                mock.patch.dict(os.environ, env or {}), contextlib.redirect_stdout(out), \
                contextlib.redirect_stderr(out), self.assertRaises(SystemExit) as e:
            dm.main()
        return e.exception.code, out.getvalue()

    def test_a_dry_run_sends_saves_and_logs_nothing_and_never_reads_the_env_file(self):
        with mock.patch.object(dm, "load_env", side_effect=AssertionError("read .env")), \
                mock.patch.object(ai_gateway.Gateway, "send", side_effect=AssertionError("sent")), \
                mock.patch.object(ai_gateway.Gateway, "_log", side_effect=AssertionError("logged")):
            code, out = self.cmd("draft", "--dry-run", "--provider", "claude")
        self.assertEqual(code, 0)
        self.assertIn("Items to describe: 12", out)
        self.assertIn("Requests: 5", out)
        self.assertEqual(self.files(), [])
        self.assertFalse(self.project.draft_log.exists())

    def test_if_configured_only_goes_with_a_dry_run(self):
        self.assertEqual(self.cmd("draft", "--if-configured")[0], 2)
        self.set("model_drafting.enabled", False)
        self.assertEqual(self.cmd("draft", "--dry-run", "--if-configured")[0], 0)
        self.assertEqual(self.cmd("draft", "--dry-run")[0], 1)

    def test_a_saved_answer_is_refused_outside_ci(self):
        answer = self.project.root / "answer.txt"
        answer.write_text("x", encoding="utf-8")
        code, _ = self.cmd("draft", "--response-file", str(answer),
                           env={"CI": "", "TF_BUILD": "", "COUNTERSIGN_OFFLINE": "1"})
        self.assertIn("automated tests only", str(code))

    def test_list_shows_states(self):
        self.draft()
        code, out = self.cmd("list")
        self.assertEqual((code, out.count("[CURRENT]")), (0, 12))
        self.assertIn("None is signed", out)


class DateOnly(unittest.TestCase):
    def test_formats(self):
        for text in ("Long Date", "Short Date", "yyyy-mm-dd", "dd MMM yyyy", "m/d/yyyy", "mmmm yyyy", 'd "de" mmmm', "dddd"):
            self.assertTrue(is_date_only(text), text)
        for text in (None, "", "General Date", "Long Time", "yyyy-mm-dd hh:nn:ss", "m/d/yyyy h:mm AM/PM", "0", "mm:ss", "c", "mm"):
            self.assertFalse(is_date_only(text), text)


class FailedCalls(unittest.TestCase):
    """_http_json with the network replaced: nothing leaves the machine."""

    def call(self, error, headers=None):
        with mock.patch.object(ai_gateway.runtime, "offline", return_value=False), \
                mock.patch("urllib.request.urlopen", side_effect=error), self.assertRaises(SystemExit) as e:
            ai_gateway._http_json("https://contoso.example/v1", {}, headers or {}, timeout=7)
        return e.exception

    def http(self, code, body, headers=None):
        data = (body if isinstance(body, str) else json.dumps(body, indent=2)).encode("utf-8")
        return self.call(urllib.error.HTTPError("https://contoso.example", code, "", {}, io.BytesIO(data)), headers)

    def test_timeouts_and_503_can_be_tried_again(self):
        for error in (TimeoutError("The read operation timed out"), urllib.error.URLError(TimeoutError("timed out"))):
            found = self.call(error)
            self.assertIsInstance(found, ai_gateway.Unavailable)
            self.assertEqual(str(found), "No answer from contoso.example within 7 seconds.")
        self.assertIsInstance(self.http(503, {"error": {"message": "busy"}}), ai_gateway.Unavailable)

    def test_a_broken_connection_stops_without_a_traceback_or_another_try(self):
        for error in (ConnectionResetError("reset"), http.client.RemoteDisconnected("closed"), urllib.error.URLError("no host")):
            self.assertNotIsInstance(self.call(error), ai_gateway.Unavailable)

    def test_the_providers_message_is_shown_in_full(self):
        long = "This model is overloaded. " * 40 + "Use {another} one"
        for body in ({"error": {"code": 503, "message": long}}, [{"error": {"message": long}}], {"error": long}):
            self.assertEqual(str(self.http(503, body)), f"The provider is busy or down (HTTP 503): {long}.")
        self.assertEqual(str(self.http(400, {"error": {"message": "Bad\nrequest"}})), "Request failed (HTTP 400): Bad request")

    def test_other_answers_are_cut_and_a_key_never_shows(self):
        self.assertEqual(len(str(self.http(500, "x" * 2000))), len("Request failed (HTTP 500): ") + 500)
        self.assertIn("no reason given", str(self.http(500, "")))
        shown = str(self.http(400, {"error": {"message": "bad key planted-key"}}, {"x-goog-api-key": "planted-key"}))
        self.assertIn("(key not shown)", shown)
        self.assertNotIn("planted-key", shown)


class RateLimitMessage(unittest.TestCase):
    def test_the_metric_drafter_still_stops_with_the_same_message(self):
        message = "The model's free-tier limit was reached (HTTP 429)."
        gateway = mock.Mock()
        gateway.list_models.side_effect = ai_gateway.RateLimited(message, [])
        with mock.patch.object(draft_metric, "Gateway", return_value=gateway), self.assertRaises(SystemExit) as e:
            draft_metric.cmd_models(argparse.Namespace())
        self.assertEqual(e.exception.code, message)

    def test_http_429_is_a_rate_limit(self):
        error = urllib.error.HTTPError("https://contoso.example", 429, "", {}, io.BytesIO(b""))
        with mock.patch.object(ai_gateway.runtime, "offline", return_value=False), \
                mock.patch("urllib.request.urlopen", side_effect=error), self.assertRaises(ai_gateway.RateLimited):
            ai_gateway._http_json("https://contoso.example", {}, {})


if __name__ == "__main__":
    unittest.main()
