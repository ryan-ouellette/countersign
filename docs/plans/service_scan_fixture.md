# Plan: correct the fixture against the real tenant (Connectors step C2, commit 4)

Status: **approved 2026-12-08 and built** (answers at the end). Paths and headers pinned from the owner's Dec 9
`--compare-fixture` output.
Parent plan: `docs/plans/service_scan_changed.md` (sections 4 and 5 promised this commit its own short plan).
Requirements: R-037 (people stay restricted), R-073 (read-only scan), R-074 (ID column set to Sum), N-013.

## In one paragraph

The owner's live tests passed on 2026-12-09 (UTC): a full scan, a changed-only run with nothing changed, and one with
1 changed workspace after a report rename. This commit makes the Contoso fixture look like what the trial tenant really
returned, with made-up values: it adds the fields the real scanner sends that the fixture lacks, keeps the fixture-only
fields Microsoft documents (none needs to go), adds the headers the real answers carry to `responses.json`, proves every
person-ID field stays restricted through the real gateway, records that the scanner never returned `summarizeBy`, puts
the `modifiedSince` call inside the dry run's call list, and adds a plain page on how changed-only scans work. No
classification rule changes: every new person field is already restricted by key or by sitting in a `users` list. The
policy fingerprint does not move.

## 0. Where things stand

