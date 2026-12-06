# Plan: enterprise foundations (roadmap step 2, "foundations first")

Status: approved 2026-11-29, with the owner's answers to the 13 questions (section 11). Step 1 built 2026-11-29
(see "Step 1 as built" below). Step 2 built 2026-11-30 (2a and 2b, each in its own session). Step 3 plan approved 2026-11-30 and built 2026-12-01 (see "Step 3 as built"). Step 4 plan approved 2026-12-01. Step 5 plan approved and built 2026-12-02, with step 6 (L3) folded in (see
"Step 5 as built"). Allowed providers built 2026-12-02 (step 7 below). Step 8, the sensitivity settings move, approved
and built 2026-12-03 (plan and answers: `docs/plans/sensitivity_settings.md`); the foundations are complete. Based on the code after the review app's Status screen (2026-11-27).

Goal: make the parts that will change for the enterprise edition swappable, put every organization choice
in one settings file, make "not checked" a result of its own, and run the checks on every push, all
without changing what the owner has signed, the commands the owner runs today, or how today's 55 ledger entries
verify.

Measured after the Status screen, 2026-11-27 (the baseline every count below starts from):

| | Today |
|---|---|
| Unit tests | 162, all pass locally (about 92 of them need a local dbt build in `fec_semantic/target/`, so they would skip without one) |
| AI safety checks | 27 of 27 pass |
| Rubric | 8 of 8 models and metrics pass; 5 of 5 metrics usable by the AI |
| Ledger | 55 entries, all schema 1 and all `sign`; chain intact; 46 items signed, 0 edited; 55 snapshots |

## Decisions (approved 2026-11-29)

| | Proposal |
|---|---|
| N1 | **One settings file**, `governance/organization.yml`, plus a starter template, `governance/templates/organization.yml`. Every key is required; a missing file, missing key, unknown key or bad value stops the program with the reason. Nothing falls back to a default. |
| N2 | **What moves into it:** `allowed_roles` (from `signers.yml`), the R-091 settings and toggles, the R-092 adapter choices, and the sensitivity defaults and ceilings (from `ai_policy.yml`). **What stays:** `signers.yml` (the list of people: data for the git identity adapter), the gateway's mechanics in `ai_policy.yml` (allow-list, detectors, block on detection, audit log), and `rubric.yml` whole (it is versioned and hashed into every ledger entry). Section 4 explains why. |
| N3 | **Toggles for features that don't exist yet** are written in the file with their default, and validated. Any other value is refused ("not built yet, must stay false"), so the file never claims a protection Countersign doesn't give. |
| N4 | **Identity behind one interface**, `IdentitySource`, chosen by `adapters.identity`. The only implementation is `git_signers` (git config plus `signers.yml`). Role checks against `allowed_roles` stay in the core, outside any adapter, so every future adapter gets them. |
| N5 | **Ledger storage behind one interface**, `LedgerStore`, chosen by `adapters.ledger_store`. The only implementation is `jsonl`. It can read lines and append; it has no way to edit or delete. The chain and entry rules stay in `ledger.py` as plain functions every store shares. |
| N6 | **Ledger addition L3: a `section` on every new entry**, as `"schema": 3`. Entries without a section (schema 1 and 2) count as `metadata` and are never rewritten. Only `metadata` can be written until the Service governance and waiver entry formats are approved. Approved as schema 3 with a required section; step 6 still stops and shows the owner the change first. Only decisions people make go in the ledger; scan results never do (section 3). |
| N7 | **Rules declare the access they need.** A rule whose access isn't available reports "not checked", which never counts as passed: not for signing, not for AI use, not in the pipeline. |
| N8 | **CI with GitHub Actions** on every push and pull request: no secrets, read-only token, offline gateway, no FEC download. Azure DevOps notes go in `docs/ci.md`. |
| N9 | **The gateway gets an offline mode** that refuses every real model call. CI turns it on, and it also turns on by itself when `CI` or `TF_BUILD` is set. In offline mode the gateway never reads `.env`. |
| N10 | **Stand-in build results in CI only.** So the unit tests that need a dbt build can run in CI, `tests/support.py` writes labelled stand-in build results into each temporary test project, from the parsed manifest. They can only be made in CI, and `sign.py`, the rubric and the review app refuse them on the owner's machine (step 1). |
| N11 | **Only decisions people make go in the ledger:** sign-offs, revokes, waivers and attestations. Scan results, rule results and findings never do; they go in reports. |
| N12 | **Separation of duties is off by default** (R-019, R-091). CLAUDE.md and review_app.md decision K are updated to match in step 2. |

## Requirements covered

| Requirement | What this plan does | Step |
|---|---|---|
| N-008 checks on every change | GitHub Actions workflow; Azure DevOps notes | 1 |
| N-009 swappable parts | Identity, ledger storage and AI provider each behind one seam, picked in settings | 4, 5, 7 |
| N-001 real sign-in (toward) | `IdentitySource` designed for a single sign-on implementation; not built | 4 |
| N-002 roles from directory groups (toward) | Same interface returns the role; a directory-group implementation can replace `signers.yml`; not built | 4 |
| N-004 database ledger store (toward) | `LedgerStore` with a compare-before-append rule a database can enforce; not built | 5 |
| R-012, R-085, R-086, decision "one ledger by section" | `section` on entries: `metadata` now; `service_governance` and `waivers` reserved | 6 |
| R-021 reject records the identity | `reject_draft` gets who from `IdentitySource`, never from typed text; test kept and extended | 4 |
| R-091 one organization settings file | Settings, toggles, defaults, validation, starter template | 2 (roles in 4, sensitivity in 8) |
| R-092 adapter choices | Placeholders for the three platform roles, plus identity, ledger store and AI providers | 2 |
| Principle 9, starter template | `governance/templates/organization.yml` | 2 |
| R-033 / decided default for typed text | Internal in the starter template, public in the demo file | 2, 8 |
| R-072 access levels and "not checked" | `countersign_core/rules.py`; rubric, sign-off test check and one safety check use it | 3 |
| R-071 three rule kinds (ready for) | Each rule carries a kind: automatic (built), AI-assisted and attestation (reserved, always "not checked") | 3 |
| R-030 organization picks AI providers (part) | `adapters.ai_providers` allow-list enforced in `send()` (built, step 7 as the owner's step 6); provider registry so Azure OpenAI is one entry later (deferred) | 7 |
| R-019, R-037, R-048, R-049, R-061 settings | Recorded and validated only (toggle defaults, backup retention, attribute map, metric table) | 2 |
| Commit identity guard (the owner's request, 2026-11-29) | Every commit's author and committer email comes from `signers.yml`: checked before committing, across history locally and in CI, before every push by a tracked hook, and set by `setup.ps1` on a fresh clone | 2 |

## 1. Swappable identity (N-009, toward N-001 and N-002)

**Today.** `identity.py` mixes three things: reading git config, looking people up in `signers.yml`, and
checking roles against `allowed_roles`. `signing.py`, `drafts.py` (R-021) and `status.py` call those
functions directly.

**Interface** (`countersign_core/identity.py`):

```python
@dataclass(frozen=True)
class Identity:            # who is at the keyboard, as the adapter proved it
    source: str            # "git_signers" today; "sso" later
    subject: str           # stable ID from the source (git: the email; SSO later: the directory object ID)
    name: str
    email: str

class IdentitySource(Protocol):
    name: str
    def current(self) -> Identity: ...                      # never from typed text or an argument
    def signer_for(self, identity: Identity) -> Signer | None: ...   # signer ID, display name, role
    def confirms(self, signer_id: str, identity: Identity) -> list[str]: ...   # why this identity isn't that signer
    def people(self) -> dict[str, Signer]: ...              # for the Status screen and the safety check
    def ledger_fields(self, identity: Identity) -> dict: ... # git: {"git_name", "git_email"}, as today
```

- `GitSigners` implements it with exactly today's behaviour: `git config user.name/user.email`, matched
  against `signers.yml`.
- `identity_source(project)` reads `adapters.identity` from the settings and returns the implementation.
  An unknown name stops with the reason. No other code constructs an identity outside tests.
- **Role rules stay in the core:** `role_problems` checks the adapter's role against `allowed_roles` (now
  read from `organization.yml`) and against the fixed `ledger.ROLES`. A future SSO adapter returns a role
  from directory groups and gets the same checks.
- `acting_signer`, `plan_sign`, `revoke`, `sign_reviewed` and `reject_draft` call the interface. The
  `identity=` parameter stays for tests only (a safety check keeps `sign.py` and `scripts/review_app/` from
  passing one).
- **R-021 keeps working:** `reject_draft` takes no "who" argument; who comes from `current()`.
- **Commands don't change:** `sign.py sign ... --signer <signer-id> [--role ...]` works as today.
- **Ledger fields don't change:** the git adapter still records `git_name` and `git_email`. A future SSO
  adapter needs new entry fields (source and subject); that will be a ledger format change for the owner to
  approve then, not now.
- **The AI never signs:** an `IdentitySource` returns only people listed by the organization's own source.
  There is no token, service account or environment variable route to an identity.

**Moving `allowed_roles`.** It moves from `signers.yml` to `organization.yml` under `signing.allowed_roles`
with the same three values. If `allowed_roles` is still found in `signers.yml`, every signing check fails
with "allowed_roles now lives in governance/organization.yml" so two files can never disagree. This changes
where "who may sign" is read, so step 4 stops and shows the owner before making the move.

## 2. Swappable ledger storage (N-009, toward N-004)

**Today.** `ledger.py` holds both the rules (chain, schema checks, status) and the file reading and writing.
Callers pass `project.ledger` (a path) to `ledger.entries`, `read_lines`, `verify_chain`, `verify_entries`
and `append`: 7 places in the core.

**Interface** (`countersign_core/ledger_store.py`):

```python
class LedgerStore(Protocol):
    name: str
    def describe(self) -> str: ...                 # "governance/signoffs.jsonl"
    def read_lines(self) -> list[Line]: ...        # every stored line, raw text included (the chain hashes it)
    def head(self) -> str: ...                     # hash of the newest line, or GENESIS
    def append(self, raws: list[str], expected_head: str) -> None: ...
```

- **No edit, no delete.** The interface has no method that changes or removes a line. A safety check fails
  if any `LedgerStore` class defines another public method, or if any file under `scripts/` other than
  `ledger_store.py` opens the ledger for writing.
- **Compare before append.** `append` refuses unless the store's current head equals `expected_head` (the
  head the caller planned against). For the JSONL file that means re-reading before writing. A Postgres
  store can enforce the same rule in one transaction, which is what N-007 (many reviewers, no lost or
  duplicated sign-off) needs.
