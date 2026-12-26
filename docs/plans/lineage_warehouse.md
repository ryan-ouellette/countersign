# L2: warehouse readers, so warehouse tables trace

**Status: approved on 2026-12-25 with all 13 recommendations and three additions** (one way to count tests, how many procedures were read, and
the exported answers in section 13.6). Four commits.

**Commit 1 is built** (the interface and SQL Server on recorded answers): 2,145 tests, 206 safety checks, and the rows of section 8 for commit 1 as
planned. What differs from the plan:

- **No `keep_reads` setting.** Every settings key is required, so a new one would have changed Contoso Coffee. `lineage.keep_runs` covers saved
  warehouse reads too.
- **A view is followed even when it is declared.** A declared source stands in for a view only when the warehouse answered in full and
  couldn't say what the view reads. It never hides a view's broken branch.
- **With a reader, a declaration alone isn't enough when the warehouse couldn't be read:** the table could be a view with a broken source, so it is
  "couldn't check". Without a reader, nothing changes.
- **Possible builders** are printed by `scan_lineage.py` and saved with the graph. The view shows them as a to-do card for now, and on the gap box
  from commit 3.

**Commit 2 is built** (Snowflake on recorded answers): 2,195 tests, 210 safety checks, and the rows of section 8 for commit 2 as planned. What
differs from the plan:

- **"Broken" needs more than section 3.5 said.** `LAST_ALTERED` also moves with Snowflake's own upkeep, so it doesn't prove that data changed. A table
  with no write on record is broken only when it was *made* inside the history. One made or changed in the 2 days before the read is couldn't
  check, because a load can take that long to appear.
- **Lines of the history that name no table** also stop "broken" for a table with nothing recorded: one of them could be about it.
- **`COPY_HISTORY` calls its stage column `STAGE_LOCATION`,** and how it writes a user's own stage isn't documented. The admin's views mask both
  known forms, and the parser refuses them again. The views also drop the file name from an outside address. The SQL in section 3 is the plan's; the
  current text is in `scripts/countersign_core/warehouse_sql.py`.
- **A user's own database (`USER$...`) is a personal location too.** The plan didn't know that kind.
- **The made-up account's `sources` name no database** (section 9 did), so its shared databases match the same warehouse.
- **A source that is a function, procedure, sequence or stream** makes that branch couldn't check. On a dbt table it is only a remark, because it may
  be part of the model's own SQL.
- **With writes or loads not read, a declaration alone isn't enough,** as in commit 1.
- **A table's own stage** is couldn't check unless it is declared: nothing says who puts files there.
- **Remarks about dbt and the warehouse** (section 5.2) are printed by `scan_lineage.py --checks --where` and saved with the graph. The view gets them in
  commit 3.

**Commit 3 is built** (the view and the counts): 2,225 tests, 211 safety checks, the rows of section 8 unchanged, and section 7's counts as planned.
What differs from the plan:

- **Shares are counted first,** before dbt and views. A view inside a share is the other account's work, not "other recorded SQL".
- **Without a usable dbt manifest, every table outside a share is "not checked",** views and loaded tables too: dbt could have built any of them. A
  warehouse with no manifest *in settings* shows "Built by dbt 0 (no dbt manifest in settings)".
- **"Used by Power BI: at least 2"** when a model or the scan couldn't be read. The demo always has one such model.
- **"From a share?" is asked for Snowflake only,** so SQL Server gets four questions, as in section 12's example.
- **"What built it?" is also answered for branches that end well,** not only where one stops, and it is on the table's page too.
- **`--counts` calls a warehouse by its place in settings** ("Warehouse 2"), because its label is a name.
- **The view's panel is on Coverage with every model shown.** A file made for one model (`--where`) has no panel.

L1 stops at the warehouse's door: without a dbt manifest or a load record, a table is "couldn't check". L2 reads what the warehouse itself
records about its views, writes and loads, so that Countersign can answer: *which warehouse tables are built by something we can see, and
which ones can nobody explain?*

**Who does what.** Only the owner runs `--live` and anything against a real system. Claude builds and tests on recorded, made-up answers.

**"(to confirm)"** marks something about Snowflake or SQL Server that this repo can't prove. I read the public documentation on 2026-12-25,
sending nothing from the repo (section 14). I connected to nothing and ran no pipeline.

## 0. What I found

| # | Found | What I propose |
|---|---|---|
| 1 | **The warehouse interface exists only on paper.** L1's plan names `relation`, `reads` and `loaded_from`, but the code has only the setting `reader: none` and one method that looks in dbt and load records | commit 1 builds the interface (section 2) |
| 2 | **Snowflake's `GOVERNANCE_VIEWER` role also opens query text.** It is needed for `ACCESS_HISTORY`, and it covers `QUERY_HISTORY` with its `QUERY_TEXT` column too. Our SQL would never ask, but the account could | don't grant that role to Countersign. The admin makes a few views that hold only our columns, and Countersign may read only those (section 3.4, question 2) |
| 3 | **SQL Server needs one more grant than `VIEW DEFINITION`:** `SELECT` on the catalog view `sys.sql_expression_dependencies`, which only `db_owner` has by default | in the setup table. It opens no table's rows |
| 4 | **`VIEW DEFINITION` lets the account read procedure bodies**, and I found no narrower permission documented to do the job | say so to the admin. Our fixed SQL never asks for one (section 4.3) |
| 5 | **SQL Server can say more than "references".** `sys.dm_sql_referenced_entities` has `is_updated`: this procedure's code *changes* this table | a better "possible builder" note. Still never Traced: code that could run isn't proof that it ran |
| 6 | **Warehouse history is full of tables that read themselves** (incremental loads). L1 treats any loop as "couldn't check", so most incremental tables would fail to trace | drop a table's reads of itself. Real loops between tables stay "couldn't check" |
| 7 | **Snowflake can be up to 2 days late on loads**, not 3 hours, for a table with few changes (fewer than 32 statements and fewer than 100 rows) | a table made in the 2 days before a read is never called broken for want of a load |
| 8 | **A user's stage carries that person's name** in both history views | the SQL replaces it with "a user's own stage"; the table counts as a personal location |
| 9 | **L1 ignores the database name.** Snowflake projects often build the same schema and table in several databases, which today gives "2 dbt items build a table of that name" | with a reader on, the database breaks the tie (section 5.1) |
| 10 | **DuckDB doesn't record what a view reads**, unless a setting that is off by default was on when the view was made. The only other place is the view's SQL text | no DuckDB reader (section 6) |
| 11 | **`Old Stock` reads Oracle**, so no L2 reader can help it | it stays "couldn't check", a fair example of what is left |

