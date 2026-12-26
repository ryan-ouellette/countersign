# Reading a warehouse's own lineage

A Power BI table often stops at a warehouse table that no dbt model or load record names. The warehouse itself may know more: what each of
its views reads, what wrote or loaded a table (Snowflake), and which procedures could change one (SQL Server). A warehouse reader asks
for that, and lineage follows it
([lineage](lineage.md), R-051).

**What works today:** SQL Server and Snowflake, on recorded, made-up answers, and on
[files that a warehouse's own admin exported](#answers-exported-by-an-admin). **Nothing connects to a real warehouse.** A live read is a later
step that needs the owner's approval, and only the owner will run it.

## What a reader may ask for

Names, kinds, flags, times and counts. **Never** a query's text, the code of a view or procedure, an error message, a person's name or a row
of a table. Every statement is fixed text in `scripts/countersign_core/warehouse_sql.py` that lists its columns by name, and a safety check
parses each one. To see them all, with the limits:

```powershell
python scripts/scan_warehouse.py --dry-run
```

It connects to nothing.

## What SQL Server knows

| Question | Answer |
|---|---|
| What does this view read? | Yes, recorded. Lineage follows it |
| What does this function or synonym read? | Yes, the same way |
| Which procedures have code that changes this table? | Yes, as code. Not whether, when or how often one ran |
| What filled this table? | **No.** A bulk load, a loading tool or a typed insert leaves nothing behind |

So a table that no dbt model, load record or view builds is a **broken chain**, and there will be many on SQL Server. Two things make that
list useful:

- **A possible builder.** "The procedure dbo.usp_LoadCustomer has code that changes it. Nothing shows that it ran (read 340 of 340 procedures)."
  It is a note for a person to follow up. It is never a trace and never a line on the map. The count shows at a glance whether every
  procedure was read. "Read 338 of 340" means there may be others.
- **A declared source.** Once somebody confirms what fills the table, declare it under `lineage.declared_sources` with an owning team.

A view needs no declaration: its sources are followed. A declared source stands in for a view's sources only when the warehouse answered
in full and still couldn't say what the view reads.

## What Snowflake knows

| Question | Answer |
|---|---|
| What does this view or dynamic table read? | Yes, recorded |
| What wrote this table, and from what? | Yes, for up to 365 days, in the **Enterprise edition or higher** |
| Which stage was it loaded from? | Yes, for up to 365 days, in any edition |
| Is this database shared by another account? | Yes. What fills it there can't be seen |

| What Snowflake says about a table | What it becomes |
|---|---|
| written from other tables, or a view | its sources are followed |
| loaded from a named stage or an outside address | **traced**: a recorded load. A declared source that names the stage shows behind it, with its owner |
| loaded from a user's own stage, or from a user's own database | **broken chain**: a personal location. The person is never named |
| loaded from the table's own stage | couldn't check, unless the stage is declared |
| in a database shared from another account | a **declared source** when settings declare it, otherwise couldn't check. Never traced |
| written, and nothing says from where | **broken chain**: "it was written 14 times, and nothing says from where" |
| made within the history, and nothing wrote or loaded it | **broken chain** |
| made or last changed before the history, or changed in the last 2 days | couldn't check: the history can't answer yet |

- **The history has two ends.** Each answer says which days it covers. It stops 3 hours before the read, because Snowflake's own
  history lags, and a load can take up to 2 days to appear.
- **A short history never breaks a table.** Snowflake also moves a table's "last changed" time for its own upkeep. So a table made before the
  history is broken only when a write is on record and nothing says from where.
- **A write with no source beside a good one changes no status,** because a delete or an update by hand looks the same. A line under the
  table says how many there were.
- **On the Standard edition** there is no history of writes. Views, loads and shares still trace, and the rest is couldn't check.
- **A stage at an address** (`s3://...`) shows its scheme and host only. Its folder is kept as a hash, so two folders can be told apart.

## dbt and the warehouse together

dbt says what should build a table. The warehouse says what did. **The warehouse can add a branch to a dbt table, and never takes one away.**

| Case | What shows |
|---|---|
| both name the same sources | one chain |
| something else filled the table too | a branch is added, with a line such as "also filled outside dbt, from OPS.FIXES (3 times, the last on 2026-04-01)" |
| dbt names a source that wasn't seen in the history | dbt's branch stays, with a line that says so |
| the warehouse doesn't list the table | dbt's branch stays: "the manifest may be from another environment, or it hasn't been built" |

One repair by hand inside the history adds a branch too. That is true, but it may surprise an owner: the line gives the number of writes and the
last date.

## Tables built outside dbt

Which warehouse tables are built by something you can see, and which ones can nobody explain? Every table and view a warehouse lists is counted
once, by the first line that fits:

| Line | Meaning |
|---|---|
| From a share | its database comes from another account. This comes first, because nothing in it can be your own work |
| Built by dbt | a dbt model, seed or snapshot. A table that dbt only reads, as a source, isn't one |
| Other recorded SQL | a view, a dynamic table, or a table that Snowflake's history shows was written from something |
| Files | a load record, or a load from a stage |
| **Nothing recorded** | we looked, and nothing says what fills it. How many are declared, and how many have a possible builder, is beside it |
| Not checked | an answer it needs is missing, refused, cut off or too short. Never part of "nothing recorded" |

```text
Stores cloud (Snowflake, made up, as of 2026-12-20 09:00 UTC, history from 2026-09-21 to 2026-12-20 06:00 UTC): 11 tables and views
  Built by dbt 1. Built outside dbt: other recorded SQL 2, files 3, shares 2
  Nothing recorded 2: MART.PRICE_LIST (written, and nothing says from where), RAW.DOOR_COUNTS (nothing wrote or loaded it). Used by Power BI: at least 2
  Not checked 1
```

- **Start with "Used by Power BI".** Those tables are named first. "At least" means that a model or the Service scan couldn't be read, so there may be more.
- **For SQL Server** the block also says how many procedures were read, so a partial read is visible beside the possible builders.
- **On SQL Server, expect a long "nothing recorded".** It never records what fills a table. Load records and declared sources shorten the list.
- **With no reader,** or a read that can't be used, only the tables that dbt and the load records name are counted, and it says so.
- **Without a usable dbt manifest,** every table that dbt could have built is "not checked", since nobody can say it is outside dbt.

`scan_lineage.py` prints these blocks, the view shows them under Coverage, and the review app's Status screen has a line for each warehouse with a reader.
`scan_warehouse.py --counts` prints the same in numbers, dates and fixed words only. A warehouse is "Warehouse 2" there, by its place in settings, so you can
pass it on without naming a table, a database or a system.

## When the answer isn't there

"Couldn't check", never passed and never broken:

- the warehouse hasn't been read, or its newest answers are older than `max_age_hours`
- a part was refused, is missing, or was cut off at `max_rows`
- the object isn't listed: the account can't see it, or it isn't there
- two objects differ only in capital letters and neither is an exact match
- a view reads something without its schema, or something the warehouse couldn't find
- a view reads another database or a linked server that no warehouse in settings matches
- a table is filled by a function, a procedure or a kind of object Countersign doesn't know
- the history has lines that name no table, and nothing is recorded for this one

A table that dbt or a load record already explains doesn't need the read.

## Settings

Each warehouse in `lineage.warehouses` has `reader: none`, `sqlserver` or `snowflake`. With a reader it also needs `read`, with every key:

```yaml
      reader: sqlserver
      read:
        from: recorded                     # recorded: a folder of made-up answers. saved: the newest import
        recorded: fixtures/warehouse/contoso/sales
        address: null                      # the exact host, for a live read (not built yet)
        databases: [SalesDW]               # the main one first
        secret: null                       # the NAME of a key in .env, starting COUNTERSIGN_WH_. Never the secret
        max_rows: 100000                   # for each statement
        max_procedures: 2000
        max_age_hours: 168                 # older answers aren't used. Monthly exports: 744
```

Snowflake has the same keys, except `max_procedures`, and four of its own:

```yaml
      reader: snowflake
      read:
        # from, recorded, address, databases, secret, max_rows and max_age_hours as above
        through: views                     # views (the admin's own, which hold no query text) or account_usage
        warehouse: null                    # the small warehouse a live read would run on
        role: null
        history_days: 90                   # 1 to 365
```

- **For Snowflake, leave `database` out of `sources`** when shared databases should match too: one account is one warehouse.
- **A declared source can match** a `stage`, or a `database` with its `warehouse` (a share).
- **Load records and dbt belong to the main database** when they name none.
- **`sources` should hold the exact server,** not only a pattern. A view that reads another database is followed by that server's name.
- **Saved reads** go to the git-ignored `scans/warehouse/`. `lineage.keep_runs` says how many are kept for each warehouse.

## Commands

| Command | What it does |
|---|---|
| `scan_warehouse.py --read` | reads the recorded answers, saves the read and prints counts, never a table's name |
| `scan_warehouse.py --dry-run` | prints the exact statements, the host and the limits. Connects to nothing, and doesn't open `.env` |
| `scan_warehouse.py --setup-sql` | prints what the warehouse's admin runs once |
| `scan_warehouse.py --export-sql` | prints the SQL an admin can run by hand, with a note for them. Connects to nothing |
| `scan_warehouse.py --import --where NAME` | checks the files the admin sent, and saves them as one dated read. Run it by hand; it refuses in CI |
| `scan_warehouse.py --counts` | tables built outside dbt, in numbers, dates and fixed words only: never a name. Saves nothing |
| `scan_warehouse.py --list` | lists the saved reads |

`--where NAME` picks one warehouse. A made-up read is marked as one and is never used for a warehouse with `from: saved`.

## Answers exported by an admin

The warehouse's own admin runs the SQL and sends the results as files. Countersign then needs no login, no driver and no network address.

1. In settings, give the warehouse a `reader` and set `read.from: saved`.
2. `scan_warehouse.py --export-sql --where NAME` prints what to send the admin. It starts with a plain note: what each statement reads (names, kinds,
   times and counts), what none of them reads (rows, query text, code, error messages, people), and that every file can be opened and checked first.
3. The admin runs each statement, saves each result as CSV, and sends the files the way their company allows. That is three files for each SQL Server
   database, and five for a Snowflake account.
4. Put the files in `scans/warehouse_files/NAME/` (git-ignored). File names don't matter.
5. `scan_warehouse.py --import --where NAME` checks and saves them. Then delete the files: Countersign never does.

**For SQL Server there are two ways to save the files.** PowerShell (`Invoke-Sqlcmd` piped to `Export-Csv`) quotes every value and saves UTF-8, so
it is the safer one. Management Studio works too, once its option to include column headers is on. **(To confirm:** the whole PowerShell command
hasn't been run on a real server. Its `Export-Csv` half was tested on Windows PowerShell 5.1.)

**The SQL hasn't been run on a real warehouse yet.** Try it in your own Snowflake trial or a local SQL Server before you send it to anyone.

### What is checked

The first problem stops the import, and nothing is saved.

| Check | Refused when |
|---|---|
| The file | it isn't a `.csv` directly in the folder, it is a link, or it is larger than its rows could need |
| The header | the columns aren't exactly the ones asked for. One extra column refuses the file before any row is read |
| The question | it answers other SQL than Countersign prints now, another warehouse, or the same question as another file |
| The rows | there are more or fewer than the file itself says. This catches a tool that cuts a result off |
| Each value | a yes or no, count, time or kind isn't in its form, or a name is too long or has a line break |

- **A message never repeats what a file holds.** It gives the file's place in the list, in order of name, and what to do.
- **A missing file isn't an error.** That part is "not checked".
- **Changed settings need a new export:** a file belongs to the exact SQL, limits and databases it was printed with.
- **Procedures aren't included,** so there are no possible builders from an export: "not checked: an export doesn't include procedures".

### How it is dated and marked

- **The date is the warehouse's own clock,** written by the SQL into every row. It is never the file's date or the day of the import, so an old export
  never looks fresh. Past `max_age_hours` it isn't used.
- **The oldest file gives the date.** Files more than 24 hours apart are refused.
- **An older export never replaces newer answers.**
- **The view, the commands and the Status screen say "exported by an admin on ...",** and that Countersign didn't run the SQL and can't tell whether
  a file was edited. Made-up answers say "made up". A table can still be Traced from an export, as it can from a dbt manifest or a load record.

## For the SQL Server admin

This is for a login of Countersign's own, which a live read would need. An export doesn't.

`--setup-sql` prints this for each database:

| Step | What to run | Why |
|---|---|---|
| 1 | a login and user for Countersign only | no person's login |
| 2 | `GRANT VIEW DEFINITION TO countersign_reader;` | to see objects and what views read |
| 3 | `GRANT SELECT ON sys.sql_expression_dependencies TO countersign_reader;` | by default only `db_owner` may read this catalog view |
| 4 | nothing else: no `db_datareader`, no `SELECT` on a schema or table | so it can't read a row |

**Said plainly:** step 2 also lets the account open the code of views and procedures. Countersign never asks for it. These grants come from
Microsoft's documentation and haven't been tried on a real server yet.

## For the Snowflake admin

This too is for a login of Countersign's own. An export doesn't need it, and creates nothing.

`--setup-sql` prints the whole script:

| Step | What to run | Why |
|---|---|---|
| 1 | a database and schema, `COUNTERSIGN.LINEAGE` | a place for five views, no data |
| 2 | five `CREATE SECURE VIEW` statements | each holds only the columns Countersign asks for |
| 3 | the role `COUNTERSIGN_READER`, with `USAGE` on that place and `SELECT` on the five views | the only things it can read |
| 4 | the warehouse `COUNTERSIGN_WH`: smallest size, off after a minute | the cost stays small |
| 5 | a service user with that role | no person's login |
| 6 | by hand: an access token limited to the role, and a network policy | the token stays out of the script |

**Why views and not Snowflake's own roles:** `GOVERNANCE_VIEWER` would be fewer steps, but it also opens every query's text and every user's
name. With the views, that text is out of reach and not only unasked for. The views also hide the name in a user's own stage.
`through: account_usage` asks the system views directly, with the same columns.

This script comes from Snowflake's documentation and hasn't been tried on a real account yet.
