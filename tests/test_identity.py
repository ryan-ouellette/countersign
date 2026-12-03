"""The identity interface (step 4 of docs/plans/enterprise.md; N-009, toward N-001 and N-002; R-021).

Every identity here is generated at run time under the reserved .invalid domain and written into the
temporary project's own signers.yml and git config, so no real name or address is stored in this file or
shown in its output. The signer ID stays the demo's, because the items' owner fields name it.
"""

from __future__ import annotations

import hashlib
import inspect
import json
import os
import secrets
import subprocess
import sys
import unittest
from dataclasses import dataclass
from unittest import mock

from tests.support import ROOT, SIGNER, TempProject, needs_dbt_state

from countersign_core import drafts, ledger
from countersign_core.identity import (GIT_SOURCE, SOURCES, GitIdentity, GitSigners, Identity, IdentityError, Signer,
                                       acting, allowed_roles, identity_source)
from countersign_core.ledger_store import LEDGER_FILE
from countersign_core.project import Project
from countersign_core.settings import BUILT
from countersign_core.signing import commit, plan_sign, revoke, verify
from countersign_core.status import build_status

METRIC = "metric:total_independent_expenditures"
FACT = "model:fct_independent_expenditures"
SETTINGS = "governance/organization.yml"
SIGNERS = "governance/signers.yml"
ROLES_LINE = "allowed_roles: [Business Analyst, Business Owner, Product Owner]"
# The first 55 ledger lines (all signed before step 4), pinned: step 4 must not change a byte of them.
FIRST_55_SHA256 = "c8dcc9b5548ceb55d8693d9fafe03a03011a171095f2fb3b82c67503f082ab7e"
TODAYS_SIGN_KEYS = {"item", "kind", "action", "schema", "section", "method", "fingerprint", "signer", "signer_role", "git_name",
                    "git_email", "signed_on", "signed_at", "rubric_version", "rubric_hash", "tests_passed",
                    "tests_warned", "prev"}


def make_identity(label: str) -> tuple[str, str]:
    token = secrets.token_hex(5)
    return f"Test {label} {token}", "@".join([f"{label.lower()}-{token}", f"example-{token}.invalid"])


