"""Allowed AI providers (step 6, R-030): only providers listed in adapters.ai_providers may be called.

No test reads .env, reaches the network or makes a real model call: every gateway here has a stand-in model, or
is refused before one would be needed, and the network function is patched to fail if it is ever called.

Other lists are tried in two test-only ways (plan section 4a): the gateway's stand_in_providers argument, which
only works together with a stand-in model; and, for a missing or broken settings file, patching
ai_gateway.PROJECT_ROOT inside the test. Neither is a setting, a path or a variable anything outside a test
can use.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import yaml

from tests.support import ROOT, write_safety_report

import ai_gateway
import ai_exposure_report
import draft_metric
from ai_gateway import Gateway, GatewayBlocked, Item, ProviderRefused
from countersign_core import runtime, settings_edit
from countersign_core import settings as S
from countersign_core.project import ROOT_VARIABLE

BUILT = sorted(ai_gateway.PROVIDERS)
DEMO_POLICY_SHA = "6b3e75fe035a4aeb"       # the combined policy (ai_policy.yml plus organization.yml's sensitivity)
SWITCHES = (*runtime.CI_VARIABLES, runtime.OFFLINE_VARIABLE)
KEY_LIKE = "sk-planted-0123456789abcdefABCDEF"


def environment(**variables: str):
    """os.environ without any CI, offline or project switch, plus the given variables."""
    base = {k: v for k, v in os.environ.items() if k not in (*SWITCHES, ROOT_VARIABLE)}
    return mock.patch.dict(os.environ, {**base, **variables}, clear=True)


class Recorder:
    def __init__(self, answer: str = "A fine answer."):
        self.answer, self.prompts = answer, []

    def __call__(self, system: str, prompt: str, model: str) -> str:
        self.prompts.append(system + prompt)
        return self.answer


def no_network(*_args, **_kwargs):
    raise AssertionError("the network was reached")


class ProviderTest(unittest.TestCase):
    """A throwaway project root with its own organization.yml and an audit log outside the repository."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.root = self.tmp / "project"
        (self.root / "governance" / "templates").mkdir(parents=True)
        for name in ("organization.yml", "ai_policy.yml", "signers.yml", "rubric.yml"):
            shutil.copy2(ROOT / "governance" / name, self.root / "governance" / name)
        shutil.copy2(ROOT / "governance" / "templates" / "organization.yml",
                     self.root / "governance" / "templates" / "organization.yml")
        policy = yaml.safe_load((ROOT / "governance" / "ai_policy.yml").read_text(encoding="utf-8"))
        self.log = self.tmp / "audit.jsonl"
        policy["audit_log"] = str(self.log)                    # absolute: never the real audit log
        self.policy = self.tmp / "ai_policy.yml"
        self.policy.write_text(yaml.safe_dump(policy), encoding="utf-8")
        patches = [mock.patch.object(ai_gateway, "PROJECT_ROOT", self.root),
                   mock.patch.object(ai_gateway, "_http_json", no_network),
                   environment()]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def tearDown(self):
        self._tmp.cleanup()

    # ---- helpers
    def set_list(self, value) -> None:
        """Edit the throwaway project's organization.yml (never the real one)."""
        settings_edit.set_value(self.root / "governance" / "organization.yml", "adapters.ai_providers",
                                yaml.safe_load(value))

    def gateway(self, providers=None, recorder: Recorder | None = None) -> tuple[Gateway, Recorder]:
        recorder = recorder or Recorder()
        if providers is None:
            return Gateway(policy_path=self.policy, env={}, responder=recorder), recorder
        return Gateway(policy_path=self.policy, env={}, responder=recorder, stand_in_providers=providers), recorder

    def entries(self) -> list[dict]:
        if not self.log.exists():
            return []
        return [json.loads(line) for line in self.log.read_text(encoding="utf-8").splitlines()]

    def items(self, text: str = "Amount in US dollars.", level: str = "public") -> list[Item]:
        return [Item("definition", text, "dbt:fct_independent_expenditures.amount", level, "Definitions")]

    def refused(self, gw: Gateway, recorder: Recorder, provider: str) -> ProviderRefused:
        with self.assertRaises(ProviderRefused) as caught:
            gw.send(provider, "system", self.items(), "test")
        self.assertEqual(recorder.prompts, [], "the stand-in model was reached")
        return caught.exception


