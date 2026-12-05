# Countersign

**If it isn't signed, it doesn't count.**

AI drafts the definitions, a human certifies them, and every answer comes from a certified metric.

Countersign is an AI-assisted way to build and check a governed semantic layer: plain-language,
single-source definitions of models, dimensions and metrics that people and AI can trust. The
reference implementation uses public FEC campaign finance data, starting with independent
expenditures for the 2024 election cycle.

**How it works**

1. Profile the data (`scripts/profile_data.py`)
2. AI drafts metrics in dbt / MetricFlow YAML, citing what is already defined (`scripts/draft_metric.py`)
3. A person reviews and certifies each model and metric
4. Automated governance checks enforce the rubric (`scripts/check_governance.py`)
5. AI answers questions only through certified metrics, never inventing numbers *(step 5)*
6. Evaluation against questions with known answers *(step 5)*

Every exchange with AI, whether Countersign asks a model or an agent asks Countersign over MCP,
passes through one gateway that withholds anything the AI policy does not allow, blocks
sensitive-looking content, and logs what was shared (`scripts/ai_gateway.py`).

## Ground rules

- Public data only in this reference implementation.
- AI sees only what the AI policy allows (`governance/ai_policy.yml`, plus the sensitivity block in
  `governance/organization.yml`): definitions, descriptions, cited evidence and test names, at or below each
  audience's sensitivity ceiling. Data values are withheld by default.
- Numbers always come from queries against the semantic layer, never from the AI.
- A metric is usable by the AI only when the metric and every model it depends on are signed in the
  sign-off ledger and pass the rubric.

## Setup (Windows)

You need Python 3.12 (3.10 to 3.13 work), Git and VS Code.

```powershell
cd path\to\countersign
powershell -ExecutionPolicy Bypass -File .\setup.ps1
```

This creates `.venv`, installs the pinned toolkit from `requirements.txt` (dbt-core 1.12,
dbt-duckdb, MetricFlow, DuckDB) and runs `dbt debug`.

## Run the pipeline

```powershell
powershell -ExecutionPolicy Bypass -File .\run_pipeline.ps1               # 2024 cycle
powershell -ExecutionPolicy Bypass -File .\run_pipeline.ps1 -Cycle 2026   # current cycle
```

It downloads three FEC bulk files for the cycle (independent expenditures, candidates and
committees), loads them into `data\fec.duckdb` unchanged, builds and tests the dbt models,
validates the semantic layer, runs the governance check and profiles the fact table. It stops
at the first failure. Files already in `data\raw` are reused; pass `-Force` to download again.

Start with **2024**: the cycle is closed, so the numbers stop moving and make reliable
known answers.

## Query the semantic layer

Activate the environment (`.\.venv\Scripts\Activate.ps1`), then from the `fec_semantic` folder:

```powershell
mf query --metrics total_independent_expenditures --decimals 2
mf query --metrics total_independent_expenditures --group-by committee__committee_category --decimals 2
mf query --metrics independent_expenditures_opposing,total_independent_expenditures --group-by candidate__party --decimals 2
mf query --metrics total_independent_expenditures --group-by metric_time__month,independent_expenditure__support_oppose
mf query --metrics super_pac_independent_expenditures --group-by candidate__office --decimals 2
mf query --metrics total_independent_expenditures --where "{{ Dimension('candidate__state') }} = 'PA'" --decimals 2
mf query --metrics total_independent_expenditures --explain      # show the SQL
mf list dimensions --metrics total_independent_expenditures     # everything you can group or filter by
```

Dimensions come from three places: `independent_expenditure__` (the expenditure itself),
`committee__` (the spender, from the committee master file) and `candidate__` (the candidate,
from the candidate master file).

## What's in here

