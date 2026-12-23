"""Shared test helpers: a throwaway copy of the project, so tests can edit files and write a ledger."""

from __future__ import annotations

import copy
import datetime as dt
import functools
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

from countersign_core import dbt_state, ledger, runtime  # noqa: E402
from countersign_core.dbt_state import STAND_IN_LABEL  # noqa: E402

# This program is a test run. Stand-in build results still need CI plus COUNTERSIGN_OFFLINE=1 and a temporary
# project; without this switch (sign.py, check_governance.py, the review app) no environment variable is enough.
dbt_state.allow_stand_ins_in_tests()
from countersign_core.identity import GitIdentity  # noqa: E402
from countersign_core.items import load_items  # noqa: E402
from countersign_core.ledger_store import LEDGER_FILE, JsonlLedgerStore  # noqa: E402
from countersign_core.project import Project  # noqa: E402
from countersign_core import settings, settings_edit  # noqa: E402
from countersign_core.signing import commit, plan_sign  # noqa: E402

# Parsing organization.yml takes about 0.15 seconds, and one test may read it 50 times. In a test run the same text is parsed
# once. The file is still opened on every read, so a change to it is always seen.
_parse_settings = functools.lru_cache(maxsize=64)(settings._parse)
settings._parse = lambda text: copy.deepcopy(_parse_settings(text))

# The made-up Power BI model (Connectors C5), as organization.yml names it, and where it is in this repository.
MODEL_FIXTURE_REL = "fixtures/powerbi_model/contoso/Contoso Sales.SemanticModel"
MODEL_FIXTURE = ROOT / MODEL_FIXTURE_REL

REAL_TARGET = ROOT / "fec_semantic" / "target"
HAS_MANIFEST = (REAL_TARGET / "manifest.json").exists()
HAS_REAL_BUILD = HAS_MANIFEST and (REAL_TARGET / "run_results.json").exists()
# In CI there is no data, so no dbt build: only a manifest from `dbt parse`. Temporary test projects then get
# labelled stand-in build results instead (decision N10). Never on a person's machine: see write_stand_in_results.
USES_STAND_INS = not HAS_REAL_BUILD and HAS_MANIFEST and runtime.stand_ins_allowed()
HAS_DBT_STATE = HAS_REAL_BUILD or USES_STAND_INS
needs_dbt_state = unittest.skipUnless(HAS_DBT_STATE, "needs a dbt build (fec_semantic/target)")
needs_real_build = unittest.skipUnless(HAS_REAL_BUILD, "needs real dbt build results, not CI stand-ins")


class StandInRefused(RuntimeError):
    pass


def write_stand_in_results(project: Project) -> Path:
    """Write labelled stand-in dbt build results into a temporary test project. CI only.

    The manifest is the real one from `dbt parse`; only run_results.json is a stand-in: every test passes,
    every model and seed succeeds, and the build time is the manifest's own time (so files aged by
    age_sources look older than the build). The file says what it is in its metadata (STAND_IN_LABEL), and
    countersign_core.dbt_state.load_state refuses it outside CI and in the real repository.
    """
    if not runtime.stand_ins_allowed():
        raise StandInRefused("stand-in build results can only be made in CI (CI or TF_BUILD, plus COUNTERSIGN_OFFLINE=1)")
    if project.root.resolve() == ROOT.resolve():
        raise StandInRefused("stand-in build results are never written into the repository itself")
    manifest = json.loads(project.manifest.read_text(encoding="utf-8"))
    results = [{"unique_id": uid, "status": "pass" if node["resource_type"] == "test" else "success",
                "message": "stand-in", "failures": 0 if node["resource_type"] == "test" else None}
               for uid, node in sorted(manifest["nodes"].items())
               if node["resource_type"] in ("test", "model", "seed")]
    run_results = {
        "metadata": {
            STAND_IN_LABEL: True,
            "dbt_version": manifest["metadata"].get("dbt_version"),
            "generated_at": manifest["metadata"]["generated_at"],
            "invocation_id": "countersign-stand-in",
        },
        "args": {"note": "Stand-in made by tests/support.py for CI tests. Not a real dbt build."},
        "results": results,
    }
    project.run_results.write_text(json.dumps(run_results, indent=1), encoding="utf-8")
    return project.run_results