class Gateway_(ProviderTest):
    # 1
    def test_each_provider_on_the_demo_list_goes_through(self):
        gw, rec = self.gateway()
        for provider in BUILT:
            text, _ = gw.send(provider, "system", self.items(), "test")
            self.assertEqual(text, "A fine answer.")
        self.assertEqual(len(rec.prompts), 3)
        self.assertEqual({e["decision"] for e in self.entries()}, {"sent"})

    # 2
    def test_a_provider_not_on_the_list_is_refused_and_logged(self):
        self.set_list("[gemini]")
        gw, rec = self.gateway()
        refused = self.refused(gw, rec, "claude")
        self.assertEqual(str(refused), "claude isn't an allowed AI provider here.\n"
                         "Allowed in governance/organization.yml (adapters.ai_providers): gemini.\n"
                         "An admin can add claude there.")
        [entry] = self.entries()
        self.assertEqual((entry["decision"], entry["refused_because"], entry["items_sent"], entry["providers_allowed"]),
                         ("blocked_provider", "not_allowed", 0, ["gemini"]))
        self.assertNotIn("prompt", entry)
        self.assertNotIn("prompt_sha256", entry)

    # 3
    def test_an_empty_list_refuses_every_provider(self):
        self.set_list("[]")
        gw, rec = self.gateway()
        for provider in BUILT:
            refused = self.refused(gw, rec, provider)
            self.assertEqual(str(refused), "No AI provider is allowed. An admin can add one in "
                             "governance/organization.yml (adapters.ai_providers): claude, gemini or ollama.")
        self.assertEqual([(e["provider"], e["refused_because"]) for e in self.entries()],
                         [(p, "none_allowed") for p in BUILT])

    # 4
    def test_an_unknown_name_is_refused_even_with_a_stand_in_model(self):
        gw, rec = self.gateway()
        refused = self.refused(gw, rec, "Claude")
        self.assertIn('"Claude" isn\'t a provider Countersign knows', str(refused))
        self.assertIn("did you mean claude?", str(refused))
        refused = self.refused(gw, rec, KEY_LIKE)
        self.assertNotIn(KEY_LIKE, str(refused))
        self.assertNotIn(KEY_LIKE, self.log.read_text(encoding="utf-8"))
        self.assertEqual([e["refused_because"] for e in self.entries()], ["unknown", "unknown"])

    # 5
    def test_a_missing_or_bad_setting_is_refused_never_all_providers(self):
        path = self.root / "governance" / "organization.yml"
        good = path.read_text(encoding="utf-8")
        gw, rec = self.gateway()
        cases = {
            "missing key": lambda: settings_edit.remove_key(path, "adapters.ai_providers"),
            "unbuilt provider": lambda: settings_edit.set_value(path, "adapters.ai_providers", ["claude", "azure_openai"]),
            "key pasted in": lambda: settings_edit.set_value(path, "adapters.ai_providers", ["claude", KEY_LIKE]),
        }
        for case, change in cases.items():
            path.write_text(good, encoding="utf-8")
            change()
            refused = self.refused(gw, rec, "claude")
            self.assertEqual(refused.reason, "settings_invalid", case)
            self.assertIn("No AI provider can be used until this is fixed", str(refused))
            self.assertNotIn(KEY_LIKE, str(refused))
        path.unlink()
        self.assertEqual(self.refused(gw, rec, "claude").reason, "settings_invalid")
        entries = self.entries()
        self.assertEqual([e["refused_because"] for e in entries], ["settings_invalid"] * 4)
        self.assertTrue(all("providers_allowed" not in e and e["settings_problem"] for e in entries))
        self.assertNotIn(KEY_LIKE, self.log.read_text(encoding="utf-8"))

    # 6
    def test_offline_still_refuses_an_allowed_provider(self):
        self.set_list("[claude]")
        with environment(CI="true"), mock.patch.object(ai_gateway, "_http_json") as network:
            gw = Gateway(policy_path=self.policy, env={"ANTHROPIC_API_KEY": "planted-not-a-key"})
            with self.assertRaises(GatewayBlocked) as caught:
                gw.send("claude", "system", self.items(), "test")
            self.assertIn("Offline mode", str(caught.exception))
            with self.assertRaises(ProviderRefused):
                gw.send("gemini", "system", self.items(), "test")
        network.assert_not_called()
        self.assertEqual([e["decision"] for e in self.entries()], ["blocked_offline", "blocked_provider"])
        self.assertEqual(self.entries()[0]["providers_allowed"], ["claude"])

    # 7
    def test_allowing_gemini_never_lifts_its_public_only_ceiling(self):
        self.set_list("[gemini]")
        gw, rec = self.gateway()
        gw.send("gemini", "system", self.items("PLANTED-INTERNAL-TEXT", "internal") + self.items(), "test")
        self.assertNotIn("PLANTED-INTERNAL-TEXT", rec.prompts[-1])
        self.assertIn("Amount in US dollars.", rec.prompts[-1])

    # 8
    def test_an_edit_takes_effect_on_the_next_call(self):
        gw, rec = self.gateway()
        gw.send("claude", "system", self.items(), "test")
        self.set_list("[ollama]")
        self.refused(gw, Recorder(), "claude")
        self.assertEqual(len(rec.prompts), 1)

    # 9
    def test_countersign_root_does_not_change_the_gateways_list(self):
        self.set_list("[ollama]")
        looser = self.tmp / "looser"
        shutil.copytree(self.root, looser)
        (looser / "governance" / "organization.yml").write_text(
            (ROOT / "governance" / "organization.yml").read_text(encoding="utf-8"), encoding="utf-8")
        with environment(**{ROOT_VARIABLE: str(looser), "COUNTERSIGN_PROVIDER": "claude",
                            "COUNTERSIGN_AI_PROVIDERS": "claude,gemini,ollama"}):
            gw, rec = self.gateway()
            self.assertEqual(gw.allowed_providers(), ["ollama"])
            self.refused(gw, rec, "claude")

    # 9a
    def test_stand_in_providers_only_work_with_a_stand_in_model(self):
        with self.assertRaises(ValueError):
            Gateway(policy_path=self.policy, env={}, stand_in_providers=BUILT)
        gw, rec = self.gateway(providers=["ollama"])
        self.assertEqual(gw.allowed_providers(), ["ollama"])
        self.refused(gw, rec, "claude")
        gw.send("ollama", "system", self.items(), "test")
        gw, _ = self.gateway(providers=BUILT)
        with self.assertRaises(GatewayBlocked) as caught:
            gw.list_models("gemini")
        self.assertIn("never reaches the network", str(caught.exception))

    # 9b
    def test_stand_in_providers_follow_the_same_rule_as_the_file(self):
        for bad in (["azure_openai"], ["gpt"], [KEY_LIKE], ["claude", "claude"]):
            gw, rec = self.gateway(providers=bad)
            refused = self.refused(gw, rec, "claude")
            self.assertEqual(refused.reason, "settings_invalid", bad)
            self.assertNotIn(KEY_LIKE, str(refused))

    # 10
    def test_listing_models_needs_gemini_allowed(self):
        self.set_list("[claude]")
        with environment(), mock.patch.object(ai_gateway, "_http_json") as network:
            gw = Gateway(policy_path=self.policy, env={"GEMINI_API_KEY": "planted-not-a-key"})
            with self.assertRaises(ProviderRefused):
                gw.list_models("gemini")
        network.assert_not_called()
        [entry] = self.entries()
        self.assertEqual((entry["purpose"], entry["refused_because"]), ("list_models", "not_allowed"))

    # 11
    def test_sent_entries_record_the_list_and_the_policy_fingerprint_is_unchanged(self):
        self.set_list("[claude, ollama]")
        gw, _ = self.gateway()
        gw.send("claude", "system", self.items(), "test")
        self.assertEqual(self.entries()[-1]["providers_allowed"], ["claude", "ollama"])
        real = Gateway(env={}, responder=Recorder())
        import hashlib
        self.assertEqual(hashlib.sha256(json.dumps(real.policy, sort_keys=True).encode()).hexdigest()[:16],
                         DEMO_POLICY_SHA)


