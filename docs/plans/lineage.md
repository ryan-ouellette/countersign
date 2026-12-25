# L1: lineage in both directions, with a view

**Status: approved by the owner on 2026-12-23**, the activity events call in section 2.1 included, exactly as written. The answers are in
section 13. Five commits. **Commit 1 is built** (the activity capture): 1,855 test methods and 188 safety checks.
**Commit 2 is built** (the graph and the upstream side): 1,921 test methods and 194 safety checks. Every row of section 6.3 came out as
planned. What differs from the plan: `report_folders`, `consumers` and Contoso Supply's report move to commit 3, where they are first
used; so do two steps of the owner fallback (the workspace's owning team and the catalog's owner); `lineage_rules.py` holds the rows,
owners and to-do cards; a web node's key also has a hash of its path (never of its query), so two feeds on one host stay apart;
typed-in rows merged with traced data follow `no_source`; and a warehouse's records can also declare a source by warehouse, schema and
table.
**Commit 3 is built** (the Service side and downstream): 1,977 test methods and 198 safety checks. Every row of section 6.4 came out as
planned, and everything deferred from commit 2 is in. What differs from the plan: the FEC report has no visuals yet (section 9, step 1 is
the owner's), so its page shows "it has no visuals"; the demo's Contoso Sales tables now show "An owner is set in the catalog", because the
made-up catalog has owners for its metrics; counts of use sit outside the saved graph's content, because they move every day; and
`--scan-counts` prints a few more counts.
**Commit 4 is built** (the view): 2017 test methods and 201 safety checks. What differs from the plan: `--svg` takes the model's name, so the
code names no model; on a map, a chain that never branches is one box that names every step; the maps by source and by consumer show a
table's status inside its box; the coverage screen opens on a list of every model; one file holds at most 300 pictures of each kind and says
what it left out; and the content policy names the page's one script and style by hash. The FEC visuals weren't there yet: once they are,
`--svg FEC` has to be run again. Colors picked to fit the palette: brick for a broken chain, slate for no source, dark clay for partly
traced, and darker shades of sage and teal for text, because sage on white is only 3.9 to 1.
**After the owner's review** (2026-12-23), a second commit: 2028 test methods, still 201 safety checks. The committed picture runs top to bottom
instead of left to right (914 px wide, no text under 12 px), with every step its own box and the measures, catalog metrics, signed links and
report below. In the view: maps go by status, a consumer stands at the right, a report with no visuals yet is shown, long names wrap, the
owner's wording is short, and every map zooms and pans. A table's page now folds chains too, so that it fits the screen; the trace beside
the coverage list has each step alone. The owner's four visuals are in the FEC report (2026-12-23), so its page "Spending overview" now uses all
three tables, and nothing says "no visuals yet". **Later idea:** an "Export list" button on the coverage screen.

L1 answers two questions for every Power BI item. Upstream: where does this table's data come from? Downstream: what uses it? Code
works out both from files, the dbt manifest and saved captures, and shows them in one HTML page you can demo.

**Who does what.** Only the owner runs `--live`, `sign`, `--write` and anything against the real tenant. Claude builds and tests on
made-up data and never opens `scans/`, `.env` or a `.pbi/` folder.

**"(to confirm)"** marks something about Microsoft's activity log or file formats that nothing in this repo proves. The owner's answers and
Microsoft's public pages, read on 2026-12-23 with the owner's yes, settled most of them (section 2.5). Your live sample settles the rest.

**Commit 5 is built** (the owner's real run): 2040 test methods, still 201 safety checks. The owner ran the captures on 2026-12-24, and a second
activity capture that evening, once the last day of use had settled. Counts only:

| Capture | Result |
|---|---|
| Full scan `20261224T051829Z-powerbi_admin_api-b34257` | complete in 32 seconds: 2 workspaces, 3 models (9 tables, 110 columns, 38 measures), 4 reports, 5 data sources |
| Tenant capture `20261224T051959Z-powerbi_admin_api-af377f` | complete: 190 settings, 1 capacity, 1 app with 1 user |
| Activity `20261224T052027Z-powerbi_admin_api-40657c` | 28 of 28 days (26 settled) in 38 calls: 273 events on 18 items, 64 activity names; 196 events name no item |
| Second activity capture `20261225T040214Z-powerbi_admin_api-ce7851` | 28 of 28 days (27 settled) in 40 calls: 322 events on 18 items, 66 activity names; 243 events name no item |
| Lineage of the scan | 9 tables: 3 traced, 1 broken chain (a personal location), 5 couldn't check (mostly no reader for the warehouse) |

What the real tenant showed, and what changed:

- **An app's copy wasn't recognized** ("App copies 0"). The scan sent `originalReportObjectId`, not the documented `originalReportId`; the
  owner's check, which prints no ID, showed that it holds another report's ID in the same workspace. Both names are read now, for the
  lineage and for the Service rules. With no link, a copy is matched by name under the owner's rule (`docs/service_rules.md`, App
  copies), marked "matched by name"; when two reports fit, nothing is matched, and that is said. Two reports whose links name each
  other are both judged; before, both would have been skipped.
- **The activity names are settled.** 268 of the 273 events are now mapped; every kind of use the owner made arrived under its documented name.
  Three names stay "not mapped", because Microsoft's list has no words that explain them: `GenerateScreenshot`,
  `GetRefreshExecutionMetricsForSemanticModel` and `SaveNewVersionForPowerBIModel`.
- **The second capture changed little.** 46 of its 49 more events are Countersign's own calls to Microsoft, 38 of them the first
  capture's (`ExportActivityEvents`). The rest are one report view (26 now), the email subscription's first run and one
  `GenerateScreenshot`. The two new names, `ExportActivityEvents` and `RunEmailSubscription`, were already mapped.
- **Counted again with the fix** (the owner, 2026-12-24): 3 reports and 1 app copy, by Microsoft's link (0 by name, 0 unclear), and 1 app with a
  copy in the scan. Use: 25 views, 2 exports, 2 Excel, 1 subscription, 47 known and not use, 0 not mapped (the three unexplained names
  name no item). 8 reports are in the log and not in the scan, and all 8 were deleted. The first count said 11, because a report logged both
  with and without its model was counted twice; each counts once now.
- **`--scan-counts` says more:** copies matched by name and unclear ones, known activities that aren't use, and how many reports missing from
  the scan have a delete event.
- **The made-up scan and log have the real shapes:** the link's real name, `contentProviderType`, `storageMode`, `columnType`, descriptions on a
  table and a column, and nine more event fields. A file data source (`connectionDetails/path`) is tested in the rules' unit tests, not in
  the made-up scan. No pinned result moved.

## 0. What I found

| # | Found | What I propose |
|---|---|---|
| 1 | **Today's reader follows only the first source of a merged table.** I ran it on made-up queries: a table that merges a database table with a CSV comes back as "database table", and the CSV is never mentioned. A merge of two queries follows only the first. A database table merged with a small typed-in list comes back as "entered data: no source" | a new reader that returns **every** source (section 3.2). Without it, "Partly traced" can't exist and some "Traced" would be false |
| 2 | **The same gap affects the AI drafting level.** `model_levels.suggest` takes the first dbt match of a table, so native SQL over a public and a confidential dbt model can suggest "public". FEC isn't affected: each table has one source | fix it in commit 2, using the highest level of all sources. It can only make a suggestion stricter |
| 3 | **Two FEC tables also depend on seeds**: `dim_committees` on `committee_interest_groups`, and the fact table on `filing_reviews` | show them as branches. They end at files kept in git, so they count as traced |
| 4 | **The FEC load log doesn't name the raw table, or where the file came from.** It says `"source": "ie"`, and its first line not even that. A file given with `--file` looks the same as a downloaded one | a small map in settings for the existing lines; the loader writes `table`, `origin` and `downloaded` from the next load on. The last hop to the FEC site is shown as **declared**, not recorded |
| 5 | **The dbt database name isn't stable.** It is `fec` here and `ci` in CI, because DuckDB names it after the file | match on the configured warehouse plus schema and name; never put the database name in a key or a committed file |
| 6 | **The FEC report has one page, "Page 1", with no visuals.** "Used by" would show an empty page | you add three or four visuals in Desktop (section 9, step 1). The semantic model doesn't change |
| 7 | **Desktop's four automatic date tables** in the FEC model would show as four more rows | recognise them by Desktop's own marks, count them apart and leave them out of the tiles |
| 8 | **"Broken chain" would be unfair to a warehouse nobody connected yet.** With L1 alone, every Snowflake table would look broken | broken means *we looked and nothing builds it*. No reader for that warehouse is **couldn't check** (section 3.1) |
| 9 | **Part of the owner fallback can't show a name.** The catalog read keeps people and teams only as hashes, and the dbt and model owners are signer IDs, which name a person | a different order that shows only roles and teams (section 3.6) |
| 10 | **The activity log looks back**, 28 days (Microsoft's page) | you can create the use now, before commit 1 exists. The December tests may still be in it |
| 11 | **The setup doc tells you to delete saved scans when the trial ends** (section 10 there) | **don't**, until commit 5 is done. Commits 3 and 5 run on those saved files |
| 12 | **The mockups weren't there** when I wrote this. They are now, in `Requirements\lineage\` | I look at them before commit 4 and say where the sketches in section 5 differ |

**Reused as they are:** `source_key.py` (one key per source, what may be shown), `pbip_model.py`, `dbt_state.dbt_access`, `scan_store.py`
(saving, locking, pruning), `service_rules.report_link` and `app_copies` (written for C4), the `Countersign_MetricLink` reader, the identity
patterns and `quiet_write.py`. **Extended:** `m_source.py`. **Left alone:** `countersign_core/lineage.py`, which feeds signed fingerprints.

## 1. Expected numbers

| | Now | Commit 1 | Commit 2 | Commit 3 | Commit 4 | Commit 5 |
|---|---|---|---|---|---|---|
| Unit tests (methods in `tests/`) | 1,813 | 1,855 | 1,921 | 1,977 | about 2,075 | about 2,080 |
| Safety checks | 184 | 188 | 194 | 198 | 201 | 201 |
| Policy fingerprint | `6b3e75fe035a4aeb` | same | same | same | same | same |
| Ledger entries | 114 | same | same | same | same | same |
| FEC model fingerprint | `8c5f32754403e950` | same | same | same | same | same |
| Contoso model fingerprint | `cb80b6d644d0f45d` | same | same | same | same | same |
| FEC model checks (passed / failed / not checked) | 61 / 0 / 0 | same | same | same | same | same |
| Service rules rows (`expected_rules.json`) | 106 | same | same | same | same | may move |
| Lineage rows, model files (passed / failed / not checked) | none | none | **12 / 6 / 3** | same | same | same |
| Lineage rows, scanned models | none | none | none | **3 / 1 / 5** | same | may move |

I counted 1,813 and read 184 from the committed report; I didn't run the pipeline. Later test counts are estimates. The lineage rows are
worked out in section 6. Commit 5 may move the scan fixture's fingerprint and rows, because it corrects the fixture to the real sample.

**What keeps the pinned numbers still:** the new made-up model is read by lineage only (`lineage.extra_folders`), and lineage results have
their own store instead of joining `scans/model/`. That is one change from your prompt. Otherwise every pinned model and catalog check moves.

## 2. Commit 1: the activity-log capture

### 2.1 The exact call, for your approval

```text
GET https://api.powerbi.com/v1.0/myorg/admin/activityevents
    first page:   ?startDateTime='2026-12-29T00:00:00.000Z'&endDateTime='2026-12-29T23:59:59.999Z'
    next pages:   ?continuationToken='<exactly the token the previous page returned>'
```

- Read only: a GET with no body and no `$filter`. It uses the same host, sign-in, app and Power BI token as the scanner.
- One UTC day per request, because Microsoft wants both times in the same day. A day has one or more pages.
- Allow-list entry: `activityEvents`, with two new kinds of value: a quoted time (that exact format, one day, inside the window, by
  Microsoft's clock) and a quoted continuation token (the previous page's, unchanged).
- Budget: Microsoft allows 200 calls an hour; ours is 180. A normal run makes 1 to 28 calls.
- No new permission or tenant setting. The app must not have Power BI permissions that need admin
  consent; that's already true for countersign-scanner. No tenant setting is named beyond the one already on.

### 2.2 What is kept

Each page is counted in memory and dropped. The saved file holds, per UTC day:

```json
{"day": "2026-12-29", "settled": true, "complete": true, "pages": 2, "events": 41,
 "counts": [{"kind": "report", "item": "…0301", "model": "…0201", "app": null, "activity": "ViewReport", "n": 12}],
 "left_out": {"no item": 3, "name not usable": 0}}
```

- **Kept, by an allow-list of fields:** the activity's name, the report, dashboard, model and app IDs, the day and the count.
  When an event names its report only as an artifact, or only as an app's copy, that ID is used. Each day also keeps a count per activity
  name, so an event that names no item is still counted by what it was.
- **Never kept:** user name, user key, IP address, browser, workspace and item names, sharing details, request IDs. Anything I don't
  know about is dropped too, because only the allow-list is read.
- **No count of different people.** It would be useful, but daily counts of people can't be added up without keeping who they were, and
  "1 person" is close to a name.
- An activity name is kept only if it is a plain word that no identity pattern matches.
- Each answer's shape is recorded as for the other calls: field paths and types, never a value.

### 2.3 The command and settings

```powershell
python scripts\scan_service.py --activity --dry-run
python scripts\scan_service.py --activity --live --days 28
python scripts\scan_service.py --activity --activity-names
python scripts\scan_service.py --activity --compare-fixture
```

```text
Activity capture, adapter powerbi_admin_api (real tenant, read only)
Run 20261230T011502Z-powerbi_admin_api-1a2b3c: complete (...)
Days read: 28 of 28 (27 settled, 1 not settled: Microsoft can still add events; settled: days ending more than 2 hours ago)
Events: 214. Items used: 9. Kinds of activity: 17
Left out of the item counts: no item 31, name not usable 0, ID not usable 0
Never read or saved: people, addresses, browsers and names of items
Saved scans/activity/20261230T011502Z-powerbi_admin_api-1a2b3c.json (git-ignored). Nothing was sent to AI or the ledger.
```

```yaml
activity_capture:
  days: 3            # UTC days read, today included, 1 to 28 (--days asks for another number in one run)
  max_calls: 100     # 1 to 180; a day cut short is saved as partial, never as complete
  settle_hours: 2    # hours after a UTC day ends before it counts as settled, 1 to 48
  keep_days: 90      # daily counts kept, 1 to 400
```

- **Overlapping captures never double count.** The view takes each day once, from its best capture: complete before partial, then newest.
- **A missing day is shown as missing**, never as zero use. A day is settled `settle_hours` after it ends (2 by default, 1 to 48; the owner's
  change, 2026-12-24; it was a fixed 24 hours). Microsoft documents a delay of up to 60 minutes, so 2 hours leaves a margin. Each capture saves
  the hours it was judged by, so an earlier one still shows 24.
- **"28 days" is today and the 27 before it.** The 28th day back starts outside Microsoft's window, so it can't be asked for whole.
- **The default is 3 days, not the 1 first proposed.** One day would be today only, which is never settled. Three always
  includes a settled day while `settle_hours` is 24 or less.
- In CI and the pipeline only the fixture is read. The daily scheduled pull waits for R-095.
- **Fixture:** `fixtures/powerbi_service/contoso/activity/`, made up: two pages, an empty page with a next token, people in every person
  field, a report the scan doesn't list, and an activity nobody mapped.

### 2.4 Kinds of use

These names are on Microsoft's operation list (read 2026-12-23). The capture saves every activity by name, and your sample settles in
commit 5 which ones a real tenant sends.

| Kind shown | Activity names | Consumer |
|---|---|---|
| Viewed | ViewReport, ViewDashboard, ViewTile | data |
| Exported or printed | ExportReport, ExportArtifact, ExportArtifactDownload, ExportTile, PrintReport, PrintDashboard, DownloadReport | data |
| Excel | AnalyzeInExcel, AnalyzeInExcelReport, AnalyzeInExcelDataset | data |
| Outside tool | AnalyzedByExternalApplication, ConnectFromExternalApplication | data |
| Subscription | CreateEmailSubscription, RunEmailSubscription | data |
| Shared | ShareReport, ShareDashboard, ShareDataset | access, not use |
| App | InstallApp | access, not use |
| Copilot | CopilotInteraction | data and metadata |
| Admin reads, Countersign's own included | GetWorkspacesInfoAPI, GetWorkspacesInfoResult, ExportActivityEvents, GetAppsAsAdmin, and from commit 5 five more | not counted as use |
| Looked up (commit 5) | gateway and data source lookups, GetSnapshots, opening a model's data model | not counted as use |
| Made or changed (commit 5) | creating, editing, deleting, publishing, refreshing, settings | not counted as use |
| Anything else | shown by name as "not mapped", with its count | unknown |

### 2.5 What Microsoft's pages say (read 2026-12-23)

Pages: Get Activity Events (REST API), the operation list, and the activity log guidance, all on learn.microsoft.com. Nothing from the repo was sent.

| Point | What they say | What the build does |
|---|---|---|
| Window | both times in the same UTC day, within the last 28 days, in single quotes | one day per request; at most 28 days, today included |
| Length of one request | the REST page allows a day; the guidance page says one hour | a day, as approved. If your tenant refuses it, the day is missing with the reason |
| Next page | the token arrives already percent-encoded. One sample sends it bare, another in single quotes | sent in quotes, as approved, and never encoded again |
| The end | carry on until no token comes back | the same. An empty page with a token isn't the end |
| `lastResultSet` | on neither page | not used; the shape record shows whether your tenant sends it |
| Delay | most events within 30 minutes, retrieval up to 60 ("Track user activities in Power BI", found 2026-12-24) | capture the same evening; a day counts as settled after `settle_hours`, 2 by default |
| Queries against a semantic model | no operation is listed for them | shows as "not mapped" if one turns up |

## 3. Commit 2: the graph and the statuses

### 3.1 The statuses

| Status | Meaning | R-051 result |
|---|---|---|
| **Traced** | every branch reaches an outside source, or a file kept in git, through recorded hops | passed |
| **Declared source** | every branch ends well, and at least one ends at a declared source with no record behind it | passed, with the owner |
| **Partly traced** | at least one branch ends well and at least one doesn't | failed |
| **Broken chain** | we looked, and the trail stops: nothing builds this table, or it ends at a file or feed nobody declared | failed |
| **No source** | typed in, or calculated from nothing else in the model | `model_checks.lineage.no_source`: note (the demo) or fail |
| **Couldn't check** | the query can't be read, a hop isn't known, a loop, too deep, or no reader for that warehouse | **not checked** |

- If no branch ends well, a broken branch wins over one that couldn't be checked, and the reasons list both.
- **"Traced to the table" is a reason, not a status.** It can be true of a broken chain (we looked) and of couldn't check (we can't look).
  Every row has a **Reached** field instead: "the table `dbo.Customer` in Sales warehouse".
- **Personal location** is a flag beside the status. It fails R-051 whatever the status, following `model_checks.lineage.personal_storage`.
- A calculated table that uses other tables follows them. Only one that uses nothing is "No source".
- **FEC is Traced, not Declared:** the load log records which file filled each raw table. Only the file's link to the FEC site is declared, and
  the view draws that hop differently.

### 3.2 The readers

| Hop | Evidence | How |
|---|---|---|
| Power BI table → its sources | the table's own query | new `m_source.sources_of`: **every** source, each with server, database, schema and object. `source_of` stays, so C5 to C7 results don't move |
| Calculated table → model tables | its DAX | table and measure names found by a tokenizer; the DAX is never shown or saved |
| Table → another model | the model named in the query | followed into that model if we have it, otherwise couldn't check |
| Warehouse table → dbt | the manifest (`relation_name`, `depends_on`, sources, seeds) | section 3.3 |
| Raw table → the file loaded into it | load records (`load_log.jsonl`) | newest record per table; field names come from settings |
| Exported file → the mart | a new export record | `export_marts.py` writes `data/export_record.json` (file, schema, mart). Committed, no times or row counts, so it only changes when the exports do |
| File, share or feed → its owner | a declared source in settings | section 3.5 |

**No DuckDB reader in L1.** The manifest covers every FEC hop, and a DuckDB reader would open a data file. The warehouse interface is
defined (`relation(name)`, `reads(relation)`, `loaded_from(relation)`), with `none` as its only built adapter. Snowflake is L2.

**Limits:** `max_hops: 20` (to 100), a loop guard on every walk, and no hop followed twice.

### 3.3 Matching a Power BI source to dbt

1. Find the configured warehouse by type, server and database, with C4a's matching (`source_key.matches`).
2. Look up schema and name in that warehouse's manifest, ignoring case. Models, seeds, snapshots and sources all count.
3. **One match:** linked. **None:** broken chain, "no dbt model or load record builds it". **Two or more:** couldn't check, naming both.
4. For an exported file, match the end of its path (`data/powerbi/dim_candidates.parquet`) to an export record, then go to its mart.

**The link by name from C5 becomes a hint.** "A dbt model has the same name" shows as a suggestion and never makes a table Traced. The C5
check and the drafting evidence keep using it, so their pinned results don't move.

### 3.4 Nodes, edges and the file

| Node | Key |
|---|---|
| Power BI model, table, column, measure | `pbi:<model>`, then today's `pbi:<model>:<kind>:<table>[:<item>]` |
| Scanned model, table, report, dashboard, dataflow, app | `svc:<kind>:<id>`, a table as `svc:table:<model id>:<name>` |
| Report on disk, its page | `pbir:<report>`, `pbir:<report>:page:<name>` |
| dbt model, seed, source | dbt's own ID: `dbt:model.fec_semantic.dim_candidates` |
| Warehouse object dbt doesn't know | `wh:<warehouse>:<schema>.<name>` |
| Loaded or exported file | `file:<record>:<name>` |
| Other file, web host | `file:<hash of the folder>:<name>`, `web:<host>` |
| File in a personal location | `personal:<table key>`: no name, no hash of the path |
| Declared source, declared consumer | `declared:<id>`, `consumer:<id>` |
| Catalog metric | `catalog:<catalog key>:<stable ID>` |

A dbt model and the warehouse table it builds are one node, so the map has one box, not two. Every edge says its kind, its evidence
(**recorded**, **read from the query**, **declared**, **seen**) and which reader found it.

**The file:** sorted JSON with LF line endings in the git-ignored `scans/lineage/`. Times sit in a separate `inputs` part, outside the content
fingerprint, and a build that finds the same content saves nothing new.

**For R-064 later:** each node keeps a fingerprint of its definition. R-064 compares two saved graphs, starts at each changed node and
walks the edges forward to the tables, measures and owners. L1 builds that walk for "By source" and "At risk", so R-064 adds only the
comparison, the messages and the drafts.

### 3.5 Settings

```yaml
lineage:
  enabled: true
  max_hops: 20
  keep_runs: 30
  extra_folders: []                  # model folders traced but not checked for descriptions
  report_folders: ["powerbi/FEC.Report"]
  warehouses:
    - name: fec-duckdb
      label: FEC warehouse
      reader: none                   # built: none. Later: snowflake (L2)
      sources: []                    # type, server, database patterns; empty: reached only through records
      dbt_manifest: fec_semantic/target/manifest.json
      load_records:
        - file: data/raw/load_log.jsonl
          fields: {table: table, file: file, at: loaded_at}
          table_from: {source: {ie: raw.independent_expenditures, candidates: raw.candidates, committees: raw.committees}}
      export_records: [data/export_record.json]
  declared_sources:
    - id: fec-bulk
      label: FEC bulk downloads
      kind: public download
      owner: Data team               # a role or team, never a person
      matches: [{loaded_file: "independent_expenditure_*.csv"}, {loaded_file: "cn??.zip"}, {loaded_file: "cm??.zip"}]
  labels:                            # first match wins; nothing matches: the raw type
    - {label: "Shared file area (SFA)", path: '\\files.contoso.example\supply\*'}
    - {label: Database, type: [Sql, Snowflake, Oracle, PostgreSql]}
    - {label: Web / API, type: [Web, OData]}
  owners:
    - {match: "pbi:fec", owner: Data team}
  consumers:
    - {id: metric-catalog, name: Metric catalog, kind: catalog, uses: metadata, owner: Data team, models: ["pbi:fec"]}
```

- The template starts with every list empty, so a new organization sees honest "couldn't check" rows, not errors.
- A declared source or label that matches a personal location is ignored there. Personal always wins.
- An owner that matches an identity pattern or a signer's name or ID is refused by `check_settings.py`.
- Shown web addresses stop at the host, as today, so keys and tokens in a URL never appear.

### 3.6 Owners and to-dos

**Fallback order:** the declared source's owner → `lineage.owners` → the workspace's `owning_teams` → the signing role of the model's owner
("Business Owner", never the ID) → "an owner is set in the catalog" (we hold only a hash) → **"No owner set"**, which is a to-do.

**The three owner actions stay text in L1.** Accepting an exception is a decision that belongs in the ledger, under the reserved `waivers`
section, and needs your OK on what gets signed. L1's to-do cards say what to do and where:

| Card | What it says in L1 |
|---|---|
| Add the missing link | which warehouse table has no builder, and that a dbt model or load record would close the gap |
| Explain how it's loaded | the lines to add under `declared_sources`, ready to copy |
| Accept as an exception | "not built yet: signing exceptions comes in a later step" |

### 3.7 Commands and modules

`scripts/scan_lineage.py`, named like `scan_model.py` and `scan_catalog.py`: `--build`, `--checks`, `--where`, `--expect-fixture`,
`--if-configured`, `--list`, and from commit 4 `--view` and `--svg`. A `scripts/lineage.py` beside `countersign_core/lineage.py` would
confuse everyone. Behind it: `lineage_graph.py` (nodes, edges, walks, statuses), `lineage_readers.py`, `lineage_store.py`, `lineage_usage.py`
(downstream, commit 3) and `lineage_view.py` (commit 4).

```text
Lineage (4 readers; no network, nothing sent to AI or the ledger)
  FEC:             3 tables: 3 traced. 4 automatic date tables left out
  Contoso Sales:   10 tables: 2 partly traced, 2 broken chain, 4 no source, 2 couldn't check. 3 built on native SQL
  Contoso Supply:  8 tables: 3 traced, 1 partly traced, 2 declared source, 1 broken chain, 1 couldn't check. 1 built on native SQL
R-051: 12 passed, 6 failed, 3 not checked. Not checked never counts as passing.
[FAIL] model.table.lineage  Contoso Sales / Customers: broken chain: reached dbo.Customer in Sales warehouse; no dbt model or load record builds it
[FAIL] model.table.lineage  Contoso Sales / Targets: broken chain: file in a personal location, path masked: holds a name
[NOT CHECKED] model.table.lineage  Contoso Sales / Legacy Orders: a stored procedure (EXEC) can't be traced
```

## 4. Commit 3: downstream

### 4.1 Built on it

| What | Where it comes from | What shows "couldn't check" |
|---|---|---|
| Measures, calculated columns | the model files' DAX. For a scanned model, the scan's expressions | DAX the tokenizer can't read; expressions switched off in the scan |
| Reports on a model | the scan: each report's model ID, across **all** workspaces | paginated reports: the scan gives no model ID |
| Fields per page and visual | report files on disk in the PBIR format | scanned reports (the scan has no fields); the older single-file format |
| Dashboards | tiles: report and model IDs | a tile with neither ID |
| Apps | app copies in the scan and the tenant capture's app list | an app with no copy in the scan: we know its workspace, not its contents |
| Models and dataflows reading this one | the scan's `upstreamDatasets` and `upstreamDataflows` | which **table** does the reading, when no query says so |
| Catalog metrics | the measures' link annotations; the ledger says whether each is signed | an unreadable annotation |
| AI instructions, verified answers | the model's `Copilot/` files: present or not, and how many | what an answer uses, until a real file has been seen |

- **Report files get their own allow-list** through the same one open call: `definition.pbir`, `.platform`, `report.json`, `pages.json`, each
  `page.json` and each `visual.json` under `definition/`. Only table, column and measure names are read. **Filter values are never kept**,
  because a filter can hold a person's name.
- **A model on disk and the same model in the Service aren't joined by name.** The view says "same name, not confirmed". A
  `lineage.same_model` line (folder and model ID) joins them; the real ID stays in your local settings.

### 4.2 Every report on a model

```text
Reports on Budget Model: 2 in the scan
  Budget vs Actual     Finance
  Budget Summary       Finance - Reports       (another workspace)
Reports on Finance Model: 1 in the scan
  Sales Overview       Sales Analytics         app copy: [App] Sales Overview
Not in these lists
  Personal workspaces: not scanned (service_scan.exclude_personal_workspaces is on)            not checked
  Reports seen in the activity log but not in the scan: 1 on Budget Model, 0 on Finance Model
  Reports whose model isn't in the scan: 1 (Partner Revenue)                                    not checked
  Paginated reports, whose model the scan doesn't give: 1 (Monthly Statement)                   not checked
```

- **Other workspaces:** joined on the model ID over the whole scan. A stale or missing workspace adds a not-checked line.
- **Personal workspaces:** never a silent zero. **No new setting:** turning off the existing one already includes them. If you do, the
  view shows only a count, because the workspace's name is a person's name. The cost is that the Service rules would then judge them too.
- **The activity log helps here.** As far as I know a view names both the report and its model (to confirm), so a report the scan can't see
  still counts as "seen, not in the scan". It is a lower bound: a report nobody opened stays unknown.
- **App copies** sit under their original, by Microsoft's IDs. Commit 5 adds a match by name, only when there is no ID, and always said.
- The heading says "in the scan", and "all" only when every not-checked line is empty.
- **Excel and other live connections** appear only under "Seen using it".

### 4.3 Seen using it, and declared

Counts per item and kind of use, over the last 30 days that have a capture, with the missing days named:

```text
Seen using it: Sales Overview, 30 days to 2026-12-30 (28 days captured, 2 missing)
  Viewed 124    Exported 6    Excel 3    Outside tool 0    Subscriptions 4    Copilot 0
```

Zero is written only for captured days. Declared consumers come from `lineage.consumers`, each labelled data or metadata, with its owner.
The three kinds of evidence never mix in one count.

### 4.4 At risk

- **At risk:** we know this item uses a table that is broken, partly traced, couldn't check or in a personal location. Measures and
  pages with field names can say this.
- **Possibly at risk:** it is built on a model that has such a table, but we can't tell which tables it uses. All scanned reports are here.
- **No known risk:** everything it uses is traced or declared. It isn't called "safe".

Risk follows model-to-model hops. A declared consumer of a model is "possibly at risk". Seen use never creates risk; it only helps you
decide what to fix first.

### 4.5 The count-only check of a real scan

`scan_lineage.py --scan-counts [RUN_ID]` reads one saved scan and prints numbers only, like `--identities`: never a name, ID or path. It
needs no network, so it works after the trial ends.

```text
Lineage counts for a saved scan (numbers only)
  Models 3, one of them with no tables returned. Tables 9: 0 traced, 0 declared, 4 broken chain, 1 no source, 4 couldn't check
  Personal locations 2. Built on native SQL 0. Reasons for couldn't check: no reader for the warehouse 3, unknown function 1
  Reports 4: on a model in the scan 3, model not in the scan 0, no model given 0, app copies 1. In another workspace than their model: 1
```

## 5. Commit 4: the view

**My recommendation is your shape:** one self-contained HTML file plus one committed SVG for FEC. Streamlit gets a line, not a page: it
can't draw this layout without extra components, and the app is meant to be replaced.

- `--view` writes `scans/lineage/view.html` (git-ignored) with inline CSS, SVG and a little JavaScript. A content policy inside the file
  blocks every network request, so even a mistake can't reach out.
- **Layout is worked out in Python**, by layer and then by a fixed ordering that reduces crossings. The same graph gives the same bytes. No
  Graphviz and no new dependency.
- **When the React app comes,** it reads the same graph and layout data. Only the drawing code is thrown away, about a third of this commit.
- `--svg` writes `docs/lineage/fec_lineage.svg`. It refuses any model that isn't public, and prints no path or database name. The
  pipeline and CI compare it with a fresh one, so it can't go stale.
- The Status screen gets a Lineage section: the counts, the R-051 line and the path of the newest view.

**Screen 1: coverage list**

```text
Contoso Sales                                                                    [Coverage] [Map] [Table]
 [ 0 Traced ] [ 2 Partly ] [ 0 Declared ] [ 2 Broken ] [ 4 No source ] [ 2 Couldn't check ]   [ 3 Native SQL ]
+---------------+----------------------+-------------------------------+--------------+----------------+ Customers
| Table         | Status               | Traced to                     | Query        | Owner          | (x) Broken chain
| Customers     | (x) Broken chain     | dbo.Customer, Sales warehouse | Power Query  | Sales Team     | 1 SQL Server, Sales warehouse
| Legacy Orders | (?) Couldn't check   | not known                     | Native SQL   | Sales Team     | 2 dbo.Customer
| Regions       | (-) No source        | typed into the model          | Enter data   | No owner set   |   - - gap - -
| Sales         | (/) Partly traced    | 1 of 2 branches               | Native SQL   | Sales Team     | 3 Customers (this table)
| Targets       | (x) Broken chain (P) | personal location, masked     | Power Query  | No owner set   | What built dbo.Customer?
+---------------+----------------------+-------------------------------+--------------+----------------+  dbt model        No
 (P) personal location      Filter: [status v] [owner v] [search]                                       |  view             Not checked
                                                                                                        |  recorded load    No
```

"What built it?" can answer **Not checked** as well as Yes and No. L1 has no warehouse reader, so it can't say a view doesn't exist.

**Screen 2: the map**, with a By model / By source / By consumer switch

```text
 ORIGINAL SOURCE           IN BETWEEN (dbt)                        MODEL TABLE                 STATUS
 +--------------------+    +---------+    +---------------+        +------------------------+
 | FEC bulk downloads |~~~>| raw     |--->| stg, int, fct |------->| Independent Expend...  |  (v) Traced
 +--------------------+    +---------+    +---------------+        +------------------------+
                           +- - - - - - - - - - - - - - - +        +------------------------+
                           :  gap: nothing builds it      : - - - >| Customers              |  (x) Broken chain
                           +- - - - - - - - - - - - - - - +        +------------------------+
 +- - - - - - - - - - +                                            +------------------------+
 : no source          : - - - - - - - - - - - - - - - - - - - - - >| Regions                |  (-) No source
 +- - - - - - - - - - +                                            +------------------------+
 +- - - - - - - - - - +                                            +------------------------+
 : query can't be read: - - - - - - - - - - - - - - - - - - - - - >| Legacy Orders [SQL]    |  (?) Couldn't check
 +- - - - - - - - - - +                                            +------------------------+
 ---> recorded or read from the query      ~~~> declared      - - > gap
```

By source starts from one source and lists every model and table that reads it. By consumer starts from a report, app or tool and walks back.

**Screen 3: one table**

```text
 Supplier Scorecard   (/) Partly traced: 1 of 2 branches
 Carrier files ---> raw.shipments ---> fct_shipments ---+                          USED BY
                                                        +---> Supplier Scorecard ---> 2 measures
 rates feed (nobody declared it) - - - - - - - - - - - -+                         ---> Supply Overview, page Suppliers   AT RISK
                                                                                  ---> no catalog metric
 Built on it 4   |   Seen using it: not checked (not in a scan)   |   Declared 1 (Planning assistant, metadata)
 +- Why it matters -------------------------+   +- Owner to do: Supply Team ------------------------------+
 | 1 report page shows numbers from a feed  |   | Explain how it's loaded: declare                        |
 | nobody has declared.                     |   | feeds.contoso.example with an owner                     |
 +------------------------------------------+   +---------------------------------------------------------+
```

**Colors and cues.** The owner's palette is in section 13, answer 7; every color sits in one place, because a dark mode comes later. Every
status also has an icon and its name in words, and gaps have dashed borders, so nothing depends on color. Text contrast is tested at 4.5 to 1.

## 6. The demo data

### 6.1 FEC: every hop and its evidence

| Hop | Evidence |
|---|---|
| FEC site → 3 bulk files | **declared** in settings (recorded too, from the next load on) |
| bulk file → raw table (3) | **recorded** in `load_log.jsonl`: file name and hash |
| raw → staging (3) → intermediate (1) → marts (3) | **recorded** in the dbt manifest |
| 2 seeds → 2 marts | **recorded** in the dbt manifest; the files are in git |
| mart → Parquet file (3) | **recorded** in the new `data/export_record.json` |
| Parquet file → Power BI table (3) | **read from the query** |
| table → 6 measures | **read from the DAX** |
| measure → 5 catalog metrics | the signed links; the sixth measure is signed as supporting |
| model → report → page | `definition.pbir`; fields per visual once the page has visuals |

### 6.2 Made-up additions

- **Contoso Sales stays exactly as it is.** Its missing parts come from new records: a small made-up manifest and load log in
  `fixtures/lineage/contoso/`. `dbo.Orders` is built and loaded, `dbo.Returns` and `dbo.Customer` aren't.
- **A new model, Contoso Supply** (8 tables), with a two-page report on disk, in `lineage.extra_folders`.
- **A second organization, Contoso Coffee,** in `fixtures/lineage/second_org/`: a Snowflake-style warehouse, no dbt, its own load record with
  different field names, one declared share. It holds a settings file and data only.

**The acceptance test:** Contoso Coffee runs from its settings alone and gives 1 Traced, 1 Declared source, 1 Broken chain and 1 Couldn't
check. A safety check also proves that no code under `scripts/` contains a warehouse, source or team name from either made-up
organization's lineage settings.

### 6.3 Expected results: model files

| Model | Table | Status | Reason |
|---|---|---|---|
| FEC | Independent Expenditures | Traced | 2 branches: the FEC file, and the `filing_reviews` seed |
| FEC | Candidates | Traced | the FEC candidate file |
| FEC | Committees | Traced | 2 branches: the FEC committee file, and the `committee_interest_groups` seed |
| Contoso Sales | Sales | Partly traced | `dbo.Orders` traced; nothing builds `dbo.Returns`. Native SQL |
| Contoso Sales | Returns | Partly traced | through Sales, the same 2 branches. Native SQL |
| Contoso Sales | Customers | Broken chain | reached `dbo.Customer`; nothing builds it |
| Contoso Sales | Targets | Broken chain | a file in a personal location, masked |
| Contoso Sales | Regions | No source | typed in |
| Contoso Sales | Date | No source | calculated from nothing else |
| Contoso Sales | Metrics | No source | calculated from nothing else |
| Contoso Sales | Time Intelligence | No source | a calculation group |
| Contoso Sales | Legacy Orders | Couldn't check | a stored procedure. Native SQL |
| Contoso Sales | Partner Feed | Couldn't check | unknown function `Contoso.Feed` |
| Contoso Supply | Shipments | Traced | a dbt mart, from a recorded load |
| Contoso Supply | Stock Levels | Traced | 2 dbt models merged |
| Contoso Supply | Open Orders | Traced | native SQL on `dbo.Orders` |
| Contoso Supply | Supplier Scorecard | Partly traced | a dbt model merged with a feed nobody declared |
| Contoso Supply | Exchange Rates | Declared source | a web feed, declared with an owner |
| Contoso Supply | Suppliers | Declared source | a file on the team share, labelled "Shared file area (SFA)" |
| Contoso Supply | Sales Customers | Broken chain | reads the model Contoso Sales, whose Customers table is broken |
| Contoso Supply | Old Stock | Couldn't check | a warehouse with no reader |

Totals: 21 tables: 6 Traced, 3 Partly traced, 2 Declared, 3 Broken, 4 No source, 3 Couldn't check. R-051: 12 passed, 6 failed, 3 not checked.
Built on native SQL: 4. Personal locations: 1.

**How known:** I ran today's reader on FEC and Contoso Sales for the kinds of source. The statuses are worked out by hand.

### 6.4 Expected results: scanned models (commit 3)

| Model | Table | Status | Reason |
|---|---|---|---|
| Finance Model | Revenue, Customer | Declared source (2) | FinanceDW's `dbo` tables, declared as the finance system |
| Finance Model | Date | No source | a generated list of dates (needs a short list of known generator functions) |
| Sales Model | Orders, Product | Couldn't check (2) | no reader for that warehouse |
| Budget Model | Budget, CostCentre | Couldn't check (2) | no reader for that warehouse |
| Campaign Spend Upload | fec_ie_2024 | Broken chain | a file in a personal OneDrive, masked |
| Marketing Model | (the whole model) | Couldn't check | Microsoft couldn't read its schema |

Rows: 3 passed, 1 failed, 5 not checked. Finance Model also gets a note: it reads the dataflow Customer Cleanup, and the scan doesn't say
which table does. The made-up scan doesn't change until commit 5, so model-to-model in the scan is tested in memory only.

## 7. Not checked, never a quiet pass

| When | What shows |
|---|---|
| No dbt manifest, or one that can't be trusted | every table that needs it: couldn't check, with "run dbt parse" |
| A load or export record that is missing or can't be read | couldn't check, not broken: we couldn't look |
| A record line that names no table | skipped and counted ("1 of 4 load records names no table") |
| An unknown function, connection type or SQL we can't parse | couldn't check, even when the table's other branches are fine |
| `SELECT *` | the tables are traced, columns aren't claimed |
| No saved scan, or one older than `full_scan_every_hours` | every downstream list from it is not checked. A scan you name by its run ID is judged as of its own time |
| No activity capture, or missing days | "not captured", never 0 |
| A lineage switch turned off | "not checked", as for every other rule |

A table with one good branch and one that couldn't be checked is **Partly traced**, which fails. Its reason says the other branch wasn't read.

## 8. Safety checks, tests, docs

**17 new safety checks, in a new group `lineage`:**

| Commit | Check |
|---|---|
| 1 | the client sends the activity call only as approved: GET, one day, inside the window, only its own next token |
| 1 | no person field reaches a saved capture, the output or an error, with made-up people planted in every field, known or not |
| 1 | the capture refuses CI and offline mode before `.env` is read |
| 1 | a partial or missing day never counts as complete or as zero |
| 2 | an unknown function, warehouse, record or loop is never Traced |
| 2 | every source of a merged table is followed: a bad second branch is never hidden |
| 2 | a personal path is never shown, hashed, labelled or declared; tokens in a URL never appear |
| 2 | the lineage code has no network import, opens no data file and loads nothing from the AI side |
| 2 | the same inputs give byte-identical graphs, whatever the order they are read in |
| 2 | a second organization works from settings alone, and no organization's warehouse, source or team names are in the code |
| 3 | reports are joined across workspaces, app copies count once, and unseen reports are always named as such |
| 3 | built on, seen and declared are never added together |
| 3 | report files: only allow-listed files are opened, and no filter value is kept |
| 3 | `--scan-counts` prints numbers and fixed words only, with distinctive names planted everywhere |
| 4 | the HTML makes no request: no outside address, and the content policy is there |
| 4 | names in the HTML and SVG are escaped, so a table name can't run as code |
| 4 | the committed SVG holds only a public model, with no path, person or database name |

**Checks that change:** the client's call list, the C5 file allow-list (report files), and "the Status screen only reads" (one more store).

**Claude's own checks of what a build writes use a temporary folder, never `scans/`** (the owner's rule, 2026-12-23), so "never open
`scans/`" needs no exception.