```
countersign/
├── setup.ps1, run_pipeline.ps1     Windows setup and end-to-end run
├── requirements.txt                Pinned, tested versions
├── metrics_worksheet.md            How to write a metric definition that holds up
├── scripts/
│   ├── load_fec.py                 Download + load one cycle as-is; logs file hash and row count
│   ├── profile_data.py             Column profile JSON (input for the AI drafter)
│   ├── check_governance.py         Rubric as code for models, dimensions, entities and metrics
│   ├── draft_metric.py             AI drafts a metric; Countersign checks it and keeps it uncertified
│   ├── ai_gateway.py               The only way content reaches AI: policy filter, detectors, audit log
│   ├── mcp_server.py               Countersign as an MCP server for Claude Desktop, Copilot and others
│   ├── scan_service.py             Read-only Power BI Service scan (today: a made-up fixture tenant)
│   ├── check_ai_safety.py          Leak tests: planted sensitive data must never get through
│   └── ai_exposure_report.py       Summary of what AI has been shown, for reviewers
├── reference/                      Documents that already define the data; cited by AI drafts
├── governance/
│   ├── rubric.yml                  The rules, with the source of each
│   ├── organization.yml            Organization settings, including the sensitivity ceilings and defaults
│   └── ai_policy.yml               What kinds of content may reach AI, and what blocks a request
├── fixtures/powerbi_service/       A made-up Power BI tenant (contoso.example) for the Service scan
│   ├── powerbi_admin_api.py        The real Power BI scanner client (read only; off until set up, never in CI)
├── scans/                          Saved Service scans (git-ignored)
├── profiles/                       Output of profile_data.py
├── data/                           DuckDB file and raw downloads (git-ignored)
└── fec_semantic/                   dbt project
    ├── profiles.yml                Local DuckDB connection (../data/fec.duckdb)
    ├── seeds/filing_reviews.csv    Signed review log: filings excluded (or kept) and why
    ├── seeds/committee_interest_groups.csv   Optional committee-to-interest-group list (ships empty)
    ├── models/staging/             Typed copies of the raw files, no rows removed
    ├── models/intermediate/        Amendment rule: latest version of each filing
    ├── models/marts/
    │   ├── fct_independent_expenditures   One row per expenditure, with the metrics
    │   ├── dim_candidates                 One row per candidate: official name, party, office, state
    │   └── dim_committees                 One row per committee or filer: type, category, party
    ├── models/utilities/           Time spine, raw-to-fact reconciliation
    └── tests/                      Singular data tests
```

## How the layer is governed

Every governed model (one with a semantic model) and every metric carries a block under `config.meta`:

| Field | Meaning |
|---|---|
| `owner` | Who answers for the definition. Ships as `CHANGE-ME`, which fails the rubric until replaced |
| `drafted_by` | `human`, the AI provider (`claude`, `gemini`, `ollama`) or `agent` (via MCP), so AI drafts stay visible |
| `grain` (models) | What one row means, stated plainly |
| `source_model`, `source_data`, `source_url` | Lineage back to the public FEC file |
| `tests` (metrics) | dbt tests that must exist and pass for the metric |
| `known_limitations` (metrics) | What the number does not cover, and how it was reconciled |

Signatures are not in these files: each sign-off is an entry in the sign-off ledger
(`governance/signoffs.jsonl`), written by `python scripts/sign.py sign`, which checks the rubric and the
tests first. Editing a signed item voids its signature.

`governance/rubric.yml` lists the rules and where each comes from. `scripts/check_governance.py`
reads the dbt manifest, checks every model, dimension, entity and metric, and writes
`governance/report.json`. It also works out which models each metric depends on, including
models reached through joins, so a metric filtered on `committee__committee_category` stays
unavailable to the AI until `dim_committees` is signed too. List what the AI may use with:

```powershell
python scripts/check_governance.py --certified-only
```

Everything ships **unsigned** and drafted by Claude. Replace `CHANGE-ME` with your handle,
review each model and metric, and sign the ones you can stand behind.

## Drafting new metrics with AI (step 4)

`scripts/draft_metric.py` asks an AI model to draft a metric in exactly the governed format, using the
signed metrics as examples, the real columns and dimensions, the existing tests and the rubric. The
AI only drafts: Countersign sets every governance field itself (owner, `drafted_by`, `drafted_model`),
checks the draft against the layer before writing anything, and never signs.

```powershell
python scripts/draft_metric.py draft "spending supporting candidates"    # writes drafts/<name>.yml
python scripts/draft_metric.py apply drafts/independent_expenditures_supporting.yml
python scripts/draft_metric.py models                                    # Gemini models your key can use
```

**Traceability.** Before drafting, the script gathers what is already defined and gives each piece an ID:
descriptions in the dbt project (`dbt:`), column comments stored in the database (`db:`), passages from
documents in `reference/` (`ref:`), and context from the person asking (`ctx:`, via `--context`). The AI
must cite those IDs for each part of its draft and list any place where the sources disagree. Citations
to IDs that were not supplied are rejected, and Countersign copies the cited text into the draft itself,
so the reviewer sees exactly what each part rests on. Conflicts are shown to the owner, never resolved
by the AI. The rubric requires evidence on every metric drafted this way.

```powershell
python scripts/draft_metric.py draft "spending supporting candidates" --context "Count by expenditure date"
```

