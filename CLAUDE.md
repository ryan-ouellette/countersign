# Countersign: instructions for Claude Code

**If it isn't signed, it doesn't count.**

Countersign governs the metadata around a semantic layer (definitions, descriptions, synonyms, lineage
and sign-offs) so the layer is enforced, people are pointed to the right answers, and models are
AI-ready. It never touches the data itself. AI drafts and fixes metadata, a named person signs it, and
only signed metadata counts. This repo is the reference implementation on public FEC data
(independent expenditures, 2024 cycle) with dbt, MetricFlow and DuckDB. Owner: the person listed in
`governance/signers.yml`.

## Ground rules (never break these)

- **Personal machine and public data only.** Keep this project fully separate from any employer:
  no employer data, systems, names, documents or code, ever.
- **Numbers always come from queries, never from AI.**
- **Every exchange with AI goes through `scripts/ai_gateway.py`.** No other script may name a model
  endpoint or import a network library. `scripts/check_ai_safety.py` enforces this; the only exceptions
  are `scripts/load_fec.py`, which may reach www.fec.gov, and `scripts/powerbi_admin_api.py` (the Power BI
  scan and the tenant capture), which may reach `api.powerbi.com`, `api.fabric.microsoft.com` (GET only) and
  `login.microsoftonline.com` only. Nothing calls Microsoft Graph. `scripts/openmetadata_api.py` (the catalog read,
  C8b) may reach only `localhost` and `127.0.0.1` on port 8585, over http, GET only, and never in CI or offline.
  `scripts/openmetadata_write_api.py` (C8d) may reach the same two hosts and port, only through its seven `ALLOWED_CALLS` (GET,
  one POST and one PATCH on metrics), with its own bot's token.
- **Only allowed AI providers are called.** The gateway calls only providers listed in `adapters.ai_providers`
  in `organization.yml`, read from this repo's file on every call; anything else is refused and logged as
  `blocked_provider`. An empty list means Countersign calls no model (agents over MCP aren't covered by the
  list). No variable, path or setting can add a provider; tests use `stand_in_providers`, which only works
  with a stand-in model. A safety check enforces this.
- **The review app is the one local web server.** Streamlit runs only under `scripts/review_app/`, bound
  to 127.0.0.1 with usage statistics off (`.streamlit/config.toml`, and the same flags in `run_app.ps1`).
  `countersign_core` never imports Streamlit, and the app imports nothing from the AI side. Safety checks
  enforce all three.
- **AI only drafts. The AI never signs.** Only a person signs. The MCP server (`scripts/mcp_server.py`)
  has no tool to apply, certify, sign, revoke or change a signing policy, and must stay that way. Every
  MCP tool is registered through `governed_tool`. `governance/signers.yml` lists people only.
- **Only allowed roles sign.** Each organization picks which roles may sign in Countersign (Business
  Analyst, Business Owner, Product Owner) in `organization.yml` (`signing.allowed_roles`); each signer in
  `signers.yml` has a role (the admin flag comes with L2). `allowed_roles` left in `signers.yml` refuses
  signing, so the two files can never disagree.
- **Who is signing comes only from the identity source** (`countersign_core/identity.py`, step 4): today
  git plus `signers.yml`, read with every `GIT_*` variable removed. Sign, revoke, reject, the Status screen
  and the commit guard all ask it. No token, setting or environment variable names a signer.
- **Two approvals.** An allowed signer signs in Countersign (V3), then the approver accepts in Collibra
  (V1). Countersign never marks anything certified or approved in Collibra.
