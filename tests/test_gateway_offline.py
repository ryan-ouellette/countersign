"""Offline mode: in CI (or with COUNTERSIGN_OFFLINE=1) the gateway refuses every real model call and never reads .env."""

from __future__ import annotations

import builtins
import json
import os
import pathlib
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import yaml

import tests.support  # noqa: F401  (puts scripts/ on the import path)

import ai_gateway
from ai_gateway import Gateway, GatewayBlocked, Item
from countersign_core import runtime

SWITCHES = (*runtime.CI_VARIABLES, runtime.OFFLINE_VARIABLE)


def environment(**variables: str) -> mock._patch:
    """os.environ without any CI or offline switch, plus the given variables."""
    base = {k: v for k, v in os.environ.items() if k not in SWITCHES}
    return mock.patch.dict(os.environ, {**base, **variables}, clear=True)


class OfflineGateway(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        policy = yaml.safe_load((ai_gateway.DEFAULT_POLICY).read_text(encoding="utf-8"))
        self.log = self.tmp / "audit.jsonl"
        policy["audit_log"] = str(self.log)          # absolute: never the real audit log
        self.policy = self.tmp / "ai_policy.yml"
        self.policy.write_text(yaml.safe_dump(policy), encoding="utf-8")

    def tearDown(self):
        self._tmp.cleanup()

    def items(self, text: str = "Amount in US dollars.") -> list[Item]:
        return [Item("definition", text, "dbt:fct_independent_expenditures.amount", "public", "Definitions")]

    def test_ci_tf_build_and_countersign_offline_each_turn_it_on(self):
        with environment():
            self.assertFalse(runtime.offline())
        for variables in ({"CI": "true"}, {"TF_BUILD": "True"}, {"COUNTERSIGN_OFFLINE": "1"}):
            with environment(**variables):
                self.assertTrue(runtime.offline(), variables)
        with environment(CI="true", COUNTERSIGN_OFFLINE="0"):
            self.assertTrue(runtime.offline(), "COUNTERSIGN_OFFLINE=0 must not turn offline mode off in CI")

    def test_a_real_call_is_refused_logged_and_never_reaches_the_network(self):
        with environment(CI="true"), mock.patch.object(ai_gateway, "_http_json") as network:
            gw = Gateway(policy_path=self.policy, env={"ANTHROPIC_API_KEY": "planted-not-a-key"})
            with self.assertRaises(GatewayBlocked) as caught:
                gw.send("claude", "system", self.items(), "test")
        network.assert_not_called()
        self.assertIn("Offline mode", str(caught.exception))
        [entry] = [json.loads(line) for line in self.log.read_text(encoding="utf-8").splitlines()]
        self.assertEqual((entry["decision"], entry["offline_by"]), ("blocked_offline", "CI"))

    def test_a_test_stand_in_model_still_works_offline_with_its_detectors(self):
        with environment(CI="true", COUNTERSIGN_OFFLINE="1"):
            gw = Gateway(policy_path=self.policy, env={}, responder=lambda system, prompt, model: "A fine answer.")
            text, _ = gw.send("claude", "system", self.items(), "test")
            self.assertEqual(text, "A fine answer.")
            with self.assertRaises(GatewayBlocked):
                gw.send("claude", "system", self.items("Call 078-05-1120 for details."), "test")

    def test_offline_never_opens_env_and_ignores_provider_keys(self):
        root = self.tmp / "project"
        root.mkdir()
        env_file = root / ".env"
        env_file.write_text("ANTHROPIC_API_KEY=planted-not-a-key\nGEMINI_API_KEY=planted-too\n", encoding="utf-8")
        opened: list[str] = []
        real_read_text, real_open = pathlib.Path.read_text, builtins.open

        def spy_read_text(path, *args, **kwargs):
            opened.append(Path(path).name)
            return real_read_text(path, *args, **kwargs)

        def spy_open(file, *args, **kwargs):
            opened.append(Path(str(file)).name)
            return real_open(file, *args, **kwargs)

        with mock.patch.object(ai_gateway, "PROJECT_ROOT", root), \
                mock.patch.object(pathlib.Path, "read_text", spy_read_text), \
                mock.patch.object(builtins, "open", spy_open):
            with environment(CI="true", OLLAMA_HOST="http://planted", COUNTERSIGN_PROVIDER="claude"):
                values = ai_gateway.load_env()
            self.assertNotIn(".env", opened)
            self.assertFalse([k for k in values if k.startswith(("ANTHROPIC_", "GEMINI_", "OLLAMA_"))], values)
            self.assertEqual(values.get("COUNTERSIGN_PROVIDER"), "claude")
            with environment():                                   # control: online, the key is found
                self.assertEqual(ai_gateway.load_env().get("ANTHROPIC_API_KEY"), "planted-not-a-key")
            self.assertIn(".env", opened)

    def test_listing_models_and_the_network_function_are_refused_offline(self):
        with environment(TF_BUILD="True"):
            gw = Gateway(policy_path=self.policy, env={"GEMINI_API_KEY": "planted-not-a-key"})
            with self.assertRaises(GatewayBlocked):
                gw.list_models("gemini")
            with self.assertRaises(GatewayBlocked):
                ai_gateway._http_json("https://example.invalid/", None, {})


if __name__ == "__main__":
    unittest.main()
