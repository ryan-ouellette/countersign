# Countersign

**If it isn't signed, it doesn't count.**

Countersign governs the metadata around a semantic layer: the definitions, descriptions, synonyms, lineage and
sign-offs that tell people and AI what a number means. AI drafts that metadata, a named person signs it, and only
signed metadata counts. Countersign never touches the data itself.

This repository is the reference implementation, built on public FEC campaign finance data (independent
expenditures, 2024 cycle) with dbt, MetricFlow and DuckDB.

## The problem

Semantic layers drift: definitions go missing, descriptions go stale, and nobody can say who stands behind a
number. AI makes it worse when it fills the gaps with confident guesses that nobody checked.

## How it works

```mermaid
flowchart LR
    A[dbt and MetricFlow<br/>models and metrics] --> B[AI drafts missing metadata<br/>through one gateway]
    B --> C[Rubric as code<br/>passed, failed or not checked]
    C --> D[A named person<br/>reviews and signs]
    D --> E[(Hash-chained<br/>sign-off ledger)]
    E --> F[Only signed metrics<br/>answer questions]
```

- **AI drafts.** Drafts are labelled as AI-made and stay uncertified until someone signs them.
- **A named person signs.** `scripts/sign.py` checks the rubric and the dbt tests, then appends one entry to the
  sign-off ledger. Editing a signed item voids its signature.
- **A hash-chained ledger.** `governance/signoffs.jsonl` is append-only. Each entry hashes the one before it, so a
  changed or removed entry is caught by `python scripts/sign.py verify`.
- **A rubric as code.** `governance/rubric.yml` lists the rules and where each one comes from. A check that can't
  run reports "not checked", which blocks signing just like "failed".

## Safety principles

- **One AI gateway.** Every exchange with a model goes through `scripts/ai_gateway.py`, which calls only the
  providers the organization allows, withholds content above each audience's sensitivity ceiling, blocks
  sensitive-looking text and logs what was shared. A safety check fails the build if anything else reaches a model.
- **Metadata only.** Countersign reads and writes definitions, never data rows. Numbers always come from queries,
  never from AI.
- **The AI never signs.** No AI-facing tool can apply, certify, sign or revoke. Only people listed in
  `governance/signers.yml` can sign.
- **Secrets only in `.env`.** It is git-ignored and never read in CI. CI runs with no secrets and never calls a model.

## How accuracy is tested

- **Against published totals.** The 2024 total comes to $4.440 billion, against the FEC's published $4.427 billion:
  0.3% higher. Super PAC spending is within $3,018 of the FEC's $2.72 billion. The gap in the total is concentrated in
  party committees ($191.6 million here, $177.5 million in the FEC's table), most likely because the FEC's table uses
  different reports for them. Each metric's known limits are written into
  [its definition](fec_semantic/models/marts/fct_independent_expenditures.yml).
- **Against the rubric.** All 8 demo models and metrics pass the quality rubric. A check that can't run blocks signing,
  just like a failed one.
- **On every push.** More than 1,800 automated tests and 180 AI safety checks run in GitHub Actions (as of December
  2026).
- **By a person.** AI drafts, but nothing counts until a named person has reviewed and signed it.

**A mistake caught along the way.** Countersign is built with Claude Code, and I direct and check its work. When I moved
the catalog checks from a made-up test catalog to a real OpenMetadata install, the first run was still pointed at the
made-up one, because the setting hadn't been switched. Two safeguards showed it: every run names its source on the first
line, and the live read refused to start. I switched the setting and ran it again, and the setup guide now says to check
that line first. The lesson: confirm which source a result came from before trusting the result.

## Quick start (public FEC demo, Windows)

You need Git and Python 3.10 to 3.13 (3.12 preferred).

```powershell
git clone https://github.com/ryan-ouellette/countersign.git
cd countersign
powershell -ExecutionPolicy Bypass -File .\setup.ps1
$env:COUNTERSIGN_OFFLINE = "1"      # no model calls
powershell -ExecutionPolicy Bypass -File .\run_pipeline.ps1
```

`run_pipeline.ps1` downloads the 2024 FEC independent-expenditure, candidate and committee files, loads them into
DuckDB, builds and tests the dbt models, validates the MetricFlow layer, runs the rubric, checks the sign-off ledger,
and runs the unit tests and the AI safety checks. It stops at the first failure.

Note: `setup.ps1` sets the clone's own git identity to the signer listed in `governance/signers.yml` (the project
owner), and the pipeline checks that every commit carries a listed signer's email. That's fine for running the demo.
If you want to commit in your own copy, list yourself in `governance/signers.yml` first.

Then look around:

```powershell
.\.venv\Scripts\Activate.ps1
python scripts\sign.py status                 # what is signed, and by whom
python scripts\sign.py verify                 # check the ledger's hash chain
python scripts\scan_service.py --rules        # the Service rules on the made-up Power BI tenant
cd fec_semantic
$env:PYTHONUTF8 = "1"
mf query --metrics total_independent_expenditures --group-by candidate__party --decimals 2
cd ..
powershell -ExecutionPolicy Bypass -File .\run_app.ps1    # review app at http://127.0.0.1:8501
```

## Status and roadmap

A working personal project in active development, not yet in production.

**Working today**

- Tamper-evident sign-off ledger, with batch signing. Editing an item voids its signature.
- Quality rubric as code, and one AI gateway that sends metadata only and logs every exchange.
- MCP server: AI agents can read governed definitions and submit drafts, but can never sign.
- Read-only Power BI scans of row-level security, connections, workspaces, reports and tenant settings, tested on a live
  trial tenant ([service rules](docs/service_rules.md)).
- Power BI descriptions end to end: AI drafts, a person signs, and Countersign writes them to the model files with a
  preview and backup. All 47 in the demo model are signed ([model drafting](docs/model_drafting.md)).
- Lineage from each Power BI table back to its source, through dbt and load records, with every gap named, and
  what uses each model: measures, report pages, reports, dashboards and apps, with what a broken table puts at risk
  ([lineage](docs/lineage.md)). What a SQL Server or Snowflake warehouse records about its own tables is followed too, from files
  that the warehouse's admin exports, tested on made-up answers only ([warehouse readers](docs/lineage_warehouse.md)). It is drawn as one page that loads nothing from the network. The demo model:

  ![The FEC demo model, from the original source to what uses each table](docs/lineage/fec_lineage.svg)
- Catalog checks that compare a data catalog with the Power BI models ([catalog checks](docs/catalog_checks.md)).
- Metric links: a person signs which catalog metric a Power BI measure is, and Countersign writes that link into the
  model ([metric links](docs/metric_links.md)).
- Catalog writes: only signed values, with a preview and backup. Countersign can also create a new catalog metric from a
  Power BI measure ([catalog writes](docs/catalog_writes.md)). The catalog features are tested on a local OpenMetadata
  install.

**Not built yet**

- The full web app. Today there is a read-only status screen, and signing is by command line.
- Connections to other catalogs, connecting to a live warehouse, and enterprise hosting with company sign-in.

## License

License: all rights reserved, see [LICENSE](LICENSE).

Not affiliated with or endorsed by Microsoft. Power BI is a trademark of Microsoft.
