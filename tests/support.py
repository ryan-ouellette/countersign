"""Shared test helpers: a throwaway copy of the project, so tests can edit files and write a ledger."""

from __future__ import annotations

import datetime as dt
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import yaml  # noqa: E402

from countersign_core.identity import GitIdentity  # noqa: E402
from countersign_core.items import load_items  # noqa: E402
from countersign_core.project import Project  # noqa: E402
from countersign_core.signing import commit, plan_sign  # noqa: E402

HAS_DBT_STATE = (ROOT / "fec_semantic" / "target" / "manifest.json").exists() and \
                (ROOT / "fec_semantic" / "target" / "run_results.json").exists()
needs_dbt_state = unittest.skipUnless(HAS_DBT_STATE, "needs a dbt build (fec_semantic/target)")

_signers = yaml.safe_load((ROOT / "governance" / "signers.yml").read_text(encoding="utf-8"))["signers"]
SIGNER = "ryan-ouellette"
IDENTITY = GitIdentity(_signers[SIGNER]["name"], _signers[SIGNER]["email"])

FACT_YML = "fec_semantic/models/marts/fct_independent_expenditures.yml"
INT_SQL = "fec_semantic/models/intermediate/int_ie__current_filings.sql"
MACRO_SQL = "fec_semantic/macros/parse_fec_date.sql"
REVIEWS = "fec_semantic/seeds/filing_reviews.csv"


class TempProject(unittest.TestCase):
    """Each test gets its own copy of the dbt project, governance files and (if present) build results."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        root = Path(self._tmp.name)
        dbt = ROOT / "fec_semantic"
        for part in ("models", "macros", "seeds", "tests"):
            shutil.copytree(dbt / part, root / "fec_semantic" / part)
        shutil.copy2(dbt / "dbt_project.yml", root / "fec_semantic" / "dbt_project.yml")
        (root / "governance").mkdir()
        for name in ("rubric.yml", "signers.yml"):
            shutil.copy2(ROOT / "governance" / name, root / "governance" / name)
        if (ROOT / "profiles").exists():
            shutil.copytree(ROOT / "profiles", root / "profiles")
        if HAS_DBT_STATE:
            (root / "fec_semantic" / "target").mkdir()
            for name in ("manifest.json", "run_results.json"):
                shutil.copy2(dbt / "target" / name, root / "fec_semantic" / "target" / name)
        self.project = Project(root)
        self.age_sources()

    def tearDown(self):
        self._tmp.cleanup()

    # ---- helpers ----
    def path(self, rel: str) -> Path:
        return self.project.root / rel

    def edit(self, rel: str, old: str, new: str, count: int = 1) -> None:
        p = self.path(rel)
        text = p.read_text(encoding="utf-8")
        self.assertIn(old, text, f"test setup: {old!r} not found in {rel}")
        p.write_text(text.replace(old, new, count), encoding="utf-8")

    def age_sources(self) -> None:
        """Make every source file older than the copied dbt build, as if dbt build ran after the edits."""
        if not HAS_DBT_STATE:
            return
        results = json.loads(self.project.run_results.read_text(encoding="utf-8"))
        built = dt.datetime.fromisoformat(results["metadata"]["generated_at"].replace("Z", "+00:00"))
        old = (built - dt.timedelta(minutes=5)).timestamp()
        for p in (self.project.root / "fec_semantic").rglob("*"):
            if p.is_file() and "target" not in p.parts:
                os.utime(p, (old, old))

    def sign_everything(self, method: str = "sign") -> list[dict]:
        """Sign every model (with its dimensions and entities), metric and review, as in the repo."""
        ids = [i for i, it in load_items(self.project).items() if it.kind in ("model", "metric", "review")]
        plan = plan_sign(self.project, ids, SIGNER, identity=IDENTITY)
        self.assertTrue(plan.ok, [plan.problems] + [(c.item.id, c.problems) for c in plan.checks if c.problems])
        plan.method = method
        return commit(plan)

    def set_test_status(self, test_name: str, status: str) -> None:
        manifest = json.loads(self.project.manifest.read_text(encoding="utf-8"))
        uids = {uid for uid, n in manifest["nodes"].items() if n["resource_type"] == "test" and n["name"] == test_name}
        self.assertTrue(uids, f"test setup: no dbt test called {test_name}")
        results = json.loads(self.project.run_results.read_text(encoding="utf-8"))
        for r in results["results"]:
            if r["unique_id"] in uids:
                r["status"] = status
        self.project.run_results.write_text(json.dumps(results), encoding="utf-8")