**Reused as they are:** the graph, the six statuses, the walk, the owner order, the to-do cards, `source_key.py`, the identity patterns, the
view's drawing code, and the safety-check group `lineage`. **Extended:** `lineage_readers.py`, `lineage.warehouses`, `lineage_rules.py`,
`lineage_view.py`. **Left alone:** `lineage.py`, which feeds signed fingerprints.

## 1. Expected numbers

| | Now | Commit 1 | Commit 2 | Commit 3 | Commit 4 (only if chosen) |
|---|---|---|---|---|---|
| Unit tests (as the runner counts them) | 2,079 | 2,145 | 2,195 | 2,225 | about 2,265 |
| Safety checks | 201 | 206 | 210 | 211 | 214 |
| Lineage rows, model files (passed / failed / not checked) | 12 / 6 / 3 | **14 / 4 / 3** | **17 / 7 / 5** | same | same |
| Lineage rows, scanned models | 3 / 1 / 5 | **5 / 3 / 1** | same | same | same |
| Policy fingerprint | `6b3e75fe035a4aeb` | same | same | same | same |
| FEC model fingerprint | `8c5f32754403e950` | same | same | same | same |
| Contoso model fingerprint | `cb80b6d644d0f45d` | same | same | same | same |
| Ledger entries | 114 | same | same | same | same |
| Service rules, model checks, catalog checks | pinned | same | same | same | same |
| `docs/lineage/fec_lineage.svg` | committed | same bytes | same bytes | same bytes | same bytes |

**Tests are counted as the runner prints them ("Ran 2079 tests"),** here and in every commit report. The plan first said 2,040: that was the number of
test methods written in the files, and tests that a second class inherits run again. Later test counts are estimates. The rows are worked out by hand in section 8. Commit 2 adds 8
rows because it adds a made-up Snowflake model.

## 2. The reader interface (commit 1)

### 2.1 Reading and tracing are two steps

```text
scan_warehouse.py --read        asks the warehouse, saves a read in scans/warehouse/ (git-ignored)
scan_lineage.py --build         opens the newest saved read. Still no network, as in L1
```

This is how the Service scan and the catalog read already work, so L1's check "the lineage code has no network import" stays true.

| Module | What it does |
|---|---|
| `scripts/scan_warehouse.py` | the command (section 10) |
| `countersign_core/warehouse.py` | the interface, and the answers in one common form |
| `countersign_core/warehouse_sql.py` | every SQL statement Countersign may send, as fixed text with its exact columns |
| `countersign_core/warehouse_sqlserver.py`, `warehouse_snowflake.py` | pure functions: recorded answers in, the common form out |
| `countersign_core/warehouse_store.py` | save, lock, prune and pick a read, like `catalog_store.py` |

### 2.2 What a reader answers

| Question | Answer |
|---|---|
| `relation(name)` | what it is (table, view, dynamic table, from a share), "not listed", or "not known" with why |
| `reads(relation)` | the objects it is built from, each with its evidence |
| `loaded_from(relation)` | the stages it was loaded from, with the time of the last load |
| `possible_builders(relation)` | procedures whose code changes it. **New since L1.** A note, never an edge |

- **Every answer can be "not known".** A part that is missing, refused or cut off by the row limit makes every table that depends on it
  "couldn't check". A partial answer never traces a table, and never breaks one either.
- **"Not listed" isn't "doesn't exist".** SQL Server hides what an account has no permission on. So a table the reader doesn't list is
  "couldn't check: the account can't see it, or it isn't there".

### 2.3 Evidence labels

| Hop | Evidence |
|---|---|
| a view reads a table (both platforms) | recorded |
| a Snowflake query wrote a table from other tables | recorded |
| a Snowflake load from a stage | recorded |
| a stage or a share belongs to a declared source | declared |
| a SQL Server procedure could fill a table | **possible**: a note beside the status, outside the graph, so the walk can't follow it |

## 3. The Snowflake reader (commit 2)

### 3.1 Which view proves which hop

| Hop | View | Delay | Kept for | Edition |
|---|---|---|---|---|
| what exists, and what kind | `TABLES` | 90 min | dropped objects too; we leave them out | any |
| which databases are shares | `DATABASES`, `TYPE = 'IMPORTED DATABASE'` | 3 h | the same | any |
| view, dynamic table → what it reads | `OBJECT_DEPENDENCIES` | 3 h | not stated | any |
| table → what wrote it, from what | `ACCESS_HISTORY` | 3 h | 365 days | **Enterprise or higher** |
| table → the stage it was loaded from | `COPY_HISTORY` | 2 h, up to 2 days for small tables | 365 days | any |

- **`COPY_HISTORY`, not `LOAD_HISTORY`.** `LOAD_HISTORY` leaves out Snowpipe and has no stage column.
- **Procedures and tasks:** each statement inside a procedure gets its own history record, so its reads and writes are seen. How tasks appear isn't
  documented (to confirm).
- **Dynamic tables** come from `OBJECT_DEPENDENCIES`, because `ACCESS_HISTORY` covers their refreshes only partly.
- **Streams, functions that call other objects, replication and rows typed with `INSERT ... VALUES`** are partly covered or undocumented (to
  confirm). A kind of object the parser doesn't know makes that branch "couldn't check".

### 3.2 The exact SQL

Every statement has named columns, a filter and a row limit. `:max_rows` is the limit plus one, so a cut-off answer is noticed. The names in
`COUNTERSIGN.LINEAGE` are the admin's views (section 3.4).