**Tests:** each status and each mix of branches; merges, appends, nested queries, two servers, a loop, the depth limit; one, none and two dbt
matches; the database name changing as it does in CI; Windows and Linux line endings; an empty activity page with a next token; overlapping
captures; every row of section 6. No fixed date is compared with the clock. I check the view in the built-in browser from a throwaway
project, never from `scans/`.

**Docs:** new `docs/lineage.md` (for an owner), a new section 9h in the trial tenant doc, and changes to `docs/model_checks.md`,
`docs/model_drafting.md` (finding 2), `docs/plans/connectors.md`, `README.md` (the SVG) and `CLAUDE.md`.

**The `CLAUDE.md` ground rule that changes, for your yes:** the list of calls the Power BI client may make (sign-in, the four
scanner calls and the seven tenant calls) gains "and, from L1, the read-only activity events call, whose person fields are dropped before
anything is saved".

## 9. Your run

The trial ends about **Jan 5** and the secret about **Jan 7**. The plan is one evening of clicking, then 20 minutes of captures **the same
evening**, about two hours after the clicking, and again a day or more later. Overlaps never double count. Finish by **Saturday, January 2**.

**The clicking doesn't need any code**, so you can do steps 1 to 4 as soon as this plan is approved.

### Evening 1: make something to see