- **The rules stay shared.** `ledger.py` keeps `serialize`, `line_hash`, `verify_chain`, `entry_problems`,
  `latest_by_item` and `status_of` as plain functions over lines. `ledger.append(store, entries)` builds the
  chained lines with today's code and hands the raw text to the store, so every store writes the same bytes.
- `ledger_store(project)` reads `adapters.ledger_store` (`jsonl` only; anything else stops with the reason).
- **The outside anchor** (N-004) is not built. `head()` is what an anchor will record.
- **Bytes stay identical.** A test appends the same entries through the old code and the new store into two
  copies and compares the files byte for byte.

## 3. Ledger sections (decision "one ledger, separated by section")

**L3 (needs the owner's OK).** Every new entry carries `"section"` and `"schema": 3`:

```json
{"item": "metric:total_independent_expenditures", "section": "metadata", "schema": 3, "action": "sign",
 "signer_role": "Business Owner", "...": "every field written today, unchanged", "prev": "sha256:..."}
```

- **Sections:** `metadata` (what is signed today), `service_governance` and `waivers` (reserved).
- **What may go in the ledger (decision N11):** only decisions people make: sign-offs, revokes, waivers and
  attestations. Scan results, rule results ("passed", "failed", "not checked") and findings never do; they
  go in reports such as `governance/report.json`. A future Service governance format can carry a person's
  sign-off or attestation about a scan, never the scan itself. Each section's format lists the actions it
  allows (`metadata`: `sign` and `revoke`), and verify fails any other action.
- **Older entries:** schema 1 (no `schema` key: today's 55) and schema 2 (role, no section; none in the real
  ledger yet, but the owner may sign some before this step lands) are read as section `metadata`. They are never
  rewritten, so their hashes and the chain stay as they are.
- **Verify rules:** schema numbers may never go down from one entry to the next (this generalizes today's
  "no schema 1 after a schema 2"). A schema 3 entry needs a `section` from the list and, for `metadata`, a
  `signer_role` from `ROLES`, as schema 2 does. Until their formats are approved, a `service_governance` or
  `waivers` entry fails verify with "no approved entry format for this section yet", and `append` refuses it.
- **Status per section:** `latest_by_item` keys on section and item, so a future waiver for `model:x` can
  never change the signed status of `model:x`.
- **Unchanged:** `REQUIRED_FIELDS`, `GENESIS`, `prev` (hash of the whole previous line), `serialize`,
  snapshots, fingerprints and item status rules.
- **Why a new schema number, not an optional field:** with a required field, verify can catch a later entry
  that drops its section; an optional field can't be enforced.

## 4. One organization settings file (R-091, R-092 placeholders)

### What goes where

| File | Holds | Why |
|---|---|---|
| `governance/organization.yml` (new) | Organization choices: adapters, allowed roles, toggles, sensitivity defaults and ceilings, conventions, retention | R-091 asks for one file; these are the choices an admin makes and that survive swapping adapters |
| `governance/signers.yml` (stays, loses `allowed_roles`) | The people: signer ID, git name, git email, role | It is the git identity adapter's data. With single sign-on and directory groups it is replaced, not merged |
| `governance/ai_policy.yml` (stays, loses the sensitivity levels) | Allowed kinds, detectors and exceptions, block on detection, audit log, MCP sources | The gateway's mechanics. Settings may tighten what is sent but can never switch these off |
| `governance/rubric.yml` (stays whole) | The rubric | It has its own version and its hash goes into every ledger entry. Moving it would change that hash for no gain. R-066's rulebook will grow from it |

`organization.yml` names the other three files by path, so it is the one place to start.

### The file, with defaults

"Demo" is this repo's file; "Starter" is the template for an organization that has none. "Not built"
toggles may only hold their default (decision N3).

| Key | Demo | Starter | Built? | Notes |
|---|---|---|---|---|
| `settings_version` | 1 | 1 | yes | Raised when the file's shape changes |
| `files.signers` / `files.ai_policy` / `files.rubric` | the three paths | same | yes | |
| **Adapters (R-092)** | | | | |
| `adapters.identity` | `git_signers` | `git_signers` | yes | Later: `sso` (N-001) |
| `adapters.ledger_store` | `jsonl` | `jsonl` | yes | Later: `postgres` (N-004) |
| `adapters.ai_providers` | `[claude, gemini, ollama]` | `[]` | yes (step 7) | Empty means drafting is off until an admin picks one. Later: `azure_openai` (R-030) |
| `adapters.semantic_model_platform` | `dbt` | `dbt` | dbt only | Later: `power_bi` |
| `adapters.governance_catalog` | `none` | `none` | none only | Later: `collibra`, others; `none` with the built-in catalog toggle = R-092's catalog mode |
| `adapters.source_systems` | `[]` | `[]` | no | Later: `snowflake`, `fabric` (read only) |
| **Signing** | | | | |
| `signing.allowed_roles` | the three roles | the three roles | yes (step 4) | Only values from the fixed `ROLES`. The starter includes Business Analyst too: it matches today's demo, R-015 calls the set configurable, and the owner rule still limits each signer to items they own. An organization removes the roles it doesn't want. There is no separate "Business Owner signing" toggle: the Status screen shows it as on or off, worked out from this list |
| **Toggles (R-091)** | | | | |
| `toggles.separation_of_duties` | `{default: false, per_model: {}}` | same | no | R-019. Off by default (decision N12) |
| `toggles.product_owner_sign_and_approve` | `{default: false, per_model: {}}` | same | no | |
| `toggles.emergency_admin_signing` | `false` | `false` | no | |
| `toggles.built_in_catalog` | `false` | `false` | no | `true` will require `governance_catalog: none` |
| `toggles.governed_renames` | `{default: false, per_model: {}}` | same | no | Turning it on will need a warning |
| `toggles.publish_owner_roles` | `false` | `false` | no | Principle 4, R-037 |
| `toggles.role_names_to_ai` | `false` | `false` | no | Principle 4, R-037 |
| **Sensitivity (moved from ai_policy.yml, step 8)** | | | | |
| `sensitivity.user_input_as` | `public` | `internal` | yes (step 8) | Decided: internal for organizations, public for the demo. Names kept from `ai_policy.yml` (answer Q3 in `sensitivity_settings.md`) |
| `sensitivity.unclassified_as` | `confidential` | `confidential` | yes | Must be confidential or restricted |
| `sensitivity.max_sensitivity_sent` | `internal` | `internal` | yes | Never restricted: confidential is the highest ceiling (answer Q1) |
| `sensitivity.audience_ceilings` | `{mcp_agent: internal}` | same | yes | `mcp_agent` or a built provider; never restricted; public for a public-only provider |
| `sensitivity.public_only_providers` | `[gemini]` | `[gemini]` | yes | Must always include gemini (answer Q4) |
| `sensitivity.sample_values_allowed_for` | `[public]` | `[public]` | yes | `[]` or `[public]` only |
| **Conventions (placeholders)** | | | | |
| `conventions.naming` | `{}` | `{}` | no | Patterns by object type; each must compile as a regular expression |
| `conventions.metric_table` | `{name: null, id_column: null}` | same | no | R-061 |
| `conventions.catalog_statuses` | `{}` | `{}` | no | Countersign status to catalog status names |
| `conventions.catalog_attribute_map` | `{}` | `{}` | no | R-049: each field marked `required` or `optional` |
| **Retention and notices** | | | | |
| `retention.backup_days` | 90 | 90 | no | R-048; whole number of days, at least 1 |
| `notices.naming_notice_every_days` | 7 | 7 | no | Weekly digest |
| `notices.admin_alert_after` | 5 | 5 | no | Notices with no rename, waiver or snooze |

### Rules for the file

- Loaded by `countersign_core/settings.py` (`load_settings(project) -> Settings`, `SettingsError`). Plain
  YAML reading, no network, no Streamlit.
- **Fail loudly:** a missing file names the starter template to copy; a missing key, unknown key (catches
  typos), wrong type, unknown adapter or role, or a not-built toggle off its default each stop the program
  with every problem listed. `sign.py`, the review app (red banner, signing disabled), the gateway and the
  MCP server all refuse to start on a bad file.
- **Can't loosen the gateway:** the settings can't name the gateway's mechanics (`on_detection`, detectors,
  audit log, allowed kinds). `unclassified_as` must be confidential or restricted. Every level must be one of
  the four. These checks run in the loader and again as a safety check.