```sql
-- objects
SELECT table_catalog, table_schema, table_name, table_type, is_dynamic, created, last_altered
FROM COUNTERSIGN.LINEAGE.OBJECTS
WHERE table_catalog IN (:databases) AND deleted IS NULL
ORDER BY table_catalog, table_schema, table_name LIMIT :max_rows;

-- databases
SELECT database_name, type
FROM COUNTERSIGN.LINEAGE.DATABASE_KINDS
WHERE deleted IS NULL ORDER BY database_name LIMIT :max_rows;

-- dependencies
SELECT referencing_database, referencing_schema, referencing_object_name, referencing_object_domain,
       referenced_database, referenced_schema, referenced_object_name, referenced_object_domain
FROM COUNTERSIGN.LINEAGE.DEPENDENCIES
WHERE referencing_database IN (:databases)
ORDER BY 1, 2, 3, 5, 6, 7 LIMIT :max_rows;

-- writes: one line per pair of tables, never one per query
SELECT target_name, target_domain, source_name, source_domain, COUNT(*) AS writes, MAX(written_at) AS last_written
FROM COUNTERSIGN.LINEAGE.WRITES
WHERE written_at >= DATEADD(day, -:history_days, CURRENT_TIMESTAMP())
GROUP BY 1, 2, 3, 4 ORDER BY 1, 3 LIMIT :max_rows;

-- loads
SELECT table_catalog_name, table_schema_name, table_name, stage, COUNT(*) AS files, MAX(last_load_time) AS last_loaded
FROM COUNTERSIGN.LINEAGE.LOADS
WHERE last_load_time >= DATEADD(day, -:history_days, CURRENT_TIMESTAMP()) AND table_catalog_name IN (:databases)
GROUP BY 1, 2, 3, 4 ORDER BY 1, 2, 3, 4 LIMIT :max_rows;
```

### 3.3 What is never asked for

| View | Left out, though it is there |
|---|---|
| `QUERY_HISTORY` | the whole view: it holds `QUERY_TEXT` |
| `VIEWS` | the whole view: as far as I know it holds each view's SQL (to confirm) |
| `ACCESS_HISTORY` | `user_name`, `invoker_identity`, `additional_properties`, `agents_info`, `query_id`, column names and policies |
| `COPY_HISTORY` | `FILE_NAME` (it can hold a person or a customer) and every `FIRST_ERROR_...` column (an error can quote a value) |
| `TABLES`, `DATABASES` | owner, `LAST_DDL_BY` (a user), `COMMENT`, `CLUSTERING_KEY`, row counts and sizes |

- **The file name isn't needed.** The stage says where the data came from, and that is what an organization declares.
- **A stage at a web address** (`s3://...`) shows its scheme and host only. Its key uses a hash of the path, as L1 does for web sources, unless
  an identity pattern matches: then it is a personal location, never hashed.

### 3.4 The setup table for a Snowflake admin

**My recommendation: views made by the admin, so query text is out of reach and not only unasked for.** Whether views over these system views work
this way for a role with no other grant is to confirm.

| Step | What the admin runs | Why |
|---|---|---|
| 1 | `CREATE DATABASE COUNTERSIGN; CREATE SCHEMA COUNTERSIGN.LINEAGE;` | a place for five views, no data |
| 2 | five `CREATE SECURE VIEW` statements, printed by `--setup-sql` | each holds only the columns in section 3.2 |
| 3 | `CREATE ROLE COUNTERSIGN_READER;` | one role, nothing inherited |
| 4 | `GRANT USAGE` on that database and schema, and `GRANT SELECT` on the five views | the only things it can read |
| 5 | `CREATE WAREHOUSE COUNTERSIGN_WH WAREHOUSE_SIZE = XSMALL AUTO_SUSPEND = 60;` and `GRANT USAGE` on it | the smallest size, off after a minute |
| 6 | a user with `TYPE = SERVICE`, that role, and an access token limited to the role | no person's login |
| 7 | a network policy for that user | Snowflake wants one for service users by default |

The view behind "writes" is the one worth reading closely. It joins what each query changed with what it read, and nothing else:

```sql
CREATE SECURE VIEW COUNTERSIGN.LINEAGE.WRITES AS
SELECT m.value:objectName::varchar AS target_name, m.value:objectDomain::varchar AS target_domain,
       IFF(b.value:stageKind::varchar ILIKE 'user%', '(a user''s own stage)', b.value:objectName::varchar) AS source_name,
       b.value:objectDomain::varchar AS source_domain, h.query_start_time AS written_at
FROM SNOWFLAKE.ACCOUNT_USAGE.ACCESS_HISTORY h,
     LATERAL FLATTEN(input => h.objects_modified) m,
     LATERAL FLATTEN(input => h.base_objects_accessed, outer => true) b;
```

**The simpler choice, from your prompt:** grant `OBJECT_VIEWER`, `USAGE_VIEWER` and `GOVERNANCE_VIEWER` to `COUNTERSIGN_READER`. It is three lines
and no new objects, but the role could then read every query's text and every user's name. The SQL is the same apart from the names in `FROM`,
and a setting says which one is used (`through: views` or `account_usage`).

**The grants are checked before every live read.** `SHOW GRANTS TO ROLE COUNTERSIGN_READER` must give exactly the expected list. Anything more, such as
`SELECT` on a table, stops the read. Grants to `PUBLIC` reach every role, so they are read too: one that opens a table is a warning that
names a count, because Countersign can't fix it.

### 3.5 "History up to"

- The view and the command say: *history from 2026-10-01 to 2026-12-30 09:00 UTC*. The end is the read's start less 3 hours.
- `history_days` is 90 by default, 1 to 365.
- **A short window never breaks a table.** If a table was last changed before the window (`LAST_ALTERED`; to confirm that it moves with
  data changes), it is "couldn't check: last changed before the history Countersign read".

### 3.6 What each table becomes

| What Snowflake says | Status |
|---|---|
| a view, or a write from other tables | follow them |
| a load from a named stage or an outside address | a recorded end: **Traced**. A declared source matching the stage shows behind it, with its owner, as L1 does for loaded files |
| a load from a user's own stage | **Broken chain**, personal location |
| in a database from a share | **Declared source** when settings declare it, otherwise **couldn't check**: the other account can't be seen |
| written, but only by queries that read nothing it can name | **Broken chain**: "it was written 14 times, and nothing says from where" |
| changed inside the window, with no write or load recorded | **Broken chain**: "nothing in the history wrote it" |
| `ACCESS_HISTORY` missing (Standard edition), refused or cut off | **couldn't check** |

