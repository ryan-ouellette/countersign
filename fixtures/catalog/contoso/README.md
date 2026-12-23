# Fixture catalog: Contoso (made up)

A stand-in governance catalog for `adapters.governance_catalog: fixture` (Connectors C8a, `docs/plans/catalog.md`).
Every name, ID and address here is made up (`contoso.example` is a reserved example domain), and so is every field,
asset type, relation and role name: none is copied from a real organization's catalog. It copies the Service scan's
fixture tenant (`fixtures/powerbi_service/contoso/`): each file holds a catalog's answers in order under `answers`
(a list call's pages), and `countersign_core/catalog_fixture.py` feeds them to the same parsers a real client will use.

The same catalog is written twice, once in each answer shape, so both parsers must give the same read (a test and a
safety check compare them). `catalog.fixture_shape` picks the shape; the demo reads OpenMetadata's.

| File | What it stands in for |
|---|---|
| `openmetadata/metrics.json` | `GET /api/v1/metrics`: thirteen metrics (seven of Contoso's, six about FEC data) on three pages joined by `paging.after`. Status in `entityStatus` (OpenMetadata 2.1's shared Draft, In Review, Approved stages); the metric ID, exclusions, numerator, denominator, data source, notes and covered models in custom properties (`extension`) |
| `openmetadata/glossaryTerms.json` | `GET /api/v1/glossaryTerms`: two business terms in a Sales glossary; a metric links a term through a `Glossary` tag |
| `openmetadata/datamodels.json` | `GET /api/v1/dashboard/datamodels`: the catalog's record of four Power BI models (Contoso Sales, Contoso Finance, FEC and FEC Archive), each carrying Countersign's model key in a custom property; Contoso Finance's record lists one table, `Ledger`, with its columns (OpenMetadata's `columns`, a table with `children`) |
| `openmetadata/api/responses.json` | the other answers a live read gets (C8b), for the real client's tests and `--compare-fixture`: the version, `whoami` for a bot, a person and an admin, the bot's permissions (view only, and with edit rights), the custom properties defined on metrics and data models, the headers, and the 401, 403, 404, 429 and 500 answers. The list pages come from the three files above |
| `collibra/assets.json` | `GET /rest/2.0/assets`: the same 13 metrics, 2 terms and 4 models as assets, on three pages (`offset`, `limit`, `total`) |
| `collibra/attributes.json` | `GET /rest/2.0/attributes`: Definition, Metric ID, Calculation Type and the other attributes |
| `collibra/relations.json` | `GET /rest/2.0/relations`: which metrics each model covers (role `covers`; Contoso Finance covers Gross margin and Return rate) and which term defines a metric |
| `collibra/responsibilities.json` | `GET /rest/2.0/responsibilities`: owners by role (three people and two groups) |
| `previous/openmetadata/` | the same catalog one read earlier, for "changed since the last read" (R-063): MET-0101's description was shorter, MET-0109 had an older version stamp and the same content, and Repeat customer rate wasn't there yet; the FEC metrics are the same. `scan_catalog.py --read --fixture-previous` reads it |
| `expected_checks.json` | every result of `scan_catalog.py --checks` with the demo's settings (the made-up catalog, the made-up model and the FEC model): 70 passed, 13 failed, 6 not checked, 4 nothing to check (93 rows). The pipeline and CI compare it (`--expect-fixture`); the R-063 notes aren't compared |
| `collibra_settings.json` | the catalog settings an organization on Collibra would set for these made-up field names, laid over the demo's block when the fixture answers in Collibra's shape |

The OpenMetadata shapes follow OpenMetadata 2.1's documentation as Countersign reads it, and the Collibra shapes
Collibra's REST 2.0 documentation; neither is a recording. The OpenMetadata ones were compared with the owner's local
OpenMetadata 2.1.2 on 2026-12-21 (`scan_catalog.py --compare-fixture`: field paths and types only) and corrected, as C2
did for the Service fixture. The words a comparison may print are in `fixtures/catalog/field_names.json`; anything else
shows as unlisted.

What stays different from that catalog, on purpose:

- **Keys that can't be named from this repo stay unlisted.** Where one matters to a test (inside a change description, a
  permission rule, a tag, `whoami`), the fixture has a stand-in whose name starts with `madeUp`. The top-level ones on
  metrics, terms and model records are left out, so the fixture's read still has 0 unknown fields.
- **The fixture has more variety:** domains, granularity, reviewers, notes, a denominator, model owners, three pages of
  metrics, a bot with edit rights, and the error answers (the real read had none, so those are still unconfirmed).
- **It is smaller:** 3 resources in the permissions answer, not 104, and no `Content-Length` header, which would be wrong.

What it carries, each a case a check catches (`scan_catalog.py --checks`, `docs/catalog_checks.md`):

| Metric | Case |
|---|---|
| MET-0101 Net revenue | accepted and certified; covered by Contoso Sales; linked to the term Net Revenue; its notes hold an address, so they are withheld (R-037); linked from two measures, `Net Revenue` and `Margin %` (R-060 check 4); its description changed since `previous/` (R-063) |
| MET-0109 Distinct orders | accepted; carries a Classification tag, not a glossary term (tags are counted by source); covered by no model, yet `Order Count` links it (R-060 check 2) |
| MET-0103 Average order value | in progress; covered by Contoso Sales but linked from no measure (R-060 check 1); a weak description, "Average order." (R-053); owned by a team |
| MET-0104 Gross margin | a status not in the map (Rejected in OpenMetadata, Under Legal Review in Collibra): not checked |
| (no ID) Repeat customer rate | a Candidate with no metric ID yet: its attributes have nothing to check yet; added since `previous/` |
| MET-0106 Return rate | a ratio missing its denominator (R-059) |
| MET-0107 Orders shipped late | retired |
| MET-0001 to MET-0006 | the six FEC metrics of the owner's local OpenMetadata, with the names, types and statuses in `docs/setup/openmetadata-local.md` section 8.4 (C8c). As in that catalog since the owner's real run (C8e), MET-0003's description and MET-0004's denominator hold the signed text, and MET-0006 is the metric Countersign made from a measure; a person has since set it to In Review. Their stable IDs are the real ones from that catalog (commit 4 of `docs/plans/catalog_links.md`), so a link signed there is known here. Both catalogs are called `demo` (`catalog.id`), so a signed link means the same in both. Keep them in step by hand |

Contoso Sales (`contoso-sales`) is the made-up Power BI model in `fixtures/powerbi_model/contoso/`, with its `Metrics`
table (R-061 passes) and three link annotations nobody signed (R-056 fails, and R-060 check 1 with it; check 3 passes two and fails `Margin %`, a ratio linked to a sum); Contoso Finance (`contoso-finance`) has a catalog record but no model
on disk, so its coverage checks are not checked; its record lists Gross margin and Return rate but only a `Ledger`
table, so the record-only metric table line (`catalog.model_shell`) fails. Owners and reviewers are
three made-up people and two teams: a read keeps them only as hashed references, counted and never named.
