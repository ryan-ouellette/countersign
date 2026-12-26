# Plan: the Connectors phase (outline)

The enterprise foundations (`docs/plans/enterprise.md`) are done. This phase connects Countersign to Power BI
and the catalog, one read-only step at a time. Writes come last and only after sign-off. Each step gets its
own detailed plan and the owner's approval before it is built.

| # | Step | What it adds | Main requirements |
|---|---|---|---|
| C1 | **Service scan** (`docs/plans/service_scan.md`) | Read a tenant's metadata through the admin scanner APIs and save the scan with a record of which parts it has. Built against a made-up fixture tenant; the real API client is built, tested with the network blocked, and ran complete against the trial tenant on 2026-12-08 (below) | R-073, R-072, R-037, R-051 (collects lineage), N-013 (full scan) |
| C1c | **Identities inside paths and expressions** | Classify people found inside any text in a scan (OneDrive paths, emails, user folders; organizations can add patterns): the whole value is restricted. Built (`docs/plans/service_scan_identities.md`); the owner checks the 2026-12-08 scan with `scan_service.py --identities` | R-037 |
| C2 | **First live scan, then changed workspaces only** | Plan: `docs/plans/service_scan_changed.md`. The first live run is done (2026-12-08, below). Built: `scan_service.py --compare-fixture` (field paths, types and counts only), a record of each answer's shape on live runs, `modifiedSince` by Microsoft's time, and changed-only runs (`--changed`) merged into the last snapshot, with removals, stale workspaces, one real scan at a time and a full scan every `full_scan_every_hours`. Proven on the trial tenant by hand on 2026-12-09 (a full scan; changed-only with 0 and with 1 changed workspace), and the fixture corrected to the real scan's shape (`docs/plans/service_scan_fixture.md`). Scheduled hourly runs come later | R-073, N-013 |
| C3 | **Service rules, first set: RLS** | Built (`docs/plans/service_rules_rls.md`): the runner (`countersign_core/service_rules.py`), access per workspace and model, stale workspaces and old access as not checked, and R-075 to R-078 on the fixture; `scan_service.py --rules`; the Status screen's Service rules section; `docs/service_rules.md` for admins. Proven on the trial tenant on 2026-12-09 (the owner's test in `docs/setup/powerbi-trial-tenant.md`, 9e; see "Real-tenant test of the RLS rules" below) | R-072, R-075 to R-078 |
| C4a | **Service rules, second set, on the saved scan** | Built (`docs/plans/service_rules_second_set.md`): data sources and environments (`countersign_core/source_key.py`, the environment map), R-079 (properties), R-080 (certified models read only production sources), R-081 (workspace admins, roles, naming, separation) and R-082 (report owner, endorsement, label, source model; visual checks reserved), all on the saved scan with no new Microsoft call. The owner's real-tenant test is section 9f of `docs/setup/powerbi-trial-tenant.md` | R-079 (properties), R-080, R-081, R-082 |
| C4b | **Service rules, second set, with new calls** | Approved plan: `docs/plans/service_tenant_calls.md` (three commits). **Commit 1 is built:** the tenant capture (`scan_service.py --tenant`, `countersign_core/tenant_capture.py`): seven read-only calls (tenant settings, connections and gateways on the Fabric host, GET only; capacities, pipelines, apps and app users on Power BI's), a second token for Fabric, paging and per-minute budgets, saved in the git-ignored `scans/tenant/`. **Commit 2 is built:** the tenant settings rules on saved captures, `service.tenant.baseline` (R-070, baseline set with `--tenant --set-baseline`) and `service.tenant.settings` (R-083, the rulebook in `service_rules.tenant_settings`); `--rules --tenant-run RUN_ID` replays a saved capture. **Commit 3 is built:** `service.connections.names` (R-079), `service.gateway.setup`, `service.capacity.state`, `service.capacity.admins`, `service.pipeline.users`, `service.pipeline.stages`, `service.app.users` (R-083) and the reserved `service.security_groups` line (`countersign_core/capture_rules.py`); reserved lines left out of the roll-up; app copies of reports ("[App] ...") not judged twice; people in a capture counted once; the Status screen's "Tenant capture" line. The owner's real-tenant tests are section 9g of `docs/setup/powerbi-trial-tenant.md` | R-079 (names), R-083, R-070 |
| C5 | **Model metadata from PBIP/TMDL** | Plan: `docs/plans/model_pbip.md` (approved 2026-12-13, three commits). The Power BI checker on PBIP/TMDL folders on disk, no network: tables, columns, measures, descriptions through the rubric; lineage from each table's own query; ID columns set to Sum (R-074: the Service scanner returned no summarize setting on the trial tenant, 0 of 69 columns, 2026-12-09). **Commit 1 is built:** `adapters.model_source` (`pbip_folder`), the file allow-list (never `.pbi/`, never a link), a TMDL reader, each table's source from its M text (native SQL through sqlglot), `scan_model.py --read` (counts only), the made-up model, the marts exported to Parquet for Desktop, and a pre-commit guard against data files. **Commit 2 is built:** the checks (`scan_model.py --checks`, `docs/model_checks.md`): descriptions through new `rubric.yml` sections (version unchanged), ID and year columns set to Sum, each table's source and its dbt model, results in `scans/model/` and on the Status screen. **Commit 3 is built:** the FEC model in `powerbi/` (written from the Parquet schemas, then opened, refreshed and saved in Desktop by the owner, 2026-12-13), configured in the demo: every table traces to its dbt mart; Desktop set `election_cycle` to Sum (failed) and left `election_year` with no setting (not checked); no person in any committed file (a safety check). C5 is done. Before C6, both year columns were set to Don't summarize in the TMDL (C6 commit 0, 2026-12-13): 17 passed, 42 failed, 0 not checked | R-047, R-051, R-074 |
| C6 | **Drafting for Power BI items** | Plan: `docs/plans/model_drafting.md` (approved 2026-12-13 with four changes). AI drafts descriptions (cited from dbt through lineage, or labelled best guesses) for tables, columns and measures through the gateway, people withheld; a person reviews and signs. **Commit 0 is built:** the FEC year columns set to Don't summarize. **Commit 1 is built:** a level per model (`model_source.folders`; FEC public, Contoso none, pinned), Countersign's suggestion from lineage and `lowered_because` below it, the content kinds `model_metadata` and `expression` (DAX, comments always and literals by default stripped), what one item may send and what never is, the Status screen's AI drafting lines; the policy fingerprint moved once, `86981843dfb0b0b4` to `6b3e75fe035a4aeb`. **Commit 2 is built:** the drafter (`scripts/draft_model.py`), one request per table, each draft cited or marked a best guess, checked and saved unsigned in `drafts/powerbi/`, with the model's level on every audit line, draft and log line; tested with a stand-in model only. **Commit 3 is built** (`docs/plans/model_signing.md`): `scripts/review_model.py` (review, check, reject) and `sign.py` for Power BI items, with statuses that include "signed, not yet in the model" (never counted as signed) and a Status screen count of signed items whose evidence changed. **Open item:** only public models can be signed until non-public signed text has a home outside git. The same holds for a draft that cites evidence that isn't public. **C6b** (bulk sign-off, R-093) is `docs/plans/bulk_signoff.md` (approved 2026-12-15) and is built: a public model's drafts use public evidence only; the ledger's rules for batch entries and the `signing.bulk` settings; and `sign.py sign --batch` | R-022 to R-029, R-037, R-093 (C6b), principles 3 and 5 |
| C7 | **Write-back to the model** | Plan: `docs/plans/model_writeback.md` (approved 2026-12-16, three commits). Signed descriptions written to PBIP/TMDL with a dry-run diff and a backup first. **Commit 1 is built:** the statuses "in model" and "changed in model", and signing a description the model already holds (`sign.py sign --from-model`, one or many). **Commit 2 is built:** the writer, `scripts/apply_model.py` (dry run, `--write` with the typed count, backups, a write log, `--undo`). **Commit 3 is built:** the owner wrote the 42 signed FEC descriptions on 2026-12-17 and checked them in Desktop: 45 of 45 signed and in the model, the checks 59 passed, 0 failed, 0 not checked; Desktop changed only the three table files. C7 is done | R-048 |
| C8 | **The catalog** | Plan: `docs/plans/catalog.md` (approved 2026-12-17; five parts: C8a offline read, C8b the owner's local OpenMetadata 2.1.2, C8c the link and the metric ending, C8d writes to the catalog, C8e the owner's real write). The open item is settled: design B, the ending is built from the signed link and never signed text (`catalog.md` section 4). **C8a commit 1 is built:** the `catalog:` settings, the catalog interface with capabilities, the OpenMetadata and Collibra parsers, and the made-up catalog in both shapes (`fixtures/catalog/contoso/`). **C8a commit 2 is built:** `scan_catalog.py --read`, saved reads in the git-ignored `scans/catalog/`, what changed since the last read (R-063), the Status screen's Catalog section. **C8a commit 3 is built, so C8a is done:** `scan_catalog.py --checks` (R-061, R-060 1/2/4 with 3 reserved, R-052, R-059, R-053, R-063 notes; `docs/catalog_checks.md`), links read from `Countersign_MetricLink` annotations, the made-up model's `Metrics` table and links, `expected_checks.json` for the catalog. **C8b** is `docs/plans/catalog_openmetadata.md` (approved 2026-12-19). **Commit 1 is built:** the read-only OpenMetadata client (`scripts/openmetadata_api.py`: `localhost` and `127.0.0.1`, port 8585, http, GET only, eight calls; never in CI or offline), the bot token `OPENMETADATA_JWT` in `.env`, `scan_catalog.py --read --live` (the owner's, by hand), the dry run, `--compare-fixture` (shapes only), the version, bot and rights checks, the record-only R-061 line (`catalog.model_shell`), the settings `catalog.openmetadata`, `catalog.status` and `catalog.model_metric_table`, and `docs/setup/openmetadata-local.md`. **Commit 2 is built, so C8b is done:** the owner's first live read (below), the fixture corrected to the real shapes, metric tags counted by source, property names that differ only in case pointed out, a missing coverage property not checked, and the setup doc rewritten. **C8c** is `docs/plans/catalog_links.md` (approved 2026-12-21, four commits). **Commit 1 is built:** signed metric links and the business or supporting choice (`sign.py sign --link`, `--batch --kind link`, `status --kind link`; `docs/metric_links.md`), `catalog.id`, `scan_catalog.py --metrics`, the check `catalog.link.signed` (R-056), and the owner's five FEC metrics in the made-up catalog. **Commit 2 is built:** the metric ending, its statuses and check (`catalog.link.ending`), and `apply_model.py` writing, replacing, taking out and undoing endings and link annotations. **Commit 3 is built:** check 3's automatic part (`catalog.coverage.definition_fit`: a linked measure's formula and format against the metric's type and unit) and catalog definitions as the first evidence for a public model's Power BI drafts. **Commit 4 is built, so C8c is done:** the owner's real run (2026-12-22): 3 links and 1 supporting choice signed, 3 endings and 4 link annotations written into the FEC model, unchanged by Desktop. **C8d** is `docs/plans/catalog_writes.md` (approved 2026-12-22, four commits, the fourth being C8e). **Commit 1 is built:** the write client (`scripts/openmetadata_write_api.py`: seven approved calls, one POST and one PATCH on metrics), the separate writer bot and its rights check. **Commit 2 is built:** signed catalog entries (`review_catalog.py`, `sign.py sign --catalog`), the writer `apply_catalog.py` with its log and undo, and the check `catalog.entry.held` (`docs/catalog_writes.md`). **Commit 3 is built:** new metrics from measures (`review_catalog.py match` and `shell`), a status the catalog gave by itself reported as a problem, AI drafts of empty fields (`draft_catalog.py`), and, on made-up answers only, who approved a signed metric and Collibra's payloads. **Commit 4 (C8e) is built, so C8 is done:** the owner's real run (2026-12-22): two metrics corrected and one made from a measure in the local OpenMetadata, 8 signatures, and the new metric's default approval cleared by a read while it was In Review | R-049, R-050, R-052, R-053, R-056 to R-061, R-063 |

## First live scan (2026-12-08)

The owner ran `scan_service.py --live` by hand against the trial tenant (two Pro workspaces with public demo
content only): run `20261208T012506Z-powerbi_admin_api-bca840`, 2026-12-08 01:25 UTC. One batch, complete in
32 seconds. Found: 2 workspaces, 2 semantic models (6 tables, 69 columns, 32 measures, 0 roles), 1 report,
0 dashboards, 0 dataflows, 2 data sources, 1 person (classified restricted). Missing parts: none. Partial parts:
none. Calls: sign-in 1, modified 1, getInfo 1, scanStatus 1, scanResult 1. Nothing was sent to AI. An earlier
attempt stopped cleanly at sign-in (`AADSTS7000215`, the secret's ID copied instead of its value): no Power BI
call, nothing saved, no secret printed. The committed demo stays on `fixture`; the real adapter is set only on
the owner's machine. Lessons are in `docs/setup/powerbi-trial-tenant.md`.

## Real-tenant test of the RLS rules (2026-12-09)

The owner ran section 9e of `docs/setup/powerbi-trial-tenant.md` by hand against the trial tenant (two Pro workspaces
with public demo content only). Every scan was a full `--live` scan, followed by `scan_service.py --rules`. Counts only:

1. As the tenant was: run `20261209T133024Z-powerbi_admin_api-2540bc` (2 semantic models, 0 roles). R-075: 2 failed
   (no RLS role, level confidential: both unlabelled). R-076 and R-077: nothing to check. R-078: 2 workspaces,
   nothing to check.
2. With two roles on table Store of the Retail Analysis model in Sales Demo (Static Test, a static filter; UPN Test,
   `USERPRINCIPALNAME()`), a security group as the only member of both, and an owning team for Sales Demo set
   locally: run `20261209T134807Z-powerbi_admin_api-bcbb35` (2 roles). R-075: 1 passed, 1 failed. R-076: 2 passed.
   R-077: 2 passed, 1 note (static filter on table Store). R-078: Sales Demo failed (1 individual with Admin access;
   1 individual with write permission on 1 semantic model).
3. With a person added directly to UPN Test: run `20261209T135445Z-powerbi_admin_api-5324e3`. R-076: 1 passed,
   1 failed (UPN Test: 1 individual member). Everything else as in run 2.

Every result matched the plan (`docs/plans/service_rules_rls.md`). In every run, "Models whose RLS flag says roles exist
but the scan listed none" was 0. What the runs showed:

- Microsoft's scanner returns roles, members (with `memberType`) and filter text on this tenant. The empty-roles issue
  from the community threads didn't appear.
- A full scan saw role and member changes within a minute or two; no 30-minute wait was needed. The 30-minute delay
  applies only to changed-only runs (`--changed`), which depend on Microsoft's list of modified workspaces.
- Adding a person to a group that is a role member is not adding them to the role: R-076 sees only a role's direct
  members, since the scan doesn't expand groups.

Afterwards the owner removed the roles and the test group, ran a full scan again, and restored `organization.yml`. The
committed demo stays on `fixture`.

## Real-tenant test of the second set of Service rules (2026-12-11 to 12)

The owner ran section 9f of `docs/setup/powerbi-trial-tenant.md` by hand against the trial tenant. Every scan was a full
`--live` scan, followed by `scan_service.py --rules`. Counts only:

1. As the tenant was (9f a): run `27ed70`. R-079: 2 failed (1 data source in no environment, 1 in personal storage).
   R-080: 2 nothing to check. Workspace admins: 2 failed. Roles: 2 nothing to check. Naming: 2 failed. Separation:
   2 passed (1 note). Report owner: 1 passed. Report endorsement: 1 nothing to check. Report label: 1 failed. Source
   model: 1 failed. Endorsed items: 0.
2. With Retail Analysis promoted (9f b1): run `4b068f`. Endorsed items: 1. Source model: 1 passed.
3. With the FEC model certified as well (9f b2): run `8d6ea1`. Endorsed items: 2. R-080: 1 failed (it reads 1 data
   source in personal storage), 1 nothing to check. Between b1 and b2 the temporary admin group was removed from
   Finance Sandbox, and workspace admins went from passed to failed there, as it should.
4. 9f b3 (a thin report in a new workspace) was skipped and moved to C4b's section 9g e.

Every result matched the plan (`docs/plans/service_rules_second_set.md`). The scanner returned `endorsementDetails` once
an item was endorsed, which settles that plan's question 10. Afterwards the owner removed the endorsements, turned the
Certification setting back, removed the test group and access, and restored `organization.yml`. The committed demo stays
on `fixture`.

## First live catalog read (2026-12-21)

The owner ran `scan_catalog.py --read --live` by hand against their own local OpenMetadata 2.1.2 (Docker, every port on
127.0.0.1; made-up and public FEC content only). Counts only: 8 calls, 5 metrics, 1 term, 2 model records, 5 coverage
pairs, 1 person and 1 team, nothing withheld; checks 12 passed, 8 failed, 6 not checked, 2 nothing to check, every one
expected. Details: "Live result, Dec 21, 2026" in `docs/plans/catalog_openmetadata.md`. The committed demo stays on
`fixture`.

## Follow-up: identities inside paths and expressions (R-037)

R-037 classifies the people the scan names as people (owners, users, role members) as restricted. The first live
scan showed that a person can also hide inside other text. A CSV uploaded in the browser is stored in the
uploader's OneDrive, whose address is built from their username, so the username turns up in the data source's
connection URL (`datasourceInstances[].connectionDetails.url`) and in the table's M expression
(`tables[].source[].expression`). For example, a file uploaded by a made-up user at `contoso.example` comes back
as `https://contoso.example/personal/jordan_contoso_example/Documents/fec_ie_2024.csv` in both places, and
neither field is classified today. Nothing leaks now, because saved scans stay in the git-ignored
`scans/service/` and nothing from a scan reaches AI, but a later step that shows connection strings (C4) or
drafts from expressions (C6) would carry the name along. The owner decided (2026-12-07) that this is the next
step, C1c, built while the trial tenant is still up so it can be tested against the real uploaded CSV. Built in
C1c (`docs/plans/service_scan_identities.md`): every text value is also checked against identity patterns; a
match restricts the whole value. Masking (a copy with the name replaced) waits for C6.

Source connectors (Snowflake, Fabric) and lineage across systems follow C8 (R-051 second phase, R-064). Lineage comes first:
**L1** is `docs/plans/lineage.md` (approved 2026-12-23, five commits). Commit 1, the activity capture, commit 2, each
table traced back to its source, commit 3, the scanned models and what uses each model, and commit 4, the view
(`docs/lineage.md`), are built. **L2**, what a warehouse says about itself, is `docs/plans/lineage_warehouse.md` (approved 2026-12-25, four
commits). Commits 1 and 2, the SQL Server and Snowflake readers on recorded answers (`docs/lineage_warehouse.md`), and commit 3, the view
and the counts of tables built outside dbt, are built. So is reading files that a warehouse's own admin exported (`docs/plans/lineage_warehouse_files.md`). Commit 4, a live
test, waits for the owner's choice.