_signers = yaml.safe_load((ROOT / "governance" / "signers.yml").read_text(encoding="utf-8"))["signers"]
SIGNER = next(iter(_signers))   # the first listed signer, the owner of the real signed models
IDENTITY = GitIdentity(_signers[SIGNER]["name"], _signers[SIGNER]["email"])

FACT_YML = "fec_semantic/models/marts/fct_independent_expenditures.yml"
INT_SQL = "fec_semantic/models/intermediate/int_ie__current_filings.sql"
MACRO_SQL = "fec_semantic/macros/parse_fec_date.sql"
REVIEWS = "fec_semantic/seeds/filing_reviews.csv"


def write_safety_report(path: Path, failing: tuple[str, ...] = ()) -> None:
    """A made-up AI safety report of three checks, so no test depends on what the last real run found."""
    results = [{"group": "leaks", "check": name, "status": "failed" if name in failing else "passed",
                "passed": name not in failing, "detail": "made up"}
               for name in ("made-up check one", "made-up check two", "made-up check three")]
    failed = sum(1 for r in results if not r["passed"])
    path.write_text(json.dumps({"checked_at": dt.datetime.now().isoformat(timespec="seconds"),
                                "passed": len(results) - failed, "failed": failed, "not_checked": 0,
                                "total": len(results), "results": results}), encoding="utf-8")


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
        for name in ("rubric.yml", "signers.yml", "ai_policy.yml", "organization.yml"):
            shutil.copy2(ROOT / "governance" / name, root / "governance" / name)
        (root / "governance" / "templates").mkdir()
        shutil.copy2(ROOT / "governance" / "templates" / "organization.yml",
                     root / "governance" / "templates" / "organization.yml")
        if (ROOT / "profiles").exists():
            shutil.copytree(ROOT / "profiles", root / "profiles")
        self.project = Project(root)
        start_from_known_adapters(self.project)
        if HAS_REAL_BUILD:
            (root / "fec_semantic" / "target").mkdir()
            for name in ("manifest.json", "run_results.json"):
                shutil.copy2(dbt / "target" / name, root / "fec_semantic" / "target" / name)
        elif USES_STAND_INS:
            (root / "fec_semantic" / "target").mkdir()
            shutil.copy2(dbt / "target" / "manifest.json", root / "fec_semantic" / "target" / "manifest.json")
            write_stand_in_results(self.project)
        self.age_sources()

    def tearDown(self):
        self._tmp.cleanup()

    # ---- helpers ----
    @property
    def ledger_path(self) -> Path:
        """The temporary project's ledger file, for tests that damage it on purpose."""
        return self.project.root / LEDGER_FILE

    @property
    def store(self) -> JsonlLedgerStore:
        return JsonlLedgerStore(self.ledger_path)

    def path(self, rel: str) -> Path:
        return self.project.root / rel

    def set_setting(self, dotted: str, value) -> None:
        """Change one setting in the copy's organization.yml by meaning (whatever its layout)."""
        settings_edit.set_value(self.project.settings, dotted, value)

    def remove_setting(self, dotted: str) -> None:
        settings_edit.remove_key(self.project.settings, dotted)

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
        manifest = json.loads(self.project.manifest.read_text(encoding="utf-8"))
        built = min(dt.datetime.fromisoformat(results["metadata"]["generated_at"].replace("Z", "+00:00")),
                    dt.datetime.fromisoformat(manifest["metadata"]["generated_at"].replace("Z", "+00:00")))
        old = (built - dt.timedelta(minutes=5)).timestamp()
        for p in (self.project.root / "fec_semantic").rglob("*"):
            if p.is_file() and "target" not in p.parts:
                os.utime(p, (old, old))

    def sign_everything(self, method: str = "sign") -> list[dict]:
        """Sign every model (with its dimensions and entities), metric and review, as in the repo.
        method="imported" writes them as the 2026 import did: schema 1 lines (no schema, section or role,
        method imported). Today's code can't append those, so they are written straight to the test file."""
        ids = [i for i, it in load_items(self.project).items() if it.kind in ("model", "metric", "review")]
        plan = plan_sign(self.project, ids, SIGNER, identity=IDENTITY)
        self.assertTrue(plan.ok, [plan.problems] + [(c.item.id, c.problems) for c in plan.checks if c.problems])
        written = commit(plan)
        if method == "sign":
            return written
        old = [{k: v for k, v in e.items() if k not in ("schema", "section", "signer_role", "prev")}
               | {"method": method} for e in written]
        raws, written = ledger.chained_lines(ledger.GENESIS, old)
        self.ledger_path.write_bytes("".join(r + "\n" for r in raws).encode("utf-8"))
        return written

    def set_test_status(self, test_name: str, status: str) -> None:
        manifest = json.loads(self.project.manifest.read_text(encoding="utf-8"))
        uids = {uid for uid, n in manifest["nodes"].items() if n["resource_type"] == "test" and n["name"] == test_name}
        self.assertTrue(uids, f"test setup: no dbt test called {test_name}")
        results = json.loads(self.project.run_results.read_text(encoding="utf-8"))
        for r in results["results"]:
            if r["unique_id"] in uids:
                r["status"] = status
        self.project.run_results.write_text(json.dumps(results), encoding="utf-8")


