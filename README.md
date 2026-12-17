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

A working reference implementation on public FEC data: the sign-off ledger, the rubric, the AI gateway, an MCP
server, the review app (Status screen), a read-only Power BI Service scan against a made-up tenant, and the first
rules on that scan: row-level security, data sources, workspaces and reports, plus a read-only capture of tenant
settings, connections, gateways, capacities, deployment pipelines and apps with rules on it
([docs/service_rules.md](docs/service_rules.md)). For Power BI model files (PBIP/TMDL) it checks descriptions and lineage, drafts what
is missing with AI, records a person's signature, and writes signed descriptions back into the files
([docs/model_drafting.md](docs/model_drafting.md)).

Next: the review app's Inbox and Review screens, more rules on the Power BI scan,
and connectors to source systems and a data catalog, all read-only toward source data.

## License

License: all rights reserved, see [LICENSE](LICENSE).

Not affiliated with or endorsed by Microsoft. Power BI is a trademark of Microsoft.