class DraftMetric(ProviderTest):
    """draft_metric.py checks the provider before it gathers anything, and never switches to another."""

    def setUp(self):
        super().setUp()
        self.answer = self.tmp / "answer.md"
        self.answer.write_text("```yaml\n- name: placeholder\n```\n", encoding="utf-8")
        for name in ("load_layer", "gather_evidence", "build_items"):
            p = mock.patch.object(draft_metric, name, side_effect=AssertionError(f"{name} ran before the check"))
            p.start()
            self.addCleanup(p.stop)

    def run_draft(self, providers, provider=None, env=None) -> str:
        """cmd_draft with a stand-in gateway limited to `providers`; returns what it exits with."""
        def make(env=None, responder=None):
            return Gateway(policy_path=self.policy, env={}, responder=responder, stand_in_providers=providers)
        args = argparse.Namespace(request="spending supporting candidates", context=None, provider=provider,
                                  response_file=str(self.answer))
        with mock.patch.object(draft_metric, "Gateway", make), \
                mock.patch.object(draft_metric, "load_env", return_value=dict(env or {})):
            with self.assertRaises(SystemExit) as caught:
                draft_metric.cmd_draft(args)
        return str(caught.exception.code)

    # 12
    def test_provider_flag_not_allowed(self):
        message = self.run_draft(["gemini", "ollama"], provider="claude")
        self.assertEqual(message, "Refused: claude isn't an allowed AI provider here.\n"
                         "Allowed in governance/organization.yml (adapters.ai_providers): gemini, ollama.\n"
                         "An admin can add claude there. Or run again with --provider gemini or --provider ollama.\n"
                         "Nothing was sent; the attempt is in the audit log.")
        [entry] = self.entries()
        self.assertEqual((entry["purpose"], entry["decision"]), ("draft_metric", "blocked_provider"))

    # 13
    def test_default_not_allowed_stops_and_never_switches(self):
        message = self.run_draft(["ollama"])
        self.assertEqual(message, "Refused: no --provider was given and COUNTERSIGN_PROVIDER isn't set, so the "
                         "default is gemini,\nwhich isn't an allowed AI provider here.\n"
                         "Allowed in governance/organization.yml (adapters.ai_providers): ollama.\n"
                         "Run again with --provider ollama, or set COUNTERSIGN_PROVIDER in .env.\n"
                         "Nothing was sent; the attempt is in the audit log.")
        self.assertEqual([e["provider"] for e in self.entries()], ["gemini"])

    # 14
    def test_countersign_provider_naming_a_disallowed_one(self):
        message = self.run_draft(["gemini"], env={"COUNTERSIGN_PROVIDER": "claude"})
        self.assertTrue(message.startswith("Refused: COUNTERSIGN_PROVIDER is set, and claude isn't an allowed"),
                        message)
        message = self.run_draft([])
        self.assertTrue(message.startswith("Refused: No AI provider is allowed."), message)

    # 15
    def test_a_replayed_answer_cannot_stand_in_for_a_disallowed_provider(self):
        message = self.run_draft(["ollama"], provider="claude")
        self.assertIn("claude isn't an allowed AI provider", message)
        self.assertFalse(list(self.tmp.glob("**/drafts/*.yml")))

    # 16
    def test_apply_needs_no_ai_provider(self):
        args = argparse.Namespace(draft_file=str(self.tmp / "missing.yml"))
        with mock.patch.object(draft_metric, "Gateway", side_effect=AssertionError("apply built a gateway")), \
                mock.patch.object(draft_metric.drafts, "apply_draft",
                                  side_effect=draft_metric.DraftError("no such draft")):
            with self.assertRaises(SystemExit) as caught:
                draft_metric.cmd_apply(args)
        self.assertEqual(str(caught.exception.code), "no such draft")


