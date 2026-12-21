# Plan: reading your local OpenMetadata (Connectors C8b)

Status: **approved by the owner on 2026-12-19**, with questions 1 and 3 to 9 as recommended and two changes:

1. **Question 2:** the catalog-only R-061 line **fails only when the record lists metrics and has no table with the ID
   column.** A record with no metric table and no metrics linked is a listed note ("no metric table and no metrics
   linked: needs one only if the model has business metrics"), not a failure, since the build spec says a model with
   only supporting measures needs no metric table. Section 3.5's third row changes accordingly.
2. **Question 4:** the setup doc's two PowerShell lines read the 1-day admin token with `Read-Host -AsSecureString`, so
   it never lands in PowerShell's history file, and the doc tells the owner to revoke that token right after.
   *(Replaced on 2026-12-21: the console doesn't take a paste there, so two functions read it from the clipboard.)*

**C8b is done** (commit 2, 2026-12-21). Where sections 3, 6 and 10 differ from `docs/setup/openmetadata-local.md`, the
setup doc is right: it was rewritten after the owner's run.

Parent plan: `docs/plans/catalog.md` (sections 3, 6.3, 6.4, 12, 13
and 16, and its "as built" notes for C8a). Patterns copied from C1b (`service_scan_client.md`: a real read-only client
next to a fixture), C2 (`service_scan_changed.md`: `--compare-fixture` prints shapes only, then the fixture is corrected),
C4b (`service_tenant_calls.md`: a new address on the allow-list) and step 6 (`allowed_providers.md`: one list, read
every time, a safety check that the code and the list agree). Requirements: R-049, R-050, R-052, R-061 (partly built
after C8a), R-037 (people stay restricted), decision N11 (read results never go to the ledger).

## In one paragraph

C8b adds one read-only client, `scripts/openmetadata_api.py`, that can reach only `localhost` or `127.0.0.1` on port
8585, over http, with GET only, using a bot's token from `.env` (`OPENMETADATA_JWT`). It makes seven kinds of call
(server version, who the token belongs to, what it may do, the custom properties of two entity types, and the metrics,
glossary terms and model records, page by page). A new adapter value, `adapters.governance_catalog: openmetadata`, feeds
those answers into the OpenMetadata parser C8a already built, so every C8a check runs on a real catalog without change.
Each live read also records the **shape** of every answer (field paths, types and counts, never a value), and a new
`scan_catalog.py --compare-fixture` prints that shape against the made-up catalog's, as C2 did for the Service scan.
Commit 1 builds all of that, the setup doc and the catalog-only R-061 line, tested on recorded answers with the network
blocked. Then you set up OpenMetadata 2.1.2, enter a small FEC catalog by hand (about 50 minutes), and run three
commands. Commit 2 corrects the fixture from your pasted comparison and records your run (counts only). Countersign
writes nothing to the catalog, sends nothing to AI and appends nothing to the ledger.

## 0. What I found (2026-12-19)

```
git log --oneline -5
ab2539e Keep same-second model results, scans and tenant captures in order
2da17bf Keep same-second model backups in order after pruning
86f1421 Check the catalog against the Power BI models (Connectors C8a, commit 3)
bea7956 Save catalog reads and show what changed since the last one (Connectors C8a, commit 2)
8502219 Read a governance catalog offline: settings, interface, parsers and the made-up catalog (Connectors C8a, commit 1)

git status --short
 M docs/plans/service_scan.md          <- your note (6 added lines); stays out of every commit
```

`governance/organization.yml` is unchanged (Service scanner `fixture`, catalog `fixture`). I re-ran the pipeline offline
(`COUNTERSIGN_OFFLINE=1`, `run_pipeline.ps1 -SkipLoad`):

| Query | Result |
|---|---|
| Unit tests | **1,468 passed** (`unittest discover`, offline, 682 s) |
| Safety checks | **158 of 158** pass |
| Rubric | **8/8**; 5 of 5 metrics usable by the AI |
| Policy fingerprint | **`6b3e75fe035a4aeb`** |
| `scan_model.py --checks` | FEC: **59 passed, 0 failed, 0 not checked**, 49 nothing to check. Contoso (made up): 29 / 15 / 3 / 14 |
| Power BI items | FEC: **45 signed and in the model**, 0 not yet in the model, 0 unsigned |
| Ledger | **100 entries**, chain intact, append-only across 76 commits |
| Catalog checks on the fixture | **19 passed, 6 failed, 7 not checked, 3 nothing to check** (35 rows, matches `expected_checks.json`) |
| Service rules | match `expected_rules.json` |

All as you said. I haven't opened `scans/`, `.env` or any `.pbi/` folder; every search named its folders or used
`git grep`. No network call was made while planning, so everything I say about OpenMetadata 2.1.2 below is from what I
know of its earlier releases and your notes; I mark each such point **(to confirm)**, and section 5 says how your run
confirms it.

## 1. The client: `scripts/openmetadata_api.py`

**The name:** `openmetadata_api.py`, beside `powerbi_admin_api.py`, for the same reason that one is separate from the
core: the network sits in one script the safety checks can name, and nothing in `countersign_core/` imports it. A new
module rather than a third host in `powerbi_admin_api.py`: different scheme (http), different sign-in (a bearer token,
no sign-in call), different errors, and C4b's reason for one module (shared sign-in and budgets) doesn't apply.

**The logic lives in a plain core module,** `countersign_core/catalog_openmetadata.py` (no network, as C4b's
`tenant_capture.py`): the call plan, turning answers into the parser's input, the shape record, the version and bot
checks, and the messages. The core never imports the client; `scan_catalog.py` builds the client and hands it in.

### The allow-list

```python
ALLOWED_HOSTS = ("localhost", "127.0.0.1")
ALLOWED_PORT = 8585
SCHEME = "http"                    # only for these two hosts; there is no https branch to misuse
API = "/api/v1"

ALLOWED_CALLS = {   # every one GET, no body
  "version":     Call(API + "/system/version", {}),
  "whoami":      Call(API + "/users/loggedInUser", {}),
  "permissions": Call(API + "/permissions", {"limit": "int:1-1000"}),
  "metricType":  Call(API + "/metadata/types/name/metric", {"fields": "exactly:customProperties"}),
  "modelType":   Call(API + "/metadata/types/name/dashboardDataModel", {"fields": "exactly:customProperties"}),
  "metrics":     Call(API + "/metrics", {"fields": "exactly:" + METRIC_FIELDS, "limit": "int:1-1000",
                                         "include": "exactly:non-deleted", "after": "continuation"}),
  "terms":       Call(API + "/glossaryTerms", {"fields": "exactly:" + TERM_FIELDS, "limit": "int:1-1000",
                                               "include": "exactly:non-deleted", "after": "continuation"}),
  "models":      Call(API + "/dashboard/datamodels", {"fields": "exactly:" + MODEL_FIELDS, "limit": "int:1-1000",
                                                      "include": "exactly:non-deleted", "after": "continuation"}),
}
METRIC_FIELDS = "owners,reviewers,domains,tags,extension"      # (to confirm: whether entityStatus needs naming)
TERM_FIELDS = "owners,reviewers,tags"
MODEL_FIELDS = "owners,extension,columns"
```

| Call | Why it's needed | What is kept from its answer |
|---|---|---|
| `version` | refuse a version the parser wasn't checked against (section 8) | the version number (OpenMetadata's, not yours) |
| `whoami` | refuse a token that is a person's, or an admin's (section 2) | only `isBot` and `isAdmin`, true or false; never a name or address |
| `permissions` | say what the bot may do, so a bot that can write is seen (section 2) | only operation names allowed beyond viewing, counted by resource type; never a policy's or role's own text |
| `metricType` | which custom properties exist on Metric, and their types, so a missing property is "not set up", not "empty" | property names and type names |
| `modelType` | the same for the model record's `modelKey` | property names and type names |
| `metrics` | the metrics, with status, owners, extension (custom properties) | through the C8a parser: people as hashed refs only |
| `terms` | glossary terms, kept apart from metrics | through the C8a parser |
| `models` | the catalog's model records, with `modelKey` and their tables (`columns`), for R-060 and R-061 | through the C8a parser, plus the metric-table answer (section 3.4) |

Not allowed in C8b, on purpose: one metric by ID (`/metrics/{id}`; C8d needs it for its read-back before a write, and an
allowed call nothing uses only widens the surface), lineage (`/lineage/...`, not used: section 3.3), search, any user
or team listing, and every method but GET.

Refused examples (each a test; several a safety check):

```
GET  http://localhost:8585/api/v1/users                       -> not in ALLOWED_CALLS. Nothing was sent.
PUT  http://localhost:8585/api/v1/metrics                     -> only GET is allowed. Nothing was sent.
GET  https://localhost:8585/api/v1/metrics                    -> only http to localhost or 127.0.0.1. Nothing was sent.
GET  http://catalog.contoso.example:8585/api/v1/metrics       -> host not allowed. Nothing was sent.
GET  http://localhost:8080/api/v1/metrics                     -> only port 8585. Nothing was sent.
GET  http://localhost:8585/api/v1/metrics?after=<not the one the previous page gave>  -> refused. Nothing was sent.
GET  http://localhost:8585/api/v1/metrics?fields=owners,usageSummary   -> fields must be exactly the allowed list.
```

### Sending

- **One sending function,** `_send(name, query)`, builds every URL from `ALLOWED_CALLS` and the base URL, checks method,
  scheme, host, port, path and every query value, and only then hands the request to the transport. The
  `Authorization: Bearer ...` header is built there and nowhere else.
- **The base URL is a setting,** `catalog.openmetadata.base_url`, checked against the allow-list when settings load
  (`check_settings.py`) and again before each call. I recommend the demo use **`http://127.0.0.1:8585`**: Docker bound
  to 127.0.0.1 listens on IPv4 only, and on Windows `localhost` is often tried as `::1` first, which wastes a timeout.
  `localhost` stays allowed. Both give the same `catalog_key` (127.0.0.1 is read as localhost before hashing), so your
  reads don't split in two.
- **No redirects** (any 3xx is a failed call), **no proxy** (an empty `ProxyHandler`, so an `HTTP_PROXY` in your
  environment can't carry the token anywhere), **a 30-second timeout**, **a 32 MB cap** on an answer.
- **Paging** by `after`, exactly as the previous page gave it (kept in memory, never saved or printed), `limit=100`, at
  most `catalog.openmetadata.max_pages` pages per list (default 50). Reaching it: the part is `partial`, "stopped after
  50 pages".
- **A call budget** per run, as a guard against a loop: at most `catalog.openmetadata.max_calls` (default 300). A
  local server publishes no rate limit, so there is no per-minute pacing; a 429, if it ever came, waits for
  `Retry-After` (at most 60 seconds), three tries.
- **Retries:** a 5xx or a timeout is retried after 2 and 5 seconds, then the part is missing with why. "Connection
  refused" is not retried (section 8).

### The token

- **Read from `.env` only, never from the process environment,** by a reader that returns `OPENMETADATA_JWT` and nothing
  else from the file (as C1b's reader does for its three keys).
- **The order is fixed:** offline or CI refuses → allow-list self-check → settings → read `.env` → token checks → calls.
  In CI or with `COUNTERSIGN_OFFLINE=1` it refuses at step one and never opens `.env`.
- **Checked before any call, without sending it anywhere:** it must look like a JWT (three dot-separated parts); its
  middle part is decoded in memory only to read `exp`, the expiry time. Nothing else from it is kept (it also holds the
  bot's name and address). Expired: stop before any call. Expiring within 7 days: a warning line. The expiry date is
  saved with the read and shown on the Status screen ("bot token expires 2027-01-18"), since a date isn't a secret.
- **Never printed, logged or saved:** a `_Token` object whose `repr` is `_Token(hidden)`; every message passes through
  the same guard as the Service scan (`scan_store.secret_problems`), which replaces the token or anything token-shaped
  with "[hidden]"; no error text is built from a request; from an error answer only the status and OpenMetadata's
  error code are kept, never its message (a 403's message names the bot).

### Errors, in plain words (none prints the token)

```
OpenMetadata isn't answering at http://127.0.0.1:8585 (connection refused). Is it running?
  docker compose ps   (in your OpenMetadata folder); start it with docker compose up --detach. Nothing was read.

OPENMETADATA_JWT is missing or empty in .env. Add the bot's token (docs/setup/openmetadata-local.md, step 7).

The bot's token expired on 2026-12-18. Make a new one (setup step 7) and put it in .env. Nothing was sent.

OpenMetadata refused the token (401). Copy the bot's token again (setup step 7): the whole token, not the bot's name.

This token belongs to a person, not a bot (or to an admin). Countersign reads only with the read-only bot's token
(setup steps 5 to 7). Nothing else was read.

Permission denied (403) reading glossary terms. The bot's role doesn't allow viewing them (setup step 5). The terms part
is missing; the other parts were read.
```

### Example: `--read --dry-run`

```
Dry run, catalog read, adapter openmetadata (http://127.0.0.1:8585, read only): nothing will be called.
.env: OPENMETADATA_JWT set (a JWT; expires 2027-01-18, in 30 days)
Would call, in order:
  GET 127.0.0.1:8585/api/v1/system/version                    once; 2.1.2 expected
  GET 127.0.0.1:8585/api/v1/users/loggedInUser                once; the token must be a bot's, not an admin's
  GET 127.0.0.1:8585/api/v1/permissions                       once; what the bot may do
  GET 127.0.0.1:8585/api/v1/metadata/types/name/metric        once; fields=customProperties
  GET 127.0.0.1:8585/api/v1/metadata/types/name/dashboardDataModel   once; fields=customProperties
  GET 127.0.0.1:8585/api/v1/metrics                           limit=100, then each after, at most 50 pages
  GET 127.0.0.1:8585/api/v1/glossaryTerms                     the same
  GET 127.0.0.1:8585/api/v1/dashboard/datamodels              the same
Budget: at most 300 calls. No other call can be made (ALLOWED_CALLS in scripts/openmetadata_api.py).
Run again with --live to read. Nothing is sent to AI; nothing goes to the ledger; nothing is written to the catalog.
```

With the `openmetadata` adapter, `--read` without `--live` is this dry run (as C1b's `--live` rule). In offline mode the
line says ".env not read: offline mode is on" instead of the token line.

## 2. The bot and its rights

**What OpenMetadata's built-in roles allow (as far as I know; to confirm in your install):** `DataConsumer` (every
new user's default, often through the Organization team) may view everything and also edit descriptions and tags.
`DataSteward` adds editing owners, display names, lineage and glossary terms. The bots OpenMetadata ships (ingestion,
profiler and others) carry write-capable bot roles. **None of them is read-only,** so a custom one is needed:

1. **A policy** "Countersign read only": one rule, resources **All**, operations **ViewAll** only, effect **Allow**.
2. **A role** "Countersign Reader" with only that policy.
3. **A bot** "countersign-reader" with only that role (no Organization default role, if the bot form lets you clear it).

**A caveat to confirm:** OpenMetadata's default Organization policy grants some edits to everyone (for example editing
the owner of an item that has none, and anything on an item you own). A bot owns nothing, but the "no owner" rule may
still apply to it. That is why Countersign reads the bot's rights itself on every live read (the `permissions` call)
and prints them:

```
Bot rights: view only (from 1 role)                                          <- what you want
Bot rights: view, and also EditOwner on 41 resource types (from the organization's default policy). Countersign sends
  GET only, so it can't use them; to remove them see docs/setup/openmetadata-local.md, step 5c.
```

**Refuse or warn?** I recommend: **refuse** a token whose `whoami` says it isn't a bot, or is an admin (a person's token
or the admin's can do anything); **warn** when a bot has edit rights beyond viewing. The client's GET-only allow-list is
the real guard; the bot's role is the second. C8d (writes) revisits this, since it needs a bot that can write a little.

**Token expiry: 30 days,** as you lean, like the Power BI secret. OpenMetadata offers a fixed set of expiry lengths for
a bot token (as far as I know 1, 7, 30, 60 and 90 days, and unlimited); pick 30, never unlimited. The read warns 7 days
before.

**How you'd check the bot can't write:**

1. In the UI: Settings, Bots, countersign-reader: its only role is Countersign Reader; Settings, Roles, Countersign
   Reader: its only policy is Countersign read only; that policy's only rule allows ViewAll.
2. Run `scan_catalog.py --read --live`: the "Bot rights" line must say "view only". Anything else names the operations
   (OpenMetadata's operation words, counted by resource type).
3. Optional, by hand, only if you want proof by trying: the setup doc gives one PowerShell line that asks OpenMetadata
   to change a throwaway glossary term's description with the bot's token; it must answer 403. I don't recommend it as
   a routine step (if the role were wrong, it would write), so it is marked optional and uses a throwaway term.

## 3. What goes into your OpenMetadata, by hand

The smallest set that lets every C8a check run for real against FEC, plus deliberate problems. Every name is FEC's
(public) or made up; owners are one made-up team, never a person. About 50 minutes.

### 3.1 Custom properties (Settings, Custom properties)

On **Metric** (names must match the demo's `catalog.attribute_map` and `metric_id`, so the same settings read the
fixture and your catalog):

| Property | Type | Used by |
|---|---|---|
| `metricId` | string | `catalog.metric_id` (the MET-0001 shown in the ending) |
| `exclusions` | string | `attribute_map.exclusion_rules` (required) |
| `numerator` | string | `attribute_map.numerator` (required for ratios) |
| `denominator` | string | `attribute_map.denominator` (required for ratios) |
| `dataSource` | string | `attribute_map.data_source` (required) |
| `notes` | string | `attribute_map.notes` (optional) |
| `models` | enum, multi-select, values `fec` and `fec-archive` | `catalog.coverage` (which models cover the metric) |

On **Dashboard Data Model**: `modelKey`, string (`catalog.coverage.model_key`).

`string` rather than `markdown` for text, so the values read back plain. If 2.1.2 has no multi-select enum, `models`
becomes a `string` holding one key, and the parser already takes a single text (C8a).

### 3.2 The metrics (Explore, Metrics, Add)

A team first: Settings, Teams, add **FEC Analysts** (made up; no members needed). A glossary **FEC** with one term,
**Independent expenditure** (Approved), tagged on MET-0001, so the terms part has something.

| Name (dbt metric) | Display name | metricId | Type, unit | Status | models | Deliberate problem |
|---|---|---|---|---|---|---|
| `total_independent_expenditures` | Total independent expenditures | MET-0001 | SUM, DOLLARS | Approved | fec | none: should pass everything |
| `independent_expenditures_opposing` | Independent expenditures opposing | MET-0002 | SUM, DOLLARS | Approved | fec | none |
| `candidates_targeted` | Candidates targeted | MET-0003 | COUNT, COUNT | In Review | fec | description "Candidates." (R-053: too short) |
| `share_of_spending_opposing` | Share of spending opposing | MET-0004 | RATIO, PERCENTAGE | In Review | fec | `numerator` filled, `denominator` empty (R-059) |
| `super_pac_independent_expenditures` | Super PAC independent expenditures | MET-0005 | SUM, DOLLARS | Rejected | fec-archive | a status not in the map (R-052: not checked) |

For each: description (copy the dbt metric's description from `fec_semantic/`, except MET-0003's), metric expression
(language SQL, the dbt metric's measure expression), owner **FEC Analysts**, `exclusions` ("None." is fine),
`dataSource` ("FEC bulk independent expenditures, 2024 cycle"). Domains and tags are optional.

**Statuses (to confirm):** with your note that from 2.1.0 the Draft, In Review and Approved stages are shared across
entities, the status is set on the metric's page. If a governance workflow owns the stage and won't let you set it
directly, the setup doc says: add yourself as reviewer and approve the task for Approved; leave a metric with a reviewer
and no approval for In Review; reject one for Rejected. If metrics have **no** stage at all in your install, you add one
more Metric property, `governanceStatus`, enum Draft, In Review, Approved, Deprecated, Rejected, and I set the demo's
`catalog.status` source to that property in commit 2 (section 6).

### 3.3 Coverage: property, relation or lineage

**I recommend `property`** (the multi-select `models` on each metric, as C8a's fixture already reads):

- **relation:** OpenMetadata has no typed relation between two arbitrary entities that a person can add in the UI; the
  closest is an entity-reference custom property, which is a property anyway.
- **lineage:** possible (lineage edges between a data model and a metric can be drawn in the UI, **to confirm** for
  metrics in 2.1.2), but lineage means "data flows from", it needs one more call per model (`/lineage/...`), and its
  direction rules would be a new parser. A real organization with OpenMetadata's Power BI connector gets data models
  but no metric links from it either.
- **property** works with the parser as built, is one click per metric, and plays the part the spec gives the catalog's
  own scan of the metric table.

An entity-reference-list property pointing at the data model record would survive a record rename, but (to confirm) may
not offer data models as a target; I'd keep it for C8d if you want it.

### 3.4 The model records, and how the catalog says "has a metric table"

Two records, as **Dashboard Data Models** under one dashboard service:

| Record | `modelKey` | Tables listed (`columns`) | Metrics (from 3.2) | Gives |
|---|---|---|---|---|
| FEC | `fec` | Candidates, Committees, Independent Expenditures, each with a few of its columns; no `METRIC_ID` | MET-0001 to MET-0004 | R-060 on FEC runs for real; R-061 already fails from the files on disk |
| FEC Archive (made up; not on disk) | `fec-archive` | one table, Archive, no `METRIC_ID` | MET-0005 | the catalog-only R-061 line fails (section 3.5) |

**How "has a metric table" is read:** from the record's own `columns`, the way a catalog that scans Power BI lists a
model's tables: a table is a column with child columns (to confirm in 2.1.2's answer). The record has a metric table
when any table holds a column named `catalog.metric_table.id_column` (and is named `metric_table.name`, when set). A
record that lists no tables is **not checked** ("the catalog's record lists none of the model's tables"), never failed.
A new setting chooses the source, `catalog.model_metric_table: {from: columns, property: null}` (or `from: property` with
a true/false custom property on the record, for a catalog that keeps it that way).

**How the records get there (to confirm, question 4):** as far as I know OpenMetadata's UI can create a dashboard
service but not a data model, which normally comes from an ingestion run. So the setup doc gives two short JSON
bodies (FEC's public table names only) and two PowerShell lines **you** run once with a short-lived personal token of
your admin account (1 day), kept in that shell only, never in the repo or `.env`. That is you writing to your catalog by
hand, as the setup is; Countersign writes nothing. If your UI does offer "add data model", use it instead and skip the
lines.

### 3.5 The catalog-only R-061 line (`catalog.model_shell`)

For a model record with **no model on disk** (most models at a real organization), R-061 is judged from the record
alone:

| The record | Line |
|---|---|
| lists tables, one holds the ID column | passed |
| lists tables, none holds the ID column, and the catalog says it covers metrics | **failed**: "the catalog's record lists 1 metric but no table with a METRIC_ID column" |
| lists tables, none holds the ID column, and covers no metrics | **a note, not a failure** (the owner's answer to question 2): "no metric table and no metrics linked: needs one only if the model has business metrics" |
| lists no tables | not checked: "the catalog's record lists none of the model's tables" |
| the switch is off, or `id_column` isn't set | not checked, with the reason |

**Settled (question 2, the owner, 2026-12-19):** only row 2 fails. The build spec (02, "Models without a metric table")
also names a shell with no metrics linked, but it says too that a model of supporting measures only needs no metric
table, so row 3 is a note. A model on disk keeps C8a's check from its files (the files win over the record).

The fixture's Contoso Finance record gains two metrics (MET-0104 and MET-0106 list it) and one table with no
`METRIC_ID`, so the line shows (commit 1).

### 3.6 Hand entry or CSV import

**Hand entry for metrics, CSV import for nothing (recommendation).** As far as I know OpenMetadata's CSV import covers
glossary terms, teams and users, and database-side assets, but **not metrics or data models** (to confirm: if the
Metrics page shows Import, the setup doc's appendix has a five-row CSV ready, and I'll check its columns against the
export of one metric you made by hand). One glossary term isn't worth an import. Five metrics by hand is about 15
minutes.

## 4. The read and the comparison

You run three commands, with `adapters.governance_catalog: openmetadata` and the base URL set in your local
`organization.yml` (not committed: the committed demo stays on `fixture`, as for the Service scan):

```powershell
.\.venv\Scripts\python.exe scripts\scan_catalog.py --read --dry-run
```

```powershell
.\.venv\Scripts\python.exe scripts\scan_catalog.py --read --live
```

```powershell
.\.venv\Scripts\python.exe scripts\scan_catalog.py --compare-fixture | Out-File -Encoding utf8 Requirements\c8b-catalog-compare-fixture.txt
```

What `--read --live` prints (made-up numbers):

```
Catalog read: openmetadata 2.1.2 (http://127.0.0.1:8585), catalog 5e0c11aa, run 20261221T190000Z-openmetadata-a1b2c3
Bot: a bot, not an admin; rights: view only. Token expires 2027-01-20 (in 30 days).
Parts: metrics present (1 page), terms present, models present, stamps present.
  Metrics: 5 (candidate 0, in progress 2, accepted 2, retired 0; status not in the map 1; no status 0; certified 2)
           5 with an ID, 0 with no ID yet
  Custom properties on Metric: metricId, exclusions, numerator, denominator, dataSource, notes, models (7 of 7 the
  settings use); on Dashboard Data Model: modelKey (1 of 1)
  Models: 2 catalog records (1 matches a model in model_source.folders, 1 doesn't)
  People: 0 people and 1 team: restricted, counted only, never named
Status map: ... 1 metric has a status not in the map ("Rejected"): not checked until it is added to catalog.statuses
Calls: 8 (version 1, whoami 1, permissions 1, metricType 1, modelType 1, metrics 1, terms 1, models 1)
Saved scans/catalog/20261221T190000Z-openmetadata-a1b2c3.json (git-ignored). Nothing was sent to AI; nothing went to
the ledger; nothing was written to the catalog.
```

**Where the comparison goes:** the third command writes it to `Requirements\c8b-catalog-compare-fixture.txt`
(git-ignored, as C2 and C4b did); you paste it here or tell me it's there, and I read it. What it looks like:

```
Structure check: catalog read 20261221T190000Z-openmetadata-a1b2c3 (openmetadata 2.1.2) against
fixtures/catalog/contoso/openmetadata. Field paths, types and counts only. No value, name or ID is printed; a key that
isn't in fixtures/catalog/field_names.json shows as (unlisted key).

Metrics (real: present):
path                                   where          type          real   fixture
(page)/paging/after                    fixture only   text             -         1
(page)/paging/total                    both           number           1         2
(item)/entityStatus                    both           text             5         7
(item)/extension/models                both           list             5         6
(item)/extension/metricId              both           text             5         6
(item)/owners/(item)/type              both           text             5         7
(item)/version                         both           number           5         7
(item)/lifeCycle                       real only      object           5         -
(item)/(unlisted key)                  real only      text             5         -   (1 distinct key)
Paths: 41 in both, 3 real only, 2 fixture only, 1 unlisted. Types differ on 0 paths.

Answers: version 200 both; whoami 200 real only; metrics 200 both; ... header names: Content-Type both, ...
```

**It holds no names, no definitions and no IDs, by construction (C2's method):** paths are made of keys only, list
positions collapse into `(item)`, and every word printed is from the repo, never the answer: the closed vocabulary
`fixtures/catalog/field_names.json` (OpenMetadata's documented field names for these entities, the paging and type
answers, and the custom property names **we** chose in section 3.1), seven type words and integers. Any other key
prints as `(unlisted key)` with a count of distinct keys. `extension` keys are the property names from section 3.1,
which are ours. Status words, enum values, property type names and the version are never printed by
`--compare-fixture` (types only); the run header gives the run ID, adapter and version, which `--read` already prints.
A safety check plants distinctive values everywhere (values, keys under `extension`, owners' names, a definition, a
JWT-shaped string, IDs) and proves none appears.

**How the shapes get recorded:** the saved read keeps only what the parser understood, so each live read also records
`responses_seen` (per call: status codes, header names through the vocabulary, and the body's shape), as C2 does. It is
left out of the content fingerprint, so it never makes R-063 report a change. The fixture's side is worked out from the
fixture files each time.

## 5. What the real answer may correct

Every assumption in the fixture's OpenMetadata shape, how the comparison shows it, and what changes if it's wrong:

| # | Assumption | Shown as | If wrong |
|---|---|---|---|
| 1 | A list answer is `{"data": [...], "paging": {"after", "before", "total"}}` | `(page)/data`, `(page)/paging/...` both | the parser can't read the part: all three parts **missing**, every check not checked. A small parser fix in commit 2 |
| 2 | The last page has no `paging.after` | `(page)/paging/after` count equals pages less one | the part reads as partial ("says more follow, but none came"); fix in the joiner |
| 3 | Status is `entityStatus`, plain text (`Approved`) | `(item)/entityStatus` both, text | "fixture only" means not returned: try `fields=...,entityStatus` (a commit 2 change to `METRIC_FIELDS`), or the custom property route (section 6). Every R-052 line is meanwhile "no status": `metrics_no_status` counts it, and R-059 (from in progress on) is not checked |
| 4 | Custom properties sit under `extension`, by name | `(item)/extension/...` | if they sit elsewhere, `attribute_map` and `metric_id` paths change (settings only, no code): R-059, the IDs and coverage read nothing until then, so R-059 fails "empty" and R-060 is not checked; the `metricType` answer shows the names exist, so `--read` says "property set up but not returned" instead of empty |
| 5 | A multi-select enum is a list of text; a single enum is a list of one | `(item)/extension/models` list | if an enum comes as an object (`{"value": ...}`), coverage reads nothing: R-060 says "the catalog lists no metrics for this model" (nothing to check, wrongly). Commit 2 fixes the value reader; a test pins both forms |
| 6 | `owners` is a list of references with `id` and `type` (`user`/`team`) | `(item)/owners/(item)/type` both | if `type` is missing, people can't be told from teams: every ref becomes `user:` (restricted anyway); R-059's business owner still counts. Fix in `_om_value` |
| 7 | `version` is a number (0.4), `updatedAt` an integer (milliseconds) | types `number` | a text version still works (kept as text); a text `updatedAt` means "no stamp" and the stamps part goes partial: R-063 notes stop. Fix in `_om_stamp` |
| 8 | `metricExpression` is `{language, code}`; `metricType` and `unitOfMeasurement` are upper-case words | paths both, text | methodology or calculation type reads empty: R-059 fails "empty" on every metric. Settings change |
| 9 | `domains` is a list (not the older single `domain`) | `(item)/domains` | domain (optional) reads empty; no check fails |
| 10 | Glossary links are `tags` with `source: Glossary` | `(item)/tags/(item)/source` | terms stay unlinked; only the "linked" count moves |
| 11 | A data model record has `columns`, tables as columns with `children` | `(item)/columns/(item)/children/...` | the record-only R-061 line is not checked ("lists none of the model's tables"); a different nesting is a reader fix |
| 12 | `modelKey` is under the record's `extension` | `(item)/extension/modelKey` | no record matches a model: R-060 on FEC is not checked ("no record for model fec") |
| 13 | Version answer is `{"version": "2.1.2", ...}` | `version` answer shape | the version check can't read it: the read stops as "unknown version" (section 8) |
| 14 | `loggedInUser` has `isBot` and `isAdmin` as true/false | `whoami` shape | can't tell: refused, "can't tell whether this token is a bot's" |
| 15 | `permissions` lists resources with operations and an access word | `permissions` shape | the rights line says "not worked out" (a warning, not a stop) |
| 16 | Errors are `{"code": 401, "message": "..."}` | recorded only if one happens | message never shown anyway; only the status is used |

The comparison also shows what's **real only** (fields the fixture lacks, like a lifecycle object or a newer field);
those are added to the fixture with made-up values only when a check uses them or they hold people (then they get a
restricted test, as C2's commit 4 did for person IDs).

## 6. Statuses

**How the native stage appears (to confirm):** as `entityStatus`, one word from OpenMetadata's list (Draft, In Review,
Approved, Deprecated, Rejected, and possibly others such as Unprocessed in 2.1.2). The parser already reads
`entityStatus`, falling back to `status` (the older glossary field).

**How the map reads it:** the word is looked up in `catalog.statuses` exactly as written, case and spaces included:

| Word | Meaning (demo map) | What follows |
|---|---|---|
| Draft | candidate | R-059 nothing to check (still being defined); a link to it later is allowed but its ending waits for an ID |
| In Review | in_progress | R-059 applies |
| Approved | accepted | R-059 applies; certified (demo: `certified_by: status`) |
| Deprecated | retired | R-059 and R-060 check 1 nothing to check ("retired") |
| Rejected | **not in the map, on purpose** | R-052 and R-059 not checked, "status Rejected isn't in catalog.statuses: add it to the map". You decide later whether Rejected means `in_progress` (sent back) or `retired` |
| any other word | not in the map | the same, and `--read` lists the word so you can map it |

**If metrics have no native stage in your install:** a new setting `catalog.status: {from: native | property,
property: null}` (demo `native`), and with `property` the parser reads `extension.governanceStatus`, taking a one-item
list as its word. The map is the same. Built in commit 1 so commit 2 is only a settings change.

## 7. Commits and order

Your split, kept. One change: **`--compare-fixture` and the shape record go in commit 1**, since your run needs them
(that is what you meant, I think, but it's worth saying).

| Commit | What | When |
|---|---|---|
| **1. The client and the read** | `scripts/openmetadata_api.py`; `countersign_core/catalog_openmetadata.py`; the `openmetadata` adapter value; settings `catalog.openmetadata` (`base_url`, `version`, `max_pages`, `max_calls`), `catalog.status`, `catalog.model_metric_table` (demo and template); `scan_catalog.py --read --live`, the dry run, `--compare-fixture`; `responses_seen`; `fixtures/catalog/field_names.json`; recorded answers `fixtures/catalog/contoso/openmetadata/api/responses.json` and `tests/fake_openmetadata.py`; the model-record metric table and `catalog.model_shell` (R-061) with the fixture's Contoso Finance change; `NON_AI_NETWORK`, the CLAUDE.md sentence; `.env.example`; `docs/setup/openmetadata-local.md`; Status screen lines; this plan file; tests and safety checks | about 2 days |
| *Your setup and run* | section 10, about 2 hours the first time (mostly downloads and first start) | after commit 1 |
| **2. The fixture corrected** | from your pasted comparison: the fixture's OpenMetadata answers (made-up values) and the `previous/` copy, the vocabulary, any parser fix section 5 calls for, `expected_checks.json` if a row moves; a record of your run in `connectors.md` (counts only); CLAUDE.md and `catalog.md` status lines | about half a day |

### Expected numbers

| | Now | After commit 1 | After commit 2 |
|---|---|---|---|
| Unit tests | 1,468 | about +95 (exact in the commit) | about +10 |
| Safety checks | 158 | +5 (exact in the commit) | same |
| Rubric | 8/8 | 8/8 | 8/8 |
| Policy fingerprint | `6b3e75fe035a4aeb` | same (nothing new goes to AI; the catalog settings sit outside the fingerprinted block) | same |
| Catalog checks on the fixture | 19 / 6 / 7 / 3 (35 rows) | **19 / 7 / 6 / 3**: Contoso Finance's R-061 line moves from not checked to failed (the record lists 2 metrics and no metric table); still 35 rows | same, unless the correction moves a row (said in the commit) |
| Fixture read's content fingerprint | as today | **moves once** (records gain `columns`; Contoso Finance gains metrics) | **moves once more** (the corrected shapes) |
| FEC model checks | 59 / 0 / 0 / 49 | same | same |
| FEC Power BI items | 45 of 45 in the model | same | same |
| Made-up model checks and fingerprint | 29 / 15 / 3 / 14, `cb80b6d644d0f45d` | same | same |
| `expected_rules.json` (Service) | 106 rows | same | same |
| Ledger | 100 | 100 | 100 |

**Your real run is never pinned in the repo** (it lives in the git-ignored `scans/catalog/`). What I expect it to show,
recorded in `connectors.md` as counts after you run it: FEC R-061 failed (files); R-060 check 1 on FEC **4 failed**
(MET-0001 to MET-0004 are covered but no FEC measure links yet: links are C8c), checks 2 and 4 nothing to check; FEC
Archive's R-061 **failed** from the record alone; R-052 4 passed, 1 not checked (Rejected); R-059 3 passed, 1 failed
(MET-0004's denominator), 1 not checked (Rejected); R-053 4 passed, 1 failed (MET-0003).

## 8. Not checked, never a quiet pass

| Case | What happens | What the checks show |
|---|---|---|
| OpenMetadata not running (connection refused, timeout on `version`) | the read stops, nothing saved | the newest saved read is used if under `max_age_hours`; else every line "not checked: no catalog read in the last 24 hours" |
| Token missing, not a JWT, or expired | stops before any call | the same |
| 401 (wrong token) | stops after the first call | the same |
| Not a bot, or an admin | stops after `whoami` | the same |
| 403 on one part | that part **missing** ("permission denied"); the others read; saved as incomplete | checks needing that part: "not checked: part terms is missing (permission denied)" |
| A part partly read (page limit, a 5xx mid-way, a page in a shape the parser doesn't know) | that part **partial** with why; saved as incomplete | the checks needing it: not checked with the why (C8a's rule) |
| A custom property the settings use isn't defined on the type | the read says "property set up: 6 of 7; missing: denominator" | the attribute's R-059 lines: "not checked: the catalog has no denominator property", never "empty" |
| Version other than the pinned one | see below | |
| An answer field the parser doesn't know | counted (`unread fields`), never shown, kept out | shown by `--compare-fixture` as real only or unlisted |
| An answer the parser can't read at all (not JSON, no `data` list) | part missing with why | not checked |
| Bot rights beyond viewing | a warning line, saved with the read | the Status screen repeats it; no check changes |

**Another version: recommendation, refuse a different major or minor, warn on a different patch.** `2.1.x` other than
`2.1.2` reads with a warning line saved with the read ("read with 2.1.3; checked against 2.1.2: run --compare-fixture");
`2.0.x` or `2.2.x` and anything unreadable stops before the data calls ("this is 2.2.0; Countersign reads 2.1.x: see
docs/setup/openmetadata-local.md"). The pinned version is a setting (`catalog.openmetadata.version`), so moving to a new
release is a one-line change after a comparison.

## 9. Safety checks

Extended (no new count):

- **"only ai_gateway.py can reach a model":** `NON_AI_NETWORK["openmetadata_api.py"] = {"localhost", "127.0.0.1"}`, and
  `openmetadata_api.ALLOWED_HOSTS` must equal it. The check's host pattern learns to drop a port (`localhost:8585` reads
  as `localhost`), which it doesn't today.
- **The catalog group's "no host, no network library":** every catalog module and `scan_catalog.py` still name no host
  and load no network library; `scan_catalog.py` may load `openmetadata_api` only inside the live read (checked in its
  source), and no AI-side script loads either.
- **"the pipeline and CI read only the made-up catalog":** the workflow names no `OPENMETADATA_` key; the pipeline and
  CI run only `--if-configured`, which with `openmetadata` says "real catalog reads run only by hand" and exits 0.

New (+5):

1. **The OpenMetadata client sends only allowed calls:** GET only, http only, host in the allow-list, port 8585, exact
   fields, a continuation only from the previous page, no redirect followed, no proxy used; a full fake read uses only
   allow-listed calls; the source has one sending function and no other method name.
2. **Offline and CI refuse before `.env` is read:** with `CI`, `TF_BUILD` or `COUNTERSIGN_OFFLINE` set, a planted `.env`
   is never opened, and no socket is touched.
3. **The token never appears:** a planted token (and a JWT-shaped string in a 401's message) is absent from every printed
   line, error, saved read, `responses_seen`, the Status screen, `report.json`, `ai_exposure_report.md` and the gateway log.
4. **`--compare-fixture` prints no value:** the planted-values proof of section 4.
5. **People in a real-shaped read stay restricted:** a fake read whose owners, reviewers, `updatedBy`, `whoami` and
   permission answers carry planted names and addresses keeps only hashed refs and counts; none of the planted text is
   in the saved read or any output.

Unchanged and still holding: saved reads only in the git-ignored `scans/catalog/` (the store refuses otherwise),
nothing to the ledger (N11), nothing to AI, the reserved R-060 check 3.

## 10. Your setup checklist (`docs/setup/openmetadata-local.md`)

Times and sizes are my estimates (to confirm on your machine). Every step is yours; I install, download and start
nothing.

| Step | What | Time | Disk |
|---|---|---|---|
| 1 | **Docker Desktop for Windows** with the WSL 2 backend and Ubuntu. Download it from Docker's site, read and accept its terms yourself. Settings, Resources: at least **6 GB of memory and 4 CPUs** | 20 min | about 3 GB |
| 2 | **The 2.1.2 compose file:** from OpenMetadata's GitHub release page for 2.1.2, download its `docker-compose.yml` (the MySQL one) into a folder **outside the repo**, for example `C:\OpenMetadata\2.1.2`. Read it before running it. Write down its SHA-256 (`Get-FileHash`) in your notes | 5 min | tiny |
| 3 | **Ports to 127.0.0.1 only:** change every published port from `"8585:8585"` to `"127.0.0.1:8585:8585"`; the same for 8586, 8080 (Airflow), 9200 and 9300 (Elasticsearch) and the database's (3306 for MySQL). No port may stay without `127.0.0.1:` | 5 min | |
| 4 | **Passwords before the first start:** the compose file reads Airflow's admin password from two variables (the ingestion container's and the server's, which must match); set both to a new password of yours in a `.env` file **beside the compose file**, not in this repo. Then `docker compose up --detach` and wait until `docker compose ps` shows the server healthy. Open http://127.0.0.1:8585, sign in with the default admin account from OpenMetadata's quickstart page (never written in this repo), and change its password at once (profile, Change password) | 30 min (images download about 6 GB the first time; first start 5 to 10 min) | about 10 GB |
| 5 | **The read-only role:** Settings, Policies: "Countersign read only" (rule: all resources, ViewAll, allow). Settings, Roles: "Countersign Reader" with that policy. 5c: if `--read` later shows edit rights from the organization's default policy, the doc says which rule to narrow on your local install | 5 min | |
| 6 | **The bot:** Settings, Bots, add "countersign-reader", role Countersign Reader only, token expiry **30 days** | 3 min | |
| 7 | **The token:** copy it and add `OPENMETADATA_JWT=<token>` to this repo's `.env` (git-ignored). Never paste it anywhere else | 2 min | |
| 8 | **The catalog:** custom properties (3.1), team and glossary (3.2), the five metrics (3.2), the dashboard service and two data models (3.4) | 35 min | |
| 9 | **Point Countersign at it, locally:** in `governance/organization.yml`, `adapters.governance_catalog: openmetadata` and `catalog.openmetadata.base_url: http://127.0.0.1:8585` (don't commit; put it back to `fixture` after) | 2 min | |
| 10 | **The three commands** (section 4); save the comparison in `Requirements\` | 5 min | |
| 11 | **Stop it:** `docker compose down` (keeps your catalog for C8c to C8e). `docker compose down -v` deletes its data too; don't, until C8e is done | 1 min | the volumes stay, about 1 GB |

Example of step 3, before and after:

```yaml
    ports:
      - "8585:8585"
      - "8586:8586"
```

```yaml
    ports:
      - "127.0.0.1:8585:8585"
      - "127.0.0.1:8586:8586"
```

And a check that nothing else listens (PowerShell): `Get-NetTCPConnection -State Listen -LocalPort 8585,8586,8080,9200,9300,3306`
must show `127.0.0.1` as the local address on every line, never `0.0.0.0` or `::`.

The setup doc never writes the default admin address or any password; it points to OpenMetadata's quickstart page. Its
data examples are FEC's public names and the made-up team only.

## 11. Docs and statuses

| Place | Commit | Before | After |
|---|---|---|---|
| `CLAUDE.md`, ground rules, the gateway bullet | 1 | "...and `scripts/powerbi_admin_api.py` (...), which may reach `api.powerbi.com`, `api.fabric.microsoft.com` (GET only) and `login.microsoftonline.com` only. Nothing calls Microsoft Graph." | the same, then: "`scripts/openmetadata_api.py` (the catalog read, C8b) may reach only `localhost` and `127.0.0.1` on port 8585, over http, GET only, and never in CI or offline." |
| `CLAUDE.md`, a new ground-rule bullet | 1 | none | "**The catalog read only reads.** `scan_catalog.py --read --live` (the owner, by hand) reads through `scripts/openmetadata_api.py`'s `ALLOWED_CALLS` with the bot token `OPENMETADATA_JWT` from `.env` only, never printed or saved; only a bot's token, never an admin's; people are kept as hashed refs and counted; nothing goes to AI or the ledger, and nothing is written to the catalog. Never make a real OpenMetadata call while building or testing: use the fixture and `tests/fake_openmetadata.py`." |
| `CLAUDE.md`, Key files | 1 | catalog rows from C8a | new row for `openmetadata_api.py` + `catalog_openmetadata.py`; `scan_catalog.py` row adds `--live`, `--compare-fixture`; `fixtures/catalog/` row adds `field_names.json` and `api/`; `docs/setup/openmetadata-local.md` |
| `CLAUDE.md`, Current work | 1, 2 | "C8a done; C8b next" | "C8b commit 1 built" then "C8b done; C8c next", with a short paragraph |
| `docs/plans/connectors.md`, C8 row | 1, 2 | "...C8a is done..." | "...**C8b commit 1 is built:** the read-only OpenMetadata client (localhost only), `--compare-fixture`, the catalog-only R-061 line" then "C8b is done: the fixture matches a real OpenMetadata 2.1.2" |
| `docs/plans/connectors.md`, new section | 2 | none | "The owner's local OpenMetadata read (date)": version, run ID, counts, the comparison's totals, what changed in the fixture. Counts only |
| `docs/plans/catalog.md`, status lines | 1, 2 | the C8a notes and "To build in C8b" | "C8b: `docs/plans/catalog_openmetadata.md`", and the "model shell" note marked built |
| `docs/catalog_checks.md` | 1 | R-061 from model files only | the catalog-only line, the record's tables, the new not-checked reasons, "bot rights" |
| `fixtures/catalog/contoso/README.md` | 1, 2 | the C8a files | `field_names.json`, `api/responses.json`, Contoso Finance's change; then "checked against a real OpenMetadata 2.1.2 on (date)" |
| `governance/templates/organization.yml` | 1 | no `openmetadata`, `status`, `model_metric_table` | the three blocks; `base_url: http://127.0.0.1:8585` |
| `.env.example` | 1 | the POWERBI_ keys | `OPENMETADATA_JWT=` with a comment (a bot's token, read only, never printed; setup doc) |
| Status screen, Catalog section | 1 | adapter, newest read, parts, counts | adds version, bot rights and the token's expiry date, for the `openmetadata` adapter |
| `docs/setup/openmetadata-local.md` | 1 | none | section 10 |
| Requirements 01 and 02 | | not edited by me | you update them. My suggestion: R-050 "partly built" adds the real local read; R-061 adds "found from the catalog's record alone"; R-049 and R-052 unchanged in status, with "confirmed on a real OpenMetadata" after commit 2 |

`docs/plans/service_scan.md` isn't touched.

## 12. Commands I'll run, and what I expect

With `organization.yml` on `fixture` for both the Service scanner and the catalog:

```powershell
$env:COUNTERSIGN_OFFLINE = "1"; $env:PYTHONUTF8 = "1"
```

```powershell
powershell -ExecutionPolicy Bypass -File .\run_pipeline.ps1 -SkipLoad
```

```powershell
.\.venv\Scripts\python.exe scripts\scan_catalog.py --checks --expect-fixture
```

```powershell
.\.venv\Scripts\python.exe scripts\scan_model.py --checks
```

```powershell
.\.venv\Scripts\python.exe scripts\sign.py status --model FEC
```

Expected after commit 1: rubric 8/8; all tests pass (about 1,468 + 95); safety checks 158 + 5, all
passing; policy fingerprint `6b3e75fe035a4aeb`; catalog checks **19 / 7 / 6 / 3**, matching `expected_checks.json`;
FEC 59 / 0 / 0 and 45 `IN MODEL`; ledger 100, chain intact; Service rules match. Then `git status`, showing only my
named files staged and your note unstaged. Expected after commit 2: the same, plus whatever the correction moves, said
in the commit. `mcp_server.py` doesn't change: **no Claude Desktop restart**. Restart `run_app.ps1` to see the new Status
lines.

I won't run `--live`, `sign.py sign` or `revoke`, or anything against OpenMetadata.

## 13. Risks

1. **Much of section 1 to 6 is from earlier OpenMetadata releases, not 2.1.2** (no network while planning). The client's
   calls are the most likely to be right (they've been stable); the status field, the enum value form and data model
   creation are the least. Each is a setting or a small parser fix, and your run shows which.
2. **Data models may not be creatable in the UI** (question 4). The fallback is two PowerShell lines with your admin's
   1-day token; if you'd rather not, R-060 on FEC stays "no record" and the record-only R-061 line stays fixture-only.
3. **The bot may have edit rights it can't shed** through the organization's default policy (section 2). The GET-only
   client is the guard; the rights line makes it visible.
4. **Docker exposes ports on every address by default,** and Docker Desktop's WSL networking may behave differently from
   Linux. The `Get-NetTCPConnection` check in step 3 catches it.
5. **OpenMetadata is heavy** (about 6 GB of memory, 10 GB of disk). If your machine struggles, Airflow (8080) can be left
   out of `up` (the server works without it for what we need, to confirm); I'd still run it as shipped the first time.
6. **Token expiry:** after 30 days a read stops with "expired", never a quiet pass; C8c to C8e will need a fresh token.
7. **A real read is never compared automatically** (it isn't in the repo), so a later OpenMetadata upgrade is caught by
   the version check and a new `--compare-fixture`, not by CI.

## Questions for me

1. **The bot's role and token expiry.** *Recommendation: a custom "Countersign Reader" role whose only policy allows
   ViewAll on all resources; a 30-day token; refuse a non-bot or admin token; warn (not refuse) on other edit rights.*
   No built-in role is read-only.
2. **The catalog-only R-061 line.** *Answered (2026-12-19): fail only a record that lists metrics and has no table with
   the ID column; a record with no metric table and no metrics linked is a note; a record with no tables listed is not
   checked; a model on disk keeps the files' check.*
3. **Coverage: relation, property or lineage.** *Recommendation: property* (a multi-select `models` enum on each metric),
   as the fixture already reads; lineage is possible but means data flow and costs a call per model.
4. **The model records.** *Recommendation: Dashboard Data Models created once by you with two PowerShell lines and a
   1-day admin token (if the UI can't add them), tables listed as their columns, so "has a metric table" is read from
   the record's own tables.* Alternative: no records, and R-060 on FEC stays not checked.
5. **Hand entry or CSV import.** *Recommendation: by hand* (five metrics, about 15 minutes); a CSV only if your Metrics
   page offers Import.
6. **Another version: warn or refuse.** *Recommendation: refuse another major or minor release; warn on another 2.1
   patch* (pinned in `catalog.openmetadata.version`).
7. **The base URL.** *Recommendation: `http://127.0.0.1:8585` in the demo and template* (both hosts stay allowed; both
   give the same catalog key).
8. **The commit split.** *Recommendation: yours, with `--compare-fixture` and the shape record in commit 1;* commit 2
   is the fixture correction and the record of your run.
9. **New permissions and dependencies.** *Recommendation: none.* Standard library only (`urllib`, `json`, `base64`);
   one new `.env` key; no change to `.claude/settings.json`, which already denies reading `.env` and `scans/`.

## Commit 2 plan

Status: **approved by the owner on 2026-12-21 and built.** Question 1: yes. Question 2: not needed, the owner gave the
lines. Written against `43c5f49`, from the owner's comparison file and prompt (both in the git-ignored
`Requirements/`).

In short: the live read worked and the parser needs no repair. Commit 2 makes the made-up catalog look like the real
one, adds two small lines to the read (tags by source, names that differ only in case), records the status workflow,
and rewrites the setup doc.

### A. What I think is wrong or needs a decision

**Corrections to the prompt, from the comparison file:**

1. **The change descriptions aren't on every entity.** They are on `whoami`, both type answers and the metrics. The term
   and the two model records have none, so the fixture gains them only where the real catalog had them.
2. **They aren't "unknown fields" today.** The parser already knows `changeDescription` and
   `incrementalChangeDescription` by name and deliberately keeps neither. They are dropped, but not counted among the 20.
   The 20 are: `provider` on 5 metrics, 2 unlisted keys on each of 5 metrics, 1 unlisted key on the term, and 2 on each of
   2 model records (5 + 10 + 1 + 4).
3. **The terms don't fully match.** Every path the fixture has is there, but the real term has 11 more (`href`, `provider`,
   `references`, `mutuallyExclusive`, `tags`, one unlisted key, and more about its glossary and owner).
4. **The model records do have a `displayName`.** It is their columns that have none.
5. **"Every metric has one tag" isn't certain.** The file shows 5 tags across 5 metrics, not how they are spread. The new
   count says on how many metrics they sit.
6. **The reader already handles a rule object.** It never looks at `rule`, `policy` or `role`; the verdict comes only from
   `access` and `operation`. The same goes for `roles`: the bot check reads only `isBot` and `isAdmin`. So these need
   tests, not code.

**Things I found that the prompt doesn't mention:**

7. **One real metric has no `exclusions`** (4 of 5 have it), and it is a required attribute. Only MET-0004 failed R-059, for its
   denominator, so it is most likely MET-0005, where "Rejected" makes R-059 not checked and hides the gap. No code
   change; worth a look if you meant to fill it in.
8. **Approved may not mean a person approved it.** The demo counts Approved as accepted and certified
   (`certified_by: status`). With no reviewers, MetricApprovalWorkflow approves a new metric by itself, so "2 certified"
   can be the workflow's doing. I'll say so in `docs/catalog_checks.md`. No rule changes in this commit.
9. **The C8d outline conflicts with your finding.** `catalog.md` section 15 says Countersign never sets a status "except
   creating a Candidate". With this workflow on, a metric created without reviewers becomes Approved at once. The C8d
   note will name this as open.
10. **A missing coverage property reads as "nothing to check" (a gap from commit 1).** I tried it on the fake catalog: with
    `models` not defined, the read shows 0 pairs, and "covered metric nothing links to" and the record-only R-061 line both
    say nothing to check. It should be **not checked**, since Countersign can't tell. This is the mistake your
    `modelkey` typo could have caused with `models`. **Question 1.**
11. **A made-up address can't go in the setup doc.** The repo's own rule allows made-up addresses only under `fixtures/`
    and `tests/`, and a safety check fails otherwise. The doc will spell it out: name `countersign-reader`, domain
    `contoso.example`, joined by an at sign.
12. **Clearing the clipboard may not clear its history.** If Windows clipboard history (Win+V) is on, the admin token
    stays there, and may sync to other devices. The doc will say to turn it off first, and to revoke the token afterwards.
13. **`git restore governance\organization.yml` throws away every uncommitted edit in that file,** not only the adapter line.
    The doc will say to run `git diff governance\organization.yml` first.
14. **I can't check the download addresses, the SHA-256 or the compose line numbers** (no network). They go in as you gave them.
    The hash must be checked before the file is edited, and the line numbers count from the untouched file.

### B. Fixture changes (made-up values only)

| File | Change |
|---|---|
| `openmetadata/api/responses.json`, `permissions_200` and `permissions_edit` | `rule` becomes an object: `name`, `description` and three keys with plainly made-up names (one text, two lists). `paging` is removed. It stays at 3 resources, not 104: the shape matters, not the size |
| the same file, the three `whoami` answers | `roles` removed; `href`, `description` and both change descriptions added (`fieldsAdded`, `fieldsUpdated`, `fieldsDeleted`, `previousVersion`, and one made-up key); five made-up top-level keys for the five unlisted ones |
| the same file, `metricType_200` and `modelType_200` | `href`, `description`, `schema`, `updatedBy`, both change descriptions, and `deleted`, `description`, `displayName`, `href` on each property type |
| the same file, headers | `Connection` on each 200 answer; `Cache-Control` and one made-up header on `whoami` and the types. `Content-Length` is left out: a recorded length would be wrong |
| `openmetadata/metrics.json` | on every metric: `href`, `provider`, both change descriptions; on one, the change description's made-up key holds an `owners` object with a made-up person's name, and `newValue` and `oldValue` hold owner details. Owners gain `href` and `description`. The existing Glossary tag gains `name`, `displayName`, `description` and two made-up keys. **MET-0109 Distinct orders gains a Classification tag** |
| `openmetadata/glossaryTerms.json` | `href`, `provider`, `references`, `mutuallyExclusive`, `tags`; the extra glossary and owner fields |
| `openmetadata/datamodels.json` | `href`, `entityStatus`, `tags`; the extra service fields; on Contoso Finance's columns `dataTypeDisplay` and `tags`, no `displayName`, and an empty `children` list on each inner column, as the real one has |
| `previous/openmetadata/` | the same additions, so what R-063 reports on the fixture doesn't change |
| `collibra/` | nothing |
| `field_names.json` | **no word added.** None of the unlisted keys can be named from the repo, so they stay unlisted: 5 on `whoami`; 3 on a permission rule; 1 in each change description, and 3 under its owners; 2 on a metric; 2 on a metric's tag; 1 on a term; 2 on a model record; and the unlisted header |

The fixture keeps its own variety where the real catalog had none: domains, granularity, reviewers, notes, a denominator,
model owners, two pages, and the error answers (a real read gave none, so those stay unconfirmed). The unlisted
top-level keys on metrics, terms and models are **not** copied: they would only make the fixture's unknown-field count
stop being zero. They stay "real only" in the next comparison, on purpose.

### C. Reader changes

| What | Change |
|---|---|
| Rule as an object | none needed; tests only (A6) |
| Change descriptions | none needed. **Confirmed: neither is kept in the saved read.** The parser copies named fields only; `responses_seen` keeps paths, types and counts, never a value. A test and a safety check will hold it to that |
| `provider` on a metric | becomes a known field that isn't kept, as it already is on terms. Your next live read should say 15 unknown fields, not 20 |
| Metric tags by source | a new line: `Metric tags: 2 on 2 metrics (Classification 1, Glossary 1)`. Counts only. A source other than those two shows as "other", never its own word. Kept beside the saved counts and outside the content fingerprint, so it never shows as a catalog change. Collibra's shape and reads saved before this have no such line |
| Names that differ only in case | under the custom properties line: `dataSource: not defined (a property "datasource" exists: names are case-sensitive)`, for metrics and model records; the same words in R-059's "not set up" reason. Only a name equal to the setting's own apart from case is ever shown |
| Coverage property not defined (A10) | *if you say yes to question 1:* those lines become not checked, with the reason |

### D. Tests and safety checks

New tests, about 14 *(as built: 11, some covering two of these cases)*:

- a rule as text and as an object give the same verdict; a rule whose words say "edit" doesn't change it; no `paging` is fine;
- a bot whose `roles` name an admin role is still judged by `isBot` and `isAdmin` alone;
- **a metric whose change descriptions hold a made-up person's name saves and prints nothing from them;**
- tag counts by source; an unexpected source; no tag name printed; an older saved read; the Collibra shape;
- the case line for a metric property and a model property; R-059's reason; no such line when no near match exists;
- an inner column with an empty `children` list isn't a table;
- *question 1:* `models` or `modelKey` not defined gives not checked, never nothing to check.

Existing tests that compare the fake's shapes with the fixture change where they expect no unlisted keys. The safety
checks stay at 163: "people stay restricted" and "`--compare-fixture` prints no value" gain planted change
descriptions, rule objects and tags.

### E. Doc changes

| Doc | Change |
|---|---|
| `docs/setup/openmetadata-local.md` | rewritten as the prompt lists: a Field, What to enter, Why table for every form; Docker problems; the `.env` beside the compose file against Countersign's own; the Airflow variable; policy against rule; the bot's form; the metric form and what is set after saving; suspending the workflow and leaving it suspended; the five metrics in one table with owner and `exclusions`; `Set-MetricStatuses` and `Add-DataModels`; the commands one at a time; what a good read looks like; what each stop means |
| `docs/catalog_checks.md` | a section on how a status is read and who owns it: the workflow, its 403, resuming approves again, Approved isn't proof of a person (A8); the tag count and the case line |
| `docs/plans/catalog.md` | the C8d note: the catalog's workflow owns the status, C8d never sets it, a capability such as `status_writable` is false when a workflow owns it, and creating a Candidate is open (A9). No code |
| this file | "Live result, Dec 21, 2026", counts only; sections 3.2 and 10 and question 4 marked as replaced by the setup doc |
| `docs/plans/connectors.md`, `CLAUDE.md` | C8b done; C8c next |
| `fixtures/catalog/contoso/README.md`, the fixtures' `_about` lines | checked against a real OpenMetadata 2.1.2 on 2026-12-21, and what stays different |

**The two PowerShell functions** will read the token from the clipboard into a variable that exists only inside the
function, print only its length, stop if it is empty, and clear the clipboard even when a call fails. I'll try them in
Windows PowerShell with stand-ins for the clipboard and web commands, so no call is made and your clipboard isn't touched.

### F. Expected numbers

| | Now | After commit 2 |
|---|---|---|
| Unit tests | 1,517 | about 1,531 *(as built: 1,528)* |
| Safety checks | 163 | 163 |
| Rubric | 8/8 | 8/8 |
| Policy fingerprint | `6b3e75fe035a4aeb` | the same |
| FEC model checks | 59 / 0 / 0 | the same |
| Ledger | 100 | 100 |
| Fixture catalog checks (passed / failed / not checked / nothing) | 19 / 7 / 6 / 3 | **the same**, and no row of `expected_checks.json` moves |
| Fixture read | 7 metrics, 4 pairs, 0 unknown fields | the same, plus the tag line |

Section 7 expected the fixture read's content fingerprint to move once more. I now expect it to stay: everything added is
something the parser doesn't keep. If it moves, I'll say why.

One commit after the pipeline passes, named files only, without `governance/organization.yml`, `Requirements/` or your
note in `service_scan.md`. No push.

### G. Questions

1. **A missing `models` or `modelKey` property: not checked instead of nothing to check (A10)?** *Recommendation: yes.* It is
   small, it moves no pinned row, and "not checked never counts as passed" is a ground rule.
2. **May I read `C:\OpenMetadata\2.1.2\docker-compose.yml`?** The doc should show the lines around `DB_PASSWORD` in the
   ingestion service, and I haven't seen them. *Recommendation: yes, that one file only, never the `.env` beside it.*
   Otherwise paste those few lines, or I'll describe the place in words.

## Live result, Dec 21, 2026

The owner's local OpenMetadata 2.1.2, every port on 127.0.0.1, run by hand. Counts only. The last of three reads: run
`20261221T060130Z-openmetadata-d5d85c`.

| | |
|---|---|
| Calls | 8, one of each |
| Bot | a bot, not an admin; rights: view only; token expires 2027-01-20 |
| Custom properties | Metric 7 of 7; Dashboard Data Model 1 of 1 |
| Metrics | 5: accepted 2, in progress 2, not in the map 1 ("Rejected"); 5 with an ID; certified 2 |
| Terms, model records | 1 term, linked to 1 metric; 2 records, 1 matching `model_source.folders` |
| Coverage | 5 metric-to-model pairs |
| People | 1 person and 1 team, counted only; 0 values withheld |
| Unknown fields left out | 20 |
| Changed since the last read | worked across the three reads: exactly the edits made in between |
| Checks | **12 passed, 8 failed, 6 not checked, 2 nothing to check** |

Every deliberate problem was caught, and nothing passed or failed unexpectedly: R-053 on MET-0003, R-059 on MET-0004,
R-061 on `fec` and (from its record alone) on `fec-archive`, and R-060 check 1 on MET-0001 to MET-0004, which have no
links until C8c. MET-0005's "Rejected" and `contoso-sales`, which that catalog doesn't know, are not checked.

**What it settled:** the parser needed no repair; metrics carry the stage natively (`entityStatus`), so
`catalog.status.from` stays `native`; a multi-select enum works for coverage; the reader role gives view only; and the
status belongs to the catalog's own workflow (`docs/catalog_checks.md`, "The status belongs to the catalog").
