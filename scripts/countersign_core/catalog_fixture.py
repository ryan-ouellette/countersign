"""The fixture catalog (Connectors C8a): a made-up governance catalog on disk, answered from recorded files in
OpenMetadata's or Collibra's answer shape (catalog.fixture_shape), for adapters.governance_catalog: fixture.

    fixtures/catalog/contoso/openmetadata/   metrics.json, glossaryTerms.json, datamodels.json
    fixtures/catalog/contoso/collibra/       assets.json, attributes.json, relations.json, responsibilities.json

Each file holds the catalog's answers in order under "answers" (a list call's pages), like the Service scan's
fixture tenant (fixtures/powerbi_service/contoso/tenant/). Both shapes describe the same made-up catalog, so both
parsers give the same read. No network, no AI, nothing written.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Iterable

from .catalog import (FIXTURE_CAPABILITIES, MISSING, PARSERS, CatalogConfig, CatalogError, CatalogRead, Capabilities,
                      catalog_key_for)
from .project import Project

FIXTURE_DIR = Path("fixtures") / "catalog" / "contoso"
FIXTURE_ADDRESS = "catalog.contoso.example"        # what the fixture's catalog_key is made from without catalog.id
FILES = {
    "openmetadata": {"metrics": "metrics.json", "terms": "glossaryTerms.json", "models": "datamodels.json"},
    "collibra": {"assets": "assets.json", "attributes": "attributes.json", "relations": "relations.json",
                 "responsibilities": "responsibilities.json"},
}


def read_answers(path: Path) -> list:
    data = json.loads(path.read_text(encoding="utf-8"))
    answers = data.get("answers") if isinstance(data, dict) else None
    if not isinstance(answers, list) or not answers:
        raise CatalogError(f"{path.name} must hold a non-empty list of answers")
    return answers


class FixtureCatalog:
    """The CatalogSource for the made-up catalog."""

    name = "fixture"
    stand_in = True

    def __init__(self, folder: Path, config: CatalogConfig):
        if config.fixture_shape not in FILES:
            raise CatalogError(f"catalog.fixture_shape: no fixture for {config.fixture_shape}")
        self.folder = folder / config.fixture_shape
        self.config = config

    def capabilities(self) -> Capabilities:
        return FIXTURE_CAPABILITIES

    def catalog_key(self) -> str:
        return catalog_key_for(self.config.catalog_id, self.name, FIXTURE_ADDRESS)

    def read(self, skip: Iterable[str] = ()) -> CatalogRead:
        """Every answer the shape has, except the files named in `skip` (tests use it to make a part missing)."""
        answers: dict[str, list | None] = {}
        for part, file in FILES[self.config.fixture_shape].items():
            path = self.folder / file
            answers[part] = None if part in set(skip) or not path.is_file() else read_answers(path)
        parser = PARSERS[self.config.fixture_shape]
        return parser(answers, self.config, self.catalog_key(), self.capabilities(), self.name)


def source_for(project: Project, config: CatalogConfig) -> FixtureCatalog | None:
    """The catalog adapters.governance_catalog names, or None for "none"."""
    if config.adapter == "none":
        return None
    if config.adapter == "fixture":
        return FixtureCatalog(project.root / FIXTURE_DIR, config)
    if config.adapter == "openmetadata":
        raise CatalogError("adapters.governance_catalog: openmetadata is read by scan_catalog.py --read --live "
                           "(scripts/openmetadata_api.py), never from the fixture")
    raise CatalogError(f"adapters.governance_catalog: {config.adapter} isn't built yet")


def collibra_settings(root: Path) -> dict:
    """The catalog settings an organization on Collibra would set for the fixture's made-up field names
    (fixtures/catalog/contoso/collibra_settings.json), to lay over the demo's catalog block."""
    data = json.loads((root / FIXTURE_DIR / "collibra_settings.json").read_text(encoding="utf-8"))
    return data["settings"]


def part_missing(read: CatalogRead, part: str) -> bool:
    return read.parts.get(part, {}).get("state") == MISSING