- `scripts/check_settings.py` prints every setting, its value and whether it does anything yet. It joins
  `run_pipeline.ps1` and CI.
- Changes to the file are tracked in git, like `signers.yml`, for now (answer 8). Signed admin entries come
  with L2.

## 5. Rule access levels and "not checked" (R-072, ready for R-071)

**Today.** Missing build results show as a signing problem, but `check_governance.py` can't run without a
manifest, and one safety check ("the real semantic layer releases no sample values") passes with a note
when there is no manifest. That is "passed" for something that never ran.

**New module** `countersign_core/rules.py`, the one place the rubric and, later, the Service governance
rules both use:

```python
class Access(Enum):
    PROJECT_FILES = "project files"          # YAML, SQL, seeds
    MANIFEST = "dbt manifest"                # dbt parse
    BUILD_RESULTS = "dbt build results"      # dbt build, newer than the files
    WAREHOUSE_METADATA = "warehouse metadata"   # read-only comments; never rows
    CATALOG_READ = "catalog (read)"          # later
    SERVICE_ADMIN_SCAN = "Power BI admin scan (read)"   # later, R-073
    DEEP_MODEL_READ = "deep model checks (opt-in)"      # later, R-074
    PERSON = "a person's attestation"        # later, R-087

class Kind(Enum): AUTOMATIC, AI_ASSISTED, ATTESTATION     # R-071

@dataclass
class Result: status: Literal["passed", "failed", "not checked"]; reasons: list[str]

def run(rule, available: set[Access]) -> Result   # missing access -> "not checked: needs <access>"
```

- `available_access(project)` works out what is present (manifest, fresh build results, and so on).
- **AI-assisted and attestation rules** always return "not checked" until those features exist. An
  AI-assisted rule will only ever produce a finding for a person; it can never pass an item by itself.
- **Today's rubric** goes through the runner. Each rubric check type declares its access in code
  (`required`, `min_length`, `allowed`, `not_allowed`, `min_items`: manifest; `must_exist_in_project`,
  `must_be_dbt_model`: manifest). `rubric.yml` is not edited, so the rubric hash and version stay the same
  and no item becomes "signed under an older rubric".
- **At sign-off,** the test check declares build results and the freshness check declares project files
  plus build results. "Not checked" blocks signing, worded as "not checked: run dbt build".
- **In the report,** `governance.evaluate` adds `not_checked` per item; an item passes the rubric only with
  no failures and nothing not checked, so it can't become usable by the AI. `check_governance.py` runs
  without a manifest and reports every rule as not checked (exit code 1) instead of crashing.
- **Safety checks** get a third result: `check_ai_safety.py` reports "not checked" with its reason and exits
  1 when any check wasn't run. The semantic-layer check moves to it.
- The Status screen shows the not checked count next to passed and failed (display only; it stays read only).

## 6. Swappable AI provider (N-009)

**What already works:** one gateway, one `PROVIDERS` table, model calls only from `Gateway.send`, a
`responder` stand-in for tests, and a safety check that no other file names a model endpoint (it already
lists `openai.azure.com`). Adding a provider is mostly adding one function.

**What is missing:**

1. **No organization allow-list** (R-030: admins choose allowed providers). Any provider in `PROVIDERS` can
   be used through `--provider` or `COUNTERSIGN_PROVIDER`. Fix: `send()` refuses a provider not in
   `adapters.ai_providers`, and the refusal goes in the audit log.
2. **Provider details are scattered:** the model name table in `_model_name`, the environment prefixes in
   `load_env`, key names inside each call function, and `list_models` for gemini only. Fix: one
   `ProviderSpec` per provider (name, call function, key variable, model variable, default model, host) in
   `ai_gateway.py`, so Azure OpenAI later is one entry plus one function.
3. **No offline switch** for CI (decision N9). Fix in step 1.

Everything stays in `ai_gateway.py`. The rubric's `drafted_by` values stay as they are; adding
`azure_openai` later loosens that rule, which doesn't raise the rubric version.

## 7. CI checks (N-008)

### GitHub Actions: `.github/workflows/checks.yml`

- **Triggers:** every push and every pull request. One job on `ubuntu-latest` only (answer 10), Python 3.11, 20-minute limit,
  older runs on the same branch cancelled.
- **Permissions:** `contents: read` only. Checkout with `persist-credentials: false`. Actions pinned to full
  commit IDs, looked up when the step is built.
- **No secrets:** the workflow uses no `secrets.` and sets no provider key variable. `COUNTERSIGN_OFFLINE=1`
  is set for every step, so the gateway refuses any real model call and never reads `.env`. A first step
  fails the run if a `.env` file exists in the checkout.
- **No FEC download:** `FEC_DUCKDB_PATH` points at an empty file in the runner's temp folder; `dbt parse`
  builds the manifest from the project files alone.

Steps, in order:

| Step | Command | Why it can run in CI |
|---|---|---|
| Install | `pip install -r requirements.txt` | Every version pinned (`pyyaml` pinned in step 1) |
| Manifest | `dbt parse` (in `fec_semantic`) | Needs project files only, no data |
| Settings | `python scripts/check_settings.py` | Files only (from step 2) |
| Rubric | `python scripts/check_governance.py` | Reads the manifest and the ledger |
| Ledger | `python scripts/sign.py verify --strict-ledger` | Fingerprints come from files. Fails on a broken chain, invalid entry, or altered or missing snapshot; an item edited since signing shows as a warning, not a failure (answer 6) |
| Commit identity | `python scripts/check_commit_identity.py --history` (from step 2) | Every commit's author and committer email must be in `signers.yml`. Needs the full history (`fetch-depth: 0`). CI has no git identity of its own, so the would-commit check (layer 1) runs only on the owner's machine |
| Append only | `python scripts/sign.py check-append --base <previous commit>` (from step 5) | The previous commit's ledger must be an exact start of the new one, so an edit to the newest line is caught. Uses the full history fetched since step 2 |
| Unit tests | `python -m unittest discover -s tests -t .` | Tests that need a dbt build run on labelled stand-in build results (decision N10); the few that need real results skip and are counted |
| Safety | `python scripts/check_ai_safety.py` | Uses the stand-in model; any check "not checked" fails the run |
| Semantic layer | `mf validate-configs --skip-dw`, if the pinned MetricFlow supports it | Skips checks that query the database; confirmed when building |

### Local only, and why

| Stays local | Why |
|---|---|
| `load_fec.py` | Downloads from www.fec.gov; CI must not need the data |
| `dbt build`, `profile_data.py`, `mf validate-configs` (database checks) | Need the loaded data |
| `ai_exposure_report.py` | Reads the audit log, which is gitignored and stays on this machine |
| Drafting with a real model, the MCP server in Claude Desktop | Need API keys or a person; CI never calls a model |
| Signing, revoking, backfill | A person runs them, on their own machine, with their identity |
| Review app walk-through | Manual; the Streamlit screen tests do run in CI |

### Azure DevOps Pipelines (notes in `docs/ci.md`, no file in the repo)

The same steps in `azure-pipelines.yml`: `trigger` and `pr` on all branches, `pool: vmImage: ubuntu-latest`,
`UsePythonVersion@0` with `3.11`, then one `script` step per row above with `COUNTERSIGN_OFFLINE: 1`. No
variable groups, no service connections, no secret variables. For Azure Repos, pull request runs come from
a build validation branch policy, not the `pr` trigger. Azure sets `TF_BUILD`, which also turns on offline
mode.

## 8. Build order