The model is a setting, so any organization can use the AI it has already approved. Copy
`.env.example` to `.env` and choose a provider:

| Provider | Cost | Notes |
|---|---|---|
| `gemini` (default) | Free tier | Key from aistudio.google.com. Rate limited, and free-tier prompts may be used by Google, so send only public data |
| `ollama` | Free, runs locally | Slower and less precise on modest hardware; nothing leaves your machine |
| `claude` | Paid API | Key from the Claude Console |

Only providers listed in `adapters.ai_providers` in `governance/organization.yml` can be used: the gateway
refuses any other and logs the attempt. The demo lists all three; a new organization's starter file lists
none, so Countersign calls no model until an admin picks one. The list covers the models Countersign calls
itself, not agents that connect over MCP.

Every attempt, passing or failing, is logged to `governance/draft_log.jsonl` with the request, the model,
the check results and the raw answer. That log is the start of an evaluation set: how often does each
model's first draft pass the checks, and how often does it survive human review?

Before each request the script prints what the gateway is releasing and withholding, for example:

```
Gateway: releasing 112 pieces of content to gemini; withholding 18.
  withheld 18 (kind 'sample_values' is not on the allow-list): profile:fct_independent_expenditures.ie_id, ...
```

## Keeping sensitive data away from AI (the gateway)

`scripts/ai_gateway.py` is the only code that can reach an AI model, and every answer Countersign's MCP
server gives an agent goes through it too. The gateway's machinery lives in `governance/ai_policy.yml` and the
sensitivity choices (ceilings, what unclassified content and typed text count as, public-only providers) in the
`sensitivity` block of `governance/organization.yml`; `scripts/countersign_core/ai_policy.py` joins them into one
policy. No setting can loosen the floors: unclassified counts as at least confidential, no ceiling is ever
restricted, Gemini is always public-only, and sample values only ever go out for public columns:

1. **Allow-list.** Only these kinds of content may be shared: instructions, the request, definitions,
   descriptions, cited evidence, test names and Countersign's status messages. Sample data values are
   off unless your organization turns them on.
2. **Sensitivity ceiling.** Each piece carries the sensitivity of where it came from: a column's
   `meta.sensitivity` overrides its model's, a source's applies to its tables, and a reference document
   declares its own with a line `Sensitivity: public`. Anything unclassified is treated as confidential.
   Each audience has a ceiling: `internal` by default, `public` for providers whose free tier may train
   on prompts (Gemini here).
3. **Detectors.** SSN, email, phone and card-number patterns (add your own) block the request if found
   anywhere, and discard a model's answer if found there. Nothing is silently redacted, because a match
   usually means something was classified wrong.
4. **Audit log.** Every request and answer is logged to `governance/ai_gateway_log.jsonl` with what was
   sent by kind, sensitivity and source, what was withheld and why, and a fingerprint of the full text.
   The log stays on your machine (it is git-ignored).

All the FEC models, seeds, sources and reference documents are classified `public` in this project
(`dbt_project.yml`, `models/staging/_sources.yml`, `reference/*.md`).

**Proving it.** `scripts/check_ai_safety.py` plants fake sensitive values (an SSN in a reference document,
an email in a request, a restricted column, a card number, an SSN in a model's answer, a sensitive draft
from an agent) and checks each is blocked or withheld before anything leaves the machine. It also checks
the code itself: no script except the gateway can reach a model, and every MCP tool is wrapped by the
gateway. `scripts/ai_exposure_report.py` turns the audit log into `governance/ai_exposure_report.md`: who
received content, the highest sensitivity each audience was ever shown against its ceiling, how many
sample values were shared (zero by default), and every block. Both run at the end of the pipeline.

## Use Countersign from Claude Desktop or another MCP client

`scripts/mcp_server.py` makes Countersign an MCP server, so an agent you already use can read the
governed definitions and draft new metrics, with no API key and no extra cost beyond your existing plan.

| Tool | What it does |
|---|---|
| `list_metrics` | Every metric with its owner and whether it is certified and usable for answers |
| `get_metric` | One metric's full definition, limitations, evidence and sign-off |
| `list_dimensions` | What metrics can be sliced or filtered by |
| `get_draft_context` | Examples, columns, tests, rubric and citable evidence for a new metric |
| `submit_metric_draft` | Checks the agent's draft, sets the governance fields and saves it uncertified to `drafts/` |

There is deliberately no tool to apply or certify anything. You review the draft and run
`python scripts/draft_metric.py apply drafts/<name>.yml`, then sign it.