- **Separation of duties** (the Countersign signer can't also be the Collibra approver) is off by default
  (decision N12 in `docs/plans/enterprise.md`). Only an admin can switch it (organization default and per-model overrides), and each change is a signed
  ledger entry. Planned; it needs the Collibra connector, so don't build it yet.
- **Ledger format changes need the owner's OK first**, and the existing entries must stay valid.
- **CI uses no secrets and never calls a model.** The workflow has a read-only token, runs the gateway offline
  (`COUNTERSIGN_OFFLINE=1`; `CI` or `TF_BUILD` also turn it on) and never reads `.env`. Stand-in dbt build
  results exist only in CI tests, in temporary projects; `sign.py`, the rubric and the review app refuse them
  everywhere else. Safety checks enforce all of this (`docs/ci.md`).
- **Never commit** `.env`, `data/*.duckdb`, `drafts/`, `governance/ai_gateway_log.jsonl`, `backups/` (model files from
  before each write) or `scans/` (Power BI Service scans: a tenant's metadata, people's names and emails included; and
  catalog reads, C8a).
- **Only the owner writes to a model.** Claude never runs `apply_model.py --write` or `--undo ... --write` on this project; dry runs
  are fine, and writes are tested only in throwaway projects.
- **Signed items are the owner's.** Signatures live only in the sign-off ledger (`python scripts/sign.py
  status` lists what is signed). Do not edit a signed item (models, dimensions, entities and metrics in
  `fec_semantic/models/marts/*.yml`, their SQL and upstream SQL, the seeds they depend on, and reviews in
  `fec_semantic/seeds/filing_reviews.csv`) without telling the owner first: an edit voids the signature.
- **Direction rules for future connectors:** never write to source systems (Snowflake, Fabric). Writes
  to Power BI models are metadata only: never data, never measure logic. Collibra is the source of truth.
- Ask before adding dependencies, and pin every version in `requirements.txt`.
- Commit or push only when the owner asks.
- **No Claude attribution.** Commit messages and pull requests carry no `Co-Authored-By` trailer, no
  "Generated with Claude Code" line and no session link. `.claude/settings.json` turns these off
  (`attribution.commit` and `attribution.pr` empty, `attribution.sessionUrl` false); keep it that way.
- **Claude never reads `scans/` or `.env`.** `.claude/settings.json` denies `Read(./scans/**)` and `Read(./.env)`, which
  also covers the Grep and Glob tools. A shell search doesn't respect that list or `.gitignore`, so repo-wide shell
  searches use **`git grep`** (it searches tracked files only, so `scans/`, `.env` and every other git-ignored file are
  left out). Otherwise, name the folders (`scripts tests docs fixtures governance`) or exclude `scans/` and `.env`
  (`grep -r --exclude-dir=scans --exclude=.env ...`). Never run plain `grep -r` from the repo root.
- **If a safety filter or permission prompt blocks an action, stop and tell me. Never retry it another way.**
- **"Not checked" never counts as passed.** A check that can't run (missing access, such as no dbt manifest
  or no real build results) reports "not checked" with the reason and what to do, and that blocks signing
  and AI use just like "failed" (`countersign_core/rules.py`). No code path may turn it into "passed", and
  stand-in build results count only in a test run, never because of an environment variable.
- **Never discard, reset or overwrite uncommitted changes** (`git checkout`, `git restore`, `git reset`,
  `git stash`, `git clean`, or anything else that throws away work in the working tree or index) without
  asking the owner first.
- **Commit only with this repo's configured git identity.** Each commit's author and committer email (and each
  annotated tag's tagger email) must be one listed in `governance/signers.yml` as of that commit's parent.
  `setup.ps1` sets the repo identity and turns on the tracked pre-push hook (`.githooks/pre-push`);
  `check_commit_identity.py --history` checks every commit in `run_pipeline.ps1`, in the hook and in CI.
  The only email addresses written in the repo are listed signers' and, in files under `fixtures/` and
  `tests/` only, made-up ones on reserved example domains (example.com, example.org, example.net, or a domain
  ending in .example). A message names the file and line, never the address (`countersign_core/repo_addresses.py`,
  safety check in the identity group; step 2b of `docs/plans/enterprise.md`).
- **The Power BI Service scan only reads.** `scripts/scan_service.py` reads metadata through the adapter in
  `adapters.service_scanner` (built: `none`, `fixture`, `powerbi_admin_api`); it never writes to Power BI, never
  reads data rows, and nothing from a scan goes to AI. People's names, emails, role members and RLS filter text are
  classified restricted. Scans are saved only in the git-ignored `scans/service/`, never in the ledger. The real
  Microsoft client (`scripts/powerbi_admin_api.py`, step C1b) makes only the calls in its `ALLOWED_CALLS` (sign-in,
  the four scanner calls and, from C4b, seven read-only tenant calls: tenant settings, connections, gateways,
  capacities, pipelines, apps, app users; and, from L1, the read-only activity events call, whose person fields are dropped
  before anything is saved; no write call), refuses offline and in CI before reading `.env`, reads its three
  `POWERBI_` keys from `.env` only, never prints a secret or token, and runs only when the owner runs
  `scan_service.py --live` by hand; the pipeline never reaches a tenant. Never make a real Power BI or Microsoft
  call while building or testing: use the fixture and the fake transport (`tests/fake_powerbi.py`). A value with a
  person inside it (an identity pattern matches: OneDrive paths, emails, user folders, the organization's own) is
  restricted as a whole, worked out when a scan is read; the built-in patterns can't be switched off. The tenant
  capture (`scan_service.py --tenant --live`) saves to the git-ignored `scans/tenant/`; it never saves credential
  details, and security group names and IDs, capacity admins, pipeline and app users and app publishers are restricted.
  The activity capture (`scan_service.py --activity --live`, L1) saves daily counts by item and activity name to the
  git-ignored `scans/activity/`; no event is ever saved, and no person field is ever read.
- **Power BI model files are read only, from an allow-list.** `scripts/scan_model.py` reads PBIP semantic model folders
  on disk (`adapters.model_source`: `none` or `pbip_folder`; `model_source.folders`) and calls no service. It opens only
  `definition.pbism`, `.platform`, `definition/**/*.tmdl` and the `Copilot/` files named in
  `countersign_core/model_files.py`, through its one open call; never `.pbi/` (`cache.abf` is a copy of the model's
  data, `localSettings.json` is per-user), never a data file, never a link out, and it never decodes entered data. The
  same identity patterns restrict a person inside any model text; RLS filter text is always restricted. Nothing from a
  model goes to AI or the ledger. `.githooks/pre-commit` refuses a staged `.pbi/`, `*.abf` or `localSettings.json`, and
  `scan_model.py` won't run while git tracks or stages one. Claude never opens a `.pbi/` folder either. Fabric's Get
  Semantic Model Definition call is not allowed (it needs write permission; `docs/plans/model_pbip.md` section 3).

- **The catalog read only reads.** `scan_catalog.py --read --live` (the owner, by hand) reads through
  `scripts/openmetadata_api.py`'s `ALLOWED_CALLS` with the bot token `OPENMETADATA_JWT` from `.env` only, never printed or
  saved; only a bot's token, never an admin's; people are kept as hashed refs and counted; nothing goes to AI or the
  ledger, and the read writes nothing to the catalog. Never make a real OpenMetadata call while building or testing: use the
  fixture and `tests/fake_openmetadata.py`.

- **Catalog writes are the owner's, and only signed values** (C8d). Only the owner runs `apply_catalog.py --write` or
  `--undo`, and a write holds only what a person signed. Countersign never sets a catalog status, never deletes a metric, and never writes a
  person, a metric ID or what a model covers. Never make a real write while building or testing.

## Environment

- Windows, PowerShell, project at `C:\Development\Countersign`.
- Virtual environment: `.\.venv\Scripts\Activate.ps1` (Python 3.11).
- Set `$env:PYTHONUTF8 = "1"` before running dbt or mf.
- Run `dbt` and `mf` from inside `fec_semantic\`. Partial parsing is off on purpose.
- Pinned toolkit: dbt-core 1.12.7, dbt-duckdb 1.11.1, dbt-metricflow 0.16.0, duckdb 2.0.1, mcp 2.3.0,
  streamlit 1.67.0, pyyaml 6.0.4, sqlglot 30.34.0 (parses native SQL in Power BI queries, C5).
- `$env:COUNTERSIGN_OFFLINE = "1"` turns on the gateway's offline mode locally (no real model calls, `.env`
  not read). Leave it unset to draft with a real model.
- Tests and safety checks change a throwaway copy of `organization.yml` by meaning, never by matching its lines
  (`countersign_core/settings_edit.py`), and every copy starts on `adapters.service_scanner: fixture`, so they pass
  whatever the owner's local file says or how an editor laid it out. The repo's `.vscode/settings.json` turns off
  format-on-save for YAML.

## Check your work before saying it's done

```powershell
powershell -ExecutionPolicy Bypass -File .\run_pipeline.ps1 -SkipLoad
```

It must finish with every model and metric passing the rubric and all AI safety checks passing.
The same checks (without the data steps) run in GitHub Actions on every push; see `docs/ci.md`.

- **While fixing, re-run only what failed,** with `CI=true` and `COUNTERSIGN_OFFLINE=1` set, as the pipeline does:
  `python -m unittest tests.test_x.Class.test_y`, or `python scripts/check_ai_safety.py --only "part of the check's name"`
  (repeatable; `--list` prints every name). A partial safety run writes no report and never replaces the full run.
  To save time, Claude may run several of these test commands side by side, each in its own process, with a throwaway helper
  kept outside the repo. It is only for fixing: the pipeline and CI never use it and run every test one after another in one
  process (`python -m unittest discover -s tests -t .`), and only that run counts before a commit. A result is read from the exit
  code, never from the printed text. Every test writes only to its own temporary folder; keep it that way.
- **One full pipeline run,** only once those pass, right before the commit.
- **Never stop and restart a full run that's still going.** If one fails, report the failing names and the first error
  lines, then fix and re-run only those.
- **No fixed date in test data that is compared with the real clock or a max age.** Stamp it relative to now, as
  `_fresh_start()` in `check_ai_safety.py` does.

After changing `scripts/mcp_server.py`, the owner has to fully quit and reopen Claude Desktop to load it.

## Key files

| Path | What it is |
|---|---|
| `scripts/load_fec.py`, `profile_data.py` | Loader and profiler |
| `scripts/check_governance.py` + `governance/rubric.yml` | Rubric as code |
| `scripts/countersign_core/rules.py` | Rule results: passed, failed or not checked. Each check declares the access it needs (`Access`) and its kind (automatic; AI-assisted and attestation reserved, always not checked). `dbt_state.dbt_access` says what the dbt project offers; the Service rules plug in the same way later |
| `governance/organization.yml` + `scripts/countersign_core/settings.py` + `scripts/check_settings.py` | Organization settings: adapters, toggles, sensitivity defaults and ceilings, conventions, retention. Every key required; unbuilt toggles and adapters must keep their defaults. Read by the check, the identity core (`adapters.identity`, `signing.allowed_roles`, from step 4), the ledger store (`adapters.ledger_store`, step 5), the AI gateway (`adapters.ai_providers`, on every call, step 6; the `sensitivity` block, step 8), the catalog reader (`adapters.governance_catalog` and the `catalog:` block, C8a) and the Status screen. The sensitivity floors are settings rules: unclassified at least confidential, no ceiling above confidential, gemini always public-only, sample values for public columns only. New organizations copy `governance/templates/organization.yml` |
| `scripts/countersign_core/identity.py` | The identity interface (`IdentitySource`: `current`, `signer_for`, `confirms`, `people`, `ledger_fields`) and its one implementation, `GitSigners`; the core's role rules and `acting()`, worked out once per confirmation, whose `entry_fields()` every ledger entry copies |
| `scripts/draft_metric.py` | Shared drafting core: evidence, checks, stamping, apply |
| `scripts/sign.py` + `scripts/countersign_core/` | Sign-off command (status, verify, sign, revoke, backfill-snapshots, check-append) over the plain Python core: items, fingerprints, ledger, signing, snapshots, drafts, and the read-only inbox and review used by the review app |
| `governance/signed/` | Signed-definition snapshots, one file per fingerprint; written when signing |
| `run_app.ps1` + `scripts/review_app/` | The review app (Streamlit): start it with `run_app.ps1`, then open http://127.0.0.1:8501. Status screen so far (read only); Inbox and Review come next |
| `governance/signers.yml` | The people (data for the git identity source): each signer ID with the git user.name and user.email it must match and their role (no default role; the admin flag comes with L2). Which roles may sign is in `organization.yml` |
| `scripts/countersign_core/ledger_store.py` | The ledger storage interface (`LedgerStore`: `location`, `read_lines`, `head`, `append`; no edit or delete) and its one implementation, `jsonl`, picked by `adapters.ledger_store`. Nothing else opens the ledger file. `append` refuses unless the head is still the one the caller planned against, and writes raw LF bytes in append mode. Also the read-only append-only check across git history (`sign.py check-append`) |
| `governance/signoffs.jsonl` | The sign-off ledger: append-only, hash-chained, one entry per signature; written only by `sign.py`, through the ledger store. Every new entry is `"schema": 3` with a `section` (`metadata` today; `service_governance` and `waivers` reserved) and `signer_role`, from a closed field list; the 55 earlier entries (schema 1) count as `metadata` and are never rewritten. Schema numbers never go down. `batch_id`, `batch_size` and `batch_exception` are for bulk sign-off (R-093): the ledger checks a batch's rules (`ledger.batch_problems`), and only `signing.commit_batch` writes one. Only people's decisions go in it, never rule results or scans |
| `scripts/ai_gateway.py` + `governance/ai_policy.yml` | The only way to AI: allowed providers and sensitivity ceilings (from `organization.yml`), allow-list, detectors, audit log (the mechanics, in `ai_policy.yml`) |
| `scripts/countersign_core/ai_policy.py` + `policy_baseline.py` | The one reader of `ai_policy.yml`: `load_policy` joins its mechanics with `organization.yml`'s `sensitivity` block into the policy the gateway, MCP server, `draft_metric.py` and safety checks use. A key in both files stops. The policy fingerprint covers both files; the demo's is pinned in `policy_baseline.py` (`6b3e75fe035a4aeb` from C6 commit 1, when `allowed_kinds` gained `model_metadata` and `expression` and the key `expression_text` came in; `86981843dfb0b0b4` before), and a deliberate policy change updates the pin in the same commit. `policy_baseline.py` also pins the demo's Power BI model levels (`DEMO_MODEL_LEVELS`), which sit outside the fingerprint |
| `scripts/mcp_server.py` | Countersign as an MCP server for Claude Desktop |
| `scripts/check_ai_safety.py`, `ai_exposure_report.py` | Leak tests and the exposure report |
| `docs/changed_only_scans.md` | How changed-only Service scans work, for a non-technical Power BI admin: an example day, the 30 minutes, the two modified calls, the daily full scan, stale workspaces, call limits |
| `.github/workflows/checks.yml` + `docs/ci.md` | CI on every push and pull request: no secrets, read-only token, gateway offline, stand-in build results for the unit tests; Azure DevOps notes |
| `scripts/check_commit_identity.py` + `scripts/countersign_core/commit_identity.py` + `.githooks/pre-push` | Commit identity guard: `--history [--rev SHA]` checks every commit and annotated tag against its parent's `signers.yml`; `--configure [--signer ID]` (run by `setup.ps1`) sets the repo-level identity, `user.useConfigOnly` and `core.hooksPath` |
| `scripts/countersign_core/runtime.py` | What "in CI", "offline" and "stand-ins allowed" mean, for the gateway and `dbt_state` |
| `scripts/countersign_core/quiet_write.py` | Writes `report.json`, `ai_safety_report.json` and `ai_exposure_report.md` only when their content changes (timestamps left out of the comparison), as LF bytes, so a second pipeline run leaves git clean. A safety check proves it |
| `scripts/scan_service.py` + `countersign_core/service_scan.py` + `countersign_core/scan_store.py` | The Power BI Service scan (Connectors C1a, C1b): the scanner interface and the fixture scanner, batches of 100, up to `scans_in_flight` at once, polling every `poll_seconds` (only `Succeeded` is done; an exact `Failed` fails the batch at once), the parts record (present, partial or missing, with why), counts, classification of identities (by where a value sits, and from C1c by what it contains: the identity patterns), `scan_service.py --identities`, `service_access()` for rules; and the store of saved scans in `scans/service/` (git-ignored, `service_scan.keep_runs`; pruning keeps each adapter's and tenant's newest complete and newest scan, C2; one real scan at a time, `run_lock`) |
| `scripts/countersign_core/service_rules.py` + `docs/service_rules.md` | The Service rules (C3, C4a): the rulebook (`service_rules` in `organization.yml`), access per workspace and model, R-075 to R-078 (row-level security), R-079 and R-080 (data sources), R-081 (workspaces), R-082 (reports; visual checks reserved; app copies skipped), from C4b the tenant settings rules R-070 and R-083 (`tenant_rules.py`) and the capture rules (`capture_rules.py`) on the newest saved tenant capture, reserved lines kept out of the roll-up, the report `scan_service.py --rules` prints and the Status screen shows, and the comparison with the fixture's `expected_rules.json`. Findings never name a person and never reach AI or the ledger; the doc explains each rule for a Power BI admin |
| `scripts/countersign_core/tenant_rules.py` | The tenant settings rules (C4b, commit 2) on a saved tenant capture, with no Microsoft call: `service.tenant.baseline` (R-070: each setting against the baseline; a change fails, new and removed settings are notes by default) and `service.tenant.settings` (R-083: the settings `service_rules.tenant_settings.expected` names). The baseline: `scan_service.py --tenant --set-baseline [RUN_ID]` writes the git-ignored `scans/tenant/baseline.json` (the previous one kept once; its capture never pruned); the fixture's is committed in `fixtures/powerbi_service/contoso/tenant/baseline.json`. `--rules --tenant-run RUN_ID` shows only the rules on a named capture, as of its own time, and runs no rule on a scan; a capture's RUN_ID may be its last six characters. Groups are counted, never named; property values shown only for Boolean and Integer |
| `scripts/countersign_core/capture_rules.py` | The rules on a tenant capture's other parts (C4b, commit 3), with no Microsoft call: `service.connections.names` (R-079), `service.gateway.setup`, `service.capacity.state`, `service.capacity.admins`, `service.pipeline.users`, `service.pipeline.stages`, `service.app.users` (R-083) and the reserved `service.security_groups`. Connections and gateways are only those shared with the scanner; a workspace is looked up only in a scan of the capture's tenant; users and admins are counted, never named; a connection's path never shown |
| `scripts/countersign_core/source_key.py` | One key for a data source (C4a): type, server or host, database or path, with spellings removed; personal storage by identity patterns or a local drive; what a finding may show (never a path or anything past a URL's host). Lineage steps (R-051, R-064) reuse it |
| `scripts/countersign_core/scan_changed.py` | Changed-only scans (C2, `scan_service.py --changed`): the base (newest usable scan of the adapter and tenant), the decision (changed, full with its reason, or "nothing to do yet"), the merge (whole workspaces replaced, removals, data sources by who uses them, moved items), stale workspaces and the kind, changes and stale lines for the summary and Status screen |
| `scripts/countersign_core/scan_shape.py` + `fixtures/powerbi_service/field_names.json` | The structure check (C2, Part A): a saved scan's shape against the fixture (`scan_service.py --compare-fixture`) and the shape of each answer a live run records (`responses_seen`). Field paths, types and counts only; a key or header name not in `field_names.json` shows as unlisted, so nothing from a tenant is printed |
| `scripts/powerbi_admin_api.py` | The real Power BI scanner client (C1b): the host and call allow-lists, client credentials sign-in (token in memory only), the call budget (10% under Microsoft's hourly caps), retries (429, 5xx, timeouts), stops (401 twice, 403, refused sign-in), the dry run, and from C2 a record of each answer's shape (never a value). From C4b: the three hosts (the Fabric one GET only), two scopes (a Power BI token and a Fabric token, each sent only to its own host), the seven tenant calls, paging (a continuation token only as the previous page gave it; `$top` and `$skip`) and per-minute budgets for the Fabric calls. Tested only through `tests/fake_powerbi.py` with the network blocked |
| `scripts/countersign_core/tenant_capture.py` + `fixtures/powerbi_service/contoso/tenant/` | The tenant capture (C4b, `scan_service.py --tenant`): tenant settings, connections and gateways shared with the scanner, capacities, pipelines, apps and app users; each part present, partial or missing with why (a failed call is never an empty list); credential details and public keys never saved; classification (security groups, admins, users, publishers and non-Boolean/Integer setting values restricted, plus the identity patterns); counts; the content fingerprint; `--setting-names` (Microsoft's catalogue, never state or a value); saved in the git-ignored `scans/tenant/`, pruned per adapter and tenant (`tenant_capture.keep_runs`). No rules yet |
| `scripts/countersign_core/activity_capture.py` + `fixtures/powerbi_service/contoso/activity/` | The activity capture (L1, `scan_service.py --activity`): how often each item was used, counts only. `READ_FIELDS` is the whole list of event fields ever looked at; days present, partial or missing with why, and settled `settle_hours` after they end; `best_days` (each day once, from its best capture), `prune` by day (`activity_capture.keep_days`), `USE_KINDS` (what each activity name means as use), `--activity-names`. Saved in the git-ignored `scans/activity/`, never in the ledger, never sent to AI |
| `fixtures/powerbi_service/contoso/` | The made-up fixture tenant (`contoso.example`), in the shape of Microsoft's scanner responses; `api/responses.json` holds the recorded responses the real client's tests use |
| `docs/setup/powerbi-trial-tenant.md` | The tenant setup checklist for the real scan: app registration, security group, 30-day secret, tenant settings, `.env` keys, first dry run and `--live` run |
| `scripts/countersign_core/catalog_rules.py` + `docs/catalog_checks.md` | The catalog checks (C8a, commit 3), `scan_catalog.py --checks`: R-061, R-060 checks 1 to 4 (3: types and units only, `formula_fit.py`, C8c), R-052, R-059, R-053, R-063 notes, on the newest saved read and the configured models, worked out each time; links read from `Countersign_MetricLink` annotations (`pbip_model.metric_link_of`, in no fingerprint); the fixture's `expected_checks.json` compared in the pipeline. Findings never name a person, a description or a formula, and never reach AI or the ledger |
| `scripts/countersign_core/pbi_links.py`, `metric_link.py` + `docs/metric_links.md` | Signed metric links (C8c, commit 1; R-056, R-057): "this measure is that catalog metric", or "it is a supporting measure", signed per lineageTag (`pbilink:<model>:<lineageTag>`, kind `pbi_link`) with `sign.py sign --link ... --metric ID` or `--supporting`, or `--batch --kind link` (offers only exact name matches among the metrics the catalog lists for the model; no AI). `metric_link.py` is the shape only, which any part may load; `pbi_links.py` is a person's side: refusals, statuses, and the plain facts (`facts`) the catalog checks get, since `catalog_rules.py` may not read the ledger. Links name the catalog by a hash of `catalog.id`. A made-up, old or incomplete read signs nothing outside a test project |
| `scripts/countersign_core/catalog_evidence.py` | Catalog definitions as evidence for Power BI drafts (C8c, commit 3; R-024): the only door from a saved catalog read to the AI side. A linked metric's name, description, calculation and exclusions, as `catalog:<ID>`, never a person, note, tag or withheld value; public catalog and public model only; none from an old, incomplete or made-up read. It can't tell whether a link is signed: `review_model.py` shows that. The demo's `catalog.sensitivity` is pinned (`DEMO_CATALOG_LEVEL`), outside the policy fingerprint |
| `scripts/countersign_core/metric_ending.py` | The metric ending (C8c, commit 2): the shape only, which any part may load. `split`, `ends_like`, `build` and the check of `catalog.ending`; the endings Countersign wrote are also known by their hashes in the write log. The person's side (`pbi_links.py`) works out the expected ending and its status |
| `scripts/scan_catalog.py` + `scripts/countersign_core/catalog_store.py` | Reading the catalog (C8a, commit 2): `--read` saves a read in the git-ignored `scans/catalog/` and prints counts only, with what changed since the previous read of the same catalog (R-063); `--dry-run`, `--list`, `--show`, `--fixture-previous`; pruning per adapter and catalog, one read at a time, `freshness` for the checks and the Status screen. In CI only `none` and `fixture` read. From C8b: `--read --live` for `openmetadata` (by hand; otherwise a dry run), `--compare-fixture`. Nothing to AI or the ledger |
| `scripts/openmetadata_api.py` + `scripts/countersign_core/catalog_openmetadata.py` | The local OpenMetadata read (C8b): the client (allow-list, token from `.env`, retries, stops, budget, paging) and the call plan with no network of its own (version, bot and rights checks, custom properties, the lists, responses' shapes, `--compare-fixture`). Tested only through `tests/fake_openmetadata.py` with the network blocked |
| `scripts/openmetadata_write_api.py` | Writing to the local OpenMetadata (C8d, commit 1): the seven approved calls, what a new metric and a patch may hold (never a status, a person, an ID, coverage or a rename), the writer bot's exact rights checked before any write, a write never sent twice (`WriteUnknown`: read it back). Only `apply_catalog.py` may load it. Tested only through `tests/fake_openmetadata.RememberingOpenMetadata` with the network blocked |
| `scripts/review_catalog.py`, `apply_catalog.py` + `docs/catalog_writes.md` | A person's side of catalog writes (C8d, commit 2), with no AI: prepare, review, check and reject an entry in the git-ignored `drafts/catalog/`; then write signed entries, list backups (`backups/catalog/`, git-ignored) and undo. Commit 3: `match`, `shell` (a new metric from a measure) and `person` (the hash for `catalog.approvals.signers`) |
| `scripts/draft_catalog.py` + `scripts/countersign_core/catalog_drafting.py`, `catalog_entry_file.py` | AI drafts of a catalog metric's empty fields (C8d, commit 3), through the gateway, from the measures linked to it in a public model; unsigned, in the metric's entry file (which both the drafter and a person's commands read and write). A draft that fails a check isn't saved; the draft log (`"source": "catalog"`) must match it at sign-off |
| `scripts/countersign_core/catalog_shells.py`, `metric_match.py`, `catalog_default.py` | New metrics from measures (C8d, commit 3): a person's side of a shell (prepare, sign, statuses); the match by name and formula, with no AI; and the status the catalog gave a metric Countersign made, carried from read to read, never shown as a person's approval |
| `scripts/countersign_core/catalog_approvals.py`, `catalog_collibra_write.py` | Who approved a signed metric (R-019), counts only, on made-up answers; and what a Collibra write would send, pure functions that only tests load |
| `scripts/countersign_core/catalog_entry.py`, `catalog_entries.py`, `catalog_writes.py`, `catalog_openmetadata_write.py`, `catalog_write_log.py` | Behind them: the entry's shape (any part may load it); a person's side (sources, refusals, statuses, `facts` for the checks); the writer, which reaches a catalog only through the `Target` it is handed; OpenMetadata's patch, as pure functions; and the write log's reader, for the Status screen and the exposure report, which never load the writer |
| `scripts/countersign_core/catalog.py`, `catalog_fixture.py` + `fixtures/catalog/contoso/` | The governance catalog, read side (C8a): `CatalogSource`, `Capabilities` (what a catalog can't do is not checked), `CatalogConfig` from the `catalog:` block, `parse_openmetadata` and `parse_collibra` (pure functions over recorded pages; parts present, partial or missing with why), people only as `user:`/`team:` hashes, identity patterns withhold a whole value, the metric ending's pattern; the fixture adapter reads the made-up catalog in either shape (`catalog.fixture_shape`). No network, no AI, no ledger |
| `scripts/countersign_core/settings_edit.py` | Tests and safety checks only: change one setting in a throwaway copy of `organization.yml` by its dotted path, keeping layout and comments; refuses the real file |
| `scripts/countersign_core/repo_addresses.py` | Which email addresses may be written in the repo: listed signers anywhere, reserved example domains only under `fixtures/` and `tests/` |
| `scripts/scan_model.py` + `countersign_core/pbip_model.py` | Power BI model files (C5, R-047): `scan_model.py --read` prints counts only for each configured PBIP model; `pbip_model.py` builds the model (tables, columns, measures, descriptions, display folders, summarize settings, relationships, synonyms, roles, AI instructions) with each item's key (`pbi:<model>:<kind>:<table>[:<item>]`), lineageTag, file and lines, and fingerprint, for C6 and C7; people inside any text restricted |
| `scripts/countersign_core/model_files.py` | The model file allow-list and the one way to open a model file (`read_model_file`): never `.pbi/`, never a link, never outside the folder, never over `max_file_kb`; the data-file rules shared with `.githooks/pre-commit` |
| `scripts/countersign_core/tmdl.py`, `m_source.py` | A small TMDL reader (a line it can't place makes the file not checked) and each table's own source from its M text (database table, native SQL through sqlglot, file, web, another query, entered data, couldn't check) |
| `scripts/export_marts.py` | Copies the three dbt marts to Parquet in the git-ignored `data/powerbi/` for Power BI Desktop (a pipeline step after `dbt build`); shares no code with the model reader |
| `scripts/countersign_core/model_rules.py` + `docs/model_checks.md` | The checks on Power BI model files (C5, commit 2), `scan_model.py --checks`: `model.read`, descriptions through `rubric.yml`'s `power_bi_tables`, `power_bi_columns` and `power_bi_measures` (vague phrases, the name again, supporting measures by convention, R-057), `model.id_columns.summarize` (R-074: ID and year columns, named as such; `summarizeBy` missing is not checked), `model.table.source` (R-051: each table's source, personal storage, the dbt model of the same name); switches in `model_checks:`; results in the git-ignored `scans/model/` and on the Status screen, never to AI or the ledger. The fixture's `expected_checks.json` is compared in the pipeline (`--expect-fixture`) |
| `scripts/countersign_core/model_levels.py`, `model_pieces.py` + `docs/model_drafting.md` | AI drafting for Power BI items (C6, commit 1): each model's level from its `model_source.folders` entry (`sensitivity`, `lowered_because`, `owner`), Countersign's suggestion from lineage (the highest level of the dbt models its visible tables trace to; untraced counts as `unclassified_as`), a level below the suggestion refused without `lowered_because`, who may receive it (the gateway's ceiling rule), the Status screen's "AI drafting" lines; and what one item may send (`model_metadata`: kind, names, type, folder, format string, current description, neighbour names, source kind and linked dbt model; `expression`: DAX after `expression_text`, comments always removed) and what is never built (M, connections, parameters, RLS, members, entered data, people) |
| `scripts/draft_model.py` + `scripts/countersign_core/model_drafting.py` | The Power BI drafter (C6, commit 2): `draft` (`--where`, `--table`, `--kind`, `--limit`, `--redraft`, `--include-passing`, `--provider`, `--dry-run`) and `list`. The script talks to the gateway; the core module picks the failing items, gathers evidence (dbt by lineage, same-model descriptions, `reference/`), checks each answer item (citation or best guess, figures, rubric, length, identity patterns), and saves unsigned drafts in the git-ignored `drafts/powerbi/`. Every audit line, draft and draft log line has the model's level; `governance/draft_log.jsonl` (committed) keeps text only for a public model and public evidence, otherwise a hash. Settings: `model_drafting:` in `organization.yml` and `power_bi_drafts` in `rubric.yml`. The pipeline and CI only dry-run it; tests use `tests/fake_drafter.py` |
| `scripts/review_model.py` + `scripts/countersign_core/pbi_items.py`, `pbi_review.py` | Review and single sign-off of Power BI items (C6, commit 3), with no AI: `review`, `check` (after editing `description:`) and `reject`. `pbi_items.py` holds the signed definition (no description from the file, formulas only as hashes, the measures a formula refers to included), the fresh checks on a draft, and the statuses ("signed, not yet in the model" and "description changed in the model since signing" never count as signed). `sign.py` signs and revokes `pbi:` items through the same plan and commit; a best guess needs `--confirm-best-guess`; only a public model's items, drafted from public evidence only, can be signed, because snapshots are in git (the draft log keeps only hashes of the rest). `load_items()` stays dbt only. AI-side scripts may not load either module |
| `scripts/apply_model.py` + `scripts/countersign_core/model_writeback.py`, `model_write_log.py` | Writes signed descriptions, and from C8c metric endings and link annotations, into PBIP/TMDL files, and undoes it (C7, commit 2), with no AI: dry run, `--write` (the owner types the count), `--backups`, `--undo`. The new bytes are checked in memory first; stops for an open Desktop, CI, a changed ledger, a signer who isn't the owner; a changed file is refused alone. Backups in the git-ignored `backups/model/`; `governance/model_writes.jsonl` (committed) holds hashes, never a description. `model_write_log.py` only reads that log, for the Status screen and the exposure report, which never load the writer |
| `scripts/scan_lineage.py` + `docs/lineage.md` | Lineage, both directions (L1, commits 2 to 4): `--view [--where MODEL]`, `--svg NAME [--check]`, `--build`, `--checks [--where MODEL] [--expect-fixture]`, `--scan-counts [RUN_ID]` (numbers and fixed words only, for a real scan), `--list`. Files on disk and saved scans only: no network, nothing to AI or the ledger; a graph can name an organization's tables, so it is saved only in the git-ignored `scans/lineage/` |
| `scripts/countersign_core/lineage_graph.py`, `lineage_readers.py`, `lineage_rules.py`, `lineage_store.py` | Behind it: nodes, edges, the walk and the six statuses; the readers (a table's query, a formula, dbt manifests, load and export records through `read_record`, the one place a record is opened) and the matching (warehouse, schema, name; a same-named dbt model is never a match); the rows, owners (teams and roles only) and to-do cards; the store. A personal location is never named, hashed, labelled or declared. `lineage.py` is older and feeds signed fingerprints: leave it alone |
| `scripts/countersign_core/lineage_service.py`, `lineage_usage.py`, `report_files.py` | Commit 3: the scanned models' tables through the same reader, and the reports, dashboards, apps and activity counts a scan and its captures hold; what is built on, declared for and seen using each model (never added together), what is at risk, and what the lists can't include; and report files on disk, field names only, never a filter's value (allow-list in `model_files.py`) |
| `scripts/countersign_core/lineage_view.py`, `lineage_layout.py`, `lineage_draw.py` | Commit 4, the view: what each picture shows (every bad branch gets a gap box), where boxes and lines go (same input, same numbers), and the drawing: the HTML page (left to right, zoom and pan) and the committed picture (`story`, top to bottom, at most 980 px wide). Nothing in `DOWNSTREAM` is ever placed in a source column. Every color is in `lineage_draw.PALETTE`, once. Every name goes through `esc()` and none enters the script; the content policy names the script and style by hash. The layout and view data hold no HTML, so a web front end can use them |
| `fixtures/lineage/contoso/`, `fixtures/lineage/second_org/` | Made-up lineage records, the models Contoso Supply and Contoso Stores (read by lineage only) and the report Supply Overview, and a second organization, Contoso Coffee, that works from its settings alone |
| `scripts/scan_warehouse.py` + `docs/lineage_warehouse.md` | What a warehouse says about its own objects (L2, commits 1 and 2): `--read` (recorded, made-up answers; counts only, saved in the git-ignored `scans/warehouse/`), `--dry-run` (the exact statements; connects to nothing), `--setup-sql`, `--counts` (tables built outside dbt, never a name), `--export-sql` and `--import` (files an admin exported), `--list`. No `--live` and no network code until the owner agrees to commit 4 |
| `scripts/countersign_core/warehouse.py`, `warehouse_answers.py`, `warehouse_sql.py`, `warehouse_sqlserver.py`, `warehouse_snowflake.py`, `warehouse_store.py` | Behind it: the common form of a read, every statement as fixed text with named columns (never a query's text, code or a row; a safety check parses them), SQL Server's and Snowflake's answers, and the store. `lineage_readers.py` joins a read to the graph: what a view reads is followed, a procedure that could change a table is only a note ("possible builder", with how many procedures were read), and an old, missing, refused or cut-off answer is not checked |
| `scripts/countersign_core/warehouse_files.py` | An admin's exported CSV files: the checks (exact columns before any row, the question's hash, the row count, each value's form), the date, and the one place such a file is opened. A message never repeats what a file holds. The printed SQL and its note are `warehouse_sql.export_script` |
| `scripts/countersign_core/lineage_outside.py` | Tables built outside dbt (L2, commit 3): each warehouse table counted once (share, dbt, other SQL, files, nothing recorded, not checked), for the view, `scan_lineage.py`, `scan_warehouse.py --counts` and the Status screen. `lines(names=False)` holds no name |
| `fixtures/warehouse/contoso/` | Three made-up SQL Server databases' and one Snowflake account's recorded answers, with planted code, values and a person that must go nowhere |
| `data/export_record.json` | Which mart each exported Parquet file holds, written by `export_marts.py`; committed, no times or row counts |
| `fixtures/powerbi_model/contoso/` | The made-up Power BI model (`Contoso Sales.SemanticModel`, TMDL, no data); its README says what each part proves |
| `powerbi/` + `docs/setup/powerbi-desktop-fec.md` | The FEC demo PBIP model (C5, commit 3) and how it was made, what Desktop changed on save and what the checks find |
| `fec_semantic/` | The dbt project |
| `reference/` | Documents cited as evidence; each has a `Sensitivity:` line |

## Current work: L2, what a warehouse says about itself

`docs/plans/lineage_warehouse.md` (approved 2026-12-25 with all 13 recommendations; four commits). **Commit 1 is built:** the SQL Server reader on
recorded, made-up answers (`docs/lineage_warehouse.md`). **Commit 2 is built:** the Snowflake reader, also on made-up answers only
(`warehouse_snowflake.py`): views, writes, loads from stages, and shares. A share is never Traced. A table is broken only when the history was read in
full and reaches far enough back. A user's own stage is a personal location and is never named. dbt beside the warehouse (`Builder.settle`): the
warehouse can add a branch to a dbt table, never take one away. The made-up model Contoso Stores. Demo model files: 17 passed, 7 failed, 5 not checked;
scanned models 5, 3 and 1. **Commit 3 is built:** the counts of tables built outside dbt (`lineage_outside.py`): each listed table once, shares
first, and a missing answer is "not checked", never "nothing recorded"; five questions under "What built it?" (`_Builder._what_built`), also for
branches that end well; a possible builder as words on the gap box; `scan_warehouse.py --counts` (no name: "Warehouse 2"); a Status screen line for
each warehouse with a reader. **Answers exported by an admin are built** (`docs/plans/lineage_warehouse_files.md`): `scan_warehouse.py --export-sql`
prints a note and SQL for the warehouse's admin, and `--import --where NAME` (the owner, by hand; never in CI) checks the CSV files in the git-ignored
`scans/warehouse_files/NAME/` and saves one read, dated by the warehouse's own clock and marked "exported by an admin" everywhere. A read's age now
counts from when its answers were true. 213 safety checks. Next: commit 4 (a live test, only if the owner chooses
one; new hosts, a driver and `--live` need the owner's yes then). Test counts in reports are the runner's ("Ran N tests"), never the number of methods
written.

## Earlier: L1, lineage in both directions

`docs/plans/lineage.md` (approved 2026-12-23 with the owner's answers; five commits). **Commit 1 is built:** the activity capture
(`scan_service.py --activity`, `countersign_core/activity_capture.py`): the one new Microsoft call, exactly as approved (one whole UTC day
per request inside Microsoft's 28 days, or exactly the next page's token, compared as raw text by `activity_query_problem`), counted in memory
into daily counts by item and activity name, with no person field ever read; a missing or partial day never counts as complete or zero;
overlapping captures count each day once (`best_days`); settings `activity_capture` (`days` 3, today included; `max_calls`; `settle_hours`, how long
after a UTC day ends it counts as settled, 2 by default, saved with each capture; `keep_days`); the made-up log in `fixtures/powerbi_service/contoso/activity/`; four safety checks in the new group
`lineage`; and section 9h of the trial tenant doc. The owner's captures ran on 2026-12-24.
**Commit 2 is built** (`docs/lineage.md`): `scan_lineage.py --checks`, `model.table.lineage` (R-051): every source of every table
(`m_source.sources_of`; `source_of` and its results unchanged) followed through the dbt manifest, load records and export records in the
`lineage:` settings to one of six statuses. Demo: 21 tables, 12 passed, 6 failed, 3 not checked, pinned in
`fixtures/lineage/contoso/expected_lineage.json`. A model's suggested drafting level now uses every source of each table (only ever
stricter). Six more safety checks (194). **Commit 3 is built:** the scanned models (a separate count: 3 passed, 1 failed, 5 not checked), what
uses each model (`lineage.report_folders`, `lineage.consumers`, `lineage.same_model`; a model file and a scanned model are never joined by
name), at risk, possibly at risk or no known risk, the count-only `--scan-counts`, and the full owner order (declared source,
`lineage.owners`, the workspace's `owning_teams`, the model owner's role, "An owner is set in the catalog"). Four more safety checks (198).
The FEC report has the owner's four visuals (2026-12-23) and uses all three tables. **Commit 4 is built:** the view (`--view`, the git-ignored
`scans/lineage/view.html`), the committed FEC picture (`--svg FEC`, `docs/lineage/fec_lineage.svg`; the pipeline and CI compare it with a fresh
one, so draw it again after a change to the FEC model, its report, its sources or a signed link), and the Status screen's Lineage section. Three more safety
checks (201). **Commit 5 is built** (the owner's real run, 2026-12-24, with a second activity capture that evening; counts in the plan).
L1 is done. An app's copy is found by `originalReportId` or `originalReportObjectId` (what the real scan sends), or by name when
there is no link, always marked "matched by name" (`service_rules.app_copies`); the activity names are settled (`USE_KINDS`). Claude's own checks of what a build writes use a
temporary folder, never `scans/`; `tests/support.demo_copy` makes one.

## Earlier: Connectors phase, step C8 (the catalog) done

Side step (2026-12-05): getting the repo ready to go public. A README and a LICENSE (all rights reserved) were
added, and the docs and tests say "the owner" instead of a name. The history rewrite and the switch to public
come next, by hand.

The enterprise foundations (`docs/plans/enterprise.md`) are done. The Connectors phase is outlined in
`docs/plans/connectors.md` (C1 to C8). Step C1 is `docs/plans/service_scan.md`, split in two: **C1a is built**
(fixture tenant, scan core, scan store, `scan_service.py`, the profile fix) and **C1b is built**
(`docs/plans/service_scan_client.md`: the real Microsoft client, limits and retries, `.env` secrets, the tenant setup
checklist, quieter reports). The first live scan of the trial tenant ran complete by hand on 2026-12-08 (run
`20261208T012506Z-powerbi_admin_api-bca840`, `docs/plans/connectors.md`); the committed demo stays on `fixture`.
C1c is built (`docs/plans/service_scan_identities.md`): every text value in a scan is also checked against identity
patterns (built in, plus `service_scan.identity_patterns`), and a match restricts the whole value;
`scan_service.py --identities` checks a saved scan without printing a value.

C2 is `docs/plans/service_scan_changed.md` (approved 2026-12-07, four commits). **Commit 1 is built:**
`scan_service.py --compare-fixture` prints a saved real scan's shape against the fixture (field paths, types and
counts; only words from `fixtures/powerbi_service/field_names.json`), live runs record each answer's shape
(`responses_seen`), and pruning keeps each adapter's newest complete scan, so fixture pipeline runs can't push out a
real one. **Commit 2 is built:** `service_scan.full_scan_every_hours` (1 to 720, default 24), `modifiedSince` on the
modified call only (Microsoft's format, 30 minutes to 30 days before Microsoft's time, which comes from the sign-in
answer's `Date`), `tenant_key` (a hash of the tenant ID), `scan_format` 2 (`kind`, `server_started_at`), the
fixture's `changes.json`, and two documented dataset fields added to the vocabulary. The owner's comparison of the
Dec 8 scan is recorded in the plan. **Commit 3 is built:** `scan_service.py --changed` (`countersign_core/scan_changed.py`)
lists today's workspaces, asks which changed since the newest saved scan of the same adapter and tenant started (less
30 minutes, by Microsoft's time), rescans those plus new and stale ones, and merges them into that scan, so every saved
scan stays a complete snapshot (`kind`, `built_from`, `changes`, per-workspace `freshness`). Removed workspaces leave
with the data sources only they used; a moved item gets one more round; a failed rescan keeps the old copy marked stale
and the snapshot incomplete. Any doubt (no base, other options, due, too old, no Microsoft time, an unknown top-level
part) is a full scan with its reason. An unknown top-level part is kept in the saved scan but restricted as a whole,
for every audience, and never printed (`service_scan.KNOWN_PARTS`). One real scan at a time (`scans/service/.lock`). The owner's changed-only
tests on the trial tenant passed on 2026-12-09 (a full scan, then changed-only with 0 and with 1 changed workspace).
**Commit 4 is built** (`docs/plans/service_scan_fixture.md`): the fixture carries what the real scanner returned (person
IDs, `userType`, dataset users, `datamarts`, a calculated column, the effective-identity flags), with made-up values;
`responses.json` has `RequestId` and `Date` on every successful Power BI answer; a safety check proves every person-ID
field is restricted wherever it sits; `--changed --dry-run` lists the `modifiedSince` call with the others; and
`docs/changed_only_scans.md` explains changed-only scans for an admin. The scanner returned no `summarizeBy` (0 of 69
columns), so R-074's ID-column check moves to C5 (PBIP/TMDL). C2 is done.

C3 is `docs/plans/service_rules_rls.md` (approved, two commits, both built). `countersign_core/service_rules.py`
runs automatic rules on the newest saved scan of the configured adapter (`scan_service.py --rules`, `--where`; the
pipeline adds `--expect-fixture` and compares with `fixtures/powerbi_service/contoso/expected_rules.json`; a real tenant
runs only by hand). Access is worked out per workspace and model: a stale workspace, a model Microsoft couldn't read, or
access data older than `service_scan.full_scan_every_hours` is not checked, never passed. The rules, each switched by
`service_rules.rls.<rule>.enabled`: R-075 `has_role` (confidential and restricted models have a role; the level comes
from `service_rules.sensitivity_labels`, unlabelled counts as `sensitivity.unclassified_as`; roles missing while the RLS
flag is true or missing are not checked), R-076 `members_are_groups`, R-077 `filters` (filters something, approved
identity functions, no hard-coded person; `person_columns` matches the whole column name; filter text is read by a
small tokenizer, never run, never shown) and R-078 `bypass` (nobody outside the workspace's `owning_teams` holds Admin,
Member, Contributor or model Write on a workspace with an RLS model; guests always fail). Findings count people and
never name one, and never reach AI or the ledger (safety checks). The Status screen has a Service rules section;
`docs/service_rules.md` explains the rules for an admin; the owner's real-tenant test is section 9e (passed 2026-12-09) of
`docs/setup/powerbi-trial-tenant.md`.

C4 is split in two. **C4a is built** (`docs/plans/service_rules_second_set.md`, approved, two commits): eleven more
automatic rules on the same saved scan, with no new Microsoft call. `countersign_core/source_key.py` turns a data source
into one key (type, server or host, database or path; spellings removed) and marks personal storage (an identity
pattern or a local drive); a finding never shows a path or anything past a URL's host. R-079
`service.connections.environment` (every data source matches `service_rules.connections.environments`, first match
wins; personal storage fails first; an empty map is not checked) and R-080 `service.connections.production_only`
(models with an endorsement in `endorsements_checked`, Certified by default, read only production sources, following
upstream dataflows one hop; a missing `endorsementDetails` means not endorsed, an unknown value is not checked). R-081
`service.workspace.admins|roles|naming|separation` (on a workspace with an RLS model, R-078 owns Admin, Member and
Contributor, so nobody is reported twice; one Admin group meets `min_admins` with a note) and R-082
`service.report.owner|endorsement|label|source_model` (owner means the workspace has an owning team; a report's label is
at least its model's level; a model outside the scan is not checked, never failed), plus `service.report.visuals`,
reserved: its switch must stay false and its line is always not checked. `owning_teams` sits at `service_rules` level,
shared by R-078, R-081 and R-082. The fixture's `expected_rules.json` has 76 rows; the Status screen groups the fifteen
rule lines (RLS, data sources, workspaces, reports). The owner's real-tenant test is section 9f of
`docs/setup/powerbi-trial-tenant.md`; it passed on 2026-12-11 to 12 (`docs/plans/connectors.md`).

C4b is `docs/plans/service_tenant_calls.md` (approved 2026-12-11, three commits). **Commit 1 is built:** the tenant
capture (`scan_service.py --tenant`, `countersign_core/tenant_capture.py`). The client gains the Fabric host (GET only),
a second token scope, and seven read-only calls: tenant settings, connections and gateways (Fabric; connections and
gateways are only those shared with the scanner), capacities, deployment pipelines, apps and app users (Power BI admin),
with paging and per-minute budgets. Settings are in `tenant_capture:` (which parts, `max_pages`, `max_app_user_calls`,
`keep_runs`, `max_age_hours`). Captures are saved in the git-ignored `scans/tenant/`, never in the ledger, never sent to
AI; the pipeline and CI run `--tenant --if-configured` and never reach a tenant. The made-up answers are in
`fixtures/powerbi_service/contoso/tenant/`. No rules yet. The owner's real-tenant tests are section 9g of
`docs/setup/powerbi-trial-tenant.md`. **Commit 2 is built:** the tenant settings rules (`countersign_core/tenant_rules.py`),
judged on saved captures with no Microsoft call. `service.tenant.baseline` (R-070) compares each setting with the
baseline the owner sets (`scan_service.py --tenant --set-baseline RUN_ID`, saved in the git-ignored
`scans/tenant/baseline.json`; the fixture's is committed in `tenant/baseline.json`): unchanged passes, a change fails
with what changed (groups counted, never named), new and removed settings are notes (`new_settings`,
`removed_settings`). `service.tenant.settings` (R-083) checks the settings in `service_rules.tenant_settings.expected`
(the demo: `PublishToWeb` off, `ExportToExcelSetting` for groups, `CertifyDatasets` for groups with no delegation;
Microsoft's names, confirmed by the owner's capture); the template's list is empty. `--rules --tenant-run RUN_ID`
shows only the tenant settings rules, on a named capture as of its own time (no scan read, so made-up and real results
never mix). The fixture's print setting is now Microsoft's `Printing`, and its tenant shapes match the owner's capture
(`@odata.context` never saved; capacity and app `users` lists and app users' `userType`, seen but undocumented, restricted);
`expected_rules.json` has 89 rows; 17 rule lines. **Commit 3 is built** (`countersign_core/capture_rules.py`), on the
same captures: `service.connections.names` (R-079: a connection shared with the scanner is named for the environment
its target is in, `service_rules.connections.names`), `service.gateway.setup` (no personal gateway, enough cluster
members), `service.capacity.state` (Active), `service.capacity.admins` (counted only: the list is plain text),
`service.pipeline.users` (none is orphaned; groups only; guests fail), `service.pipeline.stages` (an assigned stage's
workspace is in the scan of the same tenant), `service.app.users` (groups only; guests fail), all R-083, and the reserved
`service.security_groups` line (needs Microsoft Graph; switch stays false). Reserved lines show "not built" and are left
out of the roll-up, which says so; every other not checked still counts. `--tenant-run` stays tenant-only but looks
workspaces up in the saved scan of the same adapter and tenant nearest the capture. From the owner's test d: an app's
"[App]" copy of a report (its link names another report in the workspace; from L1 commit 5 also by name when there is no link) is skipped by R-081 and
R-082 and counted on one line, and the capture counts a person written as a graph ID, sign-in name or address in several
places once. The Status screen has a "Tenant capture" line; `expected_rules.json` has 106 rows; 25 rule lines in seven
groups. C4 is done.

C5 is `docs/plans/model_pbip.md` (approved 2026-12-13 with the owner's changes, three commits). **Commit 1 is built:**
`adapters.model_source` (`none`, `pbip_folder`; `repo_api` and `powerbi_modeling_mcp` reserved; `fabric_definition` not
allowed) and `model_source` (`folders`, `max_file_kb`); the file allow-list and its one open call
(`countersign_core/model_files.py`); a TMDL reader (`tmdl.py`); each table's own source from its M text (`m_source.py`,
native SQL through sqlglot, pinned); the model (`pbip_model.py`) with keys, places and fingerprints; `scan_model.py
--read` (counts only); the made-up model (`fixtures/powerbi_model/contoso/`); `export_marts.py` (marts to Parquet for
Desktop); `.githooks/pre-commit` against data files; the "model files" safety checks (a directory junction on Windows, a
symbolic link on Linux, for the link check); and `docs/setup/powerbi-desktop-fec.md` for the owner's FEC model.
**Commit 2 is built:** the checks (`countersign_core/model_rules.py`, `scan_model.py --checks`, `docs/model_checks.md`).
`rubric.yml` gains `power_bi_tables`, `power_bi_columns` and `power_bi_measures` (description rules; the version stays 1,
and `tests/test_rubric_power_bi.py` proves every ledger entry still verifies and no signed item needs signing again);
`organization.yml` gains `model_checks:` (descriptions and vague phrases, supporting measures, ID columns with the
demo-only year pattern whose findings say "year column", lineage) and `model_source.keep_runs`; `Access.MODEL_FILES`;
results in the git-ignored `scans/model/` and a Status screen section; the made-up model gains `Date[Year]`, and its
results are pinned in `expected_checks.json` (pipeline and CI, `--expect-fixture`). **Commit 3 is built:** the FEC model,
`powerbi/FEC.pbip` with `FEC.SemanticModel/` and `FEC.Report/`, written by Claude Code from the Parquet schemas (no rows)
and opened, refreshed and saved in Desktop by the owner (2026-12-13); `.pbi/` stays git-ignored. It is in the demo's
`model_source.folders`. Its tables read `data/powerbi/*.parquet` through the `DataFolder` parameter and each traces to
its dbt mart; Desktop added auto date/time tables and set `election_cycle` to Sum (failed), and left `election_year`
with no setting (not checked). Before C6 both were set to Don't summarize in the TMDL (C6 commit 0): the FEC checks are
17 passed, 42 failed (the missing descriptions), 0 not checked, until C7 wrote them. `tests/test_fec_model.py` pins its fingerprint and results; a safety check proves no
file under `powerbi/` names a person. What Desktop changed is in `docs/setup/powerbi-desktop-fec.md`. C5 is done.

C6 is `docs/plans/model_drafting.md` (approved 2026-12-13 with the owner's four changes; commit 0, then three commits;
bulk sign-off is its own step, C6b, right after). **Commit 1 is built:** a level per model in `model_source.folders` (the FEC
model public, owner set; Contoso none), Countersign's suggestion from lineage, `lowered_because` for a level below it, the
demo's levels pinned (`DEMO_MODEL_LEVELS`), the content kinds `model_metadata` and `expression` and `expression_text` in
`ai_policy.yml` (DAX comments always removed, literals by default), what one item may send (`model_pieces.py`), the Status
screen's "AI drafting" lines, and the new policy pin `6b3e75fe035a4aeb`. **Commit 2 is built:**
the drafter (`scripts/draft_model.py`, `countersign_core/model_drafting.py`), one request per table through the gateway, paced,
stopping on a rate limit with finished drafts kept; each draft cites released evidence or is marked a best guess, and states no
figure its evidence doesn't. The gateway logs the model's level on every line, and logs a rate limit (`rate_limited`) or failed
call (`call_failed`) too. No real model has been called while building. **Commit 3 is built** (`docs/plans/model_signing.md`, approved
2026-12-14): review, check and reject (`scripts/review_model.py`) and single sign-off through `sign.py`, for public models only until
non-public signed text has a home outside git (an open item in `docs/plans/connectors.md`). Claude never runs `sign.py sign` or
`revoke` on this project, not even with `--dry-run`: signing is tested only in throwaway projects.

C6b is `docs/plans/bulk_signoff.md` (bulk sign-off, R-093; approved 2026-12-15, three commits). **Commit 1 is
built:** a public model's drafts use public evidence only (`model_drafting.public_only`); anything else is never put in the
request, and the dry run lists it. **Commit 2 is built:** the ledger's rules for batch entries (schema stays 3) and the settings
`signing.bulk` (`enabled`; `roles`, each also an allowed role, at least one when it is on; `max_items`). **Commit 3 is built:**
`sign.py sign --batch` (`signing.plan_batch` and `commit_batch`, with single sign-off's own item checks): filters `--model`,
`--kind` and `--status`; only items the signer owns; every item shown in full; `reviewed` and the count typed in a terminal. Best
guesses, warnings and conflicts are left out, and added back one by one with `--include` (`batch_exception`). An item that changed
before the write is dropped and the rest signed in one append. `status`, `verify` and the Status screen show batches. C6b is done;

C7 is `docs/plans/model_writeback.md` (write signed descriptions into the model files, R-048; approved 2026-12-16, three commits).
**Commit 1 is built:** statuses `IN MODEL` and `CHANGED IN MODEL` (the file holds some other text: never counts as signed, will never
be overwritten; words must match, spacing and line breaks may differ), `EDITED` says what changed, `sign.py sign --from-model` (single
and `--batch`: signs the description the model holds, `basis: from_model`, no evidence, a figure is a warning), and `--model` in any
case. No fingerprint, schema or ledger entry changed, and it writes to no model.
**Commit 2 is built:** the writer (`scripts/apply_model.py`, `countersign_core/model_writeback.py`): a dry run by default, `--write` with
the typed count, backups, the write log, `--undo`; only `///` lines change, and only a current signature is written. Settings:
`model_writeback` (`enabled`, `keep_backups`). In a test run the same settings text is parsed once (`tests/support.py`); the file is
still read every time. **Commit 3 is built:** the owner wrote the 42 FEC descriptions (2026-12-17) and checked them in Desktop: 45 of 45 signed and in
the model, FEC checks 59 passed, 0 failed, 0 not checked (`tests/test_fec_model.py` pins it, fingerprint `4b4e013c76103986`); the
first line of `governance/model_writes.jsonl` records it. C7 is done.

C8 is `docs/plans/catalog.md` (approved 2026-12-17 with all 12 recommendations and four additions; five parts, C8a to
C8e). The metric ending is design B: the description signed is the body only, and the ending ("Metric: Net revenue
(MET-0101)") is built from the signed link (C8c). C8a reads a catalog offline, in three commits. **Commit 1 is built:**
`adapters.governance_catalog` gains `fixture` (the committed demo); the `catalog:` block in `organization.yml` (level,
fixture shape, metric ID, status map, certification, attribute map, metric table, coverage, Collibra asset types),
replacing the three recorded-only `conventions.*` catalog keys; `countersign_core/catalog.py` (the interface, a
capabilities record, the OpenMetadata and Collibra parsers, people kept only as hashed refs, the metric ending's
pattern) and `catalog_fixture.py`; the made-up catalog in `fixtures/catalog/contoso/` in both answer shapes; three
safety checks in a new group `catalog`. No network, nothing to AI or the ledger. **Commit 2 is built:** `scripts/scan_catalog.py
--read` (counts only; `--dry-run`, `--list`, `--show`, `--if-configured`, and `--fixture-previous`, which reads the made-up
catalog's copy from one read earlier so the next read shows what changed) and `countersign_core/catalog_store.py`: reads saved in
the git-ignored `scans/catalog/` (`catalog.keep_runs` per adapter and catalog, one read at a time, a run ID always after the
previous one), what changed since the last read of the same catalog (R-063: changed with the fields, added, removed; a
version stamp moving alone is a note; owners compared by count, never by who), `catalog.max_age_hours` (an older read is not
checked), the Status screen's Catalog section, and the pipeline and CI step `scan_catalog.py --read --if-configured`.
**Commit 3 is built:** the checks (`countersign_core/catalog_rules.py`, `scan_catalog.py --checks [--where] [--expect-fixture]`,
`docs/catalog_checks.md`): R-061 metric table, R-060 checks 1, 2 and 4 (check 3, definition fit, reserved until
C8c commit 3), R-052 status, R-059 required attributes (from in progress on), R-053
descriptions (rubric.yml's metrics rule) and R-063 as notes; switches in `catalog.checks`. The model reader learns
`Countersign_MetricLink` annotations (`Measure.metric_link`, in no fingerprint; all unsigned until C8c). The made-up model
gains three hand-written links and a hidden `Metrics` table (fingerprint `cb80b6d644d0f45d`; its checks 29/15/3/14); the
catalog checks are pinned in `fixtures/catalog/contoso/expected_checks.json` (19 passed, 6 failed, 7 not checked, 3
nothing to check; the FEC model fails R-061 and has no catalog record) and shown on the Status screen. C8a is done.
C8b is `docs/plans/catalog_openmetadata.md` (approved 2026-12-19 with the owner's answers to questions 2 and 4).
**Commit 1 is built:** the read-only client `scripts/openmetadata_api.py` (`localhost` and `127.0.0.1`, port 8585, http, GET
only, eight calls in `ALLOWED_CALLS`, no proxy, no redirect, refused in CI and offline before `.env` is read), the bot token
`OPENMETADATA_JWT` in `.env` (its expiry read, never printed or saved), `countersign_core/catalog_openmetadata.py` (the
call plan: version, a bot's token and not an admin's, the bot's rights, the custom properties, the three lists; a part
that fails is missing or partial with why; each answer's shape recorded, never a value), `scan_catalog.py --read --live`
(the owner's, by hand; without `--live` a dry run) and `--compare-fixture`, the settings `catalog.openmetadata`,
`catalog.status` and `catalog.model_metric_table`, the record-only R-061 line `catalog.model_shell` (fails only when a
record lists metrics and no table with the ID column; no table and no metrics is a note), R-059's "not set up" for a
custom property the catalog doesn't have, the fixture's recorded answers (`openmetadata/api/responses.json`,
`fixtures/catalog/field_names.json`), `tests/fake_openmetadata.py`, and `docs/setup/openmetadata-local.md`. The catalog
checks are 19 passed, 7 failed, 6 not checked, 3 nothing to check. **Commit 2 is built:** the owner's first live read
(2026-12-21; counts in the plan) needed no parser repair. The fixture has the real shapes (rule objects, no `roles` on
`whoami`, change descriptions, tags; stand-ins for keys that can't be named start with `madeUp`); change descriptions
are never kept; the read counts metric tags by source (`metric_tags`, outside the content fingerprint) and points out a
custom property that differs only in case; a missing coverage property (`models`, `modelKey`) makes the checks that need it
not checked (`catalog_openmetadata.coverage_gap`); and the setup doc is rewritten. A metric's status is owned by the
catalog's workflow (`docs/catalog_checks.md`): Countersign never sets it, and Approved may be the workflow's doing. C8b is
done.
C8c is `docs/plans/catalog_links.md` (approved 2026-12-21 with all ten recommendations, four commits). **Commit 1 is built:**
signed metric links and the business or supporting choice (R-056, R-057; `pbi_links.py`, `metric_link.py`,
`docs/metric_links.md`): `sign.py sign --link`, `--batch --kind link`, `status --kind link`, `revoke "pbilink:..."`; a signed
choice wins over the convention everywhere; `catalog.id` (the demo's and the owner's local catalog are both `demo`, key
`adce0b99`; `null` in the template refuses signing links); `scan_catalog.py --metrics`; the check `catalog.link.signed`; R-060
check 1 counts only signed links in the model; and the owner's five FEC metrics in the made-up catalog, with their real
stable IDs (commit 4). Claude never signs a link, dry runs included.
**Commit 2 is built:** the metric ending ("Metric: Net revenue (MET-0101)", setting `catalog.ending`). The model reader splits it off
every measure's description (`metric_ending.py`), so the rubric, AI drafting, evidence and signing see the body only, and a text that
ends like one is refused. Its statuses (in model, missing, out of date, without a signed link, waits, not checked) sit beside the
description's own and never void it; the check `catalog.link.ending`; and `apply_model.py` writes, replaces, takes out and undoes
endings and `Countersign_MetricLink` annotations, never from a made-up, old, incomplete or non-public catalog read. An ending written
under an earlier template is known by its hash in the write log. **Commit 3 is built:** R-060 check 3's automatic part (`formula_fit.py`, `catalog.checks.definition_fit`: a linked
measure's outermost calculation and format against the metric's type and unit; only a clear mismatch fails, anything unclear is not
checked; `catalog.coverage.definition_words` stays reserved, for a person), and catalog definitions as the first evidence for a public
model's Power BI drafts (`catalog_evidence.py`; existing content kind `evidence`, policy fingerprint unchanged). dbt metrics and the
MCP server don't get them. **Commit 4 is the owner's real run** (2026-12-22): three links and one supporting
choice signed (ledger 104 entries), three endings and four link annotations written into the FEC model, and Desktop kept every byte on
save. The FEC fingerprint is `d67f08ee14addc11` and the catalog checks are 50 passed, 16 failed, 6 not checked, 4 nothing to check (76
rows). C8c is done.
C8d is `docs/plans/catalog_writes.md` (approved 2026-12-22 with all twelve recommendations and the seven calls; four commits, the fourth
being C8e, the owner's real write, aimed at 2027-01-13). **Commit 1 is built:** the write client (`scripts/openmetadata_write_api.py`), its
own token `OPENMETADATA_WRITE_JWT` (never the reader's), the check that the writer bot has exactly its four rights, `Capabilities.status_writable`
(false everywhere), a fake server that remembers what is written (`tests/fake_openmetadata.py`), and step 12 of the setup doc.
**Commit 2 is built:** signed catalog entries (`catalogentry:<catalog>:<metric>`, kind `catalog_entry`, schema 3: the values a metric's
description, exclusion rules, numerator, denominator and data source should hold), prepared with `review_catalog.py` from a signed dbt metric, a
signed measure's description or typed text, and signed with `sign.py sign --catalog` or `--batch --kind catalog-entry`; the writer
`apply_catalog.py` (dry run by default; `--write` with the typed count, a read before and after each metric, one patch per metric, never sent
twice; `--backups`, `--undo`); the write log `governance/catalog_writes.jsonl` (IDs and hashes; made at the first real write); the settings
`catalog.writeback`; the check `catalog.entry.held` (no line while nothing is signed); and five safety checks. Claude never signs an entry, dry runs included. **Commit 3 is built** (measure first, R-058): `review_catalog.py match`
and `shell`, signed new metrics (`catalogshell:<model>:<lineageTag>`, kind `catalog_shell`), made once by `apply_catalog.py`; the catalog marks a new
metric Approved by itself, so it is a problem ("Approved by catalog default, nobody signed off"), never certified, until a saved read shows another
status (`catalog_default.py`); AI drafts of a metric's empty fields (`draft_catalog.py`, existing content kinds, policy fingerprint unchanged); who
approved a signed metric, counted on made-up answers only (`catalog.approvals.signers`, R-019; the live call isn't approved); and Collibra's payloads,
loaded by tests only. Still seven allowed calls and no status ever set. **Commit 4 is C8e, the owner's real run** (2026-12-22): MET-0003's
description and MET-0004's denominator corrected, MET-0006 made from the measure *Independent Expenditures Supporting* and then filled in
(ledger 112 entries; `governance/catalog_writes.jsonl` begins), and two FEC measures added with descriptions, endings and links. The new
metric's default approval showed as a problem and cleared with a read made while it was In Review. The FEC fingerprint is `8c5f32754403e950`
(6 measures, checks 61 passed, 0 failed, 0 not checked), and the made-up catalog has all six FEC metrics (69 passed, 13 failed, 7 not checked,
4 nothing to check, 93 rows). Also fixed: an entry's own write no longer reads as its cited source having changed. On 2026-12-23
*Independent Expenditures Opposing* was changed to show $0, as its signed description says, and two descriptions were signed again (ledger 114).
C8 is done.

## Earlier: step 2, the review app

Goal: the owner never signs by hand-editing YAML again.

Items 1 to 3 and 6 (ledger, fingerprints, `sign` command, tests) are built. The approved plan for the rest,
including the review app, snapshots, removing the in-file signature fields and seed coverage, is
`docs/plans/review_app.md`. Follow its build order and stop before each step that changes what the owner has signed,
who may sign, or the ledger entry format. Decisions I to M there cover signer roles, the two approvals,
separation of duties and the AI never signing. Ledger additions L1 (`signer_role`) and L3 (sections,
schema 3, enterprise step 5) are approved and built; L2 (policy entries for separation of duties) is not, so
don't build it.

1. **Sign-off ledger** in git, the same for every platform: one entry per signed item with the item ID,
   a fingerprint of its definition, signer, date and rubric version. Editing an item voids only that
   item's signature.
2. **Fingerprints** for every governed item (model, dimension, entity, metric, filing review).
3. **A `sign` command** that checks the rubric and passing tests at sign-off, then writes the ledger.
4. **A local Streamlit app** with three screens: Inbox (drafts to review, rubric failures, signed items
   edited since signing), Review (draft beside its evidence, conflicts and best guesses highlighted;
   edit, approve and sign, or reject), and Status (governance results, AI-usable metrics, safety checks).
5. **Two layers:** all logic in a plain Python core with no Streamlit imports, so a polished front end
   can replace Streamlit later. The CLI, the MCP server and the app all call the same core.
6. Add tests for the ledger and fingerprints, and keep the safety checks passing.

## Where it's going (context, not current work)

Full-circle governance for Power BI first: find missing or weak descriptions in a model, retrieve
definitions from its source system (read only), have AI draft what is missing (labelled as a best
guess), get an owner to sign each item, write the metadata back to the model, ship it to Collibra, and
give the warehouse team a list of definitions their source lacks. In Collibra the approver accepts what
Countersign signed (the second approval); Countersign reads that status back and enforces separation of
duties, but never approves anything itself. Order after step 2: a Power BI checker
on PBIP/TMDL files, then best guesses and column descriptions, then source and catalog connectors.

## Style

Plain language in docs, messages and commit messages. Explain what changed and why in a sentence or two.
