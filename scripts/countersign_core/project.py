"""Where Countersign's files live. Tests point a Project at a temporary copy of the repo."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

DEFAULT_ROOT = Path(__file__).resolve().parents[2]


@dataclass(frozen=True)
class Project:
    root: Path = DEFAULT_ROOT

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
    def reviews_csv(self) -> Path:
        return self.dbt_dir / "seeds" / "filing_reviews.csv"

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
    def ledger(self) -> Path:
        return self.governance_dir / "signoffs.jsonl"

    @property
    def signers(self) -> Path:
        return self.governance_dir / "signers.yml"

    def rel(self, path: Path) -> str:
        try:
            return path.resolve().relative_to(self.root.resolve()).as_posix()
        except ValueError:
            return path.as_posix()
