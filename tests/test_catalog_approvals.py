"""Who approved a signed metric in the catalog (Connectors C8d, commit 3; R-019): on made-up answers, as counts, never a name."""

from __future__ import annotations

import contextlib
import datetime as dt
import io
import unittest
from unittest import mock

from tests.test_catalog_entries import NET, EntryProject

import review_catalog
from countersign_core import catalog_approvals as ca, status
from countersign_core.catalog import person_ref
from countersign_core.settings import SettingsError, load_setting

SAM_ID, OTHER_ID = "9d0c0000-0000-4000-8000-0000000000a1", "9d0c0000-0000-4000-8000-0000000000a2"
SAM_REF = person_ref("user", SAM_ID)
SIGNED = dt.datetime(2026, 1, 2, tzinfo=dt.timezone.utc)
SIGNERS = {"sam-sample": SAM_REF}


def step(metric, by=SAM_ID, at="2026-01-03T00:00:00Z", **changes):
    return {"metric": metric, "finished": True, "outcome": "Approved", "at": at, "by": {"id": by, "type": "user"} if by else None} | changes


class Cases(unittest.TestCase):
    def said(self, steps, metrics=1, signers=SIGNERS):
        return ca.report({f"m{i}": ("sam-sample", SIGNED) for i in range(metrics)}, ca.parse(steps), signers)

    def test_the_demo_today_no_approval_by_a_person(self):
        self.assertEqual(self.said([], 3), ["Signed and approved by the same person: not checked",
                                            "The catalog records no approval by a person for 3 signed metrics"])

    def test_no_signers_set(self):
        self.assertEqual(self.said([step("m0")], signers={}),
                         ["Signed and approved by the same person: not checked: catalog.approvals.signers isn't set"])

    def test_nothing_signed_says_nothing(self):
        self.assertEqual(ca.report({}, {}, {}), [])

    def test_the_signer_somebody_else_and_the_workflow(self):
        self.assertEqual(self.said([step("m0")]), ["Signed and approved by the same person: 1 (separation of duties is off)"])
        self.assertEqual(self.said([step("m0", OTHER_ID)]),
                         ["Signed and approved by the same person: 0 (separation of duties is off)", "Approved by another person: 1"])
        for by in (None, {"id": SAM_ID, "type": "bot"}):
            said = self.said([step("m0", by=None) | {"by": by}])
            self.assertEqual(said, ["Signed and approved by the same person: not checked",
                                    "Approved by the catalog's workflow, no person recorded: 1 signed metric"])

    def test_zero_is_never_said_while_something_wasnt_read(self):
        said = self.said([step("m0", OTHER_ID)], 2)
        self.assertEqual(said[0], "Signed and approved by the same person: not checked for 1 of 2 signed metrics")
        said = self.said([step("m0")], 2)
        self.assertEqual(said, ["Signed and approved by the same person: 1 (separation of duties is off)",
                                "Not checked: The catalog records no approval by a person for 1 signed metric"])

    def test_what_isnt_a_finished_approval(self):
        for changes in ({"finished": False}, {"outcome": "Rejected"}, {"finished": None}):
            self.assertIn("not checked", self.said([step("m0", **changes)])[0])
        self.assertIn("Approved before the text was signed", self.said([step("m0", at="2026-01-01T00:00:00Z")])[1])
        self.assertIn("Approved before the text was signed", self.said([step("m0", at=None)])[1])

    def test_the_newest_approval_counts_and_an_unknown_signer_is_said(self):
        old, new = step("m0", at="2026-01-03T00:00:00Z"), step("m0", OTHER_ID, at="2026-01-04T00:00:00Z")
        for steps in ([old, new], [new, old]):
            self.assertEqual(self.said(steps)[1], "Approved by another person: 1")
        self.assertIn("isn't in catalog.approvals.signers", self.said([old], signers={"alex-sample": SAM_REF})[1])


class InAProject(EntryProject):
    def test_the_status_screen(self):
        self.assertFalse([x for x in status._catalog(self.project).lines if ca.TITLE in x])
        self.sign_entry("MET-0101")
        self.assertIn("isn't set", " ".join(status._catalog(self.project).lines))
        self.set("catalog.approvals.signers", {"sam-sample": SAM_REF})
        self.assertIn("The catalog records no approval by a person for 1 signed metric", status._catalog(self.project).lines)
        ledger = (self.project.root / "governance" / "signoffs.jsonl").read_bytes()
        later = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(minutes=1)).isoformat()
        self.edit_read(lambda saved: saved.update(approvals=[step(NET, at=later)]))
        lines = status._catalog(self.project).lines
        self.assertIn("Signed and approved by the same person: 1 (separation of duties is off)", lines)
        self.assertNotIn(SAM_REF, " ".join(lines))
        self.assertEqual((self.project.root / "governance" / "signoffs.jsonl").read_bytes(), ledger)

    def test_the_setting(self):
        for bad in ({"sam-sample": SAM_ID}, {"Sam Sample": SAM_REF}, {"sam-sample": SAM_REF, "alex-sample": SAM_REF}, []):
            self.set("catalog.approvals.signers", bad)
            with self.assertRaises(SettingsError) as refused:
                load_setting(self.project, "catalog.approvals.signers")
            self.assertNotIn(SAM_ID, str(refused.exception))

    def test_the_command_makes_a_hash_and_saves_nothing(self):
        def run(typed):
            out = io.StringIO()
            with mock.patch("builtins.input", return_value=typed), contextlib.redirect_stdout(out):
                return review_catalog.main(["person"], project=self.project), out.getvalue()
        before = {p: p.read_bytes() for p in self.project.root.rglob("*") if p.is_file()}
        code, out = run(SAM_ID.upper())
        self.assertEqual((code, SAM_REF in out, SAM_ID in out.lower()), (0, True, False))
        code, out = run("Jordan Sample")
        self.assertEqual((code, "Jordan" in out), (1, False))
        self.assertEqual({p: p.read_bytes() for p in self.project.root.rglob("*") if p.is_file()}, before)


if __name__ == "__main__":
    unittest.main()