Each step is about one session, ends with `run_pipeline.ps1 -SkipLoad` passing, and is committed then (not
pushed unless the owner asks). Counts are estimates; each step reports the real numbers.

### Step 1. CI checks, the gateway's offline mode and stand-in build results (N-008)
- **Files:** `.github/workflows/checks.yml` (new), `docs/ci.md` (new), `scripts/ai_gateway.py` (offline
  mode, `.env` skipped when offline), `scripts/sign.py` (`verify --strict-ledger`),
  `scripts/countersign_core/dbt_state.py` (refuses labelled stand-in results outside CI), `tests/support.py`
  (writes stand-in results into temporary test projects, in CI only), `scripts/check_ai_safety.py`,
  `requirements.txt` (pin `pyyaml` to the installed version; header says Python 3.11),
  `tests/test_gateway_offline.py` (new), `tests/test_stand_in_results.py` (new), `CLAUDE.md` (Key files).
- **Stand-in build results (decision N10):**
  - Made only by `tests/support.py`, only when `CI` (or `TF_BUILD`) and `COUNTERSIGN_OFFLINE` are set, and
    only inside a temporary test project, never in `fec_semantic/target/`.
  - Labelled in the file itself (`"countersign_stand_in": true` in the results metadata), with every test
    marked as passing and a build time of now.
  - `dbt_state.load_state` refuses labelled results unless running in CI, so `sign.py`, the rubric and the
    review app can never use them on the owner's machine.
  - Tests that depend on real results (a warned test, for example) are marked `needs_real_build` and stay
    local only.
- **Tests (+8):** offline refuses a real call; a test stand-in model still works offline; `CI` and
  `TF_BUILD` turn offline on; offline never reads `.env`; `--strict-ledger` fails a broken chain but not an
  edited item; stand-in results are labelled; `load_state` refuses them outside CI; support writes none
  outside CI.
- **Safety checks (+4):** the workflow has read-only permissions and no `secrets.`; the workflow sets offline
  mode and names no provider key; `.env` is gitignored and the workflow fails when one is present; stand-in
  build results can only be made by `tests/support.py` in CI, are labelled, and are refused by `sign.py`, the
  rubric and the review app outside CI.
- **After:** 170 tests, 31 of 31 safety checks, rubric 8 of 8. CI (after the owner pushes): nearly all tests run;
  the few marked `needs_real_build` skip and are counted.
- **The owner looks at branch protection** after the first green run (answer 11).
- **The owner restarts Claude Desktop** afterwards (the MCP server loads the gateway).
- **Step 1 as built (2026-11-29), with the owner's answers to the step 1 plan:**
  - Actions pinned: `actions/checkout` v7.0.1 (`3d3c42e5aac5ba805825da76410c181273ba90b1`) and
    `actions/setup-python` v7.1.0 (`6d4fd22b20465ccc0f7354476588e8df7c9ca0e0`). `workflow_dispatch` added.
    `mf validate-configs --skip-dw` runs right after `dbt parse`.
  - `FEC_DUCKDB_PATH` points at a path that doesn't exist yet (a zero-byte file isn't a valid DuckDB file).
  - New `countersign_core/runtime.py` holds the one definition of in CI, offline and stand-ins allowed.
  - Stand-in build time is the manifest's own time, not "now", so files aged by the tests stay older
    than the build.
  - `run_pipeline.ps1` now runs `verify --strict-ledger` by default (`-Strict` unchanged). Ledger warnings
    print as GitHub `::warning::` annotations.
  - 12 new tests (not 8): 174 tests, 31 of 31 safety checks.

### Step 2. Organization settings file (R-091, R-092 placeholders, principle 9) and the commit identity guard

Two parts in one step: 2a the settings file, 2b the commit identity guard (added 2026-11-29 at the owner's
request). They touch different files and can be built in either order.

#### 2a. Organization settings file
- **Files:** `governance/organization.yml` (new), `governance/templates/organization.yml` (new),
  `scripts/countersign_core/settings.py` (new), `scripts/countersign_core/project.py` (`settings` path),
  `scripts/check_settings.py` (new), `run_pipeline.ps1` and the workflow (new step), `tests/support.py`
  (copy the file into temp projects), `tests/test_settings.py` (new), and `CLAUDE.md` plus
  `docs/plans/review_app.md` decision K (separation of duties off by default, decision N12).
- Nothing reads the settings yet except the check. `allowed_roles` and the sensitivity keys appear in the
  file only when steps 4 and 8 move them. Role validation comes with `signing.allowed_roles` in step 4.
- **The rule for values:** toggles and adapters claim behaviour, so they must hold their default or a built
  value (a known but unbuilt adapter such as `power_bi` is refused as "not built yet"). Recorded-only values
  (conventions, retention, notices) may be changed, are validated, and `check_settings.py` labels them
  "recorded only". Duplicate keys are refused. Every problem is listed in one run.
- **Tests (+15):** demo file loads with the planned values; starter template loads; demo and template have the
  same keys; missing file names the template; missing key; unknown key (with a suggestion); duplicate key;
  wrong type; unknown adapter; known but unbuilt adapter; not-built toggle off its default (plain and
  per model); naming patterns must compile; retention and notices must be whole numbers of at least 1; every
  problem listed at once; `check_settings.py` labels and exit code. The `built_in_catalog` rule is written
  when that toggle is built: until then it can't be true, so the rule could never trigger.
- **Safety checks (+2):** the settings file is valid and complete, and its AI provider names match the
  gateway's; the starter template is valid, allows no AI provider and turns on no unbuilt feature (the
  "typed text is internal" part joins in step 8, when the key exists).
