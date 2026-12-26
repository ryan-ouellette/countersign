# CI checks

Every push and pull request runs `.github/workflows/checks.yml` on GitHub Actions: one job on Ubuntu with
Python 3.11 and a 20-minute limit. It uses no secrets, its token can only read the repository, the AI
gateway is offline, and it never downloads FEC data. Older runs on the same branch are cancelled.

## What runs, in order

| Step | Command | Why it can run without data |
|---|---|---|
| Refuse `.env` | fails if a `.env` file is in the checkout | Runs before anything is installed |
| Install | `python -m pip install -r requirements.txt` | Every direct dependency is pinned |
| Manifest | `dbt parse` (in `fec_semantic`) | Needs the project files only. `FEC_DUCKDB_PATH` points at a path in the runner's temp folder that doesn't exist yet |
| Semantic layer | `mf validate-configs --skip-dw` | Skips the checks that query the database |
| Settings | `python scripts/check_settings.py` | Reads `governance/organization.yml` and its starter template only |
| Activity capture | `python scripts/scan_service.py --activity --if-configured` | The made-up activity log in `fixtures/powerbi_service/contoso/activity/`, no network (L1). Never a real tenant: the same refusals as the Service scan below |
| Service scan | `python scripts/scan_service.py --if-configured` | The demo's adapter is `fixture`: a made-up tenant in `fixtures/powerbi_service/`, no network. The scan is saved in the git-ignored `scans/service/` on the runner and thrown away with it. CI never reaches Power BI or Microsoft sign-in: the real client (`scripts/powerbi_admin_api.py`, step C1b) refuses in CI (`CI`, `TF_BUILD`) and offline mode before it reads `.env`, reads its keys from `.env` only (never the environment), and `--if-configured` never scans a real tenant. The workflow names no `POWERBI_` variable and no secret; a safety check proves each of these. The client's tests use a fake transport with the network blocked |
| Model files | `python scripts/scan_model.py --read --if-configured` | The demo reads the made-up Power BI model in `fixtures/powerbi_model/` (TMDL text, no data). Only allow-listed files are opened, never `.pbi/`; no network, nothing sent to AI. It stops if git tracks a Power BI data file (`.pbi/`, `*.abf`, `localSettings.json`) |
| Model checks | `python scripts/scan_model.py --checks --if-configured --expect-fixture` | The checks on the made-up model (descriptions, ID and year columns, each table's source), compared with `fixtures/powerbi_model/contoso/expected_checks.json`; a different result fails. Results are saved in the git-ignored `scans/model/` on the runner and thrown away with it |
| Warehouse reads | `python scripts/scan_warehouse.py --read --if-configured` | The recorded, made-up SQL Server and Snowflake answers in `fixtures/warehouse/` (L2): names, kinds, times and counts, never code, query text or rows. There is no code that connects to a warehouse. The reads are saved in the git-ignored `scans/warehouse/` on the runner and thrown away with it |
| Lineage | `python scripts/scan_lineage.py --checks --if-configured --expect-fixture` | Each table of the FEC, Contoso Sales, Contoso Supply, Contoso Stores and made-up scanned models traced back to its source, and what uses each made-up model, from the model files, the dbt manifest from `dbt parse` the committed load and export records, the recorded warehouse answers, the report files and the made-up scan and captures saved earlier in the job, compared with `fixtures/lineage/contoso/expected_lineage.json`; a different result fails. No network, no data. The graph is saved in the git-ignored `scans/lineage/` on the runner and thrown away with it |
| Lineage picture | `python scripts/scan_lineage.py --svg FEC --check` | The committed `docs/lineage/fec_lineage.svg` is exactly what a fresh one would be. It writes nothing. If it is out of date, run `python scripts/scan_lineage.py --svg FEC` and commit the result |
| AI drafting | `python scripts/draft_model.py draft --dry-run --if-configured` | A dry run of the Power BI drafter: how many items, requests and pieces a real run would send, as counts. It calls no model, reads no `.env`, and saves and logs nothing |
| Rubric | `python scripts/check_governance.py` | Reads the manifest and the ledger |
| Ledger | `python scripts/sign.py verify --strict-ledger` | Fingerprints come from the files |
| Ledger append-only | `python scripts/sign.py check-append --rev <head>` | Reads git history only: every commit that changed `governance/signoffs.jsonl` must only add lines to its parent's version, so an edit to the newest line is caught once it is committed. A shallow clone fails rather than passing on part of the history. Locally, `run_pipeline.ps1` runs it without `--rev`, which also compares the working file with `HEAD` |
| Commit identity | `python scripts/check_commit_identity.py --history --rev <head>` | Reads git history only. The checkout uses `fetch-depth: 0`; a shallow clone fails rather than passing on part of the history |
| Unit tests | `python -m unittest discover -s tests -t .` | Tests that need a dbt build use stand-in build results (below) |
| Safety | `python scripts/check_ai_safety.py` | Uses a stand-in model; nothing leaves the runner |

**Ledger step.** `--strict-ledger` fails on a broken chain, an invalid entry, or an altered or missing
snapshot. An item edited since signing, or signed under an older rubric, is only a warning: it shows as a
`::warning::` annotation on the run's summary page. `run_pipeline.ps1` uses the same check (and `-Strict`
still fails on edited items too).

