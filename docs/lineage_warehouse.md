# Reading a warehouse's own lineage

A Power BI table often stops at a warehouse table that no dbt model or load record names. The warehouse itself may know more: what each of
its views reads, and which procedures could change a table. A warehouse reader asks for that, and lineage follows it
([lineage](lineage.md), R-051).

**What works today:** SQL Server, on recorded, made-up answers. **Nothing connects to a real warehouse yet.** A live read is a later step
that needs the owner's approval, and only the owner will run it.

## What a reader may ask for

Names, kinds, flags and counts. **Never** a query's text, the code of a view or procedure, an error message, a person's name or a row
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

## When the answer isn't there

"Couldn't check", never passed and never broken:

- the warehouse hasn't been read, or its newest read is older than `max_age_hours`
- a part was refused, is missing, or was cut off at `max_rows`
- the object isn't listed: the account can't see it, or it isn't there
- two objects differ only in capital letters and neither is an exact match
- a view reads something without its schema, or something the warehouse couldn't find
- a view reads another database or a linked server that no warehouse in settings matches

A table that dbt or a load record already explains doesn't need the read.

## Settings

Each warehouse in `lineage.warehouses` has `reader: none` or `reader: sqlserver`. With a reader it also needs `read`, with every key:

```yaml
      reader: sqlserver
      read:
        from: recorded                     # recorded: a folder of made-up answers. saved: the newest real read
        recorded: fixtures/warehouse/contoso/sales
        address: null                      # the exact host, for a live read (not built yet)
        databases: [SalesDW]               # the main one first
        secret: null                       # the NAME of a key in .env, starting COUNTERSIGN_WH_. Never the secret
        max_rows: 100000                   # for each statement
        max_procedures: 2000
        max_age_hours: 168                 # an older saved read isn't used
```

- **Load records and dbt belong to the main database** when they name none.
- **`sources` should hold the exact server,** not only a pattern. A view that reads another database is followed by that server's name.
- **Saved reads** go to the git-ignored `scans/warehouse/`. `lineage.keep_runs` says how many are kept for each warehouse.

## Commands

| Command | What it does |
|---|---|
| `scan_warehouse.py --read` | reads the recorded answers, saves the read and prints counts, never a table's name |
| `scan_warehouse.py --dry-run` | prints the exact statements, the host and the limits. Connects to nothing, and doesn't open `.env` |
| `scan_warehouse.py --setup-sql` | prints what the warehouse's admin runs once |
| `scan_warehouse.py --list` | lists the saved reads |

`--where NAME` picks one warehouse. A made-up read is marked as one and is never used for a warehouse with `from: saved`.

## For the SQL Server admin

`--setup-sql` prints this for each database:

| Step | What to run | Why |
|---|---|---|
| 1 | a login and user for Countersign only | no person's login |
| 2 | `GRANT VIEW DEFINITION TO countersign_reader;` | to see objects and what views read |
| 3 | `GRANT SELECT ON sys.sql_expression_dependencies TO countersign_reader;` | by default only `db_owner` may read this catalog view |
| 4 | nothing else: no `db_datareader`, no `SELECT` on a schema or table | so it can't read a row |

**Said plainly:** step 2 also lets the account open the code of views and procedures. Countersign never asks for it. These grants come from
Microsoft's documentation and haven't been tried on a real server yet.