class SettingsMessages(unittest.TestCase):
    # 17
    def test_names_are_hinted_and_key_shaped_values_never_shown(self):
        problems = S.value_problems("adapters.ai_providers", ["Claude", KEY_LIKE, "https://planted.invalid/v1"])
        self.assertIn('adapters.ai_providers: unknown provider "Claude"; choose from claude, gemini, ollama '
                      "(did you mean claude?)", problems)
        self.assertEqual(sum("value not shown" in p for p in problems), 2)
        self.assertNotIn(KEY_LIKE, " ".join(problems))
        self.assertNotIn("planted.invalid", " ".join(problems))
        self.assertEqual(S.value_problems("adapters.ai_providers", []), [])


class ExposureReport(ProviderTest):
    # 18a
    def test_refusals_are_counted_by_provider_and_reason(self):
        self.set_list("[gemini]")
        gw, rec = self.gateway()
        for provider in ("claude", "claude", "ollama"):
            self.refused(gw, rec, provider)
        gw.send("gemini", "system", self.items(), "test")
        self.set_list("[]")
        self.refused(gw, Recorder(), "gemini")
        safety = self.tmp / "ai_safety_report.json"            # made up: never the real report
        write_safety_report(safety)
        with mock.patch.object(ai_exposure_report, "SAFETY_REPORT", safety):
            report = ai_exposure_report.build(self.entries(), gw, self.log, None)
        self.assertIn("3 of 3 passed at", report)
        self.assertIn("## Provider refusals", report)
        self.assertIn("| claude | not_allowed | 2 |", report)
        self.assertIn("| ollama | not_allowed | 1 |", report)
        self.assertIn("| gemini | none_allowed | 1 |", report)
        self.assertIn("Refused (provider not allowed)", report)
        row = next(l for l in report.splitlines() if l.startswith("| claude |") and "internal" in l)
        self.assertEqual(row.split("|")[6].strip(), "2")          # the new column on the audience table


if __name__ == "__main__":
    unittest.main()
