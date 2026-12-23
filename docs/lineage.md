# Lineage: where each Power BI table's data comes from, and what uses it

Countersign follows every Power BI table back to its source and says whether the trail holds (`model.table.lineage`, R-051).
It works from files on disk only: the model's files, your dbt manifest, and records of what was loaded and exported. It opens no
data, uses no network, sends nothing to AI and writes nothing to the ledger. It does the same for the models in the newest saved
Power BI Service scan, and lists what uses each model. A picture of all this comes in the next step of `docs/plans/lineage.md`.

## Running it

```powershell
python scripts/scan_lineage.py --checks
```

This prints counts for each model and every table that failed or couldn't be checked. For one model, with the owner and what to do
about each gap:

```powershell
python scripts/scan_lineage.py --checks --where "Contoso Supply"
```

`--where` takes a model folder's name or a scanned model's name. It also prints what uses the model.

The graph is saved in the git-ignored `scans/lineage/`, only when it says something new. `--list` shows the saved ones.

## The six statuses

| Status | What it means | Result |
|---|---|---|
| Traced | every branch reaches a file that a load record or a dbt seed names | passed |
| Declared source | every branch ends well, and at least one ends at a source you declared, with no record behind it | passed |
| Partly traced | at least one branch ends well and at least one doesn't | failed |
| Broken chain | Countersign looked, and nothing builds, loads or declares what it reached | failed |
| No source | typed in, or calculated from nothing else in the model | passed with a note, or failed (`model_checks.lineage.no_source`) |
| Couldn't check | Countersign couldn't look: a query it can't read, a missing record, a loop, no reader for that warehouse | not checked, which never counts as passed |

- **Every source counts.** A table that merges or appends queries, or whose SQL reads several tables, has a branch for each one.
- **Typed-in rows merged with traced data** don't change the status while `no_source` is `note`. With `fail`, the table is
  partly traced.
- **A personal location** (a person's name in the path, or a local drive) fails whatever the status, unless
  `model_checks.lineage.personal_storage` is `note`. It is never named, and can't be declared or labelled.
- **Desktop's automatic date tables** are counted apart and left out.

## How things are matched

1. A table's own query gives its server, database, schema and table.
2. The type, server and database pick a warehouse from `lineage.warehouses`.
3. Schema and table are looked up in that warehouse's dbt manifest, then its load records, ignoring case. One match links, none is
   a broken chain, and two or more can't be told.

A dbt model that only has the same name is never a match here. A file is matched with an export record by the end of its path. A
calculated table follows the tables its formula uses, and a table that reads another Power BI model is followed into it when that
model's folder is in the settings.

**What it can't see:** a warehouse itself (no reader is built yet), a table a dbt model reads without `ref` or `source`, and
functions it doesn't know. The last one shows as couldn't check.

## Models in the Service

The newest saved scan (`scan_service.py`) gives each model's queries, so its tables get the same six statuses. They are counted on
their own line, never with the model files. A scan older than `service_scan.full_scan_every_hours`, a stale workspace or a model
Microsoft couldn't read is not checked.

A model file and a scanned model are never joined because their names match. `lineage.same_model` says which folder is which model.

**For a real tenant, numbers only:**

```powershell
python scripts/scan_lineage.py --scan-counts RUN_ID
```

It prints counts and fixed words, never a name, an ID, a path or a formula, and judges the scan as of its own time. It needs no
network. `scan_service.py --list` shows the run IDs. Without one it takes the newest scan of the configured adapter.

## What uses a model

Three kinds of evidence, always listed apart and never added together:

| Kind | Where it comes from |
|---|---|
| Built on it | measures and calculated columns (their formulas), report pages (report files on disk), reports, dashboards, apps and models (the scan), and catalog metrics (the measures' links, signed or not) |
| Declared in settings | `lineage.consumers`: tools, catalogs and AI agents Countersign can't see, each a data or a metadata consumer with an owner |
| Seen using it | counts from the saved activity captures, over the last 30 days. Never who. A day with no capture is missing, never zero |

Each item built on a model, or declared, shows what a bad table means for it. A bad table is one that is broken, partly traced,
couldn't be checked, or in a personal location.

| Word | Meaning |
|---|---|
| At risk | it is known to use a bad table |
| Possibly at risk | the model has a bad table, but which tables this item uses isn't known. A scan never says which fields a report uses, so its reports are at most this |
| No known risk | nothing bad was found in what it uses. This doesn't mean safe |

**An empty list never means "nothing uses it".** "Not in these lists" says what can't be seen: personal workspaces, paginated reports,
reports on a model outside the scan, apps with no copy in the scan, reports only the activity log knows, a missing or old scan. An app's copy
of a report counts under the original.

**Report files** (`lineage.report_folders`) are read for the names of tables, columns and measures only. A filter's value is never kept,
because it can be a person's name. The older single-file report format isn't read.

## Settings

All in the `lineage` block of `governance/organization.yml`. The starter template has an example of each, and every list starts
empty.

| Setting | What it holds |
|---|---|
| `enabled`, `max_hops`, `keep_runs` | on or off, how many steps back a branch may go, how many saved graphs to keep |
| `extra_folders` | model folders traced here but left out of the other model checks |
| `report_folders` | report files on disk (`*.Report`) |
| `same_model` | which model folder is which model in the Service (`folder`, `model_id`) |
| `warehouses` | each warehouse: its label, how a source is recognized as it, its dbt manifest, load records and export records |
| `declared_sources` | sources with no record behind them, each with an owning team or role |
| `labels` | your words for kinds of source ("Shared file area"); the first match wins |
| `owners` | the team or role to ask about a model or table; the first match wins |
| `consumers` | what uses a model that Countersign can't see: `id`, `name`, `kind`, `uses` (data or metadata), `owner`, `models` |

**Load records** are JSON Lines files with one line per load. `fields` says which field holds the table, the file and the time. The
newest line for a table wins, and lines that name no table or no file are counted and left out. When a record holds a short name
instead of a table, `table_from` maps it.

**The FEC demo's records:** `data/raw/load_log.jsonl` (written by `load_fec.py`) and `data/export_record.json` (written by
`export_marts.py`, with no times or row counts). From the next load on, the load log also says which table was filled and whether
the file was downloaded in that run.

## Owners

Owners are teams or roles, never people. A name, ID or email of a listed signer is refused by `check_settings.py`, without
repeating it. The first of these that answers is shown:

1. the declared source's owner
2. `lineage.owners`
3. the workspace's owning teams (`service_rules.owning_teams`). A model file needs its `same_model` line for this
4. the signing role of the model's owner
5. "An owner is set in the catalog (not named here)": the newest catalog read has an owner on one of the model's metrics. Countersign
   keeps only a hash of who, so look in the catalog
6. "No owner set"

## What to do about a gap

`--where MODEL` lists it under each table: add the missing link, explain how the data is loaded (with lines to copy into the
settings), move a file out of a personal location, or connect a warehouse. Accepting a gap as an exception isn't built yet.

## What is never shown

People, file paths, server names, formulas, and anything in a web address after its host. The saved graph can still name your
tables, so it stays out of git.