## 4. The SQL Server reader (commit 1)

### 4.1 What it can and can't show

| Question | Can SQL Server's catalog say? |
|---|---|
| What does this view read? | **Yes.** Recorded |
| Which procedures could change this table? | **Yes, as code.** Not whether, when or how often one ran |
| What filled this table? | **No.** An outside loading tool, a bulk load and a typed insert leave nothing in the catalog |
| SQL that a procedure puts together as text and then runs | **No** (my reading of the docs; to confirm) |

### 4.2 The exact SQL

```sql
-- objects
SELECT s.name AS schema_name, o.name AS object_name, RTRIM(o.type) AS object_type
FROM sys.objects AS o JOIN sys.schemas AS s ON s.schema_id = o.schema_id
WHERE o.is_ms_shipped = 0 AND o.type IN ('U', 'V', 'P', 'FN', 'IF', 'TF', 'SN')
ORDER BY s.name, o.name OFFSET 0 ROWS FETCH NEXT @max_rows ROWS ONLY;

-- dependencies of views and functions
SELECT s.name AS schema_name, o.name AS object_name, d.referenced_server_name, d.referenced_database_name,
       d.referenced_schema_name, d.referenced_entity_name, d.is_caller_dependent, d.is_ambiguous,
       CASE WHEN d.referenced_id IS NULL THEN 0 ELSE 1 END AS found
FROM sys.sql_expression_dependencies AS d
JOIN sys.objects AS o ON o.object_id = d.referencing_id JOIN sys.schemas AS s ON s.schema_id = o.schema_id
WHERE d.referencing_class = 1 AND d.referenced_class = 1 AND d.referenced_minor_id = 0 AND o.type IN ('V', 'FN', 'IF', 'TF')
ORDER BY 1, 2, 3, 4, 5, 6 OFFSET 0 ROWS FETCH NEXT @max_rows ROWS ONLY;

-- synonyms: another name for an object
SELECT s.name AS schema_name, n.name AS synonym_name, n.base_object_name
FROM sys.synonyms AS n JOIN sys.schemas AS s ON s.schema_id = n.schema_id
ORDER BY 1, 2 OFFSET 0 ROWS FETCH NEXT @max_rows ROWS ONLY;

-- possible builders: once for each procedure, @procedure = [schema].[name]
SELECT r.referenced_database_name, r.referenced_schema_name, r.referenced_entity_name, r.is_selected, r.is_updated
FROM sys.dm_sql_referenced_entities(@procedure, 'OBJECT') AS r
WHERE r.referenced_minor_id = 0 AND r.referenced_class = 1;
```

- **Schema-bound views** may list only columns, not the table itself (to confirm). If so, the filter on `referenced_minor_id` becomes a
  `SELECT DISTINCT`, so that no source is missed.
- **One procedure per call,** because one that names a missing table raises an error (2020) that could end the whole answer. It is then counted as
  "couldn't be read". `max_procedures` caps the calls.
- **From an error only its number is kept,** never its message.
- **An unresolved reference** (no schema, ambiguous, or `found = 0` in the same database) makes that branch "couldn't check".
- **Another database or a linked server:** followed when a warehouse in settings matches it, otherwise "couldn't check".

### 4.3 The setup table for a SQL Server admin

| Step | What the admin runs, in each database | Why |
|---|---|---|
| 1 | a login and user for Countersign only | no person's login |
| 2 | `GRANT VIEW DEFINITION TO countersign_reader;` | to see objects and dependencies |
| 3 | `GRANT SELECT ON sys.sql_expression_dependencies TO countersign_reader;` | by default only `db_owner` may read it |
| 4 | nothing else: no `db_datareader`, no `SELECT` on a schema or table | it can't read a row |

- **Said plainly to the admin:** step 2 also lets the account read the code of views and procedures. Countersign never asks for it, and a safety
  check proves that. SQL Server 2022 adds `VIEW SECURITY DEFINITION` and `VIEW PERFORMANCE DEFINITION`; whether either is enough is to confirm.
- **Checked before every live read:** `HAS_PERMS_BY_NAME(NULL, 'DATABASE', 'SELECT')` must be 0. An account that can read the whole database is
  refused. Grants on single tables or schemas need their own check, written in commit 4 against a real server.

### 4.4 "A procedure changes this table"

**Broken chain, with a "possible builder" note.** Broken means we looked and the trail stops, and that is true here.

```text
[FAIL] model.table.lineage  Contoso Sales / Customers: broken chain: reached dbo.Customer in Sales warehouse; no dbt model, load record or
       view builds it, and SQL Server doesn't record what fills a table
       Possible builder: the procedure dbo.usp_LoadCustomer has code that changes it. Nothing shows that it ran (read 2 of 3
       procedures, so there may be others)
       To do: Ask whether dbo.usp_LoadCustomer fills dbo.Customer in Sales warehouse. If so, declare it under lineage.declared_sources
```

- With several, at most three are named, then "and 4 more".
- **The note always says how many procedures were read,** for example "read 340 of 340 procedures", so a partial read shows at a glance. The same when
  none is found: "Possible builder: none found (read 1 of 1 procedure)".
- What the procedure reads isn't shown as a source: that would look like a trace.

### 4.5 Where the catalog views match

| Platform | Views and dependencies | Possible builders |
|---|---|---|
| SQL Server 2017 and later, Managed Instance | yes | yes |
| Azure SQL Database | the dependencies page doesn't list it in its text, though its metadata does (to confirm) | yes |
| SQL database in Fabric | yes; the page on `sys.objects` doesn't list it (to confirm) | yes |
| Fabric Warehouse, SQL analytics endpoint | yes (to confirm) | **no**: not supported there, so always "not checked" |

## 5. How readers fit the graph

### 5.1 Matching and one box

1. The configured warehouse is found by type, server and database, as today.
2. Schema and name are looked up: exact spelling first, then ignoring case if exactly one fits. Two that differ only in case, and no exact match, is
   "couldn't check". Snowflake keeps quoted names case-sensitive; most SQL Server databases ignore case.
