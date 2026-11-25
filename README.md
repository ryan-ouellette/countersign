# Countersign

**If it isn't signed, it doesn't count.**

AI drafts the definitions, a human certifies them, and every answer comes from a certified metric.

Countersign is an AI-assisted way to build and check a governed semantic layer: plain-language,
single-source definitions of models, dimensions and metrics that people and AI can trust. The
reference implementation uses public FEC campaign finance data, starting with independent
expenditures for the 2024 election cycle.

**How it works**

1. Profile the data (`scripts/profile_data.py`)
2. AI drafts entities, dimensions, metrics and descriptions in dbt / MetricFlow YAML *(build step 4)*
3. A person reviews and certifies each model and metric
4. Automated governance checks enforce the rubric (`scripts/check_governance.py`)
5. AI answers questions only through certified metrics, never inventing numbers *(step 5)*
6. Evaluation against questions with known answers *(step 5)*

## Ground rules

- Public data only. Countersign reads data definitions (metadata); numbers come only from queries.
- Numbers always come from queries against the semantic layer, never from the AI.
- A metric is usable by the AI only when the metric and every model it depends on are certified
  and pass the rubric.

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
│   └── check_governance.py         Rubric as code for models, dimensions, entities and metrics
├── governance/rubric.yml           The rules, with the source of each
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
| `drafted_by` | `human` or `claude`, so AI drafts stay visible |
| `certified`, `certified_by`, `certified_on` | The sign-off. Certifying a model covers its dimensions and entities |
| `grain` (models) | What one row means, stated plainly |
| `source_model`, `source_data`, `source_url` | Lineage back to the public FEC file |
| `tests` (metrics) | dbt tests that must exist and pass for the metric |
| `known_limitations` (metrics) | What the number does not cover, and how it was reconciled |

`governance/rubric.yml` lists the rules and where each comes from. `scripts/check_governance.py`
reads the dbt manifest, checks every model, dimension, entity and metric, and writes
`governance/report.json`. It also works out which models each metric depends on, including
models reached through joins, so a metric filtered on `committee__committee_category` stays
unavailable to the AI until `dim_committees` is certified too. List what the AI may use with:

```powershell
python scripts/check_governance.py --certified-only
```

Everything ships **uncertified** and drafted by Claude. Replace `CHANGE-ME` with your handle,
review each model and metric, and sign the ones you can stand behind.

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
- [ ] 4. AI step drafts new metrics and dimension descriptions in the same format (`drafted_by: claude`)
- [ ] 5. Question answering through certified metrics only, then evaluation against known answers
- [ ] 6. Second format: check a Power BI semantic model (PBIP/TMDL files) against the same rubric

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
