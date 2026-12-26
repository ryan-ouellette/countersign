# Lineage: where each Power BI table's data comes from, and what uses it

Countersign follows every Power BI table back to its source and says whether the trail holds (`model.table.lineage`, R-051).
It works from files on disk only: the model's files, your dbt manifest, records of what was loaded and exported, and saved answers
from a warehouse about its own views ([warehouse readers](lineage_warehouse.md)). It opens no
data, uses no network, sends nothing to AI and writes nothing to the ledger. It does the same for the models in the newest saved
Power BI Service scan, lists what uses each model, and draws it all as one page.

![The FEC demo model, from the original source to what uses each table](lineage/fec_lineage.svg)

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

## The view

```powershell
python scripts/scan_lineage.py --view
```

This writes `scans/lineage/view.html`. Open it in a browser. Add `--where MODEL` for one model only.

| Screen | What it shows |
|---|---|
| Coverage | each model's counts, then every table with its status, what it was traced to, the kind of query and the owner. Filter by status, owner or a word. Picking a table shows its trace, what built the table it stops at, and what the owner can do |
| Map | **By model:** where each table comes from. **By source:** every table that reads one source, for when a source changes. **By consumer:** from a report, app or tool back to its sources |
| Table | every path back, what uses the table, why it matters and the owner's to-do list |

- **Lines:** solid is recorded or read from a query, wavy is declared in settings, dashed is a gap. Every status has an icon and its
  name, and every gap a dashed border, so nothing depends on color.
- **Order:** the tables of a map go by status (Traced, Declared source, Partly traced, Broken chain, No source, Couldn't check), then by name.
- **Steps in one box:** a chain that never branches is one box with an arrow between its steps. The trace beside the coverage list shows
  each step alone.
- **What uses data is never drawn as a source.** On the map by consumer, the consumer is at the right and what it depends on is to its left.
- **A report with no visuals yet** uses the model and no table so far. It is shown on every table's page as "no visuals yet", and counted
  apart from what uses that table.
- **Zoom and move:** every map has **-**, **+**, **Fit** and **100%** (25% to 300%). Ctrl with the mouse wheel, or a trackpad pinch, zooms where
  you point, and dragging the background moves the map. With the map selected, `+`, `-` and `0` (fit) and the arrow keys work too. The
  plain wheel still scrolls the page, and each map keeps its own zoom.
- **"What built it?"** is asked about the warehouse table each branch stops at or starts from: built by a dbt model, a view, written by
  recorded SQL, loaded from files and, for Snowflake, from a share. It says No only where Countersign looked. SQL Server never records
  what writes a table, so that answer is always "Not checked" there, and so is most of it for a warehouse with no reader.
- **A possible builder** is only words, on the gap box and under "What built it?", with how many procedures were read. It is never a box or a line.
- **"What the warehouse adds"** says what the warehouse shows beside dbt, such as a table that is also filled by hand.
- **"Built outside dbt"** (Coverage, with every model shown) has the counts for each warehouse
  ([what each line means](lineage_warehouse.md#tables-built-outside-dbt)).
- **It loads nothing.** The page's content policy refuses every network request, and names are always shown as text.
- **It can name your organization's tables.** Git ignores it, but it is one file and easy to email. It says so at the top.
- **Very large tenants:** one file holds at most 300 pictures of each kind. The page and the command say what was left out.

**The one picture that may be committed** is of a public model:

```powershell
python scripts/scan_lineage.py --svg FEC
```

It writes `docs/lineage/fec_lineage.svg`, from files on disk only: nothing from a scan or a catalog read. It runs top to bottom, one row per
step and one lane per table, down to the measures, their catalog metrics and the report. A metric's ID is the one in the model file, and
"signed link" means the sign-off ledger has a signature for exactly that link. Whether the metric is still in the catalog isn't asked, so
the picture is the same on every computer. A model without the level public in
`model_source.folders` is refused, and so is one that reads such a model. The pipeline and CI compare the committed picture with a
fresh one, so draw it again after changing the model, its report, its sources or a signed link.

The review app's Status screen shows the counts, one line for each warehouse with a reader, and where the newest view is.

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
4. With a warehouse reader, what a view reads is followed too, and a table is a broken chain only when the warehouse answered in full. A
   procedure that could change it is shown as a possible builder, with how many procedures were read. It never counts as a trace.
5. With the Snowflake reader, what wrote or loaded a table is followed as well. It can add a branch to a dbt table, and never takes
   one away.

A dbt model that only has the same name is never a match here. A file is matched with an export record by the end of its path. A
calculated table follows the tables its formula uses, and a table that reads another Power BI model is followed into it when that
model's folder is in the settings.

**What it can't see:** a warehouse with no reader (SQL Server and Snowflake have one, on recorded answers), a table a dbt model reads without `ref` or `source`, and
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
| `enabled`, `max_hops`, `keep_runs` | on or off, how many steps back a branch may go, how many saved graphs, and saved reads of each warehouse, to keep |
| `extra_folders` | model folders traced here but left out of the other model checks |
| `report_folders` | report files on disk (`*.Report`) |
| `same_model` | which model folder is which model in the Service (`folder`, `model_id`) |
| `warehouses` | each warehouse: its label, how a source is recognized as it, its dbt manifest, load records and export records, and its [reader](lineage_warehouse.md) |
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
tables, so it stays out of git, and so does the view.