3. Snowflake's history gives `DB.SCHEMA.TABLE` as one text. A small parser reads quoted parts, so a dot inside quotes doesn't split a name.
4. **A dbt model and the table it builds stay one box.** A warehouse object that matches a dbt item takes dbt's key, as in L1.
5. **The database name** is used only to choose between two dbt items with the same schema and name. It never goes into an existing key, because
   DuckDB's changes between computers. An object in *another* database of the same server gets that database in its key.
6. dbt's temporary tables (`...__dbt_tmp`, `...__dbt_backup`) are folded into their model.

### 5.2 When dbt and the warehouse disagree

**dbt says what should build a table. The warehouse says what did. Warehouse evidence can add a branch, never remove one.**

| Case | What shows |
|---|---|
| both name the same sources | one chain, both kinds of evidence on it |
| the warehouse shows a source that isn't anywhere behind the dbt model | **a branch is added**: "also written by SQL outside dbt, from OPS.FIXES". A bad one makes the table Partly traced |
| dbt names a source the history doesn't show | dbt's branch stays, with a note: "not seen in the history Countersign read" |
| the manifest has a model the warehouse doesn't list | a note: "the manifest may be from another environment, or the model hasn't been built" |
| a dbt *source* that the warehouse knows how to follow | followed. **This closes the most gaps:** L1 stops there |
| a load record and the warehouse name different loads | both branches |

### 5.3 Walk, loops, statuses

- `max_hops` (20) counts every hop across all systems, as today. No separate limit.
- A table's reads of itself are dropped. Any other loop is still "couldn't check".
- **The six statuses keep their names and results.** Two meanings get sharper:

| Status | Change |
|---|---|
| Broken chain | with a reader: the reader looked too, and its answer was complete |
| Couldn't check | "no reader for that warehouse" is joined by: the read is old, missing or cut off; not listed; from a share nobody declared; changed before the window |

An old read (`max_age_hours`, 168 by default) is not used, so its tables are "couldn't check". The made-up answers are judged at their own time.

## 6. DuckDB: no reader

**Recommendation: no.**

- dbt's manifest already covers every FEC hop, so the reader would add none and the picture wouldn't change.
- DuckDB lists views and tables, but records what a view reads only when `enable_view_dependencies` was on as the view was made. It is off by default.
- The other way is to read each view's SQL from the `sql` column. That is exactly what "never read query text" forbids.
- It would also be the first lineage code to open a data file. The recorded answers prove the interface without that.

If you want it anyway, for a live local demo: a read-only connection with outside access off and settings locked, `duckdb_tables()` and
`duckdb_views()` with named columns and never `sql`, and a safety check on those two statements. It would show that a table exists and nothing about
what built it.

## 7. "Tables built outside dbt"

A count for each warehouse. Every table and view in the configured databases is counted once, by the first line that fits
(as built, a share comes first):

| Line | Meaning |
|---|---|
| Built by dbt | a dbt model, seed or snapshot |
| Built by other recorded SQL | a view, a dynamic table, or a table written from other tables |
| Loaded from files | a load record, or a load from a stage |
| From a share | in a database that comes from another account |
| **Nothing recorded** | we looked, and nothing says what fills it. How many are declared, and how many have a possible builder, follow it |
| Not checked | the answer it needs is missing. Never added to "nothing recorded" |

