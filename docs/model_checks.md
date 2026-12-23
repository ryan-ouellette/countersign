# Power BI model checks

Countersign checks the metadata of a Power BI semantic model saved as a PBIP project (the TMDL text format): the
descriptions, the summarize setting of ID and year columns, and where each table's data comes from. It reads the model
files on disk. It never opens the model's data (the `.pbi/` folder), never calls Power BI or any other service, never
changes the model, and sends nothing to AI. Results never go to the sign-off ledger. This page explains each check for
a Power BI developer or admin.

```powershell
.\.venv\Scripts\python.exe scripts\scan_model.py --checks
```

Which models are checked comes only from `governance/organization.yml` (`adapters.model_source: pbip_folder` and
`model_source.folders`). Each result is **passed**, **failed**, **not checked** or **nothing to check**. Not checked
means Countersign couldn't tell, and it never counts as passed. Nothing to check means the item has nothing for the
check to look at (a hidden column needs no description; a text ID column can't be summed) and is left out of the
counts. Results are saved in the git-ignored `scans/model/` when they change (`model_source.keep_runs` files are kept)
and shown on the review app's Status screen.

Findings name tables, columns and measures. They never show a description, a DAX or M expression, a file path, a
server, or an RLS filter. A name with a person inside it (an email, a `C:\Users\<name>` folder, a OneDrive address)
shows as "(name not shown)".

Descriptions that fail can be drafted by an AI, for a person to review: a separate command with its own rules about what may
leave the machine (`docs/model_drafting.md`). Once signed, they can be written into the model files with `scripts/apply_model.py` (the same page).
Running the checks never sends or writes anything.

A measure's description is judged without its metric ending, the last line Countersign adds from a signed metric link
(`docs/metric_links.md`), so the ending can't help a short description pass.

## The checks

| Check | Requirement | What it looks at |
|---|---|---|
| `model.read` | R-047 | every allow-listed file was read and understood. A file Countersign can't read (a line it can't place, a file too big, a link) makes this not checked, with the file and line |
| `model.table.description` | R-047 | each visible table has a description of at least 30 characters (`rubric.yml`, `power_bi_tables`) that says something |
| `model.column.description` | R-047 | each visible column, at least 20 characters (`power_bi_columns`) |
| `model.measure.description` | R-047, R-057 | each measure. A business metric needs 60 characters, like a dbt metric: what is counted and what is excluded (`power_bi_measures`). A supporting measure needs only `supporting_min_length` |
| `model.id_columns.summarize` | R-074 | ID and year columns that can be summed are set to Don't summarize |
| `model.table.source` | R-051 | each table's own query: where its data comes from |

### Descriptions

A description fails when it's missing, too short, or says nothing: one of `model_checks.descriptions.vague.phrases`
("TBD", "n/a", "description", ...), compared ignoring case, spaces and punctuation, or the item's own name again
(`Amount` described as "Amount"; `same_as_name: note` makes that a note instead). Hidden tables and columns need no
description unless `hidden_columns_need_description` is true. The lengths live in `rubric.yml`, beside the dbt rules;
the switches and phrases live in `organization.yml`.

**Business metric or supporting measure (R-057).** The owner's signed choice wins when there is one (`docs/metric_links.md`).
Without one, a convention applies: a hidden measure
(`supporting_measures.hidden`), or one in a display folder matching `supporting_measures.display_folders` (`*` and `?`
wildcards, for example `Helpers*`), is a supporting measure. Every other measure is a business metric, the stricter
kind. Each line says which kind it took the measure to be.

### ID and year columns set to Sum

Power BI sums a number column by default, so a visual that drops in `CustomerID` shows a meaningless total. An **ID
column** is one whose name matches `model_checks.id_columns.name_patterns` (regular expressions on the whole name; by
default `order_id`, `Customer Key`, `CustomerID`, `ProductKey`), or one at either end of a relationship
(`relationship_columns`). A **year column** matches `year_patterns`; the demo checks `..._year` and `..._cycle`, the
template none. Each finding says which kind of column it is.

| The column's summarize setting in the file | Result |
|---|---|
| Don't summarize (`none`), or a value in `summarize_allowed` | passed |
| Sum, Average, Minimum, Maximum (or Count when not allowed) | failed: set Summarize by to Don't summarize |
| **not in the file** | **not checked**: Power BI's default applies, which for a number is usually Sum. Set it in Desktop and save, so the file says so |
| a column that isn't a number (text, date) | nothing to check |

The Power BI Service scanner doesn't return this setting (0 of 69 columns on the owner's trial tenant, 2026-12-09),
which is why this check reads the model files.

### Each table's own source

Countersign reads each table's partition (the M query, or DAX for a calculated table) and works out where its data
comes from, following references to other queries up to `lineage.max_reference_depth` levels:

| Source | Result |
|---|---|
| a database table, native SQL (read with sqlglot, never run), a file or a web address | passed, with what it reads ("native SQL: dbo.Orders, dbo.Returns"). A file shows its name only, a web source its host only |
| a calculated table, a calculation group, entered data | passed with a note "no source" (`no_source: fail` makes it fail). Entered data is never decoded |
| a source with a person inside its path (a user folder, OneDrive) | failed: personal storage isn't a governed source (`personal_storage: note` makes it a note). The name isn't shown |
| anything else: a stored procedure, an unknown connector, SQL built from pieces | not checked, with the reason |

With `dbt_link: by_name`, a traced table or file whose name matches a dbt model (its name or alias, ignoring case; a
file without its extension) gets a note "dbt: fct_independent_expenditures". No match is a note, not a failure: most
sources in an organization aren't dbt models. Without a dbt manifest, the note says the link wasn't checked.

This check looks at the first source of a table's own query. Following every source all the way back is a separate check,
`model.table.lineage` ([lineage](lineage.md)), where a dbt model of the same name is only a hint and never a match.

## Switching a check off

`model_checks.descriptions.enabled`, `id_columns.enabled` and `lineage.enabled` turn a check off. Its lines then show
not checked ("... enabled is false"), never passed.

## The made-up model

`fixtures/powerbi_model/contoso/` holds a made-up model with something for every check to find. The pipeline and CI run
`scan_model.py --checks --expect-fixture`, which compares its results with `expected_checks.json`; any difference fails
the step.