**1. Visuals (10 minutes, helps the demo most).** Open `powerbi\FEC.pbip` in Desktop. On Page 1 add a card with *Total Independent Expenditures*, a bar
chart by `Candidates[party]`, a table by `Committees[committee_name]`, and a card with *Share of Spending Opposing*. Rename the page
"Spending overview". Save and close. Then:

```powershell
git status --short
```

Expect changes only under `powerbi/FEC.Report/`. If a file under `FEC.SemanticModel` changed, don't publish; tell me. Leave the changes
uncommitted; they go into commit 3.

**2. Publish.** Desktop → Publish → *Finance Sandbox*. Don't set up a refresh: the data is already inside, and it is public FEC data. In the
Service, open the report → File → Save a copy → into *Sales Demo*, as "FEC thin report". That gives a report in another workspace than its model.

**3. An app.** Publish an app from *Finance Sandbox* to yourself only.

**4. Use it on purpose.** Write down roughly how often you did each, so we can compare:

- open each report three times, and open one from the app
- export one visual's data, and export one report to PDF
- Analyze in Excel, and refresh the pivot table once
- subscribe yourself to one report
- share one report with yourself or a test user

Skip Copilot: as far as I know it needs a paid capacity.

### The same evening, about two hours later: capture (needs commit 1)