Expected on the made-up data (the demo's warehouses, after commit 2; the lines are printed from commit 3):

| Warehouse | Total | dbt | Other SQL | Files | Share | Nothing recorded | Not checked |
|---|---|---|---|---|---|---|---|
| Sales warehouse (SQL Server) | 16 | 8 | 1 | 6 | n/a | 1 (1 possible builder) | 0 |
| Finance warehouse (SQL Server) | 4 | 0 | 1 | 0 | n/a | 3 (2 declared) | 0 |
| Orders warehouse (SQL Server) | 3 | 0 | 1 | 0 | n/a | 2 (1 declared, 1 possible builder) | 0 |
| Stores cloud (Snowflake) | 11 | 1 | 2 | 3 | 2 | 2 | 1 |
| FEC warehouse (no reader) | 14 known | 11 | not checked | 3 | not checked | not checked | |

```text
Stores cloud (snowflake, history 2026-10-01 to 2026-12-30 09:00 UTC): 11 tables and views
  Built by dbt 1. Built outside dbt: other recorded SQL 2, files 3, shares 2
  Nothing recorded 2: MART.PRICE_LIST (written, and nothing says from where), RAW.DOOR_COUNTS     used by Power BI: 2
  Not checked 1
```

For SQL Server, the same block says how many procedures were read ("read 340 of 340 procedures"), beside the number of possible builders.
`scan_warehouse.py --read` prints it from commit 1.

"Used by Power BI" counts the tables that a model file or scanned model reaches, so the owner knows where to start.

## 8. Before and after on the made-up data

### 8.1 What is added

- **Contoso Sales and Contoso Supply stay as they are.** Only recorded answers, warehouse settings and one load-log line (`landing.returns`) are added.
- `fixtures/warehouse/contoso/`: answers for three SQL Server databases and one Snowflake account, plus made-up query text, users and error messages
  in columns we never ask for, to prove that they go nowhere.
- **A new model, Contoso Stores** (8 tables on Snowflake), in `lineage.extra_folders`.
- **Contoso Coffee doesn't change.** It keeps `reader: none` and its four statuses, so L1's acceptance test passes untouched. A copy of it in a
  test turns the Snowflake reader on from settings alone.

### 8.2 Model files

Rows that aren't listed don't move.

| Model / table | L1 | L2 | Why |
|---|---|---|---|
| Contoso Sales / Sales | Partly traced | **Traced** | `dbo.Returns` is a view on `landing.returns`, which a load record fills |
| Contoso Sales / Returns | Partly traced | **Traced** | the same two branches |
| Contoso Sales / Customers | Broken chain | Broken chain | now with the possible builder `dbo.usp_LoadCustomer` |
| Contoso Supply / Sales Customers | Broken chain | Broken chain | the same, through Contoso Sales |
| Contoso Supply / Old Stock | Couldn't check | Couldn't check | Oracle: no reader |
| Contoso Sales / Legacy Orders | Couldn't check | Couldn't check | runs a procedure; what it returns isn't recorded |
| Contoso Stores / Store Sales | new | **Traced** | a dbt model, whose dbt source is loaded from a stage |
| Contoso Stores / Store Targets | new | **Traced** | written by a procedure from a table that Snowpipe loads |
| Contoso Stores / Footfall | new | **Partly traced** | a view on Store Sales and on `RAW.DOOR_COUNTS`, which nothing fills |
| Contoso Stores / Weather by Store | new | **Declared source** | from a share, declared with an owner |
| Contoso Stores / Postcodes | new | **Couldn't check** | from a share nobody declared |
| Contoso Stores / Price List | new | **Broken chain** | written, and nothing says from where |
| Contoso Stores / Staff Uploads | new | **Broken chain** | loaded from a user's own stage: personal location |
| Contoso Stores / Old Promotions | new | **Couldn't check** | last changed before the history that was read |

| Totals | Traced | Partly | Declared | Broken | No source | Couldn't check | R-051 |
|---|---|---|---|---|---|---|---|
| L1 (21 tables) | 6 | 3 | 2 | 3 | 4 | 3 | 12 / 6 / 3 |
| Commit 1 (21) | 8 | 1 | 2 | 3 | 4 | 3 | 14 / 4 / 3 |
| Commit 2 (29) | 10 | 2 | 3 | 5 | 4 | 5 | 17 / 7 / 5 |

"What uses each model" moves too: the Contoso Sales measures that use Sales go from "at risk" to "no known risk".

### 8.3 Scanned models

| Model / table | L1 | L2 | Why |
|---|---|---|---|
| Finance Model / Revenue, Customer | Declared source (2) | the same | declared as the finance system |
| Finance Model / Date | No source | the same | a generated list |
| Budget Model / Budget | Couldn't check | **Declared source** | `plan.Budget` is a view on `dbo.Revenue`, which is declared |
| Budget Model / CostCentre | Couldn't check | **Broken chain** | a table; nothing builds it |
| Sales Model / Orders | Couldn't check | **Declared source** | a view on `erp.Orders`, declared as the ERP system |
| Sales Model / Product | Couldn't check | **Broken chain** | a table, with a possible builder |
| Campaign Spend Upload / fec_ie_2024 | Broken chain | the same | a personal location |
| Marketing Model / (the whole model) | Couldn't check | the same | Microsoft couldn't read it |

3 passed, 1 failed, 5 not checked becomes **5 passed, 3 failed, 1 not checked**. More failures is the point: they were unknowns before.

## 9. Settings

```yaml
lineage:
  warehouses:
    - name: contoso-stores-cloud
      label: Stores cloud
      reader: snowflake                    # none, snowflake or sqlserver. none turns the reader off
      sources: [{type: Snowflake, server: stores.snowflake.example, database: STORES}]
      dbt_manifest: fixtures/lineage/contoso/stores_manifest.json
      load_records: []
      export_records: []
      read:                                # needed when reader isn't none, refused when it is
        from: recorded                     # recorded (a folder of made-up answers) or saved (the newest read in scans/warehouse/)
        recorded: fixtures/warehouse/contoso/stores
        address: null                      # the exact host; needed for a live read, no wildcard
        databases: [STORES, WEATHER_SHARE, POSTCODE_SHARE]
        secret: null                       # the NAME of the key in .env, for example COUNTERSIGN_WH_STORES. Never the secret
        through: views                     # snowflake: views (the admin's) or account_usage
        warehouse: null                    # snowflake: the X-Small warehouse to run on
        role: null
        history_days: 90                   # snowflake: 1 to 365
        max_rows: 100000                   # per statement, 1,000 to 1,000,000. A cut-off answer is not checked
        max_procedures: 2000               # sqlserver
        max_age_hours: 168                 # an older read isn't used
  declared_sources:
    - id: contoso-weather-share
      label: Weather data share
      kind: share from another company
      owner: Stores team
      matches: [{warehouse: contoso-stores-cloud, database: WEATHER_SHARE}]   # new match fields: stage, and database with warehouse
```

- **The template keeps every reader off:** `warehouses` stays an empty list, and its commented example has `reader: none`.
- Refused by `check_settings.py`: a value that looks like a secret, a `secret` that isn't a `COUNTERSIGN_WH_` name, a wildcard in `address`, a person's or
  signer's name (as in L1; `role` and `databases` included).
- `keep_runs`, under `lineage`, prunes saved reads for each warehouse too (the plan had a key of its own, `keep_reads`).
- **Contoso's made-up Snowflake host ends in `.example`,** so it can never be a real account.

## 10. Commands, network and live runs

```powershell
python scripts\scan_warehouse.py --read
python scripts\scan_warehouse.py --dry-run --where contoso-stores-cloud
python scripts\scan_warehouse.py --setup-sql --where contoso-stores-cloud
python scripts\scan_warehouse.py --counts
```

| Option | What it does | When |
|---|---|---|
| `--read` | reads the recorded answers and prints counts | commit 1 |
| `--dry-run` | prints the exact SQL, host, role and limits. No connection, `.env` not opened | commit 1 |
| `--setup-sql` | prints the statements of section 3.4 or 4.3 for the admin | commits 1 and 2 |
| `--counts` | numbers and fixed words only, never a name | commit 3 |
| `--list` | saved reads | commit 1 |
| `--compare-fixture` | columns and types of a saved real read against the made-up one, never a value | commit 4 |
| `--live` | the real read. The owner only, by hand | commit 4 |

**The new addresses, for your yes. None is reached before commit 4:**

| Client | Host and port | Calls |
|---|---|---|
| Snowflake | `<account>.snowflakecomputing.com`, 443, https, exactly the host in settings | `POST /api/v2/statements` (only with a statement from `warehouse_sql.py`), `GET /api/v2/statements/<handle>`, the same with `?partition=<n>`. No redirect, no proxy |
| SQL Server | exactly the host in settings, port 1433, encrypted. For a local test only `localhost` | the statements in section 4.2 |

- **Snowflake needs no new package.** Its SQL API is plain https, so the standard library is enough, with an access token from `.env`.
- **SQL Server needs a driver, so I'd ask you first.** `mssql-python` 1.20.0 (Microsoft's own, no separate ODBC install on Windows, works with
  Python 3.11) looks better than `pyodbc` 5.5.0, which also needs Microsoft's ODBC driver installed. I couldn't read the first one's license, so that is to confirm.