**Commit identity step.** Every commit reachable from the pushed commit must have an author and committer
email listed in `governance/signers.yml` as it was in that commit's parent (today's list only when no parent
has one, such as the root commit), and every annotated tag's tagger email must be listed too. On a pull
request the step checks the pull request's head commit (`github.event.pull_request.head.sha`), never
GitHub's synthetic merge commit, which never lands. A failure names the commit or tag and the field, never
the address, because the log of a public repository is public. The same check runs in `run_pipeline.ps1`
and in the pre-push hook (`.githooks/pre-push`, turned on by `setup.ps1`). CI has no git identity of its
own and never commits, so the safety check for the next commit's identity reports itself as skipped in CI
and confirms this step runs with full history instead.

**GitHub account settings (outside the repo).** Under Settings, Emails, turn on "Keep my email addresses
private" and "Block command line pushes that expose my email". GitHub then refuses a push that contains a
private address, even one made with `git push --no-verify`, before it becomes public. Both are on for this
repository's owner. Merges and edits happen locally only, so GitHub never becomes a committer.

## What stays local, and why

| Stays local | Why |
|---|---|
| `load_fec.py` | Downloads from www.fec.gov; CI must not need the data |
| `dbt build`, `profile_data.py`, the database checks of `mf validate-configs` | Need the loaded data |
| `ai_exposure_report.py` | Reads the audit log, which is gitignored and stays on this machine |
| Writing descriptions into a Power BI model (`apply_model.py --write`, `--undo`) | Only the model's owner does it, by hand. In CI it is refused unless the whole project is a temporary copy, which is how the tests run it |
| Drafting with a real model, the MCP server in Claude Desktop | Need API keys or a person; CI never calls a model |
| Signing, revoking, backfill | A person runs them, on their own machine, with their identity |
| Review app walk-through | Manual; the Streamlit screen tests do run in CI |

## Offline mode

`scripts/countersign_core/runtime.py` decides it, and `scripts/ai_gateway.py` enforces it.

| Variables | Result |
|---|---|
| none (your machine, as usual) | Online: `.env` is read and real models can be called |
| `COUNTERSIGN_OFFLINE=1` | Offline, anywhere (useful to rehearse CI) |
| `CI` (GitHub sets `CI=true`) or `TF_BUILD` (Azure DevOps sets `TF_BUILD=True`) | Offline. `COUNTERSIGN_OFFLINE=0` can't turn it off |

Offline, the gateway:

- never opens `.env`, and ignores `GEMINI_*`, `ANTHROPIC_*` and `OLLAMA_*` variables even when they are set;
- refuses every real model call in `send()`, and logs it as `blocked_offline`. The provider allow-list
  (`adapters.ai_providers`) is checked first, so a provider that isn't allowed is logged as `blocked_provider`
  instead; either way nothing is sent, whatever the list says;
- refuses `list_models()`, and refuses in `_http_json()` too, in case a future code path skips `send()`;
- still works with a test stand-in model (`responder`), detectors and all, which is what the tests and the
  safety checks use.

## Stand-in build results (decision N10)

CI has no data, so no `dbt build` and no `run_results.json`. So that the unit tests that need build results
still run, `tests/support.py` writes **stand-in** results into each temporary test project:

- Only when `CI` (or `TF_BUILD`) **and** `COUNTERSIGN_OFFLINE=1` are both set, only into a temporary folder,
  and never into the repository's own `fec_semantic/target`.
- The manifest is the real one from `dbt parse`. Only `run_results.json` is a stand-in: every test `pass`,
  every model and seed `success`, and a build time equal to the manifest's own time.