_STARTED: dict[str, str] = {}


def start_from_known_adapters(project: Project) -> None:
    """Every temporary copy starts on the fixture scanner, the made-up Power BI model and the made-up catalog, whatever the owner's local
    organization.yml says (it may be switched to powerbi_admin_api for a live run, list other model folders, or be laid
    out differently). Changed by meaning: layout and comments kept. Nobody signs in bulk, so a test can change
    signing.allowed_roles on its own (a bulk role must be an allowed one). The same text is worked out once per run."""
    text = settings_edit._read(project.settings)
    if text in _STARTED:
        settings_edit._write(settings_edit._guard(project.settings), _STARTED[text])
        return
    settings_edit.set_value(project.settings, "signing.bulk.enabled", False)
    settings_edit.set_value(project.settings, "signing.bulk.roles", [])
    settings_edit.set_value(project.settings, "adapters.service_scanner", "fixture")
    settings_edit.set_value(project.settings, "adapters.model_source", "pbip_folder")
    settings_edit.set_value(project.settings, "model_source.folders", [MODEL_FIXTURE_REL])
    settings_edit.set_value(project.settings, "adapters.governance_catalog", "fixture")
    settings_edit.set_value(project.settings, "catalog.id", "demo")
    settings_edit.set_value(project.settings, "catalog.fixture_shape", "openmetadata")
    _STARTED[text] = settings_edit._read(project.settings)


class ScanProject(unittest.TestCase):
    """A throwaway git repository with the governance files, the fixture tenant and the real .gitignore, for
    the Power BI Service scan (no dbt project needed)."""

    def setUp(self):
        import subprocess
        self._tmp = tempfile.TemporaryDirectory()
        root = Path(self._tmp.name)
        shutil.copytree(ROOT / "governance", root / "governance",
                        ignore=shutil.ignore_patterns("*.jsonl", "signed", "*.json", "*.md"))
        shutil.copytree(ROOT / "fixtures", root / "fixtures")
        shutil.copy2(ROOT / ".gitignore", root / ".gitignore")
        subprocess.run(["git", "init", "-q", str(root)], check=True, capture_output=True, timeout=60)
        self.project = Project(root)
        start_from_known_adapters(self.project)

    def tearDown(self):
        self._tmp.cleanup()

    @property
    def fixture_dir(self) -> Path:
        return self.project.root / "fixtures" / "powerbi_service" / "contoso"

    def set_tenant(self, **settings) -> None:
        path = self.fixture_dir / "tenant_settings.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        path.write_text(json.dumps({**data, **settings}), encoding="utf-8")

    def set_adapter(self, adapter: str) -> None:
        settings_edit.set_value(self.project.settings, "adapters.service_scanner", adapter)