- `git status --short`: ` M docs/plans/service_scan.md` (the owner's note), plus this new plan file. I won't touch the note.
- HEAD `e221551` (commit 3). Safety checks today: **88/88**. `organization.yml` is on `fixture`.
- I have not opened `scans/service/` or `.env`, and won't.
- The Dec 9 `--compare-fixture` output (run `20261209T030309Z-powerbi_admin_api-94bb15`; the owner's copy is in the
  git-ignored `Requirements/`) pinned the paths: 60 in both, 21 real only, 45 fixture only, 3 unlisted, no type
  differences. `configuredById` on semantic models only; `createdById`/`modifiedById` on reports; `graphId` and
  `userType` on report and dataset users; `userType` on workspace users; `datamarts` on every workspace; `expression` on
  6 of 69 real columns. Statuses as `responses.json` assumed (getInfo 202, the rest 200).
- Microsoft's Get Scan Result page, read again today (definitions, updated 2026-05-18), settles what is documented
  (section 1).

## 1. The fixture additions (made-up values only)

All IDs stay in the fixture's made-up GUID range (`00000000-0000-4000-8000-...`). A person keeps the same made-up
`graphId` everywhere (Analyst One `...0901`, Contractor One `...0902`, Manager One `...0903`, Finance Lead `...0904`,
Developer One `...0905`, Former One `...0906`), so an ID and an address in one item point to the same person.

| Field | Where it goes (to confirm against the paste) | Made-up value | Documented by Microsoft? |
|---|---|---|---|
| `configuredById` | every dataset, beside `configuredBy` | the configurer's `graphId` | **No**: Get Scan Result lists it on datamarts only. Real-only, so it goes in with a note in `field_names.json` (`seen_on_trial_tenant`) |
| `createdById`, `modifiedById` | every report, beside `createdBy`/`modifiedBy` | that person's `graphId` | Yes, `WorkspaceInfoReport` |
| `graphId` | report users, and the new dataset users (workspace users already have it) | that person's `graphId` | Yes, every `*User` definition |
| `identifier` | already on every user; added to the new dataset users | the address (or the group's GUID) | Yes |
| `userType` | every workspace, report and dataset user | `Member`; **Contractor One `Guest`** (question 2) | Yes, every `*User` definition |
| dataset `users` | every dataset with tables: the configurer as `ReadWriteReshareExplore`, the workspace's reader group as `Read` | existing people and groups only | Yes, `DatasetUser` / `datasetUserAccessRight` |
| `datamarts` | `[]` on every workspace | empty list | Yes, `WorkspaceInfo` |
| calculated column `expression` | one new column in Finance Model's Revenue table: `Amount Band`, `IF(Revenue[Amount] >= 1000, "Large", "Small")`, `String` | made-up DAX | **No**: `Column` lists no `expression`. Real-only, noted like `configuredById` |
| `isEffectiveIdentityRequired`, `isEffectiveIdentityRolesRequired` | every dataset with tables | `false`; **`true`/`true` on every model with RLS roles** (Finance, Sales and Budget) | On the datasets pages, not Get Scan Result (already in `field_names.json`'s `documented_elsewhere`) |

**Fixture-only fields to drop: none.** Every key in the fixture is in a Get Scan Result definition (checked key by key
today): `roles`, `dashboards`/`tiles`/`isReadOnly`, `dataflows`/`modelUrl`/`objectId`, `sensitivityLabel`,
`endorsementDetails`, `expressions`, `format`, `schemaRetrievalError`, `upstreamDataflows`, `gatewayId` and the rest. A
two-workspace Pro trial with public demo content simply has no RLS, dashboards, dataflows, labels or endorsements. They
stay, and `field_names.json` gains a `not_seen_on_trial_tenant` list naming them, so a reader knows which shapes are
documented but unproven.

**Not added** unless you say otherwise: `columnType` (question 1) and `storageMode`, which no Microsoft page documents.

**Counts** (default options), before → after:

| Count | Before | After |
|---|---|---|
| workspaces, semantic models, tables, measures, roles, reports, dashboards, dataflows, data sources | 3, 5, 8, 8, 4, 5, 1, 1, 4 | unchanged |
| columns | 27 | **28** (the calculated column) |
| people | 6 | **6** (`people()` counts addresses, not IDs, so the same person under an ID isn't counted twice; dataset users are existing people) |

The scan's **content fingerprint** in `governance/ai_exposure_report.md` (`30afaf208e72`) moves once. The policy
fingerprint `86981843dfb0b0b4` doesn't.

Every existing rule-test case stays exactly as it is (individual RLS member, empty role, hard-coded address in a
filter, ID column summed, unreadable schema, contractor with Member access, personal and deleted workspaces, the CSV in
OneDrive); their tests run unchanged.

## 2. Proof that every person-ID field is restricted

No code change is expected: `configuredById`, `createdById`, `modifiedById`, `graphId` and `identifier` are already in
`PERSON_KEYS`, and everything inside a `users` list (so `userType` and `datasetUserAccessRight` too) is restricted by
`PERSON_LISTS`. What's missing is proof on fields the fixture didn't have. One new safety check:

**"Every person-ID field the real scanner returns is restricted and never reaches AI"**

1. On the corrected fixture, for `public`, `internal` and `confidential` as the unclassified level: every value at
   `datasets/configuredById`, `reports/createdById`, `reports/modifiedById`, `*/users/graphId`, `*/users/identifier`,
   `datasets/users/*` (all of a dataset user's fields) is classified restricted.
2. The check also fails if the fixture **stops carrying** any of those paths, so removing a field later can't make the
   check pass vacuously.
3. Planted: the same keys put where Microsoft might add them later (a dashboard, a dataflow, a tile, a datamart user, an
   unknown top-level part) come back restricted, because classification is by key and by list, not by place.
4. All of them go through the **real gateway** (`_withheld_everywhere`) for every provider and audience: none would be sent.

The existing check "people's identities in a Service scan are restricted and never reach AI" gains the new paths in its
`needed` list.

## 3. `responses.json`

From your note: the real `modified` and `scanStatus` answers carry `RequestId`, and every Power BI answer carries `Date`.

- `RequestId` (made-up, `7c1e0d3a-0000-4c00-9000-...`) added to every `scanStatus_*` entry. `modified` and `scanResult`
  answers come from the fake transport's `ok()` (no recorded entry); `ok()` gains `RequestId` and `Date` so they match.
- `Date` (made-up, `Fri, 04 Dec 2026 10:00:00 GMT`) added to `getInfo_202`, every `scanStatus_*`, and `ok()`. As
  built, `ok()` reads its headers from two new recorded entries, `modified_200` and `scanResult_200`, and
  `--compare-fixture` reads them too (no more hard-coded answer in `scan_shape.py`).
- Not added: `Location` (real on getInfo and scanStatus; its value is a real Power BI address, and no real host may be
  written under `fixtures/`) and the generic transport headers (`Cache-Control`, `Pragma`, `Strict-Transport-Security`
  and the like), which nothing reads. The fake
  transport already swaps `Date` for its simulated server time; that now applies to every answer, and the client still
  takes Microsoft's time **only from the sign-in answer** (commit 2's rule; a test pins that a different `Date` on a later
  answer changes nothing).
- Statuses: kept unless the paste shows otherwise (`getInfo` 202, the rest 200).
- **The error shapes (401, 403, 429, 503, 404, refused secret) stay as Microsoft documents them**; no error happened in
  your runs. The README says so.
- `header_names` in `field_names.json` already has `RequestId` and `Date`; nothing to add unless the paste shows an
  unlisted header.

## 4. `summarizeBy` and R-074

**What we know:** the scanner returned `summarizeBy` for 0 of 69 real columns, across both models, including numeric
columns, which Power BI Desktop saves with an explicit `summarizeBy: sum` in TMDL. Microsoft documents it on `Column` as
"Optional" and says nothing about when. So it's not "the setting was default and left out"; on this tenant the scanner
just doesn't send it. Two models on a Pro trial can't prove it never does on any tenant (Premium or Fabric capacity,
large-format models might differ).

**What it means for R-074's "ID column set to Sum":**

- The Service scan **can't be the source** for that check. R-074's text ("runs in the read-only scan, which includes
  each column's summarize setting") is wrong for the tenant we've seen.
- **It moves to C5 (PBIP/TMDL)**, where every column's `summarizeBy` is in the model files. C5's row in
  `docs/plans/connectors.md` already lists R-074; I'd add "ID columns set to Sum (the Service scan didn't return
  summarize settings, 2026-12-09)".
- If C4 still wants a Service-side version, it must declare the access it needs (column summarize settings); a scan where
  no column has `summarizeBy` gives **not checked**, with the reason "the scanner didn't return summarize settings; this
  check runs on PBIP/TMDL (C5)", never passed. That needs no code now; C3 builds the rule runner.
- **The fixture keeps `summarizeBy`** on its existing models (documented, and the ID-summed test case stays), but the
  CSV-upload model (Campaign Spend Upload, which mirrors the real tenant's upload) **loses it on all 3 columns**, so the
  fixture carries both shapes and C3/C4 rule tests must handle the absence. Counts unchanged.
- I won't edit the requirements docs. Suggested R-074 note for you: "The scanner returned no summarize setting on the
  trial tenant (0 of 69 columns, 2026-12-09); the ID-column check runs on PBIP/TMDL (C5)."

## 5. `--changed --dry-run`: `modifiedSince` in the call list

Today the second `modified` call appears only in the "With --changed:" lines below the list. After:

```text
Dry run, adapter powerbi_admin_api (real tenant, read only), changed-only: nothing will be called.
.env: POWERBI_TENANT_ID set, POWERBI_CLIENT_ID set, POWERBI_CLIENT_SECRET set
Base: 20261214T090003Z-powerbi_admin_api-1a2b3c (started 2026-12-14T09:00:03Z by Microsoft's clock), if it is the same tenant (checked after sign-in)
Would call, in order:
  POST login.microsoftonline.com/<tenant>/oauth2/v2.0/token      sign in; its Date header gives Microsoft's time
  GET  api.powerbi.com/v1.0/myorg/admin/workspaces/modified       excludePersonalWorkspaces=true, excludeInActiveWorkspaces=true (today's list)
  GET  api.powerbi.com/v1.0/myorg/admin/workspaces/modified       the same, plus modifiedSince=2026-12-14T08:30:03.0000000Z (what changed; by Microsoft's time at sign-in, so this may move)
  POST api.powerbi.com/v1.0/myorg/admin/workspaces/getInfo        only if something changed or is new or stale: once per 100, up to 16 at a time; ...
  GET  .../scanStatus/<id>                                        every 30 seconds until Succeeded, ...
  GET  .../scanResult/<id>                                        once per batch, right after Succeeded
```

When the decision is a full scan, the list is the full scan's list with one line above it: "It would run a full scan:
<reason>". When it's "nothing to do yet", there is no list: "No call would be made: <reason>". `api.dry_run_lines`
takes the changed-only decision as an optional argument; the fixture dry run gets the same shape. The "With --changed:"
block below the list goes away. Tests pin all three shapes.

## 6. A plain page: "How changed-only scans work"

New file **`docs/changed_only_scans.md`**, written for a Power BI admin who isn't technical, about one page:

1. **What it does, in two sentences.** A full scan reads every workspace. A changed-only scan asks Power BI which
   workspaces changed since the last scan and reads only those, then fits them into a complete copy.
2. **A timeline example** (made up, three workspaces), as in the parent plan's section 6, in plain words: 9:00 full
   scan; 9:20 someone renames a report in B; 10:00 changed-only scan reads B only; next day 9:00 a full scan again.
3. **Why it builds on the last run.** Every saved scan is complete on its own; the new one is the last one with the
   changed workspaces swapped in and the deleted ones taken out. Nothing is added up across runs.
4. **Why 30 minutes.** Microsoft says a change can take up to 30 minutes to show. So it asks "what changed since 30
   minutes before the last scan started": a workspace may be read twice, never missed. And it uses Microsoft's clock, not
   yours.
5. **The two "modified" calls.** One lists every workspace today (to spot new and deleted ones), one asks which changed.
   If nothing changed, that's all: three calls including sign-in.
6. **The daily full scan.** Some changes, such as access, may not count as "modified", so a changed-only run becomes a
   full scan once `full_scan_every_hours` (24) has passed, and says why.
7. **When a workspace can't be read**, the old copy is kept, marked stale, and the scan counts as incomplete, so no
   check uses it until the next run reads it again.
8. **The call limits**, as a small table: Microsoft's hourly limits (modified 30, getInfo 500, scanResult 500, at most 16
   scans at once), Countersign's budget (10% less), and what one hourly changed-only run uses.
9. **What it never does:** write to Power BI, read data rows, or send anything from a scan to AI.

Linked from `docs/setup/powerbi-trial-tenant.md` section 9d and the fixture README is left alone (it's about the fixture).

## 7. Expected numbers

| What | Today | After |
|---|---|---|
| Unit tests | (read at build time) | about +12: fixture additions read through, the uploaded model without `summarizeBy`, three dry-run shapes, `Date` on later answers ignored, `RequestId` on every answer |
| AI safety checks | 88/88 | **89/89** (+1, section 2) |
| Rubric | 8/8 | 8/8 |
| Fixture counts | 27 columns, 6 people | 28 columns, 6 people; the rest unchanged |
| Scan content fingerprint | `30afaf208e72` | moves once, then stable between runs |
| Policy fingerprint | `86981843dfb0b0b4` | unchanged |

## 8. Docs and statuses

- **Fixture README**, the C2 sentence, after:
  > Checked against the trial tenant's real scan on 2026-12-09 (`scan_service.py --compare-fixture`: field paths, types
  > and counts only) and corrected to its shape with made-up values. Fields the real tenant didn't return but Microsoft
  > documents (RLS roles, dashboards, dataflows, labels, endorsements, parameters) are kept and listed in
  > `field_names.json`; two real fields Microsoft doesn't document (`configuredById` on a semantic model, a calculated
  > column's `expression`) are added and noted there. Error answers (401, 403, 429, 5xx) are still Microsoft's
  > documented shapes, not recordings.
- **`docs/plans/service_scan_changed.md`**: status line says commit 4 is built; a short "The owner's live tests
  (2026-12-09)" section with the three results.
- **`docs/plans/connectors.md`**: C2 row ends "Built and proven on the trial tenant (2026-12-09); fixture corrected.
  Scheduled hourly runs come later"; C5 row gains the R-074 line (section 4).
- **`CLAUDE.md`**: "Current work" says C2 is done and next is C3's plan; key files gain `docs/changed_only_scans.md`.
- **`docs/setup/powerbi-trial-tenant.md`**: 9d links the new page; your test results stay yours to record.
- `governance/ai_exposure_report.md` and the Status screen are generated; only the content fingerprint moves.
- `docs/plans/service_scan.md` stays out (your note); I don't need to touch it this time.

## 9. Checking and committing

```powershell
$env:PYTHONUTF8 = "1"; $env:COUNTERSIGN_OFFLINE = "1"; powershell -ExecutionPolicy Bypass -File .\run_pipeline.ps1 -SkipLoad
```

Twice, the second to prove git stays clean. Then stage by name only, show `git status` and `git diff --cached --stat`,
commit with this repo's identity, no attribution lines, no push. No `--live`, no `scans/service/`, no `.env`.
`scripts/mcp_server.py` doesn't change, so no Claude Desktop restart.

## Questions for the owner

1. **The Dec 9 paste.** It didn't come through (`[paste it]`). Paste the output of
   `scan_service.py --compare-fixture 20261209T030309Z-powerbi_admin_api-94bb15` so I can pin exact paths and the
   per-call headers and statuses before building.
2. **`columnType`.** The Dec 8 run showed one unlisted column key, probably `columnType` (beside a calculated column's
   `expression`). It isn't on any Microsoft page. If you read the key name in your file and tell me it is `columnType`,
   I add it to the vocabulary and the fixture (`Calculated` on the new column, `Data` on the others) with the same
   "seen, not documented" note. Recommendation: **add it if you confirm the name**; otherwise leave it unlisted.
3. **Contractor One as `userType: Guest`.** Makes the existing "contractor with Member access" case realistic (an
   external user with Member access) for C4. Recommendation: **yes**; every other user is `Member`.
4. **R-074 moves to C5** (Service-side version, if any, reports not checked when the scanner gives no summarize
   setting). Recommendation: **yes**.
5. **Page name and place**: `docs/changed_only_scans.md`, beside `docs/ci.md`. Recommendation: **yes**.
6. **One commit** for all of this (fixture, responses, safety check, dry run, page, docs). Recommendation: **yes**; it's
   small, and the plan file goes in with it.

## The owner's answers (2026-12-08)

Approved. The Dec 9 output was supplied as a file (paths, types and counts only).

| # | Question | Answer |
|---|---|---|
| 1 | The Dec 9 paste | Supplied; paths and headers pinned from it (section 0) |
| 2 | `columnType` | **Not added.** The 3 unlisted keys stay unlisted unless the owner names them |
| 3 | Contractor One as `Guest` | Yes |
| 4 | R-074 moves to C5 | Yes |
| 5 | `docs/changed_only_scans.md` | Yes |
| 6 | One commit | Yes |