To connect Claude Desktop on Windows, open `%APPDATA%\Claude\claude_desktop_config.json` (in Claude
Desktop: Settings, Developer, Edit Config), add the server, save, and restart Claude Desktop:

```json
{
  "mcpServers": {
    "countersign": {
      "command": "C:\\Development\\Countersign\\.venv\\Scripts\\python.exe",
      "args": ["C:\\Development\\Countersign\\scripts\\mcp_server.py"]
    }
  }
}
```

Then ask, for example: *"Using Countersign, which metrics are certified? Then draft a metric for spending
supporting candidates and submit it."*

## Data notes

- Independent expenditures are spent *about* candidates, never given to them. For any
  candidate-level view, split support from oppose.
- The independent expenditure file keeps original rows after a filing is amended.
  `int_ie__current_filings` keeps only the latest filing in each amendment chain.
- The raw file also contains implausible filings (the 2024 file has single "expenditures" in the
  billions). These are listed in `seeds/filing_reviews.csv` with a reason and excluded. Any single
  expenditure of $50M or more fails `assert_large_expenditures_reviewed` until it is reviewed, and
  `assert_filing_reviews_signed` warns until each review is signed.
- Candidate and committee attributes come from the FEC master files, not from what filers typed.
  The filer-typed names stay on the fact table as `*_name_reported` for rows whose ID is blank or
  not found. Two warning tests report spenders and candidates missing from the master files.
- `committee_category` groups FEC committee types to line up with FEC's Independent Expenditure
  Table 1. Its 2024 figures (generated 3/27/2025) are known answers to reconcile against: super PACs
  $2,723,830,840; hybrid PACs $1,372,324,217; party $177,543,413; PACs $66,858,359; persons other
  than political committees $85,991,217; total $4,426,548,047. Source:
  https://www.fec.gov/resources/campaign-finance-statistics/2024/tables/ie/IE1_2024_24m.pdf
- `dbt show --select audit_ie_reconciliation` shows the rows and dollars each step removes.
- `data/raw/load_log.jsonl` records the hash, row count and time of every load, so any
  published number can be traced to an exact FEC file.

## Build order

- [x] 1. Toolkit set up
- [x] 2. One cycle loaded: independent expenditures, candidates and committees
- [x] 3. Gold-standard metrics written and reconciled (re-certify after setting your handle)
- [ ] 4. AI drafting: metric drafts with traceability, the AI gateway with leak tests, and the MCP server built; next, dimension descriptions and MCP connectors to source systems and catalogs
- [ ] 5. Question answering through certified metrics only, with refused questions logged as the backlog of what to certify next; then evaluation against known answers
- [ ] 6. Second format: check a Power BI semantic model (PBIP/TMDL files) against the same rubric
- [ ] Connectors (`docs/plans/connectors.md`): C1a, a read-only Power BI Service scan against a made-up fixture
  tenant, is built (`python scripts/scan_service.py`); C1b, the real Microsoft client, is built and stays off until a
  tenant is set up (`docs/setup/powerbi-trial-tenant.md`)

dbt 1.12 also writes `fec_semantic/target/osi_document.json`, an export in the Open Semantic
Interchange format (now Apache Ossie), a vendor-neutral standard for semantic model definitions.
It is a candidate for the common format that lets one rubric check several tools.

## Troubleshooting

- **"running scripts is disabled"**: use `powershell -ExecutionPolicy Bypass -File ...`, or once:
  `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`.
- **DuckDB "could not set lock on file"**: another program has `data\fec.duckdb` open
  (a DuckDB CLI, a VS Code database extension, a Python session). Close it and rerun.
- **Loader stops with rejected rows**: read `data\raw\rejects_<file>_<cycle>.csv`. For encoding
  errors, rerun with `--encoding latin-1`.
- **`assert_amounts_and_dates_parse_cleanly` fails**: FEC changed a format. Fix parsing in the
  staging model before trusting any metric.
- **dbt reports a duplicate resource after you edit YAML**: partial parsing is turned off in
  `dbt_project.yml` to prevent this. If it still appears, the name really is duplicated.
- **Countersign does not appear in Claude Desktop**: check the paths in `claude_desktop_config.json` use
  double backslashes, run the `command` and `args` yourself in PowerShell to see any error, and fully quit
  Claude Desktop from the system tray before reopening it. The server needs `fec_semantic\target\manifest.json`
  (run the pipeline once first).
- **The gateway withholds something you expected to be shared**: the drafting output and the audit log give
  the reason. Usually the content is unclassified; add `meta: {sensitivity: ...}` to the model or column,
  or a `Sensitivity:` line to the reference document.