def clean_env() -> dict[str, str]:
    return {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_") and k != "COUNTERSIGN_ROOT"}


@dataclass
class StandInSource:
    """A second identity source, as single sign-on would be one: it shows the core's rules apply to any source."""
    role: str | None = "Business Owner"
    name = "stand_in"
    label = "stand-in"
    where = "the stand-in directory"

    def current(self) -> Identity:
        return Identity(self.name, "object-1", "Stand-in Person", "")

    def people(self) -> dict[str, Signer]:
        return {SIGNER: Signer(SIGNER, "Stand-in Person", "", self.role)}

    def signer_for(self, identity: Identity) -> Signer | None:
        return self.people()[SIGNER] if identity.subject == "object-1" else None

    def confirms(self, signer_id: str, identity: Identity) -> list[str]:
        return [] if signer_id == SIGNER and identity.subject == "object-1" else ["not this person"]

    def ledger_fields(self, identity: Identity) -> dict:
        return {"stand_in_subject": identity.subject}


class IdentityBase(TempProject):
    """A temporary project that is its own git repository, with a generated signer. No tests of its own."""

    def setUp(self):
        super().setUp()
        self.name, self.email = make_identity("Signer")
        self.write_signers(self.name, self.email)
        self.git("init", "-q")
        self.set_git(self.name, self.email)

    def git(self, *args: str, env: dict | None = None) -> str:
        return subprocess.run(["git", *args], cwd=self.project.root, capture_output=True, text=True,
                              env=env or clean_env(), check=True).stdout.strip()

    def set_git(self, name: str, email: str) -> None:
        self.git("config", "--local", "user.name", name)
        self.git("config", "--local", "user.email", email)

    def write_signers(self, name: str, email: str, extra: str = "") -> None:
        self.path(SIGNERS).write_text(f"{extra}signers:\n  {SIGNER}:\n    name: {name}\n    email: {email}\n"
                                      f"    role: Business Owner\n", encoding="utf-8")

    def assertNotShown(self, texts, *values: str) -> None:
        joined = "\n".join(texts)
        for value in values:
            self.assertNotIn(value, joined)


class GitSourceAndCore(IdentityBase):
    # 1
    def test_the_git_source_gives_todays_answer_for_a_listed_person(self):
        source = identity_source(self.project)
        self.assertIsInstance(source, GitSigners)
        identity = source.current()
        self.assertEqual(identity, Identity(GIT_SOURCE, self.email.lower(), self.name, self.email))
        self.assertEqual(source.signer_for(identity), Signer(SIGNER, self.name, self.email, "Business Owner"))
        who = acting(self.project)
        self.assertEqual(who.problems, [])
        self.assertEqual(who.entry_fields(), {"signer": SIGNER, "signer_role": "Business Owner",
                                              "git_name": self.name, "git_email": self.email})

    # 2
    def test_email_matches_ignoring_case_and_name_exactly(self):
        source = GitSigners(self.project)
        self.assertEqual(source.signer_for(GitIdentity(self.name, self.email.upper())).id, SIGNER)
        self.assertIsNone(source.signer_for(GitIdentity(self.name.upper(), self.email)))
        self.assertIsNone(source.signer_for(GitIdentity("", "")))

    # 3
    def test_an_unlisted_identity_gets_no_signer_and_is_never_repeated(self):
        other_name, other_email = make_identity("Other")
        self.set_git(other_name, other_email)
        anyone = acting(self.project)
        self.assertIsNone(anyone.signer)
        self.assertIn("this machine's git identity does not match anyone listed in governance/signers.yml",
                      anyone.problems)
        named = acting(self.project, SIGNER)
        self.assertIn(f"git user.email does not match the email listed for {SIGNER}", named.problems)
        self.assertEqual(named.shown_as(), "git: does not match governance/signers.yml")
        status = build_status(self.project)
        texts = anyone.problems + named.problems + [named.shown_as(), status.who.label, *status.who.problems]
        self.assertNotShown(texts, other_name, other_email, other_email.split("@")[0], "Other")

    # 4
    def test_environment_variables_cannot_change_who_is_signing(self):
        other_name, other_email = make_identity("Injected")
        injected = {"GIT_CONFIG_COUNT": "2", "GIT_CONFIG_KEY_0": "user.name", "GIT_CONFIG_VALUE_0": other_name,
                    "GIT_CONFIG_KEY_1": "user.email", "GIT_CONFIG_VALUE_1": other_email,
                    "GIT_CONFIG_PARAMETERS": f"'user.name'='{other_name}' 'user.email'='{other_email}'",
                    "GIT_AUTHOR_NAME": other_name, "GIT_COMMITTER_EMAIL": other_email,
                    "CI": "true", "COUNTERSIGN_OFFLINE": "1"}
        # git itself would report the injected name: this is what the source has to ignore.
        self.assertEqual(self.git("config", "user.name", env={**clean_env(), **injected}), other_name)
        with mock.patch.dict(os.environ, injected):
            identity = GitSigners(self.project).current()
            who = acting(self.project)
        self.assertEqual((identity.name, identity.email), (self.name, self.email))
        self.assertEqual((who.signer.id, who.problems), (SIGNER, []))

    # 5
    def test_an_unknown_or_unbuilt_source_stops_with_the_reason(self):
        self.edit(SETTINGS, "identity: git_signers", "identity: sso")
        who = acting(self.project)
        self.assertIsNone(who.signer)
        self.assertTrue(any("adapters.identity" in p and "sso" in p for p in who.problems), who.problems)

        class Pretend:
            def get(self, key):
                return {"adapters.identity": "unknown_source"}[key]
        with self.assertRaises(IdentityError) as raised:
            identity_source(self.project, Pretend())
        self.assertIn("no identity source of that name is built", str(raised.exception))

    # 6
    def test_allowed_roles_are_read_from_organization_yml(self):
        self.assertEqual(allowed_roles(self.project), ["Business Analyst", "Business Owner", "Product Owner"])
        self.edit(SETTINGS, ROLES_LINE, "allowed_roles: [Product Owner]")
        self.assertEqual(acting(self.project).problems,
                         [f"{SIGNER}'s role Business Owner is not in signing.allowed_roles in governance/organization.yml"])

    # 7
    def test_allowed_roles_left_in_signers_yml_refuses_everything_even_when_it_agrees(self):
        self.write_signers(self.name, self.email, extra=ROLES_LINE + "\n")
        words = "allowed_roles is in governance/signers.yml, but it now lives in governance/organization.yml"
        self.assertTrue(any(words in p for p in acting(self.project).problems))
        plan = plan_sign(self.project, [METRIC], SIGNER)
        self.assertFalse(plan.ok)
        self.assertTrue(any(words in p for p in plan.problems), plan.problems)
        with self.assertRaises(ledger.LedgerError) as raised:
            revoke(self.project, METRIC, SIGNER, "why")
        self.assertIn(words, str(raised.exception))
        self.project.drafts_dir.mkdir(exist_ok=True)
        (self.project.drafts_dir / "some_draft.yml").write_text("name: some_draft\n", encoding="utf-8")
        with self.assertRaises(drafts.DraftError) as raised:
            drafts.reject_draft("some_draft", "why", self.project)
        self.assertIn(words, str(raised.exception))
        status = build_status(self.project)
        self.assertTrue(any(words in p for p in status.signing_problems))
        self.assertTrue(any(words in p for p in status.who.problems))

    # 8
    def test_role_rules_run_in_the_core_for_any_source(self):
        for role, expected in (("Product Owner", "is not in signing.allowed_roles"),
                               ("Data Steward", "is not one of Business Analyst, Business Owner, Product Owner"),
                               (None, "there is no default role")):
            with self.subTest(role=role):
                self.edit(SETTINGS, ROLES_LINE, "allowed_roles: [Business Owner]")
                who = acting(self.project, source=StandInSource(role))
                self.assertFalse(who.ok)
                self.assertTrue(any(expected in p for p in who.problems), who.problems)
                self.edit(SETTINGS, "allowed_roles: [Business Owner]", ROLES_LINE)
        who = acting(self.project, source=StandInSource())
        self.assertEqual(who.entry_fields(), {"signer": SIGNER, "signer_role": "Business Owner",
                                              "stand_in_subject": "object-1"})

    # 9
    def test_settings_can_pick_only_the_built_person_source(self):
        self.assertEqual(SOURCES, {GIT_SOURCE: GitSigners})
        self.assertEqual(BUILT["identity"], (GIT_SOURCE,))
        self.edit(SETTINGS, "identity: git_signers", "identity: stand_in")
        self.assertTrue(any('unknown' in p and "stand_in" in p for p in acting(self.project).problems))

    # 10
    def test_reject_records_who_from_the_source_and_takes_no_who_argument(self):
        params = set(inspect.signature(drafts.reject_draft).parameters)
        self.assertEqual(params, {"name", "reason", "project", "identity", "source"})
        self.project.drafts_dir.mkdir(exist_ok=True)
        for name, source in (("git_draft", None), ("stand_in_draft", StandInSource())):
            (self.project.drafts_dir / f"{name}.yml").write_text(f"name: {name}\n", encoding="utf-8")
            drafts.reject_draft(name, "counts the wrong thing", self.project, source=source)
        log = [json.loads(x) for x in self.project.draft_log.read_text(encoding="utf-8").splitlines()]
        self.assertEqual([(e["rejected_by"], e["signer_role"]) for e in log], [(SIGNER, "Business Owner")] * 2)
        self.assertEqual((log[0]["git_name"], log[0]["git_email"]), (self.name, self.email))
        self.assertEqual(log[1]["stand_in_subject"], "object-1")
        self.assertNotIn("git_name", log[1])

    # 14
    def test_business_owner_signing_follows_allowed_roles(self):
        status = build_status(self.project)
        self.assertTrue(status.business_owner_signing)
        self.assertEqual((status.identity_source_name, status.allowed_roles_from), (GIT_SOURCE, SETTINGS))
        self.edit(SETTINGS, ROLES_LINE, "allowed_roles: [Product Owner]")
        status = build_status(self.project)
        self.assertFalse(status.business_owner_signing)
        self.assertEqual([(s.signer_id, s.allowed) for s in status.signers], [(SIGNER, False)])


@needs_dbt_state
class SigningThroughTheInterface(IdentityBase):
    # 11
    def test_a_sign_entry_records_exactly_todays_identity_fields(self):
        plan = plan_sign(self.project, [METRIC], SIGNER)
        self.assertTrue(plan.ok, plan.problems + [p for c in plan.checks for p in c.problems + c.not_checked])
        self.assertEqual(plan.identity_shown, f"git: {self.name} <{self.email}>")
        [entry] = commit(plan)
        self.assertEqual(set(entry), TODAYS_SIGN_KEYS)
        self.assertEqual((entry["signer"], entry["signer_role"], entry["git_name"], entry["git_email"], entry["schema"]),
                         (SIGNER, "Business Owner", self.name, self.email, 3))
        revoked = revoke(self.project, METRIC, SIGNER, "re-check")
        self.assertEqual((revoked["signer"], revoked["signer_role"], revoked["git_name"], revoked["git_email"]),
                         (SIGNER, "Business Owner", self.name, self.email))

    # 12
    def test_each_entry_of_a_multi_item_sign_records_its_own_signer_and_role(self):
        written = commit(plan_sign(self.project, [FACT], SIGNER))
        self.assertGreater(len(written), 1)
        for entry in written:
            self.assertEqual((entry["signer"], entry["signer_role"], entry["git_name"], entry["git_email"]),
                             (SIGNER, "Business Owner", self.name, self.email))
        written[0]["signer"] = "changed"
        self.assertTrue(all(e["signer"] == SIGNER for e in written[1:]), "entries must not share one dict")
        lines = [line.entry for line in self.store.read_lines()]
        self.assertTrue(all(e["signer"] == SIGNER and e["signer_role"] == "Business Owner" for e in lines))

    # 13
    def test_status_and_verify_run_with_a_broken_settings_file_but_signing_refuses(self):
        self.edit(SETTINGS, "backup_days: 90", "backup_days: 0")

        def run(*args):
            env = {**clean_env(), "COUNTERSIGN_ROOT": str(self.project.root), "PYTHONUTF8": "1"}
            return subprocess.run([sys.executable, str(ROOT / "scripts" / "sign.py"), *args],
                                  capture_output=True, text=True, env=env)
        for args in (["status"], ["verify"]):
            result = run(*args)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        refused = run("sign", METRIC, "--signer", SIGNER, "--dry-run")
        self.assertEqual(refused.returncode, 1, refused.stdout)
        self.assertIn("governance/organization.yml has 1 problem", refused.stdout)
        self.assertIn("Nothing written.", refused.stdout)
        self.assertNotShown([refused.stdout, refused.stderr], self.email)


class RealLedger(unittest.TestCase):
    # 15
    def test_the_real_ledger_and_every_sign_off_are_unchanged(self):
        project = Project(ROOT)
        raw = (ROOT / LEDGER_FILE).read_bytes().replace(b"\r\n", b"\n").split(b"\n")
        self.assertEqual(hashlib.sha256(b"\n".join(raw[:55]) + b"\n").hexdigest(), FIRST_55_SHA256)
        result = verify(project)
        self.assertGreaterEqual(result.entry_count, 55)
        self.assertEqual((result.chain_problems, result.entry_problems), ([], []))
        self.assertGreaterEqual(len(result.by_status(ledger.SIGNED)), 46)
        self.assertEqual([len(result.by_status(s)) for s in (ledger.EDITED, ledger.REVOKED)], [0, 0])


if __name__ == "__main__":
    unittest.main()