def demo_copy(root: Path) -> Project:
    """The demo project's model, report, record and governance files in a temporary folder, with its own empty scans/ folder:
    nothing here can read or write the real scans/. Never .env, .pbi/ or a data file."""
    import subprocess
    for name in ("governance", "fixtures", "powerbi"):
        shutil.copytree(ROOT / name, root / name, ignore=shutil.ignore_patterns(".pbi", "*.abf", "ai_gateway_log.jsonl"))
    shutil.copy2(ROOT / ".gitignore", root / ".gitignore")
    (root / "data" / "raw").mkdir(parents=True)
    for rel in ("data/export_record.json", "data/raw/load_log.jsonl"):
        shutil.copy2(ROOT / rel, root / rel)
    if HAS_MANIFEST:
        (root / "fec_semantic" / "target").mkdir(parents=True)
        shutil.copy2(ROOT / "fec_semantic" / "target" / "manifest.json", root / "fec_semantic" / "target" / "manifest.json")
    subprocess.run(["git", "init", "-q", str(root)], check=True, capture_output=True, timeout=60)
    project = Project(root)
    for name in ("service_scanner", "governance_catalog"):        # the owner's local file may name the real ones
        settings_edit.set_value(project.settings, f"adapters.{name}", "fixture")
    return project


FEC_DESCRIBED_IN_C5 = ("Total Independent Expenditures", "Candidates Targeted", "_Rows")


def copy_fec_model(root: Path) -> Path:
    """The FEC demo model copied into a temporary project with its 42 gaps: only the three measures described in C5 keep their
    description, whatever signed texts C7 has written into the real files since."""
    folder = root / "powerbi" / "FEC.SemanticModel"
    shutil.copytree(ROOT / "powerbi" / "FEC.SemanticModel", folder, ignore=shutil.ignore_patterns(".pbi"))
    for path in folder.glob("definition/tables/*.tmdl"):
        kept, block = [], []
        for line in path.read_bytes().splitlines(keepends=True):
            if line.lstrip(b"\t").startswith(b"///"):
                block.append(line)
                continue
            if any(line.lstrip(b"\t").startswith((f"measure {n} ".encode(), f"measure '{n}' ".encode()))
                   for n in FEC_DESCRIBED_IN_C5):
                kept += block
            block = []
            kept.append(line)
        path.write_bytes(b"".join(kept))
    return folder


def make_directory_link(link: Path, target: Path) -> None:
    """A link to a folder: a directory junction on Windows (no administrator or Developer Mode needed), a symbolic
    link elsewhere (Linux CI). Raises when neither can be made, so a test can't pass without one."""
    import subprocess
    if os.name == "nt":
        done = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], capture_output=True, timeout=60)
        if done.returncode != 0 or not link.exists():
            raise OSError(f"couldn't make a directory junction: {done.stderr.decode(errors='replace').strip()}")
    else:
        os.symlink(target, link, target_is_directory=True)


class ModelCopy(unittest.TestCase):
    """A throwaway copy of the made-up Power BI model (Connectors C5), to damage or plant things in."""

    MARKER = "COUNTERSIGN-PLANTED-DATA-" + "7d41"     # must never appear in any output or result

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)
        self.folder = self.base / "models" / MODEL_FIXTURE.name
        shutil.copytree(MODEL_FIXTURE, self.folder)

    def tearDown(self):
        self._tmp.cleanup()

    def write(self, rel: str, text: str) -> Path:
        path = self.folder / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode("utf-8"))
        return path

    def plant_data_cache(self) -> None:
        """What Power BI Desktop leaves next to a model: its data cache and per-user settings, holding the marker."""
        self.write(".pbi/cache.abf", f"{self.MARKER} rows of model data")
        self.write(".pbi/localSettings.json", '{"note": "%s"}' % self.MARKER)