Then repeat step 9 at least `settle_hours` after the UTC day of your last use ends: the last days settle, and late events are picked up.

**5. Switch the adapter.** In `governance\organization.yml` set `adapters.service_scanner: powerbi_admin_api` and save without formatting. Then:

```powershell
$env:PYTHONUTF8 = "1"
```

```powershell
Remove-Item Env:COUNTERSIGN_OFFLINE -ErrorAction SilentlyContinue
```

**6. Dry runs.** No call is made. Check that the activity call matches section 2.1.

```powershell
python scripts\scan_service.py --dry-run | Out-File -Encoding utf8 l1-01-scan-dry.txt
```

```powershell
python scripts\scan_service.py --activity --dry-run --days 28 | Out-File -Encoding utf8 l1-02-activity-dry.txt
```

**7. The full scan.** Lineage is already on in the settings. Expect at least 1 more model and 3 more reports than before, app copy included.

```powershell
python scripts\scan_service.py --live | Out-File -Encoding utf8 l1-03-scan.txt
```

**8. The tenant capture**, for the app.

```powershell
python scripts\scan_service.py --tenant --live | Out-File -Encoding utf8 l1-04-tenant.txt
```

**9. The activity log**, 28 days. Expect about 28 calls or a few more.

```powershell
python scripts\scan_service.py --activity --live --days 28 | Out-File -Encoding utf8 l1-05-activity.txt
```

