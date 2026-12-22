"""Where Countersign's files live. Tests point a Project at a temporary copy of the repo.

Project() uses the repository this file is in, unless the COUNTERSIGN_ROOT environment variable names
another folder: the review app's screen tests set it to point the app at a temporary copy.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

DEFAULT_ROOT = Path(__file__).resolve().parents[2]
ROOT_VARIABLE = "COUNTERSIGN_ROOT"


def _root_from_environment() -> Path:
    override = os.environ.get(ROOT_VARIABLE, "").strip()
    return Path(override).resolve() if override else DEFAULT_ROOT


@dataclass(frozen=True)
class Project:
    root: Path = field(default_factory=_root_from_environment)

    @property
    def dbt_dir(self) -> Path:
        return self.root / "fec_semantic"

    @property
    def models_dir(self) -> Path:
        return self.dbt_dir / "models"

    @property
    def macros_dir(self) -> Path:
        return self.dbt_dir / "macros"

    @property
    def seeds_dir(self) -> Path:
        return self.dbt_dir / "seeds"

    @property
    def dbt_project_yml(self) -> Path:
        return self.dbt_dir / "dbt_project.yml"

    @property
    def reviews_csv(self) -> Path:
        return self.seeds_dir / "filing_reviews.csv"

    @property
    def manifest(self) -> Path:
        return self.dbt_dir / "target" / "manifest.json"

    @property
    def run_results(self) -> Path:
        return self.dbt_dir / "target" / "run_results.json"

    @property
    def governance_dir(self) -> Path:
        return self.root / "governance"

    @property
    def rubric(self) -> Path:
        return self.governance_dir / "rubric.yml"

    @property
    def signed_dir(self) -> Path:
        return self.governance_dir / "signed"

    @property
    def signers(self) -> Path:
        return self.governance_dir / "signers.yml"

    @property
    def ai_policy(self) -> Path:
        return self.governance_dir / "ai_policy.yml"

    @property
    def settings(self) -> Path:
        return self.governance_dir / "organization.yml"

    @property
    def settings_template(self) -> Path:
        return self.governance_dir / "templates" / "organization.yml"

    @property
    def fact_yaml(self) -> Path:
        return self.models_dir / "marts" / "fct_independent_expenditures.yml"

    @property
    def profile(self) -> Path:
        return self.root / "profiles" / "main.fct_independent_expenditures.json"

    @property
    def drafts_dir(self) -> Path:
        return self.root / "drafts"

    @property
    def rejected_dir(self) -> Path:
        return self.drafts_dir / "rejected"

    @property
    def draft_log(self) -> Path:
        return self.governance_dir / "draft_log.jsonl"

    @property
    def model_writes_log(self) -> Path:
        """What was written into Power BI model files (C7): committed, hashes only."""
        return self.governance_dir / "model_writes.jsonl"

    @property
    def model_backups_dir(self) -> Path:
        """Copies of model files from before each write (C7): git-ignored."""
        return self.root / "backups" / "model"

    @property
    def catalog_writes_log(self) -> Path:
        """What was written to the catalog (C8d): committed, IDs and hashes only."""
        return self.governance_dir / "catalog_writes.jsonl"

    @property
    def catalog_backups_dir(self) -> Path:
        """The values each catalog write replaced (C8d): git-ignored."""
        return self.root / "backups" / "catalog"

    @property
    def catalog_drafts_dir(self) -> Path:
        """Catalog entries waiting for a signature (C8d): git-ignored."""
        return self.drafts_dir / "catalog"

    def rel(self, path: Path) -> str:
        try:
            return path.resolve().relative_to(self.root.resolve()).as_posix()
        except ValueError:
            return path.as_posix()
