# Plan: Power BI model files (Connectors step C5)

Status: **approved by the owner on 2026-12-13, with the changes below.** Written 2026-12-13.

**The owner's changes on approval (2026-12-13):**

1. Q4: yes to the year/cycle pattern, in the demo's `organization.yml` only. Findings for those columns say "year
   column", not "ID column". The template keeps only the two ID patterns. So the setting gets a second list,
   `model_checks.id_columns.year_patterns` (empty in the template), and a finding names which kind of column it is.
2. Q9: yes, with a test proving every existing ledger entry still verifies and no signed dbt item becomes "needs
   re-sign" after `rubric.yml` changes (commit 2).
3. The link safety check makes a directory junction on Windows (no administrator or Developer Mode needed) and a
   symbolic link on Linux (CI), so the local pipeline never fails just because a symbolic link can't be made.
4. Q13: records use 2026-12-13.

**Built:** commit 1 (the reader), commit 2 (the checks) and commit 3 (the FEC model), 2026-12-13. Commit 3 changed
how the model was made: Claude Code wrote it from the Parquet schemas and the owner opened, refreshed and saved it in
Desktop; what Desktop changed and what the checks find are in `docs/setup/powerbi-desktop-fec.md`. C5 is done.
Commits 1 and 2 as built: Commit 2 as built, where it differs
from the sections below: the made-up model gains one column, `Date[Year]` (int64, set to Sum), so the year pattern has
something to find; the fixture's results are 28 passed, 15 failed, 3 not checked and 11 nothing to check (every row in
`expected_checks.json`); `model.read` passes with 20 files; the checks read the model files each time the Status screen
is read rather than a saved result; and `test_rubric_power_bi.py` is the ledger test from change 2 (every entry
verifies, no signed item needs signing again, and the rubric's dbt sections are pinned to their fingerprint before C5).

Every other question: approved as recommended (Q1 sqlglot pinned at 30.34.0, Q2 `powerbi/FEC.pbip` committed, Q3
Parquet, Q5 `scans/model/`, Q6 no `model.bim`, Q7 hidden columns need no description, Q8 the Copilot paths as planned,
Q10 counts only, Q11 the pre-commit hook, Q12 no new permission or address).

C5 reads a Power BI semantic model from its PBIP files on disk (the TMDL text format), checks what it finds against the
rubric, records where each table's data comes from, and checks ID columns set to Sum. It makes no network call, sends
nothing to AI, writes nothing to the model and puts nothing in the ledger. It covers R-047 (read), the first phase of
R-051 (each table's own query) and the ID-column part of R-074. It keeps R-072 (can't run means not checked), R-037
(people stay restricted, including inside paths and expressions), R-057 (business metric or supporting measure, as far
as a convention allows), principle 4 (AI sees metadata only) and decision N11 (results never go to the ledger).

## 0. What I see in the repo today

- `git log`: `fc56629` (Print not-checked reasons on failed service rule results) on top of `0db1a98` (C4b, commit 3).
  `main` and `origin/main` both point to `fc56629`, so C4 is pushed.
- `git status`: one change, your note at the end of `docs/plans/service_scan.md` (6 added lines). It stays out of every
  commit. I have not opened `scans/`, `.env` or any `.pbi/` folder.
- Last numbers (from your prompt; I re-run them before commit 1): 905 tests, 109/109 safety checks, 8/8 rubric, policy
  fingerprint `86981843dfb0b0b4`.
- Three things in the code that shape this plan:
  - `sqlglot` 30.34.0 is already installed in `.venv`, pulled in by `metricflow` (`sqlglot>=20.0.0`). It isn't in
    `requirements.txt`. Using it directly means pinning it there, which needs your OK (question Q1).
  - The policy fingerprint covers `ai_policy.yml` and only the `sensitivity` block of `organization.yml`: C3 and C4
    added whole sections to `organization.yml` and it stayed `86981843dfb0b0b4`. C5's new settings sit outside
    `sensitivity` and nothing changes the gateway, so **the fingerprint stays the same.**
  - `adapters.semantic_model_platform: dbt` already exists ("Later: power_bi"). It says which semantic layer is the
    governed one. C5 adds a separate `adapters.model_source` for where Power BI model files are read from, and leaves
    `semantic_model_platform` alone.

## 1. Expected numbers, per commit

Test and safety-check counts are estimates; each commit reports the exact count.

| After | Tests | Safety checks | Rubric | Policy fingerprint | Model fixture fingerprint |
|---|---|---|---|---|---|
| Today | 905 | 109/109 | 8/8 | `86981843dfb0b0b4` | none |
| Commit 1 (the reader) | about 955 (+50) | about 116/116 (+7) | 8/8 | unchanged | new: a content fingerprint of the made-up model's parsed metadata, pinned in a test (the value is printed when it is built) |
| Commit 2 (the checks) | about 1,015 (+60) | about 121/121 (+5) | 8/8 | unchanged | unchanged (the fixture doesn't change in commit 2) |
| Commit 3 (the FEC run) | about 1,020 (+5) | about 122/122 (+1) | 8/8 | unchanged | unchanged; the FEC model gets its own pin |

The rubric's "8/8" stays about the dbt models and metrics. Power BI items get their own line ("model checks") and
never change the 8/8 count. The policy fingerprint stays the same because C5 sends nothing to AI and doesn't touch the
`sensitivity` block or `ai_policy.yml`. If any commit moved it, that would be a bug, and I would stop and tell you.

## 2. The commits and their order

The order is yours, with one change: the export of the dbt marts to Parquet (section 13) moves into commit 1. That way
you can build the FEC model in Desktop while I build commit 2, and commit 3 isn't waiting on both.

| # | What it adds | Who | Days |
|---|---|---|---|
| 1. The reader | `adapters.model_source` (`none`, `pbip_folder`; the rest reserved and refused) and a `model_source:` settings block. A TMDL reader written by hand, an M source reader, the made-up model, `scan_model.py --read` (counts only), the file allow-list, a pre-commit guard against `cache.abf` and `.pbi/`, and safety checks. `scripts/export_marts.py`, which writes the three marts to Parquet in the git-ignored `data/powerbi/` | Claude Code | 1.5 |
| 2. The checks | Rubric sections for Power BI tables, columns and measures (descriptions, vague descriptions, R-057 supporting measures), R-074 ID columns set to Sum, R-051 phase 1 (each table's source, its link to a dbt mart, untraceable tables flagged). `scan_model.py --checks`, the fixture's `expected_checks.json`, the git-ignored results store, a pipeline step, the Status screen section, `docs/model_checks.md` | Claude Code | 2 |
| 3. The real run | The FEC PBIP model that you build (section 13) under `powerbi/`, its run, its pin, the records in `connectors.md`, `CLAUDE.md` and the docs | You build the model (about 1 to 2 hours), then Claude Code (half a day) | 0.5 |

**The trial tenant (ends about Jan 5).** Nothing in C5 needs it. One optional check is worth doing before it ends:
publish the FEC model from Desktop to the trial tenant and run a full `scan_service.py --live`. Then you can compare
counts (tables, columns, measures) between what the scan sees and what the reader sees, and confirm the scan still
returns no `summarizeBy` for a model whose files do have it. That's by hand, after commit 3, and only if you want it.
I'd list it as section 9h of `docs/setup/powerbi-trial-tenant.md`.

## 3. Where the model files come from

C5 reads a PBIP semantic model folder from disk. It calls no service (GitHub, Azure DevOps, Fabric or any other) and
adds no network address. A local clone of any repository looks the same on disk, so the setting is a folder, not a
provider.

```yaml
adapters:
  model_source: pbip_folder                # Power BI model files (C5), read only, from folders on disk; no network.
                                           # Built: none, pbip_folder. Reserved, refused: repo_api (Azure DevOps or
                                           # GitHub API), powerbi_modeling_mcp, fabric_definition (not allowed: see
                                           # docs/plans/model_pbip.md section 3)

model_source:                              # where the model files are (adapters.model_source: pbip_folder)
  folders:                                 # *.SemanticModel folders, relative to the project folder or absolute
    - "fixtures/powerbi_model/contoso/Contoso Sales.SemanticModel"
  max_file_kb: 2048                        # a bigger file isn't read: not checked (a TMDL file is small; a data file isn't)
  keep_runs: 30                            # saved results kept in the results store (git-ignored); 1 to 1000
```

The template (`governance/templates/organization.yml`) starts with `model_source: none` and `folders: []`, because each
organization must choose its own folders.

**Refusals, each with the reason printed:** `none` means every model check shows not checked ("adapters.model_source is
none"). A reserved value (`repo_api`, `powerbi_modeling_mcp`, `fabric_definition`) is refused by `check_settings.py`
("reserved, not built"), like the other unbuilt adapters. A folder that doesn't end in `.SemanticModel`, sits inside
another configured folder, is listed twice, or is inside a `.pbi` folder is a settings error. A folder that is missing
is worked out when the models are read: that model is not checked ("folder not found"), so a clone missing on one
machine doesn't make the whole settings file invalid (as built in commit 1; section 10). `model_source.keep_runs` comes
with the results store in commit 2, so the file never holds a setting nothing uses yet.

**The reserved ways in, and the Fabric call.** Fabric's "Items - Get Semantic Model Definition" is a POST that needs
read and write permission on the model and the `SemanticModel.ReadWrite.All` or `Item.ReadWrite.All` scope (as you
checked on Microsoft Learn). It breaks the read-only rule, so it's recorded as reserved and **not allowed**. Before it
could be used, all of these would have to change:

1. You'd have to decide in `CLAUDE.md` that a write scope may be granted to a read step. Today the Service scan "only
   reads", and the Fabric host is GET only.
2. `powerbi_admin_api.py`'s `ALLOWED_CALLS` would have to allow one POST to the Fabric host, plus the polling of
   Fabric's long-running operation.
3. The app registration would need the ReadWrite scope with admin consent. A safety check would then have to prove
   that no other write call can go out with that token.

The likelier path is that Microsoft adds a read-only way to get the definition, or that C7's write-back decision
covers it, since C7 writes to the model anyway.

## 4. The reader

### Parser or library

I recommend **a small TMDL parser written by hand** (about 400 lines in `countersign_core/tmdl.py`), with no new
dependency, because:

- Microsoft's TMDL parser is .NET (the Tabular Object Model), and Python can't use it without a .NET runtime.
- I don't know of a maintained Python TMDL library on PyPI that I'd trust with pinning.
- TMDL is simple: indentation (tabs) for nesting, `objectType Name` lines, `property: value` lines, `///` description
  lines above an object, and multi-line expressions after `=`.

The parser is tolerant but honest. It knows the object types C5 needs (`model`, `table`, `column`, `measure`,
`partition`, `relationship`, `expression`, `role`, `tablePermission`, `cultureInfo`, `linguisticMetadata`,
`annotation`, `hierarchy`, `level`, `calculationGroup`, `calculationItem`, `perspective`) and keeps any other property as
unknown text. A line it can't place stops that file: the whole file is not checked, with the file name and line number,
and nothing in that file counts as passed. It adds no network code and imports nothing from the AI side or Streamlit.

The M source reader (`countersign_core/m_source.py`) is also hand-written: it recognises known function names in a
partition's `source` text (section 8). It doesn't evaluate M.

For native SQL inside M, I recommend **sqlglot** (question Q1), pinned at the installed version.

### What a TMDL file looks like (made up)

```
table Sales
	lineageTag: 6a1c0b9e-0000-4000-8000-000000000101

	/// Revenue from completed orders, in US dollars, after returns. Excludes tax and shipping.
	measure 'Net Revenue' = SUM(Sales[Amount]) - SUM(Sales[ReturnAmount])
		formatString: \$#,0.00
		displayFolder: Revenue
		lineageTag: 6a1c0b9e-0000-4000-8000-000000000102

	measure 'Order Count' = DISTINCTCOUNT(Sales[OrderID])
		lineageTag: 6a1c0b9e-0000-4000-8000-000000000103

	column CustomerID
		dataType: int64
		summarizeBy: sum
		sourceColumn: CustomerID
		lineageTag: 6a1c0b9e-0000-4000-8000-000000000104

	partition Sales = m
		mode: import
		source =
				let
				    Source = Sql.Database("sql.contoso.example", "SalesDW"),
				    Query = Value.NativeQuery(Source, "SELECT o.OrderID, o.CustomerID, o.Amount FROM dbo.Orders o JOIN dbo.Returns r ON r.OrderID = o.OrderID")
				in
				    Query
```

### What the reader keeps (per model)

- **Model:** its folder, a stable model key (section 12), the format (TMDL, or model.bim not supported), and each file
  read, with its fingerprint.
- **Tables:** name, description, hidden or not, kind (`m`, `calculated`, `entered data`, calculation group), and the
  partition's source summary (section 8). It never keeps the M text itself, only its fingerprint.
- **Columns:** name, table, data type, `summarizeBy` (or "not set"), hidden or not, display folder, description, source
  column, calculated or not.
- **Measures:** name, table, description, display folder, format string, hidden or not. The DAX is kept for its
  fingerprint and for C6, classified confidential (section 6), and never printed.
- **Relationships:** from and to column (used to recognise ID columns).
- **Synonyms:** from `definition/cultures/*.tmdl` (`linguisticMetadata` holds a JSON document; the reader counts terms
  per table and column).
- **Roles:** names and the count of table permissions. Filter text is restricted and never kept in results (section 6).
- **AI instructions** (Copilot, outside the TMDL): whether `Copilot/Instructions/instructions.md` exists and how long it
  is; whether `Copilot/schema.json` exists, and how many tables and columns it selects; the count of verified answers
  under `Copilot/VerifiedAnswers/definitions/`. A missing `Copilot/` folder means "AI instructions: not set": not
  checked for AI instructions, never passed. The paths come from a community write-up, so confirming them on your real
  model is a step for you (section 13, step 9, and Q8).

### The read command

`scan_model.py --read` prints counts only: no names, no expressions, no paths past the model folder's own name. Made-up
output on the fixture:

```
Power BI model files (adapters.model_source: pbip_folder; read only, no network, nothing sent to AI)
Model: Contoso Sales.SemanticModel  (TMDL, 14 files read, 0 not read)
  Tables: 8 (5 Power Query, 1 calculated, 1 entered data, 1 calculation group)
  Columns: 31 (24 visible, 7 hidden); described 15, not described 16
  Measures: 6; described 3, not described 3; in display folders 4
  Relationships: 4
  Synonyms: 9 terms on 3 tables and 5 columns (1 culture: en-US)
  Roles: 1 (1 table permission; filter text restricted)
  AI instructions: present (1 file, 412 characters); AI data schema: present (6 tables); verified answers: 2
  Tables by source: database table 1, native SQL 2, file 1, calculated 1, entered data 1, couldn't check 2
  Values with a person inside text: 3, classified restricted (expression DataFolder, partition Targets, role Region Managers)
Files left alone on purpose: .pbi/ (data cache and local settings), diagramLayout.json
```

`--read --where NAME` limits it to one configured model. `--if-configured` (for the pipeline) prints one line and exits
0 when `model_source` is `none`.

## 5. The reader's safety

### The file allow-list

Inside each configured `*.SemanticModel` folder, the reader may open only these:

| Path (relative to the model folder) | Why |
|---|---|
| `definition.pbism` | The model's format and version (JSON) |
| `.platform` | The model's `logicalId` and display name (JSON): part of the stable key |
| `definition/**/*.tmdl` | The model (TMDL) |
| `model.bim` | **Only checked for existence, never opened**: its presence means the TMSL format, which C5 shows as not checked (Q6) |
| `Copilot/Instructions/instructions.md`, `Copilot/Instructions/version.json` | AI instructions |
| `Copilot/schema.json` | AI data schema |
| `Copilot/VerifiedAnswers/version.json`, `Copilot/VerifiedAnswers/definitions/**/*.json` | Verified answers (counted; any text kept is classified) |

Everything else is refused, including `.pbi/` (with `cache.abf`, which holds the model's data, and the per-user
`localSettings.json`), `diagramLayout.json`, any `*.Report` folder, any `.abf`, `.pbix`, `.csv`, `.parquet` or other data
file, and anything outside the configured folders.

### How it is enforced

1. **One way to open a file.** `countersign_core/model_files.py` has the only open call in the C5 code:
   `read_model_file(root, relative)`. It refuses if:
   - the path doesn't match the allow-list;
   - any part of it is `.pbi`;
   - the resolved path is outside the model folder (`..`, a drive letter, a UNC path);
   - any part is a symbolic link or a Windows junction (checked with `os.lstat` and the reparse-point flag, so links
     are never followed);
   - the file is bigger than `max_file_kb`;
   - it isn't valid UTF-8 text.
2. **The folder walk doesn't descend into `.pbi`** or any folder not on the allow-list, and uses `os.scandir` without
   following links.
3. **The reader imports no data library.** The C5 modules import neither `duckdb` nor `pandas`, `pyarrow` nor
   `sqlite3`. `export_marts.py` (the one script that reads data) imports nothing from the reader, and the reader
   imports nothing from it.
4. **Entered data is never decoded.** A partition built with `Table.FromRows(Json.Document(Binary.Decompress(...)))`
   or a calculated table with `DATATABLE(...)` holds rows inside the TMDL. The reader records "entered data" and the
   fingerprint, and drops the text.

### Safety checks (new group `model files`, commit 1)

| Check | How |
|---|---|
| The reader never opens `.pbi/cache.abf` or `.pbi/localSettings.json` | A temporary copy of the fixture gets a `.pbi/cache.abf` and a `localSettings.json` holding a planted marker string. The run records every path passed to `open`/`io.open`/`Path.read_*` (patched): neither is in it, and the marker appears in no output, results file or log |
| Only allow-listed files are opened | The same recording: every opened path matches the allow-list |
| No link is followed out of a model folder | A temporary copy gets a link to a folder outside it holding the marker: a directory junction on Windows (`mklink /J`, no administrator or Developer Mode needed), a symbolic link on Linux (CI). Neither is followed and the marker never shows |
| Nothing outside the configured folders is read | `..` and absolute paths given to `read_model_file` are refused; the AST of the C5 modules has no other `open` |
| The reader imports no data or network library | AST check over the C5 modules, in the same way `structure` checks the gateway rule |
| No `.pbi/`, `cache.abf` or `.abf` file is tracked or staged | `git ls-files` and `git diff --cached --name-only` hold no such path; `.gitignore` ignores them |
| The pre-commit guard is installed and refuses a staged `cache.abf` | `.githooks/pre-commit` exists, and on a temporary git repo with a staged `x.SemanticModel/.pbi/cache.abf` it exits 1 |

### The guard against committing the data file

- `.gitignore` gets `**/.pbi/`, `*.abf`, `data/powerbi/` and the results store (section 10).
- A new `.githooks/pre-commit` (`setup.ps1` already sets `core.hooksPath .githooks`, so it is on without any new step).
  It stops a commit if any staged path has a `.pbi` folder, ends in `.abf`, or is named `localSettings.json`, and it
  says which rule matched (the path is printed, but it's yours). `git commit --no-verify` skips it, and the safety check
  above catches it on the next pipeline run and in CI.
- `scan_model.py` also refuses to run if any staged or tracked path matches the same rules ("a Power BI data cache is
  staged for commit: unstage it with git restore --staged PATH"). That's advice to you; I never run it myself.

## 6. Identities and restricted values (R-037)

Every text value the reader keeps (names, descriptions, display folders, M and DAX text, parameter values, synonyms, AI
instructions, verified answers) goes through C1c's identity patterns (`service_scan.identity_patterns_for`: the six
built in, always on, plus the organization's). A match restricts the whole value. A restricted value is never printed,
shown, saved in results or sent anywhere. Where it would appear, output says what kind of value it was and where it sat
(for example "partition Targets"), never the value.

**What counts as sensitive in a model:**

| Part | Level | Why |
|---|---|---|
| RLS role filter text (`tablePermission`) | restricted, always | Same as C3: a static filter can name a person or a customer |
| Role members (in TMDL `member` lines, if present) | restricted, always | People (R-037) |
| Any value an identity pattern matches | restricted | C1c |
| M expressions, connection details, parameter values | confidential | Same as the Service scan's Power Query (`service_scan.dataset_expressions`) |
| DAX (measures, calculated columns and tables) | confidential | Same as the Service scan. A literal in a measure (`Customer[Segment] = "Key Accounts"`) is business logic, not a person; an email or user path inside it is caught by the patterns |
| Entered-data and `DATATABLE` rows | never kept | They're data, not metadata (section 5) |
| Names, descriptions, display folders, synonyms, AI instructions | `sensitivity.unclassified_as` (confidential in the demo) | Unclassified metadata |

C5 sends nothing to AI, so these levels matter for output now and for C6 later. Findings name tables, columns and
measures (like the Service rules name models) but never print an expression, a path or a filter.

**The planted made-up values in the fixture** (all on `contoso.example`):

- `expressions.tmdl`: parameter `DataFolder` = `C:\Users\jordan.sample\Documents\Contoso` (`windows_user_folder`).
- Table `Targets`: `Csv.Document(File.Contents(DataFolder & "\targets.csv"))` (restricted through the parameter it
  uses), and the same table's description is clean.
- Role `Region Managers`: filter `[ManagerEmail] = "<a made-up address on contoso.example>"` (restricted as filter text, and an
  `email` match).
- A measure whose DAX holds `"https://contoso.example/personal/jordan_contoso_example/..."` (`onedrive_personal`).

A safety check proves none of these strings appears in the read command's output, the check output, the results file,
the Status screen's data, or anything handed to the gateway.

**A catch in the parameter idea.** A Power Query parameter keeps the path out of each table's query, but Desktop saves
the parameter's current value in `definition/expressions.tmdl`. So the parameter alone doesn't keep a `C:\Users\<name>\`
path out of git. The fix for the FEC model is to keep the data under a folder with no user name in it
(`C:\Development\Countersign\data\powerbi`, which is where the export writes). The identity patterns still catch it if a
user path ever gets in, and the safety check on the committed FEC model fails if any value in it is restricted by a
pattern.

## 7. ID columns set to Sum (R-074)

### Which columns are ID columns

An ID column is one whose name matches an ID pattern, or one used at either end of a relationship. Both parts can be
configured. The rule only applies to columns that can be summed (`int64`, `double`, `decimal`). An ID column of another
type (text, date, Boolean) can't be summed, so it has "nothing to check" and is left out of the roll-up, like the
Service rules' "nothing to check" lines. FEC IDs are text, which is why Q4 asks about a year pattern for the demo.

```yaml
model_checks:                              # checks on Power BI model files (C5). Results go to the Status screen and the
                                           # results store, never to AI or the ledger. A check switched off shows not checked
  id_columns:                              # model.id_columns.summarize (R-074): ID columns are not summed
    enabled: true
    name_patterns:                         # matched against the whole column name; regular expressions
      - '(?i)^(.*[_ ])?(id|key)$'          # order_id, Customer Key, id
      - '^.*[a-z0-9](ID|Id|Key)$'          # CustomerID, OrderId, ProductKey
    relationship_columns: true             # a column at either end of a relationship counts as an ID column
    summarize_allowed: [none]              # what passes: none (Don't summarize). May add count, distinctCount
```

The template keeps the two generic patterns (they're not any organization's choice), and `relationship_columns: true`.

### Results

| `summarizeBy` in the file | Result |
|---|---|
| `none` (or another value in `summarize_allowed`) | passed |
| `sum`, `average`, `min`, `max` | failed: "set Summarize by to Don't summarize" |
| `count`, `distinctCount` | failed unless listed in `summarize_allowed` |
| **not in the file** | **not checked**: "summarizeBy isn't set in the file, so Power BI's default applies (for a number, that is usually Sum). Set it to Don't summarize in Desktop and save." It never shows as passed (R-072). |
| A value the reader doesn't know | not checked, with the value's name |

### Three made-up examples

```
column CustomerID                    -> failed      Sales[CustomerID] is an ID column set to Sum: set Summarize by to
	dataType: int64                                 Don't summarize
	summarizeBy: sum

column CustomerKey                   -> passed      (relationship column, summarizeBy none)
	dataType: int64
	isHidden
	summarizeBy: none

column OrderID                       -> not checked Returns[OrderID]: summarizeBy isn't set in the file, so Power BI's
	dataType: int64                                 default applies (usually Sum for a number). Set it to Don't summarize
	sourceColumn: OrderID                           in Desktop and save
```

## 8. Each table's own source (R-051, first phase)

### Source kinds

The M source reader looks at each partition (and follows references to shared expressions and parameters in
`expressions.tmdl`, one level at a time, at most 5 levels, with no loops):

| Kind | Recognised by (examples) | Object recorded |
|---|---|---|
| database table | `Sql.Database`, `Snowflake.Databases`, `Databricks.Catalogs`, `Odbc.DataSource`, `PostgreSQL.Database`, `Oracle.Database`, then a navigation step `Source{[Schema="dbo",Item="Orders"]}[Data]` | `server / database / schema.table` |
| native SQL | `Value.NativeQuery(...)`, `Sql.Database(..., [Query="..."])`, `Odbc.Query(...)` | the tables sqlglot finds in the SQL |
| file | `File.Contents` inside `Csv.Document`, `Excel.Workbook`, `Parquet.Document`, `Json.Document`; `Folder.Files`, `SharePoint.Files` | the file name only (never the folder path) |
| web | `Web.Contents`, `OData.Feed` | the host only |
| another query | a step that names another table or shared expression | that query's name, then its own source |
| calculated table | `partition ... = calculated` | none |
| entered data | `Table.FromRows(Json.Document(Binary.Decompress(...)))` | none; the rows are never decoded |
| couldn't check | anything else: an unknown function, SQL built with `&` from parts, `EXEC` or `CALL` (stored procedures), SQL sqlglot can't parse, a reference chain over 5 levels | the reason |

**Native SQL.** sqlglot parses the SQL with the dialect that fits the connector (`tsql` for `Sql.Database`,
`snowflake`, `databricks`, `postgres`; generic for ODBC). The tables are every `Table` node except names defined by a
CTE. `SELECT *` gives table level only: no columns are claimed. A stored procedure (`EXEC`, `CALL`) or SQL put together
from parts is "couldn't check".

### Statuses per table (rule `model.table.source`)

- **traced**: passed, with the kind and object ("native SQL: dbo.Orders, dbo.Returns").
- **no source**: a calculated table or entered data. It passes with a note by default, because a date table or a small
  lookup can be fine (`model_checks.lineage.no_source: note | fail`).
- **couldn't check**: not checked, with the reason. That's the "flagged" R-051 asks for, and it never shows as passed.

A source with a person inside it (an identity pattern matches) is traced but shown as "file (name not shown: a person is
inside its path)". It also gets a failed line from the same personal-storage idea as R-079: data in someone's own
folder isn't a governed source (`model_checks.lineage.personal_storage: fail | note`, default fail).

### The link to a dbt mart

When the dbt manifest is available, a traced object is linked to a dbt model when the names match. The table name
(for a database or native SQL source) or the file name without its extension (`fct_independent_expenditures.parquet`)
is compared, ignoring case, with each dbt model's name and its `alias`. The link is shown as "dbt: fct_independent_expenditures".
No manifest means the link is not checked (`needs the dbt manifest: run dbt parse inside fec_semantic`), and the table's
own source result still stands. The FEC demo should trace every table to a mart. A table that traces but matches no
mart is a note in C5, not a failure, because in an organization most sources aren't dbt models.

```yaml
model_checks:
  lineage:                                 # model.table.source (R-051, first phase): each table's own query
    enabled: true
    no_source: note                        # calculated tables and entered data: note | fail
    personal_storage: fail                 # a source with a person inside its path: fail | note
    dbt_link: by_name                      # by_name | off: link a traced object to a dbt model of the same name
    max_reference_depth: 5                 # 1 to 10: how far references to other queries are followed
```

**Left out of C5 (later, R-051 second phase and R-064):** lineage across systems (from the warehouse table to its own
upstream, dbt lineage beyond the mart, the catalog's lineage), column-level lineage, matching a Power BI source to the
Service scan's data source by `source_key.py` (the key is ready for it), and DirectQuery or composite-model details
beyond the partition's source.

## 9. The rubric for Power BI items

### Where the rules live

The description rules go in `governance/rubric.yml` as three new sections, using the existing `check_rule` (`required`,
`min_length`). The patterns and switches go in `organization.yml` under `model_checks:`. **The rubric version stays 1**:
the new sections apply only to Power BI items, which nobody has signed, so nothing already signed gets stricter. New
sign-offs will record the new rubric hash, as they should. Existing entries stay valid (Q9).

```yaml
power_bi_tables:
  rules:
    description:
      required: true
      min_length: 30

power_bi_columns:                          # visible columns; hidden ones per model_checks.descriptions
  rules:
    description:
      required: true
      min_length: 20

power_bi_measures:                         # business metrics; supporting measures use supporting_min_length
  rules:
    description:
      required: true
      min_length: 60                       # the same as a dbt metric: what is counted and what is excluded
```

```yaml
model_checks:
  descriptions:                            # model.table.description, model.column.description, model.measure.description
    enabled: true
    hidden_columns_need_description: false # hidden technical columns (keys, sort columns) need none
    vague:                                 # a description that says nothing fails, however long
      phrases: [tbd, todo, "to do", "n/a", "na", "description", "placeholder", "test", "see above"]   # whole description, ignoring case and punctuation
      same_as_name: fail                   # the name again ("Order Count: order count"): fail | note
  supporting_measures:                     # R-057: how a supporting measure is recognised, by convention only in C5
    hidden: true                           # a hidden measure is supporting
    display_folders: []                    # folders whose measures are supporting (* and ? wildcards), e.g. ["Helpers*"]
    supporting_min_length: 20              # a supporting measure needs only a description this long
```

The template keeps `display_folders: []`, because each organization picks its own helper folder.

### What each check is

| Rule ID | Checks | Fails when |
|---|---|---|
| `model.table.description` | every table that isn't hidden | missing, shorter than 30, vague |
| `model.column.description` | every visible column (and hidden ones only if `hidden_columns_need_description`) | missing, shorter than 20, vague |
| `model.measure.description` | every measure: business metric (60) or supporting (20) | missing, too short, vague |
| `model.id_columns.summarize` | section 7 | |
| `model.table.source` | section 8 | |
| `model.read` | every file in the model parsed | any file not checked (the line names the file and line) |

**R-057, how much fits in C5:** only the convention ("hidden, or in a helper folder, means supporting"). AI proposing the
classification, the owner confirming it, and saving the choice with the measure (an annotation) are C6 and C7. With no
convention set, every measure counts as a business metric (the stricter one), and the line says so.

**Synonyms and AI instructions get counts in C5, with no pass or fail.** The rubric has no rule for them yet, and
C6 drafts them. A rule that says "every business metric has at least one synonym" is easy to add later, and I'd leave
it for your call (Q10).

### The fixture's expected results (`fixtures/powerbi_model/contoso/expected_checks.json`)

The made-up model, `Contoso Sales.SemanticModel`:

| Item | Rule | Expected |
|---|---|---|
| table Sales (described) | table.description | passed |
| table Customers (no description) | table.description | failed: missing |
| table Targets (described) | table.description | passed |
| table Date (calculated, "Dates") | table.description | failed: shorter than 30 |
| table Regions (entered data, hidden) | table.description | nothing to check (hidden) |
| table Legacy Orders (stored procedure) | table.description | passed |
| table Partner Feed (unknown connector) | table.description | failed: vague ("TBD") |
| Customers[CustomerName] (described) | column.description | passed |
| Customers[Segment] (no description) | column.description | failed: missing |
| Customers[CustomerKey] (hidden key) | column.description | nothing to check (hidden) |
| Sales[Amount] ("Amount") | column.description | failed: same as the name |
| measure Net Revenue (described, folder Revenue) | measure.description | passed (business metric) |
| measure Order Count (no description) | measure.description | failed: missing |
| measure _Rows (hidden, folder Helpers, "Row count used by other measures.") | measure.description | passed (supporting, 20) |
| measure Margin % (no description, folder Revenue) | measure.description | failed: missing |
| Sales[CustomerID] (int64, sum) | id_columns.summarize | failed |
| Customers[CustomerKey] (int64, none, relationship) | id_columns.summarize | passed |
| Returns[OrderID] (int64, not set) | id_columns.summarize | not checked |
| Customers[CustomerCode] (string) | id_columns.summarize | nothing to check (text) |
| table Sales (native SQL: dbo.Orders, dbo.Returns) | table.source | passed, traced |
| table Customers (Sql.Database navigation: dbo.Customer) | table.source | passed, traced |
| table Targets (file, a person in the path) | table.source | failed: personal storage, name not shown |
| table Date (calculated) | table.source | passed with a note: no source |
| table Regions (entered data) | table.source | passed with a note: no source |
| table Legacy Orders (`EXEC dbo.usp_LegacyOrders`) | table.source | not checked: stored procedure |
| table Partner Feed (`Contoso.Feed(...)`) | table.source | not checked: unknown function Contoso.Feed |
| every file | model.read | passed (14 files) |

The final table and counts are settled when the fixture is written, and the README explains each row. The pipeline
compares the run with this file (`--expect-fixture`). A different result fails the step, like `expected_rules.json`.

## 10. Not checked, never a quiet pass

| Situation | Result and exact reason |
|---|---|
| `adapters.model_source: none` | every model check not checked: "adapters.model_source is none: no Power BI model files are read" |
| `folders: []` | not checked: "model_source.folders is empty: add a *.SemanticModel folder" |
| A folder is missing | that model not checked: "folder not found: <folder as configured>" |
| A folder has `model.bim` and no `definition/` | not checked: "this model is saved as model.bim (TMSL), which C5 doesn't read: in Desktop, turn on the TMDL format and save again" |
| No `definition.pbism` | not checked: "not a PBIP semantic model folder: definition.pbism is missing" |
| A file won't parse | that file's items not checked: "definition/tables/Sales.tmdl line 42: <what was expected>" |
| A file over `max_file_kb` | not checked: "too big to be a model file (3,100 KB > 2,048 KB)" |
| A link or junction inside the folder | not checked: "a link isn't followed" |
| `summarizeBy` not set on an ID column | not checked (section 7) |
| A source that can't be read | not checked (section 8) |
| No dbt manifest (for the mart link) | the link not checked: "needs the dbt manifest: run dbt parse inside fec_semantic" |
| No `Copilot/` folder | AI instructions "not set": not checked |
| A check switched off | not checked: "model_checks.<name>.enabled is false" |

Every rule runs through `rules.run` with a new access, `Access.MODEL_FILES` ("Power BI model files"), worked out per
model by `model_access()` like `service_access()`. Tests prove each row shows not checked, and that `combine` of a
model's lines never shows passed when any line is not checked. A pipeline that hits any of these on the fixture fails,
because the fixture's expected file says what must happen.

**Results store.** The results go to the Status screen and to a git-ignored store, never to the ledger or AI. I
recommend `scans/model/<run_id>.json` (Q5): `scans/` is already git-ignored and already closed to me. Each file holds
item names, rule IDs, statuses, reasons and counts, with no restricted value. Runs are pruned to `model_source.keep_runs`
and written with `quiet_write`, so a second run with nothing changed leaves the store alone. A safety check proves the
ledger's write path is never called by the model checks (as for the Service rules).

## 11. Example output (made up)

```
scan_model.py --checks
Model: Contoso Sales.SemanticModel (TMDL; read 2026-12-15 10:04)
[FAIL] model.measure.description  Sales['Order Count']: no description (business metric: at least 60 characters)
[FAIL] model.id_columns.summarize Sales[CustomerID]: an ID column set to Sum: set Summarize by to Don't summarize
[NOT CHECKED] model.id_columns.summarize Returns[OrderID]: summarizeBy isn't set in the file, so Power BI's default
              applies (usually Sum for a number). Set it to Don't summarize in Desktop and save
[NOT CHECKED] model.table.source  'Partner Feed': couldn't check its source: unknown function Contoso.Feed
[NOT CHECKED] model.table.source  'Legacy Orders': couldn't check its source: a stored procedure (EXEC) can't be traced
[FAIL] model.table.source  Targets: file (name not shown: a person is inside its path): personal storage isn't a
              governed source
[PASS] model.table.source  Sales: native SQL: dbo.Orders, dbo.Returns
[PASS] model.table.source  Date: no source (calculated table), a note
Values with a person inside text: 3, classified restricted (expression DataFolder, partition Targets, role Region Managers)
Model checks: 14 passed, 11 failed, 4 not checked, 3 nothing to check. Not checked never counts as passing.
Results saved (scans/model/, git-ignored; never sent to AI or written to the ledger)
```

## 12. How this sets up C6 (drafting) and C7 (write-back)

The reader keeps, per item (table, column, measure, plus the model's AI instructions and each culture's synonyms):

- **A stable item key:** `pbi:<model key>:<kind>:<table>[:<item>]`, for example
  `pbi:contoso-sales:measure:Sales:Order Count`. The model key is the folder name without `.SemanticModel`, lowercased,
  with spaces as dashes. `.platform`'s `logicalId` is kept too, so two models with the same name can't mix.
- **Its `lineageTag`** (a GUID per object in TMDL, which survives renames). C6 and C7 use it to tell "renamed" from
  "removed and added".
- **Where it is:** the file (relative to the model folder), the object's first and last line, and the line range of its
  `///` description (or the line where one would go). C7 writes there after checking that the item's fingerprint still
  matches, and re-reads instead of trusting old line numbers if it doesn't.
- **A fingerprint per item:** SHA-256 of its normalised definition (kind, name, data type, expression, format string,
  display folder, hidden, `summarizeBy`, description, synonyms), with the same helper `items.py` uses for dbt items.
  That's the drift rule's "an edit voids only that item" for Power BI items, when they can be signed.
- **The classification of every text value** (section 6), so C6 hands the gateway only what may go.

C5 doesn't sign Power BI items, add them to `items.py`'s governed items, or write anything. C6 adds the content kinds
(and moves the policy pin then). C7 adds the dry-run diff, the backup and the write.

## 13. The real FEC model: what you build

**How Desktop reads the dbt output: Parquet (recommended).** `scripts/export_marts.py` (commit 1) copies the three marts
from `data/fec.duckdb` into `data/powerbi/*.parquet` with DuckDB's own `COPY ... TO ... (FORMAT parquet)`. That needs no
new package, and `data/powerbi/` is git-ignored. It becomes a pipeline step right after `dbt build`, skipped in CI with
the other data steps. It needs less setup than ODBC:

- Desktop reads Parquet with its built-in connector.
- DuckDB through ODBC means installing a driver (as administrator), setting up a DSN, and keeping DuckDB's file locked
  while Desktop is open, which breaks `dbt build` (DuckDB allows one writer).

**Where it lives (recommended):** `powerbi/FEC.pbip`, with `powerbi/FEC.SemanticModel/` and `powerbi/FEC.Report/`,
committed because FEC data is public. `.pbi/` folders are never committed (Desktop's own `.gitignore`, the root
`.gitignore`, the pre-commit guard and the safety check).

**Steps** (you do each of these yourself; I don't open Desktop or accept anything):

1. Install Power BI Desktop (free) if it isn't installed, and accept its terms yourself.
2. In Desktop: File > Options and settings > Options > Preview features. Turn on "Power BI Project (.pbip) save option"
   and "Store semantic model using TMDL format" if your version still lists them (to confirm: newer versions may have
   them on by default). Restart Desktop.
3. In PowerShell from the project folder: `.\.venv\Scripts\python.exe scripts\export_marts.py`. It prints three
   file names and row counts, from DuckDB.
4. New blank report. Home > Transform data > Manage parameters > New parameter: name `DataFolder`, type Text, current
   value `C:\Development\Countersign\data\powerbi` (no user name in it; section 6 explains why).
5. Home > New source > Blank query, three times. In each, Advanced Editor:
   `let Source = Parquet.Document(File.Contents(DataFolder & "\fct_independent_expenditures.parquet")) in Source`
   (then `dim_candidates.parquet`, `dim_committees.parquet`). Name the queries `Independent Expenditures`,
   `Candidates`, `Committees`. The link to the dbt mart comes from the file name, so friendly names are fine. Close &
   Apply.
6. Model view: relationships `Independent Expenditures[spender_id]` to `Committees[committee_id]` and
   `Independent Expenditures[candidate_id]` to `Candidates[candidate_id]`, many to one, single direction. Hide
   `ie_id`, `spender_id` and `candidate_id` on the fact table.
7. Measures on `Independent Expenditures`, mirroring the dbt metrics (the numbers still come from queries):
   `Total Independent Expenditures = SUM('Independent Expenditures'[amount])`, `Independent Expenditures Opposing`
   (filtered on `support_oppose`), `Candidates Targeted = DISTINCTCOUNT('Independent Expenditures'[candidate_id])`.
   Put them in a display folder `Spending`. Describe two of them (Properties > Description) and leave one blank on
   purpose, so the checks have something to find. Add a hidden helper measure in a folder `Helpers`.
8. Leave `election_year` (Candidates) and `election_cycle` on their default summarization, so you can see what Desktop
   writes (Q4).
9. Synonyms: Modeling view > select `amount` > Properties > Synonyms: add `spend`, `spending`. If your Desktop offers
   "Prep data for AI" (it needs Copilot, which may not be on free Desktop), add a short AI instruction. If you can,
   look at whether a `Copilot\` folder appears next to `definition\` after saving, and tell me the file names (not
   their contents).
10. File > Save as > Power BI project (.pbip): `C:\Development\Countersign\powerbi\FEC.pbip`. Close Desktop.
11. In PowerShell: `git status --short powerbi`. Expect `FEC.pbip`, `FEC.SemanticModel/` and `FEC.Report/`, and no
    `.pbi`. Then tell me, and I'll take it from there (commit 3). I'll read only the allow-listed files.

**Commit 3** then sets `model_source.folders` to both the fixture and `powerbi/FEC.SemanticModel`, and runs `--read`
and `--checks`. It records the counts in `connectors.md` ("Real FEC model run"), pins the FEC model's fingerprint, and
adds a safety check that no value in the committed FEC model is restricted by a pattern. The FEC model's findings
(the blank description, a year column set to Sum if Q4 says so) are shown, not failures of the pipeline. The pipeline
fails only on a different result for the fixture, a broken read, or a restricted value in the FEC model.

## 14. Docs and statuses (before and after)

| Where | Before | After |
|---|---|---|
| `docs/plans/connectors.md`, C5 row | "The Power BI checker on a FEC PBIP model: tables, columns, ..." | "Built (`docs/plans/model_pbip.md`): reads PBIP/TMDL folders from disk (no network), the file allow-list and the cache guard; description rules, ID columns set to Sum, each table's own source linked to a dbt mart; results on the Status screen and in `scans/model/`, never the ledger or AI. FEC model run: see below" |
| `connectors.md`, new section | none | "Real FEC model run (date)": counts only, as for the Service runs |
| `CLAUDE.md`, ground rules | none | One line: "**Power BI model files are read only, from an allow-list.** `scan_model.py` opens only `definition.pbism`, `.platform`, `definition/**/*.tmdl` and the `Copilot/` files named in `model_files.py`; never `.pbi/` (the data cache and per-user settings), never a data file, never a link out. A pre-commit hook refuses a staged `cache.abf`." |
| `CLAUDE.md`, key files | none | Rows for `scan_model.py`, `countersign_core/tmdl.py`, `m_source.py`, `model_files.py`, `model_rules.py`, `scripts/export_marts.py`, `fixtures/powerbi_model/contoso/`, `docs/model_checks.md`, `docs/setup/powerbi-desktop-fec.md` |
| `CLAUDE.md`, current work | "C4 is done; next is C5." | C5's state per commit, in the same style as C4 |
| `CLAUDE.md`, environment | pinned toolkit list | adds `sqlglot 30.34.0` (if Q1 is yes) |
| `governance/templates/organization.yml` | no `model_source`, no `model_checks` | `adapters.model_source: none`, `model_source.folders: []`, `model_checks` with the generic defaults and `display_folders: []` |
| `governance/organization.yml` | same | the demo's values (section 3) |
| `fixtures/powerbi_model/contoso/README.md` | none | what each table, column and measure is there to prove, and each expected row |
| `docs/model_checks.md` (new) | none | each check explained for a Power BI modeler, like `docs/service_rules.md` |
| `docs/setup/powerbi-desktop-fec.md` (new) | none | section 13's steps |
| `docs/ci.md` | none | the model checks run on the fixture in CI; no data step |
| Status screen | sections up to "AI safety" | a new "Power BI model files" section: per model, the counts, the rule lines (passed, failed, not checked, nothing to check), the not-checked reasons, the restricted-values count |
| `.gitignore` | no Power BI lines | `**/.pbi/`, `*.abf`, `data/powerbi/` (`scans/` already covers `scans/model/`) |
| `requirements.txt` | no sqlglot | `sqlglot==30.34.0` with a comment (Q1) |
| `run_pipeline.ps1` | no model step | "Export the marts to Parquet (for Power BI Desktop)" after dbt; "Power BI model files (read only, no network)" after the Service rules: `scan_model.py --checks --if-configured --expect-fixture` |

**Requirement statuses** (you update the requirements docs; I don't edit them): after commit 2, R-047 "partly built
(C5: read built; write-back is R-048)"; R-051's note gains "first phase from model files built (C5): each table's own
query, linked to dbt marts by name"; R-074 "partly built (C5: ID columns set to Sum only)". R-057 gets a note: "the
convention part checked in C5; AI proposal and saved choice not built". R-037's note gains "model files: identity
patterns over every kept value (C5)".

## 15. Tests (all offline)

New files: `tests/test_tmdl.py`, `tests/test_model_files.py`, `tests/test_m_source.py`, `tests/test_model_rules.py`,
`tests/test_scan_model.py`, `tests/test_export_marts.py` (on a tiny temporary DuckDB file, not the real one).

- **The reader on the fixture:** counts, every object type, descriptions from `///`, multi-line expressions, quoted
  names (`'Order Count'`), `isHidden` written alone, unknown properties kept, `lineageTag`s, synonyms from the culture
  JSON, roles counted, the `Copilot/` files.
- **The allow-list and every refusal:** `.pbi/cache.abf`, `localSettings.json`, `..`, an absolute path, a link or
  junction, a file over the size limit, a non-UTF-8 file, `diagramLayout.json`, a `.Report` folder, `model.bim`
  (existence only).
- **Restricted values:** each planted value is restricted and appears in no output, results file or Status data; an
  organization pattern restricts too; a clean value isn't restricted.
- **Each source kind:** database table, native SQL (joins, CTEs, `SELECT *`, `WITH` names not counted as tables),
  `EXEC`, SQL built with `&`, a file through a parameter, web host only, another query (and a loop, and the depth
  limit), calculated, entered data (never decoded), an unknown function.
- **The ID check:** name patterns, a relationship column, every `summarizeBy` value, not set, text ID columns, the
  switch off, the organization's own patterns.
- **Every not-checked path in section 10**, and that none shows passed, alone or combined.
- **Twice in a row:** the same results and the same fingerprints. The second run leaves the results store and git clean.
- **Settings:** the new keys are required, a reserved adapter is refused, the template is valid and starts empty where
  it should (through `settings_edit.py`, never the real file).

## 16. Commands I'll run before each commit, and what I expect

```powershell
$env:PYTHONUTF8 = "1"
$env:COUNTERSIGN_OFFLINE = "1"
.\.venv\Scripts\python.exe scripts\scan_model.py --read
.\.venv\Scripts\python.exe scripts\scan_model.py --checks --expect-fixture
.\.venv\Scripts\python.exe -m unittest discover -s tests -t .
.\.venv\Scripts\python.exe scripts\check_ai_safety.py
powershell -ExecutionPolicy Bypass -File .\run_pipeline.ps1 -SkipLoad
git status --short
```

Expected afterwards: the numbers in section 1's table, the rubric at 8/8, the policy fingerprint `86981843dfb0b0b4`, and
a clean git status apart from the staged named files, `governance/organization.yml` if your local copy differs, and
your note in `docs/plans/service_scan.md`. I'll show you `git status` before each commit. **No Claude Desktop restart is
needed:** C5 doesn't change `scripts/mcp_server.py`.

## 17. Risks

- **TMDL details I can't confirm offline.** Whether Desktop writes `summarizeBy` for every column or leaves defaults
  out, exactly how `linguisticMetadata` is laid out in a culture file, and how a parameter and entered data are written.
  The fixture follows what I know; commit 3 corrects it to what your real model shows (like C2 did for the scan), and
  any parser gap shows as "not checked" with a file and line, never as passed.
- **The Copilot paths come from one community write-up.** If they're wrong, AI instructions show "not set" (not
  checked), which is safe but wrong. Your step 9 settles it.
- **A hand-written parser can drift from Microsoft's format.** A file it can't place stops that file (not checked), and
  `definition.pbism`'s version is recorded, so a format change is visible.
- **A Desktop update could start saving something new under `definition/`** (for example a data-bearing file). Only
  `.tmdl` there is read, and anything else under `definition/` is counted as "left alone" in the read output so you'd
  see it.
- **FEC IDs are text**, so the real run's ID check would have nothing to check unless Q4 adds year columns.
- **sqlglot moves with metricflow.** Pinning it could clash with a later metricflow upgrade; the pin would then move with
  it, tested.
- **A real `cache.abf` holds data on your machine.** The reader never opens it and git never holds it, but it does sit
  in `powerbi/FEC.SemanticModel/.pbi/`. It's public FEC data, so that's fine for the demo. In an organization the clone's
  `.pbi/` stays on the analyst's machine as it does today.

## 18. Questions for me (each with my recommendation)

1. **Parser or library?** Recommend a hand-written TMDL parser (no dependency), and **sqlglot for native SQL, pinned as
   `sqlglot==30.34.0`** in `requirements.txt`. It's already installed through metricflow, so nothing new is downloaded
   on your machine or in CI. This is a new direct dependency, so it needs your yes. The alternative is to call native SQL
   "couldn't check" in C5 and add sqlglot later.
2. **Where the FEC PBIP lives, and is it committed?** Recommend `powerbi/FEC.pbip` with `FEC.SemanticModel/` and
   `FEC.Report/`, committed (public data), `.pbi/` never committed.
3. **How Desktop reads the dbt output?** Recommend Parquet in the git-ignored `data/powerbi/`, exported by
   `scripts/export_marts.py` with DuckDB (no new package, no driver, no file lock).
4. **The ID column pattern?** Recommend the two generic name patterns plus relationship columns, `summarize_allowed:
   [none]`, and `summarizeBy` missing as not checked. For the demo only, also add a pattern
   `'(?i)^(.*_)?(year|cycle)$'` in the demo's `organization.yml`, so the real run has numeric columns to check (FEC IDs
   are text). That's a stretch of "ID column"; the other choice is to leave the FEC run with nothing to check there.
   Also: should a missing `summarizeBy` on a numeric ID column be failed instead of not checked? Recommend not checked,
   as your prompt says.
5. **The results store?** Recommend `scans/model/` (already git-ignored and closed to me), pruned to `keep_runs`. The
   other choice is a separate `results/model/` that I could read when debugging. For an organization's model that's
   tenant metadata, so I'd keep it under `scans/`.
6. **Support `model.bim`?** Recommend no: detect it and show not checked with how to switch Desktop to TMDL. Reading
   TMSL (JSON) is easy to add later behind the same reader interface.
7. **Hidden columns need descriptions?** Recommend no by default (`hidden_columns_need_description: false`),
   configurable. The same for hidden tables.
8. **The Copilot paths.** Plan as in your prompt. Please confirm on your FEC model at step 9 (file names only). If
   free Desktop can't make them, the fixture keeps them, and the real run shows "not set".
9. **The rubric sections.** Recommend the three `power_bi_*` sections in `rubric.yml` with the version left at 1 (no
   signed item gets stricter). New sign-offs will carry a new rubric hash; existing ledger entries are unchanged and
   stay valid, and no ledger format changes. If you'd rather keep `rubric.yml` untouched until Power BI items can be
   signed (C7), the same rules can sit in `model_checks` instead.
10. **Synonyms and AI instructions as rules?** Recommend counts only in C5, with no rule. A "business metric needs a
    synonym" rule comes with C6, when AI can draft them.
11. **A new hook.** Recommend `.githooks/pre-commit` for the cache guard (the hooks path is already set by `setup.ps1`,
    so no new step for you). Any objection to a second hook?
12. **New permissions or network addresses?** None. C5 adds no host, no call and no scope. `export_marts.py` reads the
    local DuckDB file only. The Fabric definition call stays reserved and not allowed (section 3).
13. **The prompt's dates.** Your prompt says the Microsoft pages were checked on 2026-12-14; today is 2026-12-13. I've
    written the facts as you gave them. Tell me if the date in the records should be different.