- **Order of the stops:** CI and offline mode refuse first, then the allow-list check, then the address, and only then `.env`. The same order as the
  OpenMetadata client.
- **The pipeline and CI** run `--read --if-configured` on recorded answers only. A warehouse with `from: saved` is skipped there, and said so.
- **I'd write no network code before commit 4.** A client that nobody can run is untested code that can reach a client's warehouse.

## 11. The live test

| | Snowflake trial | Local SQL Server 2022 Developer |
|---|---|---|
| Money | free for 30 days, no card needed to sign up. Our reads are minutes on an X-Small (1 credit an hour, 60 seconds at least) | free as far as I know (to confirm); the license is for development and testing |
| Your time | about 1.5 hours, with a 3-hour wait in the middle for the history to arrive | about 1.5 hours, most of it the install |
| Needs | an email address, the terms accepted by you, Enterprise chosen at sign-up | Windows 10 1607 or later (yours is newer), 6 GB of disk, 4 GB of memory advised, the license accepted by you |
| `ACCESS_HISTORY` | Enterprise or higher. You choose the edition at sign-up, but the pages I could read don't list the choices (to confirm on the sign-up page) | n/a |
| What it settles | nearly every "(to confirm)" in section 3 | section 4.2's schema-bound question, permissions, error 2020 |

**A container is possible but second best:** Microsoft supports its SQL Server images only on Linux hosts, so Docker Desktop on Windows is outside
what it tests.

**My recommendation: neither for commits 1 to 3, then the Snowflake trial as commit 4.** Snowflake has more unknowns, costs nothing and
needs no new package. SQL Server can follow later. Sign up only when commit 4 is ready, because the 30 days start at once.

**The smallest useful Snowflake test:** one made-up database with three tables, a view, a named stage with a made-up CSV, a `COPY INTO`, a procedure run by
a task, one `INSERT ... VALUES`, and one file loaded from your own user stage. **Load at least 100 rows,** or the load can take 2 days to show. Then the
admin setup, a dry run, a wait of 3 hours and `--live`.

**A cheaper first look:** paste the SQL from `--dry-run` into Snowflake's own worksheet and compare the column names by eye. That needs no client code.

## 12. The view

- **"What built it?"** gets five questions, each Yes, No or Not checked:

```text
What built dbo.Customer?                         What built RAW.POS_SALES?
  Built by a dbt model?          No                Built by a dbt model?          No (dbt reads it, as a source)
  A view?                        No                A view?                        No
  Written by recorded SQL?       Not checked:      Written by recorded SQL?       No, 2026-10-01 to 2026-12-30
                                 SQL Server        Loaded from files?             Yes: stage RAW.POS_FILES
                                 doesn't record it From a share?                  No
  Loaded from files?             No
  Possible builder: dbo.usp_LoadCustomer (code only)
```

- **Coverage** gains a "Built outside dbt" panel for each warehouse (section 7) and the line "history up to ...".
- **Map** shows warehouse views, tables, stages and shares in the "In between" and "Original source" columns, with L1's boxes and lines. A
  possible builder is text on the gap box, never a box or a line.
- **Table** gets the new to-do card "Ask whether this procedure fills it".
- **The FEC picture stays byte for byte the same,** because FEC has no reader. The pipeline already checks that.
- The review app's Status screen gets one line for each warehouse with a reader: when it was read, and the counts.

## 13. Safety, tests, docs, requirements, commits

### 13.1 Not checked, never a quiet pass

| When | What shows |
|---|---|
| no saved read, an old one, or an answer in an unknown form | every table that needs it: couldn't check, with the command to run |
| one part refused, missing or cut off by `max_rows` | the same for every table that needs that part; the others keep their answer |
| a view with no recorded dependencies | couldn't check, not broken |
| an object kind or reference the parser doesn't know | that branch couldn't be checked |
| `reader: none` | as in L1 |

### 13.2 New safety checks, group `lineage`

| Commit | Check |
|---|---|
| 1 | every SQL Server statement is one of the fixed ones: a single `SELECT`, named columns, a row limit where it lists, and only the allowed catalog views. `OBJECT_DEFINITION`, `sql_modules`, `syscomments` and `sp_helptext` appear nowhere |
| 1 | made-up code, literals and error messages planted in every answer never reach a saved read, the graph, the page or an error |
| 1 | a possible builder never makes a table Traced, and never becomes an edge |
| 1 | an old, missing, refused or cut-off answer never gives Traced, Declared or Broken |
| 1 | the reader modules load no network library and nothing from the AI side, and nothing on the AI side loads them |
| 2 | the same as the first line for Snowflake, admin views included: no `QUERY_HISTORY`, no `VIEWS`, no `SELECT *`, no text or person column |
| 2 | a user's stage, a user name or a stage's path is never shown, saved or hashed |
| 2 | warehouse evidence can add a branch to a dbt table and never remove one |
| 2 | a share is never Traced, and a table changed before the window is never Broken |
| 3 | each table is counted once, "not checked" is never inside "nothing recorded", and `--counts` prints no name |
| 4 | the live client sends only the fixed statements, to the one configured host |
| 4 | it refuses CI and offline mode before `.env` is read |
| 4 | an account that can do more than the expected grants is refused, and the token is never shown |

The SQL is checked by parsing it with sqlglot, which is already pinned, not by searching for words. L1's checks on byte-identical graphs, the second
organization and personal locations are extended to the new data.

### 13.3 Tests and docs

- **Tests:** every row of section 8; every line of sections 3.6 and 5.2; quoted names and names that differ only in case; a self-reading table and a
  two-table loop; a cut-off part; synonyms and other databases; an error on one procedure; the settings refusals. Claude's own checks of what a build
  writes use a temporary folder, never `scans/`.
- **Docs:** a new `docs/lineage_warehouse.md` (for an owner, with both admin setup tables), and changes to `docs/lineage.md`,
  `docs/plans/connectors.md`, `README.md` and `CLAUDE.md`.
- **The `CLAUDE.md` ground rule for your yes, in commit 4 only:** the list of scripts that may reach the network gains the live client, with its host rule.

### 13.4 Requirements (you update the document)

