"""The combined AI policy (enterprise step 8, R-091, R-033, R-004): the sensitivity settings live in organization.yml,
the gateway's mechanics in ai_policy.yml, and countersign_core/ai_policy.py joins them.

No test reads .env, reaches the network or makes a real model call: every gateway here has a stand-in model, the
network function is patched to fail, and each test works in a throwaway project (ai_gateway.PROJECT_ROOT patched
inside the test only).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import yaml

from tests.support import ROOT

import ai_gateway
import draft_metric
from ai_gateway import Gateway, GatewayBlocked, Item
from countersign_core import ai_policy, runtime
from countersign_core import settings as S
from countersign_core.policy_baseline import BASELINE, DEMO_POLICY_SHA, DEMO_SENSITIVITY, PIECES, source
from countersign_core.project import ROOT_VARIABLE, Project
from countersign_core.settings import SettingsError

SWITCHES = (*runtime.CI_VARIABLES, runtime.OFFLINE_VARIABLE)
KEY_LIKE = "sk-planted-0123456789abcdefABCDEF"
FAKE_SSN = "078-05-1120"
AUDIENCES = ("claude", "gemini", "ollama", "mcp_agent")


def fingerprint(policy: dict) -> str:
    return hashlib.sha256(json.dumps(policy, sort_keys=True).encode()).hexdigest()[:16]


def no_network(*_args, **_kwargs):
    raise AssertionError("the network was reached")


def stand_in(system: str, prompt: str, model: str) -> str:
    return "A fine answer."


class PolicyTest(unittest.TestCase):

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.root = self.tmp / "project"
        (self.root / "governance" / "templates").mkdir(parents=True)
        for name in ("organization.yml", "ai_policy.yml", "signers.yml", "rubric.yml"):
            shutil.copy2(ROOT / "governance" / name, self.root / "governance" / name)
        shutil.copy2(ROOT / "governance" / "templates" / "organization.yml",
                     self.root / "governance" / "templates" / "organization.yml")
        self.project = Project(self.root)
        mechanics = yaml.safe_load((ROOT / "governance" / "ai_policy.yml").read_text(encoding="utf-8"))
        self.log = self.tmp / "audit.jsonl"
        mechanics["audit_log"] = str(self.log)                 # absolute: never the real audit log
        self.policy = self.tmp / "ai_policy.yml"
        self.policy.write_text(yaml.safe_dump(mechanics), encoding="utf-8")
        base = {k: v for k, v in os.environ.items() if k not in (*SWITCHES, ROOT_VARIABLE)}
        for p in (mock.patch.object(ai_gateway, "PROJECT_ROOT", self.root),
                  mock.patch.object(ai_gateway, "_http_json", no_network),
                  mock.patch.dict(os.environ, base, clear=True)):
            p.start()
            self.addCleanup(p.stop)

    def tearDown(self):
        self._tmp.cleanup()

    # ---- helpers
    @property
    def org_file(self) -> Path:
        return self.root / "governance" / "organization.yml"

    def set_sensitivity(self, **values) -> None:
        """Edit the throwaway project's sensitivity block (never the real file). A value of ... removes the key."""
        data = yaml.safe_load(self.org_file.read_text(encoding="utf-8"))
        for key, value in values.items():
            if value is ...:
                data["sensitivity"].pop(key, None)
            else:
                data["sensitivity"][key] = value
        self.org_file.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")

    def gateway(self, providers=None) -> Gateway:
        return Gateway(policy_path=self.policy, env={}, responder=stand_in,
                       stand_in_providers=list(AUDIENCES[:3]) if providers is None else providers)

    def problems(self) -> list[str]:
        with self.assertRaises(SettingsError) as raised:
            ai_policy.load_policy(self.project, self.policy)
        return raised.exception.problems

    def assertRefused(self, fragment: str, **values) -> list[str]:
        self.set_sensitivity(**values)
        problems = self.problems()
        self.assertTrue(any(fragment in p for p in problems), f"{fragment!r} not in {problems}")
        with self.assertRaises(SettingsError):              # the gateway refuses to start too
            self.gateway()
        return problems

    def accepted(self, **values) -> dict:
        self.set_sensitivity(**values)
        return ai_policy.load_policy(self.project, self.policy)

    def results(self, gw: Gateway) -> dict:
        out = {}
        for audience in AUDIENCES:
            sent, withheld = gw.prepare(audience, [Item(k, "text", source(k, lvl), lvl) for k, lvl in PIECES])
            out[audience] = {"ceiling": gw._ceiling(audience), "sent": [i.source for i in sent],
                             "withheld": [w["source"] for w in withheld]}
        return out

    def entries(self) -> list[dict]:
        return [json.loads(line) for line in self.log.read_text(encoding="utf-8").splitlines()] if self.log.exists() else []

    # 1
    def test_demo_combined_policy_is_todays_policy(self):
        policy = ai_policy.load_policy(Project(ROOT))
        mechanics = yaml.safe_load((ROOT / "governance" / "ai_policy.yml").read_text(encoding="utf-8"))
        self.assertEqual(sorted(mechanics), sorted(ai_policy.MECHANICS_KEYS))
        self.assertEqual(policy, {**mechanics, **DEMO_SENSITIVITY})
        self.assertEqual(len(policy), 14)          # 13 until C6 commit 1 added expression_text
        self.assertEqual(fingerprint(policy), DEMO_POLICY_SHA)
        self.assertEqual(fingerprint(Gateway(env={}, responder=stand_in).policy), DEMO_POLICY_SHA)

    # 2
    def test_demo_sends_and_withholds_exactly_as_before(self):
        self.assertEqual(self.results(self.gateway()), BASELINE)

    # 3
    def test_lowest_ceiling_wins_changes_nothing_for_the_demo(self):
        gw = self.gateway()
        policy = gw.policy

        def before(audience: str) -> str:                   # _ceiling() as it was before step 8
            if audience in policy["audience_ceilings"]:
                return policy["audience_ceilings"][audience]
            if audience in policy["public_only_providers"]:
                return "public"
            return policy["max_sensitivity_sent"]
        for audience in AUDIENCES:
            self.assertEqual(gw._ceiling(audience), before(audience), audience)
            self.assertEqual(gw._ceiling(audience), BASELINE[audience]["ceiling"], audience)

    # 4
    def test_a_sensitivity_key_in_ai_policy_stops_and_nothing_is_picked(self):
        clean = self.policy.read_text(encoding="utf-8")
        for key, value in DEMO_SENSITIVITY.items():
            self.policy.write_text(clean + yaml.safe_dump({key: value}), encoding="utf-8")
            problems = self.problems()
            self.assertTrue(any(p.startswith(f"{key}: is set here and in governance/organization.yml "
                                             f"(sensitivity.{key})") for p in problems), problems)
            with self.assertRaises(SettingsError):
                self.gateway()

    # 5
    def test_a_missing_block_or_key_stops_and_never_falls_back(self):
        for key in DEMO_SENSITIVITY:
            shutil.copy2(ROOT / "governance" / "organization.yml", self.org_file)
            self.assertRefused(f"sensitivity.{key}: missing", **{key: ...})
        data = yaml.safe_load(self.org_file.read_text(encoding="utf-8"))
        del data["sensitivity"]
        self.org_file.write_text(yaml.safe_dump(data), encoding="utf-8")
        self.assertEqual(self.problems(), ["sensitivity: missing"])

    # 6
    def test_an_unknown_level_stops_and_a_key_shaped_value_is_never_shown(self):
        problems = self.assertRefused('unknown level "internl" (did you mean internal?)', max_sensitivity_sent="internl")
        self.assertRefused("sensitivity.user_input_as: unknown level", max_sensitivity_sent="internal",
                           user_input_as="Public")
        problems = self.assertRefused("unknown level (value not shown)", user_input_as=KEY_LIKE)
        self.assertNotIn(KEY_LIKE, " ".join(problems))
        self.assertRefused("must be one of public", user_input_as="public", unclassified_as=3)

    # 7
    def test_unclassified_can_never_be_below_confidential(self):
        problems = self.assertRefused("sensitivity.unclassified_as: is public, but content with no level always "
                                      "counts as at least confidential (R-004); use confidential or restricted",
                                      unclassified_as="public")
        self.assertEqual(len(problems), 1)
        self.assertRefused("is internal, but", unclassified_as="internal")
        self.assertEqual(self.accepted(unclassified_as="restricted")["unclassified_as"], "restricted")

    # 8
    def test_no_ceiling_may_be_restricted(self):
        message = "restricted content never goes to AI; the highest ceiling is confidential"
        self.assertRefused(f"sensitivity.max_sensitivity_sent: {message}", max_sensitivity_sent="restricted")
        self.set_sensitivity(max_sensitivity_sent="internal")
        self.assertRefused(f"sensitivity.audience_ceilings.mcp_agent: {message}",
                           audience_ceilings={"mcp_agent": "restricted"})
        policy = self.accepted(max_sensitivity_sent="confidential", audience_ceilings={"mcp_agent": "confidential"})
        self.assertEqual(policy["max_sensitivity_sent"], "confidential")

    # 9
    def test_gemini_can_never_leave_the_public_only_list(self):
        self.assertRefused("gemini is always public-only (its free tier may train on prompts) and can't be removed",
                           public_only_providers=[])
        self.assertRefused("gemini is always public-only", public_only_providers=["ollama"])
        self.set_sensitivity(public_only_providers=["gemini"])
        gw = self.gateway(providers=["gemini"])             # gemini the only allowed provider
        sent, _ = gw.prepare("gemini", [Item("description", "x", "dbt:x.internal", "internal"),
                                        Item("description", "y", "dbt:x.public", "public")])
        self.assertEqual([i.source for i in sent], ["dbt:x.public"])

    # 10
    def test_a_public_only_provider_cannot_be_given_a_higher_ceiling(self):
        self.assertRefused("sensitivity.audience_ceilings.gemini: gemini is public-only; its ceiling can only be public",
                           audience_ceilings={"mcp_agent": "internal", "gemini": "internal"})
        self.assertRefused("sensitivity.audience_ceilings.ollama: ollama is on public_only_providers",
                           public_only_providers=["gemini", "ollama"],
                           audience_ceilings={"mcp_agent": "internal", "ollama": "internal"})
        policy = self.accepted(public_only_providers=["gemini", "ollama"],
                               audience_ceilings={"mcp_agent": "internal", "ollama": "public"})
        self.assertEqual(policy["audience_ceilings"]["ollama"], "public")

    # 11
    def test_the_gateway_backstops_each_floor_even_with_a_hand_built_policy(self):
        gw = self.gateway()
        gw.policy = {**gw.policy, "public_only_providers": [], "max_sensitivity_sent": "restricted",
                     "audience_ceilings": {"gemini": "confidential", "ollama": "restricted", "mcp_agent": "nonsense"},
                     "unclassified_as": "public"}
        self.assertEqual(gw._ceiling("gemini"), "public")           # always public-only
        self.assertEqual(gw._ceiling("ollama"), "confidential")     # never above confidential
        self.assertEqual(gw._ceiling("claude"), "confidential")
        self.assertEqual(gw._ceiling("mcp_agent"), "public")        # an unknown level counts as public
        self.assertEqual(gw._level(None), "confidential")           # unclassified never below confidential
        gw.policy = {**gw.policy, "public_only_providers": ["ollama"], "audience_ceilings": {"ollama": "internal"}}
        self.assertEqual(gw._ceiling("ollama"), "public")           # the lowest ceiling that applies wins

    # 12
    def test_public_only_provider_names_must_be_built_providers(self):
        self.assertRefused('unknown provider "gemni"', public_only_providers=["gemini", "gemni"])
        self.assertRefused("azure_openai isn't built yet", public_only_providers=["gemini", "azure_openai"])
        self.assertRefused("lists gemini more than once", public_only_providers=["gemini", "gemini"])
        problems = self.assertRefused("not a provider name (value not shown", public_only_providers=["gemini", KEY_LIKE])
        self.assertNotIn(KEY_LIKE, " ".join(problems))

    # 13
    def test_an_unknown_audience_stops(self):
        self.assertRefused("sensitivity.audience_ceilings.mcp_agents: unknown audience (did you mean mcp_agent?)",
                           audience_ceilings={"mcp_agents": "internal"})
        self.assertRefused("azure_openai isn't built yet", audience_ceilings={"mcp_agent": "internal",
                                                                              "azure_openai": "internal"})
        problems = self.assertRefused("(name not shown): unknown audience", audience_ceilings={KEY_LIKE: "internal"})
        self.assertNotIn(KEY_LIKE, " ".join(problems))

    # 14
    def test_sample_values_only_ever_go_out_for_public_columns(self):
        self.assertRefused("sample values may only ever go out for public columns", sample_values_allowed_for=["internal"])
        self.assertRefused("may only ever go out for public columns", sample_values_allowed_for=["public", "internal"])
        self.assertEqual(self.accepted(sample_values_allowed_for=[])["sample_values_allowed_for"], [])
        self.set_sensitivity(sample_values_allowed_for=["public"])
        gw = self.gateway()
        pieces = [Item("sample_values", "a", "p:public", "public"), Item("sample_values", "b", "p:internal", "internal")]
        self.assertEqual(gw.prepare("claude", pieces)[0], [])                # off: not on the allow-list
        gw.policy = {**gw.policy, "allowed_kinds": [*gw.policy["allowed_kinds"], "sample_values"],
                     "sample_values_allowed_for": ["public", "internal"]}     # hand-built, past the settings rules
        self.assertEqual([i.source for i in gw.prepare("claude", pieces)[0]], ["p:public"])

    # 15
    def test_no_ceiling_switches_off_the_detectors_block_or_audit_log(self):
        self.set_sensitivity(max_sensitivity_sent="confidential", unclassified_as="confidential",
                             user_input_as="public", sample_values_allowed_for=["public"],
                             audience_ceilings={"mcp_agent": "confidential", "claude": "confidential"})
        gw = self.gateway()
        with self.assertRaises(GatewayBlocked):
            gw.send("claude", "system", [Item("description", f"Call {FAKE_SSN}.", "dbt:x.y", "confidential")], "test")
        self.assertEqual(self.entries()[-1]["decision"], "blocked_request")
        released, withheld = gw.release("mcp_agent", [Item("evidence", f"Call {FAKE_SSN}.", "ref:x#1", "public")], "test")
        self.assertEqual((released, self.entries()[-1]["decision"]), ([], "released_with_items_blocked"))
        for key in ("detectors", "on_detection", "audit_log", "allowed_kinds", "log_full_prompt"):
            shutil.copy2(ROOT / "governance" / "organization.yml", self.org_file)
            self.assertRefused(f"sensitivity.{key}: unknown key", **{key: "off"})

    # 16
    def test_ai_policy_keeps_its_closed_list_of_required_mechanics(self):
        clean = yaml.safe_load(self.policy.read_text(encoding="utf-8"))
        cases = {"detector: {}\n": "detector: unknown key (did you mean detectors?)"}
        for text, fragment in cases.items():
            self.policy.write_text(yaml.safe_dump(clean) + text, encoding="utf-8")
            self.assertTrue(any(fragment in p for p in self.problems()), self.problems())
        for change, fragment in ((("on_detection", "allow"), "on_detection: only block is supported"),
                                 (("detectors", {}), "detectors: must list at least one detector"),
                                 (("audit_log", ""), "audit_log: must be the path"),
                                 (("detectors", ...), "detectors: missing")):
            data = dict(clean)
            if change[1] is ...:
                del data[change[0]]
            else:
                data[change[0]] = change[1]
            self.policy.write_text(yaml.safe_dump(data), encoding="utf-8")
            self.assertTrue(any(fragment in p for p in self.problems()), (fragment, self.problems()))
            with self.assertRaises(SettingsError):
                self.gateway()

    # 17
    def test_starter_template_is_valid_and_typed_text_is_internal(self):
        template = self.root / "governance" / "templates" / "organization.yml"
        self.assertEqual(S.settings_problems(template, self.project), [])
        shutil.copy2(template, self.org_file)
        policy = ai_policy.load_policy(self.project, self.policy)
        self.assertEqual(policy["user_input_as"], "internal")
        self.assertEqual(policy["public_only_providers"], ["gemini"])
        self.assertEqual({k: v for k, v in policy.items() if k != "user_input_as"},
                         {k: v for k, v in Gateway(policy_path=self.policy, env={}, responder=stand_in).policy.items()
                          if k != "user_input_as"})

    # 18
    def test_drafting_and_the_mcp_server_read_typed_text_from_the_combined_policy(self):
        import mcp_server
        self.set_sensitivity(user_input_as="internal")
        gw = Gateway(policy_path=self.policy, env={}, responder=stand_in)
        self.assertEqual(gw.typed_text_level(), "internal")
        self.assertEqual(mcp_server._user_level(gw), "internal")
        # A missing key stops drafting before anything is gathered, and the MCP server releases nothing.
        self.set_sensitivity(user_input_as=...)
        args = argparse.Namespace(request="total spending", context=None, provider="claude",
                                  response_file=str(self.root / "governance" / "rubric.yml"))
        with mock.patch.object(draft_metric, "load_env", return_value={}), \
                mock.patch.object(draft_metric, "load_layer", side_effect=AssertionError("evidence gathered")):
            with self.assertRaises(SystemExit) as stopped:
                draft_metric.cmd_draft(args)
        self.assertIn("sensitivity.user_input_as: missing", str(stopped.exception.code))
        self.assertIn("Nothing was sent.", str(stopped.exception.code))
        with mock.patch("sys.stderr"):
            answer = mcp_server.list_metrics()
        self.assertEqual(answer, "Countersign's settings have a problem; the owner can see it in the server log.")


if __name__ == "__main__":
    unittest.main()
