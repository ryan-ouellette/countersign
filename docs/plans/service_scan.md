# Plan: read-only Power BI Service scan (Connectors step C1)

Status: **approved 2026-12-03, split into C1a and C1b** (answers at the end). **C1a and C1b built**; the first live scan ran complete on 2026-12-08, C1c (identities inside text, `docs/plans/service_scan_identities.md`) is built, and changed-only scans are C2 (`docs/plans/service_scan_changed.md`). Phase outline:
`docs/plans/connectors.md`.

Requirements: R-073 (read-only scan through the admin scanner APIs), R-072 (a rule that can't run shows "not
checked"), R-037 (identities classified, never sent to AI), R-051 (lineage from the scan), N-013 (scale).
Principles 4 (identities stay out of AI) and 7 (the customer owns its data).

## In one paragraph

Countersign gets a fourth adapter, `adapters.service_scanner`, with three values: `none`, `fixture` (a made-up
tenant shipped in the repo) and `powerbi_admin_api` (Microsoft's admin scanner APIs). A new command,
`scripts/scan_service.py`, lists the tenant's workspaces, asks Power BI to scan them in batches of 100,
waits, downloads the results and saves one JSON file per run in a git-ignored `scans/` folder. Each saved
scan records which parts it has (users, schema, expressions, lineage, data sources) and which are missing and
why, so later rules can say "not checked" instead of "passed". People's names and emails in the scan are
marked restricted. Nothing in the scan goes to AI in this step. The only network code is one new module that
can make exactly five calls, refuses in CI and offline mode, and is tested with a stand-in transport and the
network blocked. No rules run on the scan yet.

## 1. The phase, and where this step sits

See `docs/plans/connectors.md` (C1 to C8). This plan is C1 only. Changed-only scans (`modifiedSince`) are C2,
because they need a merge of partial scans into the last full scan, which is its own design; the full scan
stores its start time so C2 can begin from it.

## 2. The adapter setting

`governance/organization.yml` (the demo) gets one adapter line and one small block:

```yaml
adapters:
  identity: git_signers
  ledger_store: jsonl
  ai_providers: [claude, gemini, ollama]
  service_scanner: fixture                 # built: none, fixture, powerbi_admin_api. fixture is the made-up
                                           # tenant in fixtures/powerbi_service/ (no network). powerbi_admin_api
                                           # reads a real tenant, read only; its sign-in values stay in .env
  semantic_model_platform: dbt
  ...

service_scan:                              # what the Service scan asks Power BI for (adapters.service_scanner)
  lineage: true                            # upstream dataflows and models, data source IDs (R-051)
  datasource_details: true                 # connection type, server, database (R-079, R-080)
  dataset_schema: true                     # tables, columns, measures (R-074, R-047)
  dataset_expressions: true                # DAX, Power Query (M) and RLS filters: confidential, never sent to AI
  artifact_users: true                     # people and groups with access: restricted, never sent to AI (R-037, R-078)
  exclude_personal_workspaces: true        # leave out people's "My workspace"
  exclude_inactive_workspaces: true
  keep_runs: 30                            # saved scans kept in scans/service/; older ones are deleted
```

The starter template is the same except `service_scanner: none` (an organization turns the scan on when it has
set up the service principal) and a comment that `fixture` is for demos and tests only.

Rules, in `countersign_core/settings.py` and `check_settings.py`, like the other adapters:

- Missing key, unknown value, wrong type: the program stops and lists the problem. No fallback.
  Example: `adapters.service_scanner: unknown adapter "powerbi"; built: none, fixture, powerbi_admin_api`.
- Only `scan_service.py` and the Status screen read it, through `load_setting`. No environment variable or
  command option can change the adapter.
- **`none` means no Service scan.** The scan access is missing with the reason "no Power BI Service scan is
  configured (adapters.service_scanner is none)". Every later Service rule shows "not checked" with that reason;
  none can pass. `scan_service.py` says so and exits 1.
- The `service_scan` options are a ceiling: a command option can turn one off for a run (`--no-users`), never on.

## 3. What the scan calls, and only those

| # | Call | Method and path | Limit (Microsoft, Dec 2026) | Why |
|---|---|---|---|---|
| 1 | Sign-in | `POST https://login.microsoftonline.com/{tenant}/oauth2/v2.0/token`, client credentials, scope `https://analysis.windows.net/powerbi/api/.default` | n/a | Get a token |
| 2 | Modified workspaces | `GET /v1.0/myorg/admin/workspaces/modified?excludePersonalWorkspaces=…&excludeInActiveWorkspaces=…` (no `modifiedSince`: every workspace) | 30 per hour | List workspace IDs |
| 3 | Start a scan | `POST /v1.0/myorg/admin/workspaces/getInfo?lineage=…&datasourceDetails=…&datasetSchema=…&datasetExpressions=…&getArtifactUsers=…`, body `{"workspaces": [up to 100 IDs]}` | 500 per hour, 16 at once | Ask for one batch |
| 4 | Scan status | `GET /v1.0/myorg/admin/workspaces/scanStatus/{scanId}` | 10,000 per hour | Wait for the batch |
| 5 | Scan result | `GET /v1.0/myorg/admin/workspaces/scanResult/{scanId}` | 500 per hour; kept 24 hours | Download the batch |

Calls 2 to 5 go to `https://api.powerbi.com`. `getInfo` is a POST but reads only: it starts a scan job.

**The allow-list** lives in one place, `ALLOWED_CALLS` in the new `scripts/powerbi_admin_api.py`: five entries
of (method, host, path pattern, allowed query keys). The one function that sends a request checks the call
against the list before anything touches the network; anything else (another path, PUT, PATCH, DELETE, an extra
query key) raises `NotAllowedCall` and nothing is sent. A safety check reads the module's code to prove there
is one sending function and every URL comes from the list.

**Query options, my recommendation for each** (all five on in the demo; an organization can switch any off):

| Option | Default | Recommendation |
|---|---|---|
| `lineage` | on | Needed for R-051 and the later lineage rules. Low risk: IDs and links |
| `datasourceDetails` | on | Needed for R-079 and R-080. Server and database names are **confidential** |
| `datasetSchema` | on | Tables, columns, measure names, summarize settings (R-074). Names and descriptions are unclassified, so they count as confidential (`unclassified_as`) |
| `datasetExpressions` | on | DAX, M and RLS filter text. It can hold server names, hard-coded emails and filter values. **Measure DAX and M are confidential; RLS `filterExpression` is restricted**, because R-077 exists precisely because those filters often hold people's addresses. Restricted never reaches any AI (the ceiling can never be restricted). Kept, because R-077 and R-051 need it |
| `getArtifactUsers` | on | **I agree with your view.** R-078 needs who has Admin, Member or Contributor, and R-076 needs role members. Every person field is **restricted** (section 9). One caution: Microsoft says item-level `users` lists are being retired in favour of this option, and the docs spell it two ways (`getArtifactUsers`, once `getArtifactUser`); we send the plural, and the parts record (section 6) catches it if users come back empty |

## 4. Sign-in and secrets

- A service principal (app registration) with a client secret, read from `.env` only:
  `POWERBI_TENANT_ID`, `POWERBI_CLIENT_ID`, `POWERBI_CLIENT_SECRET`.
- `powerbi_admin_api.py` reads these three keys and nothing else from `.env`, its own small reader (the
  scanner must not import the AI gateway). It never prints, logs or saves a value.
- **Missing value: stop before any call.** All three are checked first; the message names every missing key
  and never shows a value; no scan file is written. Example:

  ```
  Power BI scan stopped before any call: POWERBI_CLIENT_SECRET is missing from .env.
  Add it (see docs/powerbi_setup.md, step 3). Nothing was scanned and no scan file was written.
  ```

- The token lives in memory only, inside the client object, whose `repr` hides it. Error messages carry the
  HTTP status and Microsoft's error code only, never a response body, a header or the request.
- Before a scan file is written, the store checks that no text in it equals the client secret or the token, and that nothing looks like a bearer token (`eyJ…` with two dots). A hit refuses to save.
- Sign-in failures stop the whole run: 400 or 401 from sign-in says "sign-in refused: check the tenant ID,
  client ID and secret in .env, and that the secret hasn't expired"; 401 or 403 from Power BI says "the service
  principal isn't allowed to use read-only admin APIs: see docs/powerbi_setup.md, steps 4 and 5".
- Certificate or secret: see Questions for me (Q2).

## 5. Tenant setup checklist (becomes `docs/powerbi_setup.md`)

Checked against Microsoft Learn on 2026-12-03:
[Enable service principal authentication for admin APIs](https://learn.microsoft.com/en-us/fabric/admin/enable-service-principal-admin-apis),
[Set up metadata scanning](https://learn.microsoft.com/en-us/fabric/admin/metadata-scanning-setup),
[Metadata scanning overview](https://learn.microsoft.com/en-us/fabric/governance/metadata-scanning-overview),
[WorkspaceInfo PostWorkspaceInfo](https://learn.microsoft.com/en-us/rest/api/power-bi/admin/workspace-info-post-workspace-info),
[GetScanStatus](https://learn.microsoft.com/en-us/rest/api/power-bi/admin/workspace-info-get-scan-status),
[GetScanResult](https://learn.microsoft.com/en-us/rest/api/power-bi/admin/workspace-info-get-scan-result),
[GetModifiedWorkspaces](https://learn.microsoft.com/en-us/rest/api/power-bi/admin/workspace-info-get-modified-workspaces).

1. **Entra ID: register an app** (single tenant). Add a client secret with a short expiry. Note the tenant ID
   and client ID.
2. **API permissions: none for Power BI.** The app must have **no admin-consent-required Power BI or Fabric
   permissions**, and must **not** have `Tenant.Read.All` or `Tenant.ReadWrite.All` (those are for delegated
   tokens only; with them a service principal call fails). Check under Enterprise applications → the app →
   Permissions.
3. **`.env`:** put the three values in `.env` on the machine that runs the scan.
4. **Entra ID: a security group** of type Security (for example `Countersign scanners`), with the app as its
   only member.
5. **Fabric admin portal → Tenant settings → Admin API settings** (needs a Fabric administrator):
   - **Service principals can access read-only admin APIs**: Enabled, Specific security groups → the group.
   - **Enhance admin APIs responses with detailed metadata**: Enabled (tables, columns, measures).
   - **Enhance admin APIs responses with DAX and mashup expressions**: Enabled (needs the previous one).
   - Leave **Service principals can access admin APIs used for updates** off. Countersign never needs it.
6. Wait for the settings to apply (Microsoft says up to 15 minutes), then run
   `python scripts/scan_service.py --dry-run`, then the scan.

Metadata scanning needs no special license. Countersign needs no capacity and no workspace role.

## 6. "Not checked": the parts record (R-072)

Each saved scan has a `parts` block. A part is `present`, `partial` (some items lack it, with which and why)
or `missing` (with why). How each is worked out, by code, from what came back:

| Part | Missing when |
|---|---|
| `workspaces` | a batch failed or timed out (the run is then incomplete) |
| `artifact_users` | not requested, or requested but no workspace came back with a `users` list |
| `dataset_schema` | not requested, or requested but no semantic model came back with `tables` (tenant setting "detailed metadata" off). Partial when some models carry `schemaRetrievalError` or `schemaMayNotBeUpToDate` |
| `dataset_expressions` | not requested, or no measure has `expression` and no table has `source` (tenant setting "DAX and mashup expressions" off) |
| `lineage` | not requested |
| `datasource_details` | not requested, or `datasourceInstances` absent while models list `datasourceUsages` |

Example, a tenant with the detailed-metadata setting off:

```json
"complete": true,
"parts": {
  "workspaces":          {"status": "present"},
  "artifact_users":      {"status": "present", "sensitivity": "restricted"},
  "dataset_schema":      {"status": "missing",
                          "reason": "requested, but none of 4 semantic models came back with tables. Turn on the tenant setting 'Enhance admin APIs responses with detailed metadata' (docs/powerbi_setup.md, step 5)"},
  "dataset_expressions": {"status": "missing", "reason": "needs dataset_schema"},
  "lineage":             {"status": "present"},
  "datasource_details":  {"status": "present"}
}
```

`complete` is about the run (every batch came back); `parts` is about what Power BI included. A later rule
declares the parts it needs, for example R-077 needs `dataset_schema` and `dataset_expressions`. This step adds
the plumbing: `rules.Access` gets one member per part (`SERVICE_SCAN_USERS`, `SERVICE_SCAN_SCHEMA`,
`SERVICE_SCAN_EXPRESSIONS`, `SERVICE_SCAN_LINEAGE`, `SERVICE_SCAN_DATASOURCES`, beside the existing
`SERVICE_ADMIN_SCAN`), and `service_access(scan) -> AccessReport` maps the record onto them. No scan, an
incomplete scan, or adapter `none` gives no Service access at all. A `partial` part counts as missing for now
(the later rule step can decide per item). `rubric.yml` is not touched, so the rubric hash stays the same.

## 7. Limits and resilience (N-013)

- **Batches** of at most 100 workspace IDs. 2,000 workspaces = 20 `getInfo` + 20 `scanResult` calls, well
  inside the hourly limits.
- **A rate keeper per call type** with the documented limits less 10% headroom (getInfo 450 per hour,
  scanResult 450, modified 27, scanStatus 9,000) and at most 16 calls in flight (setting it lower is a code
  constant; default 8). When a budget is used up, the scan waits rather than calls.
- **429:** wait for `Retry-After` (seconds, capped at 10 minutes), up to 5 tries, then that batch fails.
  **5xx or a network error:** wait 5, 10, 20, 40 seconds, then the batch fails.
- **Polling:** scanStatus every 5 seconds rising to 30; only `Succeeded` means done. Microsoft documents
  `NotStarted` and `Succeeded`; anything else keeps polling until the batch deadline (15 minutes), then the
  batch fails. A status that says it failed fails the batch at once.
- **Per-request timeout:** 60 seconds.
- **A failed batch never looks like success.** The run is saved with `"complete": false`, the failed batch's
  workspace IDs and the reason. Later rules get no Service access from an incomplete scan. The command exits 1.
- **Auth errors stop everything** (no point retrying 400 batches with a bad secret).
- The `scanResult` is fetched straight after `Succeeded` (results expire after 24 hours).
- Concurrency uses the standard library (`concurrent.futures`, `urllib.request`): **no new dependencies.**

## 8. Where scan results live

- **Not in the ledger.** The ledger holds only decisions people make; its closed field list already keeps
  machine output out.
- **Folder:** `scans/service/`, one file per run, **git-ignored as a whole** (`scans/` in `.gitignore`), fixture
  runs included, so one rule covers everything and no customer metadata can be committed by mistake. The store
  refuses to write to a path git doesn't ignore.
- **The fixture tenant is committed** as input, under `fixtures/powerbi_service/contoso/`: `modified.json`,
  `scan_result.json` (the full tenant, in Microsoft's documented shape) and `tenant_settings.json` (which settings
  the made-up tenant has on). The fixture adapter answers each batch from it and leaves out what the tenant
  settings or options say Power BI would leave out, so the same parts code runs as for a real tenant.
- **Run names:** `20261204T143005Z-fixture-3f9a1c` (start time in UTC, adapter, 6 random hex). Sorting the
  names sorts by time.
- **Format:** JSON, written to a temporary file and renamed, so a crash never leaves half a file:

  ```json
  {
    "scan_format": 1,
    "run_id": "20261204T143005Z-fixture-3f9a1c",
    "adapter": "fixture",
    "stand_in": true,
    "started_at": "2026-12-04T14:30:05Z",
    "finished_at": "2026-12-04T14:30:05Z",
    "options": {"lineage": true, "datasource_details": true, "dataset_schema": true,
                "dataset_expressions": true, "artifact_users": true,
                "exclude_personal_workspaces": true, "exclude_inactive_workspaces": true},
    "complete": true,
    "batches": [{"workspaces": 3, "status": "Succeeded"}],
    "parts": {"...": "section 6"},
    "counts": {"workspaces": 3, "semantic_models": 4, "tables": 11, "columns": 58, "measures": 23,
               "roles": 3, "reports": 5, "dataflows": 1, "data_sources": 4, "people": 6},
    "sensitivity": {"default": "confidential", "restricted_fields": ["users", "roles[].members", "..."]},
    "result": {"workspaces": [], "datasourceInstances": [], "misconfiguredDatasourceInstances": []}
  }
  ```

- **Kept:** the newest `service_scan.keep_runs` runs (30 in the demo). Pruning deletes only files in
  `scans/service/` whose names match the run pattern, never the newest complete run.
- **Counts** are computed by code from `result` when saving, and every place that shows a count (command
  output, Status screen, exposure report) reads them from the saved file. No AI touches them.

One workspace from the fixture (people's addresses written as placeholders; see Q1):

```json
{
  "id": "0f6a1c2e-1111-4a0b-9c11-000000000001",
  "name": "Sales Analytics",
  "type": "Workspace",
  "state": "Active",
  "isOnDedicatedCapacity": false,
  "users": [
    {"displayName": "Analyst One", "emailAddress": "{person:analyst1}", "identifier": "{person:analyst1}",
     "groupUserAccessRight": "Admin", "principalType": "User"},
    {"displayName": "Sales Readers", "identifier": "00000000-2222-4a0b-9c11-000000000002",
     "groupUserAccessRight": "Viewer", "principalType": "Group"}
  ],
  "datasets": [{
    "id": "5b3e9d10-3333-4a0b-9c11-000000000003",
    "name": "Finance Model",
    "configuredBy": "{person:developer1}",
    "targetStorageMode": "Abf",
    "tables": [{
      "name": "Revenue",
      "columns": [{"name": "Amount", "dataType": "Double", "isHidden": false, "summarizeBy": "Sum"},
                  {"name": "CustomerID", "dataType": "Int64", "isHidden": false, "summarizeBy": "Sum"}],
      "measures": [{"name": "Total Revenue", "expression": "SUM(Revenue[Amount])", "isHidden": false}],
      "source": [{"expression": "let Source = Sql.Database(\"sql01.contoso.example\", \"FinanceDW\") in Source"}]
    }],
    "roles": [{"name": "Region Managers", "modelPermission": "Read",
               "members": [{"memberName": "{person:manager1}", "memberType": "User", "identityProvider": "AzureAD"}],
               "tablePermissions": [{"name": "Revenue", "filterExpression": "[Region] = \"West\""}]}],
    "datasourceUsages": [{"datasourceInstanceId": "9c7d2b40-4444-4a0b-9c11-000000000004"}]
  }],
  "reports": [{"id": "7a1b2c3d-5555-4a0b-9c11-000000000005", "name": "Sales Overview",
               "datasetId": "5b3e9d10-3333-4a0b-9c11-000000000003", "reportType": "PowerBIReport"}]
}
```

The fixture deliberately includes things later rules must catch: an individual (not a group) as a role member,
an empty role, a hard-coded address in a filter, `CustomerID` summarized as Sum, a model with a schema error,
and a personal workspace that the exclude option must drop.

## 9. Sensitivity and the gateway

- **Default:** everything in a scan is **confidential** (the organization's `unclassified_as`).
- **Restricted, by a fixed list in code** (`countersign_core/service_scan.py`, `PERSON_FIELDS`): every `users`
  list, `displayName`, `emailAddress`, `identifier`, `graphId`, role `members` (`memberName`, `memberId`),
  `configuredBy`, `createdBy`, `modifiedBy` and their IDs, and RLS `filterExpression`. Restricted can never
  reach any AI: no ceiling may be restricted, and the toggles that could later loosen this for role names
  (`toggles.role_names_to_ai`) are not built and must stay false.
- **Nothing from the scan goes to AI in this step.** No scan module imports `ai_gateway.py` or the MCP server,
  and the MCP server gets no scan tool. A safety check proves both. When C6 sends scan metadata to AI, it goes
  through the gateway as new pieces with their levels, with person fields stripped before they become pieces.
- **`mcp_sources`: no entry, now or in C1 to C5.** That list is for MCP servers Countersign calls as a client;
  the scan is a REST call outside the AI path. It changes only if a later step reads Power BI through an MCP
  server.
- **Policy fingerprint: unchanged at `86981843dfb0b0b4`.** It covers `ai_policy.yml` and the `sensitivity`
  block only. This step edits neither; the new `adapters.service_scanner` line and `service_scan` block sit
  outside both. The existing pin check proves it.

## 10. The command

`scripts/scan_service.py` (from the project root):

```
python scripts/scan_service.py                 # scan with the adapter in organization.yml
python scripts/scan_service.py --dry-run       # show what it would call; no call, no .env values shown
python scripts/scan_service.py --no-users      # also --no-lineage, --no-datasource-details,
                                               #      --no-schema, --no-expressions (turn off only)
python scripts/scan_service.py --list          # saved runs, newest first, with complete/parts
python scripts/scan_service.py --show RUN_ID   # one run's summary
```

Sample output, fixture:

```
Power BI Service scan, adapter fixture (a made-up tenant, no network)
Run 20261204T143005Z-fixture-3f9a1c: 1 batch, complete
Scanned 3 workspaces: 4 semantic models (11 tables, 58 columns, 23 measures, 3 roles), 5 reports, 1 dataflow, 4 data sources
People found: 6, classified restricted (never sent to AI)
Missing parts: none. Partial: dataset_schema (1 of 4 semantic models: Marketing Model has a schema retrieval error)
Saved scans/service/20261204T143005Z-fixture-3f9a1c.json (git-ignored). Nothing was sent to AI.
```

Dry run, real adapter:

```
Dry run, adapter powerbi_admin_api: nothing will be called.
.env: POWERBI_TENANT_ID set, POWERBI_CLIENT_ID set, POWERBI_CLIENT_SECRET set
Would call, in order:
  POST login.microsoftonline.com/<tenant>/oauth2/v2.0/token        sign in (client credentials)
  GET  api.powerbi.com/v1.0/myorg/admin/workspaces/modified           excludePersonalWorkspaces=true, excludeInActiveWorkspaces=true
  POST api.powerbi.com/v1.0/myorg/admin/workspaces/getInfo            once per 100 workspaces; lineage, datasourceDetails, datasetSchema, datasetExpressions, getArtifactUsers
  GET  api.powerbi.com/v1.0/myorg/admin/workspaces/scanStatus/<id>    until Succeeded, at most 15 minutes per batch
  GET  api.powerbi.com/v1.0/myorg/admin/workspaces/scanResult/<id>    once per batch
No other call can be made (ALLOWED_CALLS in scripts/powerbi_admin_api.py).
```

`run_pipeline.ps1` gets a step after the settings check: with `fixture` it runs the scan; with `none` it says
"no Service scan configured"; with `powerbi_admin_api` it skips and says to run `scan_service.py` yourself, so a
pipeline run never reaches a tenant by surprise. CI runs the fixture scan too.

## 11. Offline and CI

- `powerbi_admin_api.py` asks `runtime.offline()` first. In CI (`CI`, `TF_BUILD`) or with
  `COUNTERSIGN_OFFLINE=1` it refuses before reading `.env` or opening a connection:
  "Offline mode is on (CI): Countersign won't reach Power BI or Microsoft sign-in." In CI this can't be turned
  off, the same as the gateway.
- The demo uses `fixture`, which has no network code at all.
- Tests of the real client inject a stand-in transport (canned status, headers, body per allowed call) and
  also replace `socket.socket` with one that raises, so a test that reached the network would fail loudly.
- The CI workflow keeps its read-only token and no secrets; a safety check confirms no `POWERBI_` variable
  is named in it.

## 12. New safety checks (a new "connectors" group; 54 → 64)

1. Only `ALLOWED_CALLS` can be called: every other path, method or query key is refused before the transport.
2. No write call exists: the list has GET plus exactly two POSTs (`token`, `getInfo`); no PUT, PATCH or DELETE
   anywhere in the module; one sending function.
3. Network code: only `load_fec.py` (www.fec.gov) and `powerbi_admin_api.py` (`api.powerbi.com`,
   `login.microsoftonline.com`) may import a network library or name a host (extends the existing check).
4. Offline and CI: with `CI=true`, the real client refuses, never opens `.env` and never reaches the transport.
5. No secret or token in output, logs or the scan file: a run with a planted secret and token, through the
   stand-in transport, including a 401 and a 429, leaves neither in stdout, stderr or the saved file.
6. Identities: every person field in the fixture scan is marked restricted; pieces built from them are withheld
   for every audience by the real gateway; no scan module imports `ai_gateway` or the MCP server.
7. A missing part makes a dependent rule "not checked": with the settings-off fixture, a sample rule that needs
   `dataset_schema` is not checked; with `none`, every Service access is missing.
8. A missing or unknown `adapters.service_scanner` stops the program.
9. `scans/` is git-ignored (`git check-ignore`), and the store refuses any other folder.
10. The fixture holds only made-up identities and hosts (`contoso.example`, placeholders), checked by pattern.

## 13. New unit tests (317 → about 365)

`tests/test_service_scan.py` (fixture and core):
- full fixture scan: counts match a hand count of the fixture; personal workspace excluded
- 250 generated workspaces make 3 batches of 100, 100, 50
- each option off removes its part and marks it "missing: not requested"
- tenant settings off (fixture variant) marks schema and expressions missing with the setting's name
- schema error on one model gives `partial` naming that model
- a failed batch gives `complete: false`, its workspace IDs and reason, exit code 1
- `service_access`: present parts become access; missing, partial, incomplete and `none` do not
- person fields restricted; RLS filter restricted; DAX, M and server names confidential

`tests/test_scan_store.py`:
- run names sort by time and carry the adapter
- the file is written whole (temp file, rename); counts read back equal counts computed
- pruning keeps `keep_runs`, never the newest complete run, never a file that isn't a run
- refuses a folder git doesn't ignore; refuses a file containing a planted secret or token-shaped text

`tests/test_powerbi_admin_api.py` (stand-in transport, socket blocked):
- each allowed call builds the exact method, URL and query; anything else raises `NotAllowedCall`
- missing `.env` keys stop before any call, naming every missing key and no value
- offline and CI refuse before `.env` is read
- 429 waits `Retry-After` (clock stubbed), then succeeds; five 429s fail the batch
- 401 at sign-in and 403 at getInfo stop the run with the setup hint
- polling: `NotStarted` → `Succeeded` fetches the result; an unknown status times out as a failed batch
- never more than 16 requests in flight; hourly budgets respected (stubbed clock)
- the token never appears in `repr`, errors or the saved file

`tests/test_settings.py` (additions): `service_scanner` missing, unknown, each built value; `service_scan` keys
and types; `keep_runs` at least 1; the template's `none`.

`tests/test_review_app.py` / status core: the scan section with no scan, a complete scan and an incomplete one.

## 14. Follow-up: the profile file

`profiles/main.fct_independent_expenditures.json`, rewritten by `scripts/profile_data.py` on every pipeline
run. Two causes: `profiled_at` changes every time, and `top_values` ties (equal row counts) come back in a
different order (today's diff swaps two vendors with 1,136 rows each, and 3-row IDs).

**Don't git-ignore it.** It is evidence the drafter cites (`profile:` IDs) and the tests copy it into their
temporary projects; CI has no database, so it must be committed. **Recommendation:** order ties by value
(`order by n desc, value`), and write the file only when anything other than `profiled_at` changed, keeping the
old timestamp otherwise. The first run after the change rewrites it once (the new tie order); after that it stays
clean. One unit test: profiling twice leaves the file byte-identical. Small enough to fit in this step; say if
you'd rather it went separately.

## 15. Docs and statuses

| Where | Line |
|---|---|
| `CLAUDE.md`, ground rules | The network rule gains its second exception: `scripts/powerbi_admin_api.py` may reach `api.powerbi.com` and `login.microsoftonline.com` only, makes only the calls in `ALLOWED_CALLS`, and refuses offline and in CI. **This changes a ground rule, so it needs your OK** |
| `CLAUDE.md`, key files | Rows for `scan_service.py`, `powerbi_admin_api.py`, `countersign_core/service_scan.py` and `scan_store.py`, `fixtures/powerbi_service/`, `scans/` (ignored), `docs/powerbi_setup.md` |
| `CLAUDE.md`, current work | "Connectors phase, step C1: Service scan" replacing the step 2 section's lead |
| `CLAUDE.md`, never commit | adds `scans/` |
| `organization.yml` and template comments | the lines in section 2 |
| `.gitignore` | `scans/` |
| `docs/powerbi_setup.md` (new) | section 5 |
| `docs/ci.md` | CI never reaches Power BI or Microsoft sign-in; the fixture scan runs in CI |
| `docs/plans/enterprise.md` | one line: foundations complete, next is `connectors.md` |
| `README.md` | one line on the Service scan and the fixture tenant |
| `governance/ai_exposure_report.md` | a "Power BI Service scan" section from `ai_exposure_report.py`: adapter, latest run, people classified restricted, and pieces from the scan sent to AI (0, counted from the gateway log by source prefix). Regenerated by the script, never typed |
| Status screen | a read-only "Power BI Service scan" section: adapter, latest run and time, complete or not, counts, missing and partial parts. Counts only, never names |
| `.github/workflows/checks.yml` | one step: `python scripts/scan_service.py` (fixture, offline) |

Requirement statuses (in `Requirements/01`, which is yours and git-ignored; see Q7):
R-073 not started → **partly built** (fixture and offline-tested client; no live tenant yet).
R-037 → **partly built** (classified in the scan; the two toggles not built).
R-072 → **partly built** if not already (Service parts declared as access).
N-013 → **partly built** (batching and limits; not measured at 2,000).
R-051 stays **in spec** (lineage collected, not traced yet).

## 16. How I'll check it, and the expected numbers

```powershell
$env:PYTHONUTF8 = "1"
.\.venv\Scripts\python.exe scripts\scan_service.py --dry-run
.\.venv\Scripts\python.exe scripts\scan_service.py
powershell -ExecutionPolicy Bypass -File .\run_pipeline.ps1 -SkipLoad
```

Expected after the pipeline: about 365 unit tests passing (317 + about 48), 64/64 safety checks, 8/8 rubric,
ledger unchanged at 55 entries / 46 signed (verify and check-append pass), policy fingerprint still
`86981843dfb0b0b4`, `git status` showing no change to the profile file on a second run. Exact test and check
numbers will be reported from the run, not from this plan. No real AI, Power BI or Microsoft call.

**No Claude Desktop restart needed:** `scripts/mcp_server.py` doesn't change.

## 17. Risks, and what I'd do differently

- **The fixture is my reading of Microsoft's docs, not a recording.** The docs are inconsistent in places
  (`appUserAccessRight` in the sample vs `groupUserAccessRight` in the definitions; scan statuses beyond
  `NotStarted` and `Succeeded` aren't listed; what exactly is left out when a tenant setting is off isn't
  stated). The parser accepts both spellings, treats unknown statuses as "not done", and the first live scan
  (C2) is where the fixture gets corrected against reality.
- **Sign-in endpoint and scope** are from Microsoft's standard client credentials flow; the scanner pages don't
  restate them. I'll check the identity platform page before building and link it in the setup doc.
- **The network ground rule widens** from one script to two. Mitigated by host and call allow-lists, offline
  refusal and checks 1 to 5.
- **Identities are stored** (restricted) in a git-ignored local file. For this machine and a trial tenant
  that's fine; the enterprise edition needs the scan store inside the customer's tenant with access controls,
  like the audit log (N-010).
- **The `fixture` adapter in a real organization** would show a made-up tenant. Every fixture run is labelled
  `stand_in: true` and every display says "made-up tenant"; see Q4 on refusing it outside the demo.
- **Size.** This is bigger than recent steps (about 6 new code files, 3 test files, 10 safety checks, a fixture,
  2 docs). See Q8.

## Questions for me

1. **Fixture emails vs the "no other email address in the repo" rule** (step 2b, `enterprise.md`: "No other email
   address or handle is written anywhere in the repo… not in code, tests, docs"). Your brief asks for
   addresses such as analyst1 at contoso.example in the fixture, which that rule forbids as written. **Recommendation:** the fixture
   stores placeholders (`{person:analyst1}`), and the fixture adapter expands them at run time to
   addresses such as analyst1 at contoso.example, the same "make identities at run time" approach as the commit identity tests. The
   committed files then hold no address, while scans, rules and the gateway tests still see realistic emails.
   (Note: a few existing tests already contain `example.com` addresses; I'd leave them unless you want them
   moved to run-time values too.)
2. **Certificate or secret?** A certificate is better (nothing to paste, can't be phished from `.env`, Microsoft's
   preferred choice), but signing the sign-in request needs a new dependency (`cryptography` or `msal`).
   **Recommendation:** secret now, with a 90-day expiry, for the trial; certificate or managed identity with Key
   Vault in the enterprise edition, behind the same client.
3. **Approve widening the network ground rule** to `powerbi_admin_api.py` (section 15). **Recommendation:** yes,
   with the host and call allow-lists.
4. **May a non-demo organization use `fixture`?** **Recommendation:** allowed in settings for now (it's how tests
   and demos run), labelled stand-in everywhere; when Service rules arrive (C3), rule results on a stand-in scan
   count only in tests, like stand-in build results.
5. **Personal workspaces:** excluded by default. **Recommendation:** keep excluded; they hold people's own work
   and add identities, and governance rules rarely apply to them.
6. **Sensitivity labels** on models and reports (Microsoft Information Protection) could set levels later instead
   of the blanket confidential. **Recommendation:** later step (C3 or C6), mapped in `organization.yml`.
7. **Requirement statuses:** shall I edit `Requirements/01` (git-ignored, yours), or will you?
   **Recommendation:** you, from the list in section 15.
8. **One day, or split?** **Recommendation: split.** C1a: setting, fixture, scan core, store, parts record,
   command, Status and exposure lines, profile fix, safety checks 6 to 10. C1b: the real client
   (`powerbi_admin_api.py`), limits and retries, secrets handling, setup doc, safety checks 1 to 5. Each ends
   with a green pipeline and its own commit.
9. **When to start the 30-day trial.** **Recommendation:** after C1b is committed and green, on a day you can do
   the tenant setup (section 5) and the first live scan. Then C2 (live scan, changed-only) and C3 (RLS rules)
   run against real data inside the 30 days. Starting before C1b would spend days of the clock on code that
   needs no tenant. Before starting, check which trial includes Power BI Pro: creating shared workspaces and
   publishing the test models needs Pro (or a Pro trial) on top of the Microsoft 365 trial; scanning itself
   needs no license.

## The owner's answers (2026-12-03)

Approved, split into C1a and C1b. C1b starts only when the owner asks.

| # | Question | Answer | Where it lands |
|---|---|---|---|
| 1 | Fixture emails | No placeholders. A narrow exception to the step 2b email rule: addresses on reserved example domains (example.com, example.org, example.net and anything ending in .example) are allowed, but only in files under `fixtures/` and `tests/`. Every other address stays refused everywhere (listed signers' addresses are the existing exception), and every other address stays refused everywhere. A safety check proves a reserved-domain address outside `fixtures/` and `tests/` fails, and a real-domain address inside them fails | C1a |
| 2 | Certificate or secret | Client secret for the trial; the setup doc notes the certificate option for later | C1b |
| 3 | Network rule | Approved as written: a second exception for `scripts/powerbi_admin_api.py` only, limited to `api.powerbi.com` and `login.microsoftonline.com`. C1a adds no network code | C1b |
| 4, 5, 6 | Fixture outside the demo, personal workspaces, sensitivity labels | As recommended | |
| 7 | Requirement statuses | The owner updates `Requirements/01` | |
| 8 | Split | C1a: fixture tenant, scan core, scan store, `scan_service.py`, the profiles fix. C1b: the real client, limits, `.env` secrets, setup checklist | |
| 9 | Trial tenant | The owner starts it after C1b is green | |
| | getArtifactUsers on, RLS filter text restricted | Agreed | C1a |

Small changes:

1. The number of saved scans is the organization setting `service_scan.keep_runs` (30 in the demo, 30 in the
   starter template). Missing or invalid stops the program.
2. Any scan status other than `Succeeded` counts as not finished: keep polling until the time limit, then mark the
   scan incomplete with the status seen. An unknown status is never success (this replaces "a status that says it
   failed fails the batch at once" in section 7).
3. When a part is missing and the cause isn't certain, the reason says "unknown (possibly a tenant setting)" instead
   of naming a specific setting. C2 makes reasons precise after the first live scan.