| Requirement | Proposed note or text |
|---|---|
| R-051 | "L2: SQL Server and Snowflake readers trace views, recorded writes and loads, from accounts that can't read rows. Tested on made-up answers; no real warehouse read yet. A procedure that could fill a SQL Server table is shown as a possible builder, never as traced" |
| R-097 | "L2: a load from a stage or a share from another account can be a declared source, with its owning team" |
| R-064 | stays in spec. Note: "L2: dated reads of warehouse objects and dependencies are saved, which a later comparison can use" |
| **R-100** (new, must) | "Warehouse readers never read, save or show query text, the code of views or procedures, error messages, or rows. They read names, kinds, times and counts, through a fixed list of statements with named columns. Where the platform allows it, the account can't reach that text either" |
| **R-101** (new, should) | "For each warehouse, count the tables built by dbt, by other recorded SQL, from files and from shares, and those with nothing recorded. What wasn't checked is counted on its own" |

R-099 is the highest number I found.

### 13.5 Commits

| Commit | Contents |
|---|---|
| **1. The interface and SQL Server** | the interface, store, settings, `scan_warehouse.py`, the SQL Server reader and answers, possible builders, 5 checks |
| **2. Snowflake** | the reader and answers, the setup SQL, shares and stages, Contoso Stores, dbt against the warehouse, 4 checks |
| **3. The view and the counts** | "What built it?", "built outside dbt", `--counts`, the Status screen, docs, 1 check |
| **4. A live test, if you choose one** | one client, `--live`, `--compare-fixture`, your run, the fixture corrected to the real shapes, 3 checks |

This is your split, without DuckDB. L1's last small commit (the second activity capture) is in as `56e1c03`, and it matches `origin/main` here. Each
commit stages named files only: never your note in `service_scan.md`, never `Requirements\`, never your local adapter lines in `organization.yml`.

### 13.6 Left for later

- **Snapshots of columns, comments and tags for R-064.** Comments and tag values are free text that can hold names, so they need their own design. L2
  reads none of them.
- **dbt Cloud (question 8).** A step of its own. It needs a new host, a token and its own approval. A read-only service token with "Job viewer" needs an
  Enterprise plan, and whether that one may download artifacts isn't documented. The file also holds the project's SQL, so saving it needs a rule.
  **Until then it already works by hand:** download `manifest.json` from the job's page and name it in `dbt_manifest`. A warehouse built by several
  dbt projects needs a list there: a small change that I'd put in that step.
- **Answers exported by an admin.** The client's admin could run the printed SQL and hand over the result files, so Countersign would need no login. It
  reuses the same parsers, and may be the easiest way into a careful company. **A candidate for the step right after commit 3,** because a careful client
  may prefer it to giving Countersign a login. **Built:** `lineage_warehouse_files.md`.

### 13.7 Risks

1. **Both readers rest on documentation until a live test.** A wrong column name gives a refusal or "couldn't check", not a wrong "Traced". An
   undocumented gap in Snowflake's history could show a table as broken when it isn't.
2. **"Broken" will be common on SQL Server,** because it never records what fills a table. The possible builder and declared sources are what make that
   list useful. Say so before showing it to the client.
3. **`ACCESS_HISTORY` needs Enterprise.** On Standard, only views, loads and shares trace. Worth asking the client early.
4. **A year of history on a large account can be slow.** The window, the row limit and one line per pair of tables keep it small; the real cost is unknown.
5. **One manual fix is history too.** A single repair query inside the window adds a branch to a dbt table. That is true, but may surprise an owner. The
   note gives the number of writes and the last date.
6. **A saved read names an organization's tables.** It stays in the git-ignored `scans/warehouse/`, like the other scans.

## 14. Pages read (2026-12-25)

- **Snowflake** (docs.snowflake.com): the Account Usage pages for `OBJECT_DEPENDENCIES`, `ACCESS_HISTORY`, `COPY_HISTORY`, `LOAD_HISTORY`, `TABLES`,
  `DATABASES`, `TAG_REFERENCES` and `QUERY_HISTORY`; database roles; object dependencies; access history; `SHOW GRANTS`; trial accounts; editions; the SQL
  API; access tokens; warehouses.
- **Microsoft** (learn.microsoft.com): `sys.sql_expression_dependencies`, `sys.dm_sql_referenced_entities`, `sys.objects`, `sys.sql_modules`,
  `sys.synonyms`, metadata visibility, Fabric's T-SQL surface, SQL Server 2022 editions and requirements, the container quickstart, the Python driver.
- **Others:** DuckDB's metadata functions, configuration and security pages; dbt's artifacts, service token and permission pages; three driver pages on PyPI.
- **Couldn't be read:** Snowflake's sign-up page and dbt's API reference (both came back without content). Two long Snowflake pages were read partly as
  summaries, so their finer points are marked to confirm.

## 15. Questions, with my recommendation

1. **The views, columns and grants in sections 3 and 4?** Yes, with fixed statements, and query text and code never asked for.
2. **Snowflake access: views made by the admin, or the three database roles from your prompt?** The admin's views. The role needed for the history also
   opens every query's text.
3. **"A procedure changes this table": Broken chain with a "possible builder" note?** Yes. Never Traced, never a line on the map.
4. **A DuckDB reader?** No (section 6).
5. **When dbt and the warehouse disagree, may the warehouse only add branches?** Yes, even when that turns a Traced table into Partly traced.
6. **The made-up data and results in section 8?** Yes: the new model Contoso Stores, `dbo.Returns` becoming a view, Contoso Coffee unchanged.
7. **"Built outside dbt" over every table in the configured databases, not only those Power BI uses?** Yes, with the Power BI number beside it.
8. **R-064 snapshots in L2?** No. L2 keeps dated reads, without comments or tags.
9. **A live test?** None for commits 1 to 3, then the Snowflake trial. SQL Server later.
10. **No network code before commit 4?** Yes. The hosts in section 10 then get your yes at that point.
11. **dbt Cloud in L2?** No, a step of its own. The manifest can be downloaded by hand until then.
12. **Settings and defaults in section 9** (90 days of history, 100,000 rows, reads older than 7 days not used)? Yes.
13. **R-100 and R-101 as worded, and the four commits?** Yes.