- Labelled in the file: `"countersign_stand_in": true` in its metadata, `invocation_id` `countersign-stand-in`,
  and a note saying it is not a real dbt build.
- `countersign_core/dbt_state.load_state` is the one place build results are read (signing behind `sign.py`,
  and the review app's Status, Inbox and Review). It refuses labelled results outside CI, and in the
  repository itself even in CI. The rubric reads only the real manifest.
- The safety check "stand-in build results stay inside CI tests" proves all of this on every run.
- A test that needs real results is marked `needs_real_build` and skips in CI; the count shows in the
  summary (`OK (skipped=N)`).

CI therefore checks structure, signatures and safety, not data. The real `dbt build` still runs locally in
`run_pipeline.ps1`, which runs the unit tests and safety checks with `CI=true` and `COUNTERSIGN_OFFLINE=1`, as CI does, so
a test that passes only on a laptop fails there first. A local run still uses the real build results, because whether a
test gets stand-ins depends on the build being there, not on `CI`. A test that drives a real-catalog adapter through a fake
transport takes `CI` and `TF_BUILD` out of its own environment (`tests/fake_openmetadata.without_ci`), as the tests that
prove CI refuses a real read do not.

## Reading a run

- The Actions tab lists runs; a red step names what failed.
- `gh run list --workflow checks.yml` and `gh run view --log-failed` show the same from a terminal.
- Skipped tests: the unit test step ends with `OK` or `OK (skipped=N)`.
- Ledger warnings: annotations on the run's summary page; the item was edited after signing and needs a new
  signature, which only a person can give, on their own machine.
- The `workflow_dispatch` trigger allows rerunning a run by hand from the Actions tab.

## Rehearsing CI on your machine

Copy the tracked and new files into an empty folder (no `fec_semantic/target`, no `.env`), then from Git Bash,
with `CI=true`, `COUNTERSIGN_OFFLINE=1`, `PYTHONUTF8=1` and `FEC_DUCKDB_PATH` set to a scratch path, run the
steps above in order. This proves the stand-ins and offline mode, but not Linux.

## Branch protection (after the first green run)

In the repository's settings, under Branches, a rule for `main` can require the `Checks (Ubuntu, Python 3.11)`
status check to pass before merging, require a pull request, and block force pushes and deletion. It's
optional for a one-person repository; decide after the first green run.

## Azure DevOps Pipelines

Not in the repository; the same steps as an `azure-pipelines.yml` would look like this:

```yaml
trigger:
  branches: { include: ['*'] }
pr:
  branches: { include: ['*'] }

pool:
  vmImage: ubuntu-latest

variables:
  COUNTERSIGN_OFFLINE: '1'
  PYTHONUTF8: '1'
  DBT_SEND_ANONYMOUS_USAGE_STATS: 'false'
  FEC_DUCKDB_PATH: $(Agent.TempDirectory)/ci.duckdb

jobs:
- job: checks
  timeoutInMinutes: 20
  steps:
  - checkout: self
    persistCredentials: false
  - script: test ! -e .env || { echo "##vso[task.logissue type=error]A .env file is in the checkout."; exit 1; }
    displayName: Refuse a .env file
  - task: UsePythonVersion@0
    inputs: { versionSpec: '3.11' }
  - script: python -m pip install -r requirements.txt
    displayName: Install the pinned packages
  - script: dbt parse && mf validate-configs --skip-dw
    workingDirectory: fec_semantic
    displayName: Manifest and semantic layer
  - script: python scripts/check_governance.py
    displayName: Governance check
  - script: python scripts/sign.py verify --strict-ledger
    displayName: Sign-off ledger
  - script: python scripts/sign.py check-append --rev $(Build.SourceVersion)
    displayName: Sign-off ledger is append-only
  - script: python -m unittest discover -s tests -t .
    displayName: Unit tests
  - script: python scripts/check_ai_safety.py
    displayName: AI safety checks
```

Notes:

- Azure sets `TF_BUILD`, which turns offline mode on by itself.
- No variable groups, no service connections, no secret variables. Never map `System.AccessToken` into a script.
- Turn on "Limit job authorization scope to current project" in the project settings.
- For Azure Repos, pull request runs come from a build validation branch policy, not the `pr:` trigger (which
  applies to GitHub and Bitbucket repositories).
- `::warning::` lines are GitHub's format; on Azure they print as plain text.