- **Step 2a as built (2026-11-30):**
  - 28 settings. `files.*` must also name the path Countersign actually reads ("other paths aren't supported
    yet"), so the file can't point somewhere nothing looks.
  - `check_settings.py` checks both the demo file and the starter template, and labels each setting
    "built; read from step N", "not built: must stay ..." or "recorded only".
  - `tests/support.py` also copies `ai_policy.yml` into temporary projects, so the copied settings file is
    valid there.
  - 15 tests and 2 safety checks, as planned: 189 tests, 33 of 33 safety checks, rubric 8 of 8, 46 signed.

#### 2b. Commit identity guard

**Goal.** No commit in this repo can carry an author or committer email other than one listed in
`governance/signers.yml` (today, only the owner's GitHub noreply address). This must hold even on a fresh clone on
another computer whose global git config uses a different email.

**Allow-list only.** The guard knows only what is allowed: the `name` and `email` of each signer in
`signers.yml`, read at run time. No other email address or handle is written anywhere in the repo, not in
code, tests, docs or messages, and not as a blocked example. Tests make their identities at run time (random
values in a temporary repository), so none is ever stored. When a check fails it says what is allowed and
which commit or setting is wrong, but never repeats the wrong address: a CI log on a public repository is
public. Emails are compared ignoring case, as `identity.signer_for` already does.

**Exception (the owner's answer, 2026-12-03, Connectors question 1).** Made-up addresses on reserved example domains
(example.com, example.org, example.net, or a domain ending in .example) may be written in files under
`fixtures/` and `tests/`, and nowhere else. A real-domain address stays refused there too, and the owner's personal
email stays refused everywhere. `countersign_core/repo_addresses.py` holds the rule; a safety check scans the
repository and proves both refusals on planted, run-time-built addresses.

**Four layers** (the pre-push hook added with the owner's answer 1):

| Layer | Where it runs | What it checks | When it catches a problem |
|---|---|---|---|
| 1. Would-commit identity | Safety check in `check_ai_safety.py`, so in `run_pipeline.ps1` | `git var GIT_AUTHOR_IDENT` and `git var GIT_COMMITTER_IDENT` (the identity git would use for the next commit, including `GIT_AUTHOR_EMAIL`-style environment overrides and conditional includes) must match the name and email of one signer in `signers.yml` | Before the commit, because the owner commits only after the pipeline passes |
| 2. Every commit in history | `scripts/check_commit_identity.py --history`, a step in the workflow and in `run_pipeline.ps1` | Every commit reachable from `HEAD` has an author email and a committer email from `signers.yml` | Locally before a push (a commit made outside the pipeline); in CI after a push, for every branch and pull request |
| 3. Fresh clone setup | `setup.ps1` calls `scripts/check_commit_identity.py --configure` | Sets the repo-level `user.name` and `user.email` from `signers.yml`, plus `user.useConfigOnly = true` so git never guesses an identity from the computer's name, and turns on the pre-push hook | On a new computer, before the first commit |
| 4. Pre-push hook | `.githooks/pre-push` (tracked), turned on by `setup.ps1` with `git config --local core.hooksPath .githooks` | Runs the layer 2 history check before every push and stops the push if it fails | Before GitHub sees anything, even for a commit made outside the pipeline |

**Layer 1 in CI.** CI has no git identity of its own, and it never commits. There, the layer 1 safety check
doesn't look at an identity. It reports "layer 1 skipped in CI: no local git identity; every commit's
identity is checked by the Commit identity step instead", and it confirms that the workflow runs that step
with full history. So it still checks something real in CI and never passes on nothing. (Step 3's "not
checked" result doesn't apply to it, because it does check the CI substitute.)

**Layer 2 details.**
- The workflow's checkout gets `fetch-depth: 0` (full history). Step 5's append-only check needs history
  too, so it reuses this.
- The guard checks the whole history, not only the commits in the push. Any commit can be checked in well
  under a second, and this avoids every edge case with the push range: new branches, force pushes, and
  pull requests from forks.
- A shallow clone fails with "history is incomplete (shallow clone); fetch the full history", rather than
  passing on part of it.
- Output names the commit ID and which field is wrong (author email, committer email), never the value.
- **Which list a commit is checked against (changed 2026-11-30, the owner's fix).** Each commit is checked only
  against `signers.yml` as it was in its parent commit (any parent, for a merge). Today's list is used only
  when no parent has a `signers.yml`, for example the root commit. Today's list is never added on top, because
  then a commit that adds its own email to `signers.yml` would approve itself.
  - Removing a signer never makes their old commits fail: those commits still match the list in their own
    parent.
  - A commit can't make itself allowed by adding its own email to `signers.yml`, even when it is the newest
    commit (`HEAD`): the parent's list is the one from before that commit, so only someone already listed can
    add a new signer.
  - The would-commit check (layer 1) uses `HEAD`'s `signers.yml`, which is the next commit's parent list, so
    the two layers agree.
  - All 21 commits so far use the one listed address, so they pass.
  - The old lists are read with `git show <parent>:governance/signers.yml`, which writes nothing, and cached
    by file ID.
- **Which commits (additions approved 2026-11-30):** `--history` checks everything reachable from `HEAD`, or
  from each `--rev <sha>` given. On `pull_request` runs the workflow passes
  `${{ github.event.pull_request.head.sha || github.sha }}`, so GitHub's synthetic merge commit (committer:
  GitHub) is never checked; it never lands, and its first parent is already checked. The tagger email of
  every annotated tag is checked too. Emails are read raw (`%ae`, `%ce`), so a `.mailmap` can't disguise one.

**Layer 3 details.**
- `setup.ps1` gets one new step, "Set this repo's commit identity from governance/signers.yml". It runs
  after the virtual environment is ready, because the script reads YAML.
- With exactly one signer listed, it uses that signer. With several, `setup.ps1 -Signer <signer ID>` picks
  one, and it stops with the list of signer IDs if none is given. It never guesses.
- It writes only the repo's own `.git/config` (`git config --local`), never the global config. It prints what
  it set. If the old repo-level email was different it says "replaced a different repo-level user.email",
  without printing the old value, which might be the wrong address (answer 4, 2026-11-30).
- It's safe to run again.
- It also sets `core.hooksPath` to `.githooks`, which turns on the pre-push hook (layer 4).

**Pre-push hook details (layer 4).**
- `.githooks/pre-push` is a short shell script. Git for Windows runs hooks with its own bash, and Linux and
  macOS run them natively.
- It finds the project's Python (`.venv/Scripts/python.exe` on Windows, `.venv/bin/python` elsewhere, from
  `git rev-parse --show-toplevel`; no environment variable can point it elsewhere). It reads the refs git
  hands it on standard input and runs `scripts/check_commit_identity.py --history --rev <sha>` for each local
  commit being pushed, so a branch that isn't checked out is covered too. A failure stops the push, with the
  same message as layer 2 (the commit and the field, never the address).
- If no virtual environment is found, it stops the push and says to run `setup.ps1`, rather than letting the
  push through unchecked.
- It is tracked in git with the executable bit set (`git update-index --chmod=+x`), so every clone has it.
  It's active only once `setup.ps1` has set `core.hooksPath`. That's why the layer 1 safety check also
  requires that setting on the owner's machine.
- `git push --no-verify` skips any hook. Layer 2 in CI and GitHub's "block command line pushes" setting still
  apply.

**Interaction with later steps, and where the allow-list comes from.**
- **Today:** the guard reads people from `signers.yml` through `identity.load_signers`.
- **Step 4:** once identity sits behind `IdentitySource`, the guard reads the current list from the git
  adapter (`people()`). The guard stays git-specific, because commits are git's.
- **When `signers.yml` is retired for single sign-on (N-001, N-002):** the commit allow-list needs its own
  source, because a directory group says who may sign, not which email each person commits with. The likely
  home is a small tracked file, `governance/commit_identities.yml`, listing allowed commit names and emails
  and nothing else, read by the same guard. That will be decided when single sign-on is built, and it must
  be in place before `signers.yml` goes.
- **The history rule never changes:** a commit passes if its emails are in the list in its parent (today's
  list only when no parent has one). When the source moves, the guard reads the parent's list from whichever
  file that parent had (`signers.yml` for older commits, the new file for later ones). So retiring
  `signers.yml`, removing a signer, or moving the list never makes an old commit fail. A test proves the
  removal case (test 13).

**Files (2b):**
- `scripts/countersign_core/commit_identity.py` (new): allow-list from `signers.yml`, the would-commit
  identity, the history check, configure. Plain git commands, no network, no Streamlit.
- `scripts/check_commit_identity.py` (new): command line with `--history` and `--configure [--signer ID]`.
- `scripts/check_ai_safety.py`: two checks.
- `setup.ps1`: new step and `-Signer` parameter; sets the repo identity and `core.hooksPath`.
- `.githooks/pre-push` (new, tracked, executable).
- `run_pipeline.ps1`: new step "Commit identity (every commit carries a listed signer's email)" after the
  ledger check.
- `.github/workflows/checks.yml`: `fetch-depth: 0` on checkout, and a "Commit identity" step after the ledger.
- `tests/test_commit_identity.py` (new).
- `docs/ci.md`: the step, and the GitHub account settings below.
- `CLAUDE.md`: a ground rule and a Key files row.

No new dependency. The one hook is tracked and installed by `setup.ps1` on every clone.

**Tests (+18, `tests/test_commit_identity.py`).** Each test uses its own temporary git repository and a
temporary `signers.yml`, with identities generated at run time from random values under the reserved
`.invalid` domain. Git runs with `GIT_CONFIG_GLOBAL` pointing at a temporary file, `GIT_CONFIG_NOSYSTEM=1`
and the `GIT_AUTHOR_*` and `GIT_COMMITTER_*` variables cleared, so the owner's global config is never read or
written. Every failing test also checks that the generated address is not in the output.
1. The allow-list is exactly the names and emails in `signers.yml`.
2. A would-commit identity matching a listed signer passes.
3. An email that isn't listed fails.
4. A listed email with a name that isn't listed fails (layer 1 checks both).
5. An environment override (`GIT_AUTHOR_EMAIL`) that isn't listed is caught.
6. No identity at all fails and says to run `setup.ps1`.
7. A history where every commit is listed passes.
8. A commit whose author email isn't listed fails, naming the commit but not the address.
9. A commit whose committer email isn't listed fails.
10. A shallow clone fails.
11. Configure sets the repo-level name, email and `useConfigOnly` from `signers.yml`, leaves the global
    config untouched, sets `core.hooksPath`, and with two signers and no `--signer` it stops without writing.
12. The pre-push hook stops a push to a temporary bare remote when a commit isn't listed, and lets it through
    when every commit is.
13. Removing a signer from `signers.yml` doesn't fail their earlier commits, while a new commit by them fails.
    A commit that adds its own author to `signers.yml` still fails.
14. A commit that adds its own author to `signers.yml` fails when it is `HEAD` (today's list is not used for
    it, because its parent has a `signers.yml`).
15. `--rev` checks the given commit's history instead of `HEAD` (the pull request case).
16. An annotated tag whose tagger email isn't listed fails.
17. The pre-push hook checks a pushed branch that isn't checked out.
18. The pre-push hook stops the push when no `.venv` is found. (Tests 12 and 17 link `.venv` to the real one
    with a directory junction on Windows, and write a small `.venv/bin/python` wrapper on Linux.)

**Safety checks (+2):**
1. "This repo commits only as a listed signer" (layer 1). On the owner's machine: the would-commit author and
   committer identity match a signer in `signers.yml`, and `core.hooksPath` is `.githooks`. In CI: reports
   layer 1 as skipped and why, and confirms the workflow runs `check_commit_identity.py --history` with
   `fetch-depth: 0`.
2. "The commit identity guard knows only the allow-list":
   - `commit_identity.py`, `check_commit_identity.py`, `setup.ps1`, `.githooks/pre-push` and
     `tests/test_commit_identity.py` contain no email-shaped text and no `@handle`
   - the allowed identities come only from `signers.yml` (today's and the parent commits')
   - `run_pipeline.ps1` runs the history check
   - `setup.ps1` runs configure
   - the hook is tracked, executable and runs the history check

**Not in the repo, but recommended to the owner** (account settings, recorded in `docs/ci.md`): on GitHub, under
Settings → Emails, turn on "Keep my email addresses private" and "Block command line pushes that expose my
email". GitHub then refuses a push containing a private address, even one made with `--no-verify`, before
it is public.

**Step 2b as built (2026-11-30):**
- As planned: `commit_identity.py`, `check_commit_identity.py`, `.githooks/pre-push` (tracked, mode 100755),
  the `setup.ps1` step with `-Signer`, the `run_pipeline.ps1` step and the workflow step with
  `fetch-depth: 0`. 18 tests and 2 safety checks (a new `identity` group in `check_ai_safety.py`).
- Old lists are read in one `git cat-file --batch-check` call for every parent, then each distinct file once
  (cached by file ID). Tags are checked against the list in the commit they tag (today's if it has none).
- The hook passes every pushed commit to one run of the history check; a deleted ref is skipped.
- `--configure` was run on the owner's repo. `user.name` and `user.email` were already set to the listed identity,
  so nothing was replaced; it added `user.useConfigOnly = true` and `core.hooksPath = .githooks`.
- `CLAUDE.md` also gained the rule never to discard, reset or overwrite uncommitted changes without asking.

#### Step 2 totals
- **Tests:** +33 (15 settings, 18 commit identity).
- **Safety checks:** +4.
- **After:** 207 tests, 35 safety checks, rubric 8 of 8. The step 1 baseline was 174 tests and 31 safety
  checks, as built.
- **Built in two sessions:** 2a first, then 2b, each committed on its own after the pipeline passes.

**The owner's answers to the step 2 plan (2026-11-30):**

| # | Question | Answer |
|---|---|---|
| 1 | Run `--configure` on the owner's repo during the 2b build, so the pipeline can pass before committing? | **Yes** |
| 2 | The three additions: `--rev` for pull requests, the hook checking each pushed ref, tagger emails | **Yes, all three** |
| 3 | Role validation now or with `signing.allowed_roles`? | **Step 4**, when the key arrives |
| 4 | Print the old repo-level email when configure replaces it? | **No**, say only that a different one was replaced |
| 5 | `Co-Authored-By` trailers in commit messages | **Keep them.** The guard checks author, committer and tagger only |
| | Allow-list rule (the owner's fix) | Each commit is checked only against its parent's `signers.yml`; today's list only when no parent has one. Test 14 added |

GitHub's "Keep my email addresses private" and "Block command line pushes that expose my email" are already on.

**The owner's answers (2b, 2026-11-29):**

| # | Question | Answer |
|---|---|---|
| 1 | Install a tracked `pre-push` hook, turned on by `setup.ps1`? | **Yes.** It is layer 4 above |
| 2 | Allow GitHub as committer for merges and edits on github.com? | **No.** The owner merges and edits locally only, so GitHub never becomes a committer. No platform-committer allow-list |

### Step 3. Rule access levels and "not checked" (R-072, R-071 ready)
- **Files:** `scripts/countersign_core/rules.py` (new), `rubric.py`, `governance.py`, `signing.py`,
  `dbt_state.py`, `status.py` and `scripts/review_app/status.py` (show the count), `check_governance.py`,
  `check_ai_safety.py` (third result), `tests/test_rules.py` (new).
- `rubric.yml` is not touched.
- **Tests (+10):** missing manifest makes every rubric rule not checked; missing build results make the test
  check not checked and block signing; not checked never counts as passed or usable; AI-assisted and
  attestation rules are always not checked; `check_governance.py` without a manifest exits 1 with not
  checked, not a crash; with the real manifest the results equal today's.
- **Safety checks (+1, 1 changed):** new: "not checked" never counts as passed; changed: the semantic-layer
  check reports not checked instead of passing with a note.
- **After:** 209 tests, 36 safety checks, rubric 8 of 8 with 0 not checked, 5 of 5 usable.
- **Step 3 plan as approved (2026-11-30),** based on the code at the end of step 2:
  - `rules.py` is the generic engine (no dbt imports): `Access`, `Kind`, `Result` (passed, failed or not
    checked, with reasons; it can't be used as true or false), `run` and `combine`. Combining nothing gives
    "not checked", so nothing passes on nothing. A crashing check gives "failed". The dbt side of access lives
    in `dbt_state.dbt_access`; a Service adapter adds its own provider later.
  - `passes_rubric` and `usable_by_ai` come from the status, never from "no problems listed".
  - An unknown check type in `rubric.yml` gives "not checked" (today it is silently ignored).
  - Shown in `check_governance.py`, `sign.py status` and `sign`, the Status screen, `report.json`,
    `ai_safety_report.json` and the MCP server's metric status. `review.py` gains a `not_checked` field for
    the Review screen; `inbox.py` is unchanged.
  - Also adds the CLAUDE.md rule: if a safety filter or permission prompt blocks an action, stop and tell
    the owner, never retry it another way.
- **The owner's answers to the step 3 plan (2026-11-30):**

| # | Question | Answer |
|---|---|---|
| 1 | A file changed after the last build: tests "not checked" or "failed"? | **Not checked** (the tests never ran on what is there now). Still blocks signing |
| 2 | `sign.py status`: access header, readiness per item not signed, or both? | **Both** |
| 3 | Stand-ins on the owner's machine: is the manifest next to them untrusted too? | **Yes**: the whole target folder is not checked |
| 4 | Manifest older than an item's files: rubric not checked for that item? | **Yes** |
| 5 | Items whose test list is empty | **Keep as today** (they pass the test check). The owner decides in a later rubric change |
| 6 | Commit the regenerated reports? | **`report.json` and `ai_safety_report.json` only**, with a summary of their contents and a check that they hold no name or email before committing. Not the exposure report or the profile |

- **The owner's two questions before building (2026-11-30):**
  - **How are stand-ins on GitHub told apart from stand-ins on the owner's machine?** Up to the end of step 2, only by
    environment variables: `CI` (or `TF_BUILD`) plus `COUNTERSIGN_OFFLINE=1`, and the project must not be the
    repository itself. Anyone can set those variables locally. Pointing `COUNTERSIGN_ROOT` at a copy that
    holds stand-ins would then have let `sign.py` (writing to that copy's ledger) and the review app treat
    them as a real build. Step 3 closes this. Accepting stand-ins now also needs a switch inside the running
    program that only `tests/support.py` turns on. `sign.py`, `check_governance.py`, the review app and the
    MCP server never import the test helpers, so no variable set locally (`CI`, `GITHUB_ACTIONS`, `TF_BUILD`,
    `COUNTERSIGN_OFFLINE`, `COUNTERSIGN_ROOT`) can make stand-ins count. They show as "not checked". The new
    safety check sets all of those variables and proves it, in the same process with the switch off and in
    a separate `check_governance.py` process. A structural check proves no script under `scripts/` turns the
    switch on or imports the test helpers (except `check_ai_safety.py`, which tests them). Only test code
    under `tests/` turns it on.
  - **Do the GitHub checks stay green?** Yes. In CI, `dbt parse` runs before every check, so the manifest
    exists and is newer than the checked-out files. The real repository has no build results there, and no
    check on the real repository needs them: the rubric needs only the manifest. Unit tests run on stand-ins
    in temporary projects, where the test helper turns the switch on. The safety checks that use stand-ins
    work in temporary projects too. So nothing is "not checked" in CI, and `check_ai_safety.py` exits 0.
  - **How is "older than the files" measured?** By file dates (modified times), not content fingerprints.
    It is the same rule `stale_files` used before step 3. Build results count as current only when every
    source file of the item is older than the build time, which is the earlier of the manifest's and the run
    results' `generated_at`. For the rubric, the manifest's own `generated_at` is used. **After a branch
    switch or `git pull`,** git rewrites every file that changed with the current time. Those items show
    "not checked: changed since the last dbt build, run dbt build" (or "run dbt parse" for the rubric) until
    you rebuild. Files git didn't touch keep their dates and stay current, which is right because their
    content is what was built. Switching away and back also marks the files as changed, a false alarm on the
    safe side. **Where dates can mislead:** a tool that restores old modified times (unzipping, copying with
    dates kept, some sync tools), a wrong system clock, or editing a file in the seconds while `dbt build`
    runs. Then a changed file could look older than the build. The signature itself is still safe: the
    fingerprint and snapshot always come from the files as they are when signing. The risk is only that the
    test results came from an earlier version. A later improvement could compare the per-file checksums dbt
    records in the manifest instead of dates.
- **Step 3 as built (2026-12-01):**
  - 17 new tests (`tests/test_rules.py`, plus one each in `test_stand_in_results.py` and `test_review_app.py`),
    and 6 changed for the new wording. One shows decision 4: editing the shared metrics YAML makes its metrics
    not checked until `dbt parse` runs again.
  - Safety checks: 1 new ("not checked" never counts as passed, group `rules`); 2 changed (the semantic-layer
    and stand-in checks declare the manifest and expect not checked). The commit identity check's message no
    longer names the signer, so the committed safety report holds no name or email.
  - A test that didn't run or was skipped is not checked; fail and error are failed.
  - **After:** 224 tests, 36 of 36 safety checks, rubric 8 of 8 with 0 not checked, 5 of 5 usable; ledger 55
    entries, chain intact, 46 signed. A CI rehearsal (scratch copy, `CI` and offline on, no data or build
    results) passed every step.
  - the owner restarts Claude Desktop afterwards (the MCP server's metric status changed).

### Step 4. Swappable identity, and `allowed_roles` moves (N-009, toward N-001 and N-002; R-021)
- **Stop first:** show the owner the before and after of `signers.yml` and `organization.yml`. The values don't
  change, but where "who may sign" is read does.
- **Files:** `identity.py` (interface and `GitSigners`), `signing.py`, `drafts.py`, `status.py`,
  `settings.py`, `governance/signers.yml` (loses `allowed_roles`, comment updated),
  `governance/organization.yml` (gains it), `check_ai_safety.py`, `tests/test_identity.py` (new), and
  `tests/test_roles.py` (its tests edit `organization.yml` instead of `signers.yml`; same count).
- **Tests (+10):** `GitSigners` gives today's answers for the owner and for an unknown identity; an unknown
  adapter stops; `allowed_roles` left in `signers.yml` fails; roles are checked in the core for any adapter
  (tested with a stand-in adapter); `reject_draft` records the adapter's identity and has no who argument;
  sign and revoke give the same results as before for every case in `test_roles.py`.
- **Safety checks (+2):** `sign.py` and the review app never construct or pass an identity; the configured
  identity adapter is a person-identity adapter, and `allowed_roles` lives only in `organization.yml`.
- The Status screen shows "Business Owner signing: on/off", worked out from `allowed_roles` (answer 3).
- **After:** 219 tests, 38 safety checks, rubric 8 of 8; still 46 signed.
- **Step 4 plan as approved (2026-12-01),** based on the code at the end of step 3 (224 tests, 36 safety checks):
  - **Interface** (`identity.py`): `Identity` (source, subject, name, email), `Signer` (ID, name, email, role)
    and `IdentitySource` with `current()`, `signer_for()`, `confirms()`, `people()` and `ledger_fields()`.
    `GitSigners` is the only source. The core keeps `identity_source(project)` (reads `adapters.identity`),
    the role rules (fixed `ROLES` plus `signing.allowed_roles`, and the leftover check) and `acting()`, worked
    out once per confirmation; each entry copies `entry_fields()` (signer, signer_role and the source's ledger
    fields), so a later R-093 `batch_id` needs no interface change.
  - **Every place that works out the signer goes through it:** `plan_sign`, `commit`, `revoke`,
    `sign_reviewed`, `reject_draft`, the Status screen's "Signing as" line and signers table, `sign.py`'s plan
    header, the commit guard's today's list and configure (always the git source, whatever
    `adapters.identity` says), and the two signer safety checks. The commit guard's old lists (each parent's
    `signers.yml`) are still read from history.
  - **Two fixes found while planning:** `GitSigners` reads git with every `GIT_*` variable removed, because
    `GIT_CONFIG_COUNT`/`GIT_CONFIG_KEY_n`/`GIT_CONFIG_VALUE_n` and `GIT_CONFIG_PARAMETERS` change what
    `git config user.name` returns; and no message repeats a git name or address that doesn't match a listed
    signer.
  - `allowed_roles` left in `signers.yml` refuses sign, revoke and reject, and shows on the Status line, even
    when the values agree. `sign.py status` and `verify` don't read the identity or the settings.
  - **Tests (+17):** 15 in `tests/test_identity.py` (generated `.invalid` identities), 2 in
    `test_settings.py`; `test_roles.py` keeps its count. **Safety checks (+3, 2 changed).**
    **After:** 241 tests, 39 safety checks, rubric 8 of 8, 5 of 5 usable, 55 entries, 46 signed.
  - **The stop for this step:** a dry run on a scratch copy with one metric unsigned, with the old code and the
    new. Commit only if the plan output and the entry each would write match field for field.
  - Also tidies the duplicated "Update packages" block in `.gitignore` (same patterns, harmless).
- **The owner's answers to the step 4 plan (2026-12-01):** all nine recommendations accepted.

| # | Question | Answer |
|---|---|---|
| 1 | Keep showing the email in `sign.py`'s plan header when it matches? | **Yes** (output unchanged) |
| 2 | Read git with every `GIT_*` variable removed? | **Yes** |
| 3 | `status` and `verify` work with a broken `organization.yml`? | **Yes**; sign, revoke, reject and "Signing as" refuse |
| 4 | Keep `settings_version` at 1? | **Yes** |
| 5 | Commit guard always uses the git source? | **Yes** |
| 6 | Replace the owner's name in older test fixtures? | **Later**, as a separate change |
| 7 | Draft log keeps `git_name` and `git_email` on reject? | **Yes** (R-021 record; the log is git-ignored) |
| 8 | Bulk-signing settings placeholders now? | **No**, with R-093 |
| 9 | Fix the profiler's tie order? | **Later**, as a separate change |

  Before committing: the scratch-copy dry run must match; the pipeline output, every report it writes, the new
  Status lines and `check_settings.py` output are scanned for the owner's name (any part), email and email-shaped
  text; and the commit identity check runs over the whole history. The two regenerated files (exposure report,
  profile) were discarded.

### Step 5. Swappable ledger storage (N-009, toward N-004)
- **Files:** `scripts/countersign_core/ledger_store.py` (new), `ledger.py`, `signing.py`, `inbox.py`,
  `review.py`, `snapshots.py`, `status.py`, `check_ai_safety.py`, `tests/test_ledger_store.py` (new),
  `scripts/sign.py` (`check-append --base <git ref>`), `run_pipeline.ps1` and the workflow (new step; the
  checkout already fetches the full history from step 2).
- **No format change.**
- **Append-only check (answer 7):** reads the ledger at the base commit with `git show` and passes only if
  those bytes are an exact start of today's file. It also runs in `run_pipeline.ps1` against `HEAD`, so an
  uncommitted edit to the newest line is caught locally too. Read only; it writes nothing.
- **Tests (+10):** reads the real 55 entries exactly; append writes bytes identical to today's code; append
  refuses when the head moved; append refuses onto a broken chain (as today); an unknown store stops; the
  store has no edit or delete; verify results for the real ledger are unchanged; `check-append` passes when
  lines are only added; `check-append` fails when the newest line is edited.
- **Safety checks (+3):** a ledger store can't edit or delete; only `ledger_store.py` writes the ledger file;
  the workflow runs the append-only check.
- **After:** 229 tests, 41 safety checks, 55 entries, chain intact, 46 signed.

- **Step 5 as built (2026-12-02),** from the plan in `docs/plans/ledger_store.md`, approved with step 6 (L3)
  folded in, as two commits:
  - **5a, storage:** `LedgerStore` (`location`, `read_lines`, `head`, `append`) in `ledger_store.py`, the one
    store `jsonl`, picked by `adapters.ledger_store`. `status` and `verify` read only that setting (answer 1);
    a missing or unknown value stops. Append opens the file in append mode and writes raw LF bytes (it used to
    rewrite the whole file), refuses unless the head is the one planned against, and re-checks the rules
    itself. `sign.py check-append` checks the whole history, not only the previous commit, plus the working
    file. 4 safety checks, 21 tests: 262 tests, 43 of 43.
  - **5b, sections (L3):** schema 3 with a required `section`, a closed field list, never-go-down schemas, a
    revoke needs a reason, `batch_id`/`batch_size`/`batch_exception` reserved and refused (answer 4), status
    per section. 1 safety check, 16 tests: 278 tests, 44 of 44. Ledger unchanged: 55 entries, 46 signed.

### Step 6. Ledger sections, schema 3 (L3): done in step 5b
- **Stop first:** the owner approves L3 (section 3) before any code. This is a ledger format change.
- **Files:** `ledger.py` (sections, schema 3, the never-go-down rule, status per section), `signing.py`
  (writes `section: metadata`), `drafts.py` if it shares the entry builder, `tests/test_ledger_sections.py`
  (new), `docs/plans/review_app.md` (note L3 beside L1), `CLAUDE.md` (ledger row).
- **Tests (+9):** the real 55 entries still verify, byte for byte (pinned hash of those lines); a copy with
  schema 2 entries followed by schema 3 verifies; schema 3 then schema 2 fails; schema 3 without a section
  fails; an unknown section fails; a `waivers` entry fails and can't be appended; a new sign writes
  `section: metadata` and `schema: 3`; an entry in another section never changes a metadata item's status;
  a metadata entry with an action other than `sign` or `revoke` fails.
- **Safety checks (+1):** only the metadata section can be written until other formats are approved, and
  nothing that runs rules or scans (`rules.py`, `check_governance.py`, `check_ai_safety.py`) imports the
  ledger's write path (decision N11).
- **After:** 238 tests, 42 safety checks; ledger still 55 entries (the next real signature is the first
  schema 3 entry).

### Step 7. AI provider registry and allowed providers (N-009, R-030 part)
- **Allowed providers built 2026-12-02 as the owner's step 6** (plan and answers: `docs/plans/allowed_providers.md`).
  The `ProviderSpec` registry is deferred to the Azure OpenAI step (answer 2). Real numbers: 299 tests, 49 of 49
  safety checks. **Later work (answer 1):** a separate MCP drafting switch (for example
  `toggles.mcp_drafting`, on in the demo, off in the starter) that turns off `get_draft_context` and
  `submit_metric_draft`, because `adapters.ai_providers` doesn't cover agents over MCP.
- **Files:** `scripts/ai_gateway.py` (`ProviderSpec`, allow-list in `send()`), `scripts/draft_metric.py`
  (choices from the allowed list; a default provider that isn't allowed stops), `settings.py`,
  `check_ai_safety.py`, `tests/test_providers.py` (new).
- **Tests (+7):** a provider not in `adapters.ai_providers` is refused and logged; an empty list refuses
  every provider; each spec is complete; the model and key come from the spec; `draft_metric.py` lists only
  allowed providers.
- **Safety checks (+2):** allowed providers are all in the registry, and public-only providers are known;
  each provider's host appears only in `ai_gateway.py`.
- **After:** 245 tests, 44 safety checks. The owner restarts Claude Desktop.

### Step 8. Sensitivity settings move to `organization.yml` (R-091, R-033)
- **Files:** `scripts/ai_gateway.py` (effective policy = `ai_policy.yml` mechanics plus
  `organization.yml` sensitivity), `governance/ai_policy.yml` (loses the six level keys, comment points to the
  settings), `governance/organization.yml`, `check_ai_safety.py` ("safe defaults" reads the effective policy),
  `tests/test_effective_policy.py` (new).
- **Tests (+6):** a key in both files stops the gateway; the demo's effective policy equals today's policy
  (same `policy_sha256` in the audit log); the starter template's typed text is internal; a settings file
  can't lower `unclassified_as` below confidential; an unknown level stops; public-only providers still get
  public content only.
- **Safety checks (+1):** settings can't switch off the gateway's safe defaults.
- **After:** 251 tests, 45 safety checks, rubric 8 of 8, 5 of 5 usable. The owner restarts Claude Desktop.
- **Step 8 as built (2026-12-03, plan and answers in `docs/plans/sensitivity_settings.md`):** the six keys moved,
  names and values unchanged, into a `sensitivity:` block (35 settings). `countersign_core/ai_policy.py` is the one
  reader of `ai_policy.yml` and joins both files; the policy fingerprint stays `86981843dfb0b0b4`, now covering both,
  pinned in `countersign_core/policy_baseline.py`. Floors are settings rules and gateway backstops: unclassified at
  least confidential, no ceiling restricted, gemini always public-only (the starter lists it), sample values public
  only, and the lowest ceiling that applies wins. The `user_input_as` fallbacks to public in the MCP server and
  `draft_metric.py` are gone. Real numbers: 317 tests (+18), 54 of 54 safety checks (+5). The owner restarts Claude Desktop.

Steps 4 and 6 stop for the owner before any change. No step changes what the owner has signed.

## 9. What stays the same for the local demo

- `powershell -ExecutionPolicy Bypass -File .\run_pipeline.ps1 -SkipLoad` (one new step: settings check).
- `run_app.ps1` and the review app at http://127.0.0.1:8501.
- `python scripts/sign.py status | verify [--strict] | sign ... --signer <signer-id> [--role ...] [--dry-run] | revoke ... | backfill-snapshots`.
- `python scripts/draft_metric.py ...` with the same providers, and the MCP server in Claude Desktop.
- `.env` holds API keys, as today. `signers.yml`, `ai_policy.yml` and `rubric.yml` keep their places.
- No item fingerprint, signature, snapshot or rubric version changes in any step.

## 10. Risks

| Risk | What could break | How the plan guards against it |
|---|---|---|
| Ledger store rewrite changes the bytes written | The next entry's `prev` wouldn't match: a broken chain | Byte-for-byte comparison test against today's `append`; `serialize` and `line_hash` untouched |
| Schema 3 rule written wrongly | Today's 55 entries (or later schema 2 entries) fail verify | Tests on the real ledger with a pinned hash, and on a copy with schema 2 entries |
| Two sources for `allowed_roles` | Files disagree about who may sign | Leftover `allowed_roles` in `signers.yml` blocks signing with the reason |
| A missing or bad settings file | Signing, drafting and the app stop | Intended (fail loudly); the error names the template; the demo file is committed in step 2 |
| "Not checked" becomes a failure | A run that passed before fails | Locally every access is present, so results equal today's; a test proves it |
| Sensitivity move loosens the policy | More content could reach a model | Effective policy must equal today's (same hash); safety check on safe defaults |
| First CI run on Linux | Windows-only assumptions in tests (paths, times, line endings) | `.gitattributes` already forces LF; fix what the first run shows, in step 1 |
| A commit with the wrong email (for example, a fresh clone using a different global email) | A private address becomes public in the history | `setup.ps1` sets the repo identity; the would-commit safety check runs before every commit; every commit is checked locally and in CI; GitHub's "block command line pushes that expose my email"; the pre-push hook (step 2b, layer 4) |
| A web merge on github.com | GitHub becomes the committer and the history check fails | The owner merges and edits locally only (step 2b, answer 2) |
| A signer is removed, or `signers.yml` is retired for single sign-on | Old commits would fail the history check | Each commit is checked against the list in its parent (today's only when no parent has one), read from whichever file that parent had; test 13 proves the removal case (step 2b) |
| A commit adds its own email to `signers.yml` | It would approve itself | Only the parent's list counts, never today's on top; tests 13 and 14 (step 2b) |
| A guard failure message repeats the wrong address in a public CI log | The address leaks a second time | Messages name the commit and the field, never the value; a test checks it |
| `dbt parse` needs a database file | CI fails at the manifest step | Point `FEC_DUCKDB_PATH` at an empty temp file; confirmed in step 1 |
| A future SSO adapter | Needs new identity fields in entries | Called out now as a later ledger format change for the owner to approve |
| The newest ledger line can still be edited unseen | Known limit of the chain | The append-only check against the previous commit (step 5) catches it once that commit exists |
| Stand-in build results leak onto the owner's machine | Signing or the rubric would trust results no build produced | Labelled in the file; refused outside CI; written only into temporary test projects; safety check (step 1) |
| CLAUDE.md and the requirements disagree on separation of duties | The toggle's default is recorded wrongly | Decided off; both documents updated in step 2 |

## 11. The owner's answers (2026-11-29)

| | Question | Answer | Where it lands |
|---|---|---|---|
| 1 | Separation of duties default | Off by default. Update CLAUDE.md and decision K | Decision N12, step 2 |
| 2 | L3 sections | Approved as schema 3 with a required section. Still stop before step 6 and show the change. Only decisions people make go in the ledger (sign-offs, revokes, waivers, attestations); scan results never do | Decisions N6 and N11, section 3, step 6 |
| 3 | "Business Owner signing" toggle | Keep only `allowed_roles`; Status shows Business Owner signing as on or off | Section 4, step 4 |
| 4 | Unbuilt toggles | Refuse any non-default value | Decision N3, step 2 |
| 5 | Unit tests needing a dbt build in CI | Stand-in build results approved, plus a safety check: made only in CI, clearly labelled, never used by `sign.py`, the rubric or the review app on the owner's machine | Decision N10, step 1 |
| 6 | Edited signed items in CI | Warn, don't fail | Section 7, step 1 |
| 7 | Append-only check across commits | Add it to step 5 | Section 7, step 5 |
| 8 | Settings changes and the audit trail | Track `organization.yml` changes in git for now | Section 4 |
| 9 | Pin `pyyaml` | Pin it and fix the Python version comment in step 1 | Step 1 |
| 10 | Runner OS | `ubuntu-latest` only | Section 7 |
| 11 | Branch protection | The owner looks at it after the first green run | Step 1 |
| 12 | `Requirements/` folder | Not committed. The requirement IDs in this plan come from the requirements doc, which is kept outside the repo. `Requirements/` is in `.gitignore` so a copy can't be committed by accident | `.gitignore` |
| 13 | Settings file name | `governance/organization.yml` | Decision N1 |

Also asked: why the starter template left Business Analyst out of `allowed_roles`. There was no strong
reason, so the starter now lists all three roles, the same as the demo (section 4).