**10. What came back:** names of activities and field shapes, never a value.

```powershell
python scripts\scan_service.py --activity --activity-names | Out-File -Encoding utf8 l1-06-activity-names.txt
```

```powershell
python scripts\scan_service.py --activity --compare-fixture | Out-File -Encoding utf8 l1-07-activity-shape.txt
```

```powershell
python scripts\scan_service.py --compare-fixture | Out-File -Encoding utf8 l1-08-scan-shape.txt
```

**11. Tidy up.** Set the adapter back to `fixture`, then check that `organization.yml` isn't listed:

```powershell
git status --short
```

Move the `l1-*.txt` files to `Requirements\` and tell me they are there. **Keep `scans\` as it is.** Remove the app, the reports and the secret
whenever you like after this.

### Later, with no tenant (after commit 3)

```powershell
python scripts\scan_service.py --list
```

Take the run ID of the newest `powerbi_admin_api` scan (without one, the made-up scan is counted):

```powershell
python scripts\scan_lineage.py --scan-counts RUN_ID | Out-File -Encoding utf8 l1-09-scan-counts.txt
```

### If you run out of time

| Skip | What it costs |
|---|---|
| 1 visuals | the demo's "Used by" shows an empty page. You can do it any time: no tenant needed |
| 2 publish | no real model beside the CSV one, and no real report in another workspace |
| 3 app, 8 tenant capture | app copies stay tested on the December scan and made-up data |
| 4 some kinds of use | those activity names stay unconfirmed and show as "not mapped" |
| 7 the scan | the December scan is used instead; its counts are older |
| **9 and 10 the activity log** | **the one thing that can't be repeated.** Names and fields stay as documented, never seen, and commit 5 marks them so |

**If you miss the date completely,** L1 still finishes: everything runs on made-up data, and the December scan still gives real counts.
The activity part would be labelled "not yet proven on a real tenant". A paid Pro month later could close that, if you want it.

## 10. Requirements

You update the document; these are proposals. The new numbers follow R-095, the highest I found.

| Requirement | Proposed text or note |
|---|---|
| R-051 | note: "L1: each table traced across dbt, load and export records and other models, or flagged; every source of a merged table followed. Warehouse readers not built" |
| R-064 | stays in spec. Note: "L1: the graph and the forward walk exist; detecting changes, flagging owners and drafting not built" |
| R-090 | note: "lineage to the source can come from L1's graph" |
| R-092 | "lineage views come in a later phase" becomes "lineage view built in L1 (a self-contained page; the web app later)" |
| **R-096** (new, must) | "Show what uses every Power BI item, in three kinds of evidence kept apart: built on it (exact), seen using it (counts from the activity log, never people), and declared. Every list says what it couldn't see" |
| **R-097** (new, must) | "Organizations declare original sources that have no history of their own, each with an owning team, and label connection types. A personal location can never be declared or labelled as shared" |
| **R-098** (new, should) | "Organizations declare consumers Countersign can't see (catalogs, BI tools, AI agents), each as a data or metadata consumer with an owning team" |
| **R-099** (new, should) | "Owners act on a lineage gap: add the link, explain the load, or accept it as an exception. Each decision is signed by a person and kept in the ledger" |

## 11. Commits

| Commit | Contents | When |
|---|---|---|
| **1. Activity capture** | the call, `--activity`, the store, the fixture, 4 safety checks, setup section 9h | built by Dec 29 |
| **2. Graph, upstream** | the all-sources reader, statuses, settings, records, owners, `--build` and `--checks`, Contoso Supply and Contoso Coffee, the drafting-level fix | January |
| **3. Service side and downstream** (built) | scanned models, report files, reports, apps, use, at risk, `--scan-counts`, your FEC visuals, and everything deferred from commit 2 (the list below) | January |
| **4. The view** (built) | HTML, the FEC SVG in the README, the Status section | January |
| **5. Your real run** (built) | counts only, activity names settled, the fixture corrected to the real shapes | after your captures |

**Deferred from commit 2 to commit 3, all built there** (the owner's note, 2026-12-23: nothing deferred gets lost):

- `lineage.report_folders`: report files on disk
- `lineage.consumers`: declared consumers
- Contoso Supply's two-page report on disk
- owner step: the workspace's `owning_teams`
- owner step: "an owner is set in the catalog"

This is your split. Only commit 1 has a deadline. Commit 5's activity corrections can come earlier if commit 3 is still open. Each commit
stages named files only, never your local `organization.yml` line, `Requirements\` or your note in `service_scan.md`.

## 12. Risks

1. **The activity call has never run on a real tenant.** A wrong format gives a refusal, not wrong data. That's why the capture has to run while there is time
   to fix it and try again.
2. **Some events may arrive late.** Capture the same evening and again a day later: overlaps never double count.
3. **Reading M is never complete.** Real queries will use functions we don't know. They show as couldn't check, and `--scan-counts` tells us how many.
4. **For a real warehouse, L1 mostly says couldn't check** until L2, unless the organization has dbt or load records. Say so in a demo.
5. **"Declared" can be abused** to turn everything green. Declared sources keep their own status and count, and never show as Traced.
6. **The HTML can hold a tenant's names.** It is git-ignored, but it is one file that is easy to email. It says so at the top when it isn't all public.
7. **Commit 2 is the largest.** If it grows too much, Contoso Coffee and the owners move to a commit of their own.

## 13. The owner's answers (2026-12-23)

1. **The activity events call in section 2.1: yes, exactly as written.** Microsoft's public pages may be read, sending nothing from the repo.
   A capture can run the same evening, about two hours after the clicking, and again a day or more later.
2. **Six statuses, "traced to the table" as a reason, and a warehouse with no reader is couldn't check: yes.**
3. **Names and files: yes.** `scripts/scan_lineage.py`, `lineage_graph.py` and siblings, `scans/lineage/`; the existing `lineage.py` left alone.
4. **dbt matching by warehouse, schema and name, with C5's name link only a hint: yes.**
5. **No DuckDB reader in L1: yes.**
6. **Downstream rules: yes.** No new personal-workspace setting, no count of different people, daily counts kept 90 days, and "at risk" kept
   apart from "possibly at risk".
7. **HTML plus a committed FEC SVG, with a line in Streamlit: yes.** Palette "H + clay":

   | Use | Color |
   |---|---|
   | Brand, teal slate | `#3f6a76` |
   | Sage, for traced / signed / passed, on white | `#5f8a6e` |
   | Light sage, fills | `#b3d3be` |
   | Clay, for accents and the signature | `#b8715a` |
   | Light clay, fills | `#f2c9b4` |
   | Body text | `#24343a` |
   | Muted text | `#56676c` |
   | Panel background | `#eef2f1` |
   | Amber, for couldn't check / not checked | text `#87501f` on `#f7ebdf` |

   Claude picks the broken-chain and no-source colors to fit. The 4.5 to 1 contrast test stays, and every color sits in one place.
8. **Owner actions as text in L1, signed in a later step: yes.**
9. **New made-up model Contoso Supply, second organization Contoso Coffee, Contoso Sales unchanged: yes.**
10. **Lineage results in their own store: yes.**
11. **The drafting-level fix (finding 2): yes, in commit 2,** as its first part, with its own test showing the suggestion only ever gets stricter.
12. **FEC owner name: "Data team".**
13. **Five commits, commit 1 built by Dec 29 and the captures by Jan 2: yes.**

**Also approved:** the `CLAUDE.md` ground rule in section 8. The owner keeps `scans\` until commit 5 is done, and the setup doc says so from commit 1.
