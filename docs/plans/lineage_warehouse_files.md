# Plan: answers exported by an admin (lineage L2)

**Status: approved 2026-12-25 with all six recommendations and two additions, and built** (2,254 tests, 213 safety checks). It follows section 13.6 of
`lineage_warehouse.md`. The guide is `docs/lineage_warehouse.md`.

**The owner's two additions:** the printed SQL starts with a plain note for the admin (what each statement reads, what none of them reads, and that the
files can be checked before they are sent), and SQL Server also gets a PowerShell way to save the files.

**What differs from the plan:**

- **The PowerShell command is marked "(to confirm)".** `Export-Csv` was tested here on Windows PowerShell 5.1: it quotes every value and writes UTF-8, and
  a test runs it. `Invoke-Sqlcmd` needs a server. Its parameters are on Microsoft's page, which has no example with `Export-Csv`.
- **The Snowflake read of databases now asks only for the ones in settings.** It used to list every database in the account, people's own included, and
  Countersign dropped the rest. The live statement changed the same way.
- **The note says plainly that a name can hold a person's name,** such as a table or a personal database named after somebody. The SQL masks only users' stages.
- **Capital letters in the header don't matter,** because Snowflake writes its columns in capitals.
- **Each saved read has a new form** (`read_format` 3). No real read existed before, so nothing has to be read again.
- **"Older than the saved read" compares the newest file of each,** so a forgotten file can be added and imported again.

A warehouse admin runs SQL that Countersign printed, saves each result as a file, and hands the files over. Countersign checks the files and saves them
as a dated read. It needs no login, no driver and no network address, and `.env` isn't opened.

```text
1. Owner   scan_warehouse.py --export-sql --where NAME    prints the SQL. Connects to nothing
2. Admin   reads it, runs it, saves each result as CSV, and sends the files the way their company allows
3. Owner   puts them in scans/warehouse_files/NAME/       git-ignored, and Claude can't read it
4. Owner   scan_warehouse.py --import --where NAME        checks every file, then saves one read in scans/warehouse/
```

Lineage then uses it like any saved read (`read.from: saved`). The parsers, the six statuses and the counts stay as they are.

**This repo stays public data only.** Here the feature is built and tested on made-up files. An organization's real files belong in its own copy, on its
own machine.

## 1. What the admin runs

**The same fixed statements as today, each inside one fixed wrapper.** The wrapper adds four columns to every row, so a file can say what it is:

| Column | Holds | What it proves |
|---|---|---|
| `asked` | the part, and a short hash of the exact statement, the warehouse's name in settings, the limits and the days of history | the file answers this question, for this warehouse, with today's settings |
| `asked_in` | SQL Server: the database it ran in. Snowflake: empty | which database it describes |
| `exported_at` | the warehouse's own clock, in UTC | when it was true |
| `total_rows` | how many rows the whole answer has | that nothing was cut off |

```sql
-- objects. Run in FinanceDW
SELECT 'objects:3f9a1c20b7de' AS asked, DB_NAME() AS asked_in,
       CONVERT(varchar(19), SYSUTCDATETIME(), 126) + 'Z' AS exported_at, COALESCE(r.total_rows, 0) AS total_rows,
       COALESCE(r.schema_name, '') AS schema_name, COALESCE(r.object_name, '') AS object_name, COALESCE(r.object_type, '') AS object_type
FROM (SELECT 1 AS one) AS always LEFT JOIN (
    ...the fixed statement, with COUNT(*) OVER () AS total_rows...
) AS r ON 1 = 1;
```

- **An empty answer still gives one row,** with `total_rows` 0. So "there are no synonyms" and "the file is missing" never look the same.
- **No NULLs, and times as fixed text,** because each tool writes those its own way.
- **SQL Server: three files for each database** (objects, dependencies, synonyms). **Snowflake: five for the account,** straight from its system
  views, so the admin creates nothing. On Standard edition the writes file can't be made; it is then "not checked".
- **Procedures are left out at first.** They need one call each, so a loop, and one bad procedure can end the whole answer. I don't want to hand
  an admin a script that has never run on a real server. Until then "possible builder" shows "not checked: procedures weren't exported".

## 2. The file format

**CSV:** UTF-8 (with or without a byte order mark), commas, a header row, standard quoting. Both admin tools can save it, and the admin can open it and
see everything they are handing over. File names don't matter, because each file says what it is.

The printed SQL starts with these instructions:

- **SQL Server Management Studio:** turn on "Include column headers when copying or saving the results" first, then use "Save Results As".
- **Snowflake:** download the result as CSV. Some accounts show only 10,000 rows of a result; `total_rows` catches that.
- **Don't save it again from Excel.** Excel can turn a table's name into a date.

## 3. How a file is checked before it is used

In this order. The first problem stops it.

| Step | Refused when |
|---|---|
| **1. The file** | it isn't a `.csv` directly in that warehouse's folder, it is a link, or it is larger than 1 KB for each allowed row (about 100 MB by default) |
| **2. The header** | the columns aren't exactly the expected ones, in order. One extra column refuses the file **before any row is read** |
| **3. What it answers** | `asked` isn't a statement Countersign prints today, the database isn't in settings, or two files answer the same question |
| **4. Row limits** | the number of rows doesn't match `total_rows`, or the four columns differ between rows. Reading stops one row past the limit |
| **5. Each value** | a flag isn't 0 or 1, a count isn't a whole number, a time isn't in the fixed form, a kind has an odd shape, a name has a line break or control character, or a value is longer than the platform allows for it |

- **No text columns.** No printed statement asks for query text, code, comments, error messages or people, and step 2 refuses a file that has
  such a column. This is stricter than for recorded answers, where an extra column is ignored: a file with query text in it shouldn't be here at all.
- **One bad file stops the whole import,** and nothing is saved. A file that **isn't there** doesn't: that part is "not checked", as today.
- **A complete answer over `max_rows`** is "cut off", as today: not checked, and never a quiet pass. A file shorter than it says is refused.
- **A message never repeats what a file holds,** not even a column's name, since a file without a header has data in its first line. It says which
  step failed, the file's place in the list, and what to do: `File 3 of 5 (part not known): not the expected columns. Was the header left out?`
- **Personal stages** are masked in the SQL and refused again by the parser, as today.

**What this can't prove:** that nobody edited a file, or put other text in a name's column. The hash catches old SQL and mix-ups, not a
deliberate change. The length and line break rules only narrow it. So the view says where the answers came from.

## 4. How it is dated

- **The date is `exported_at`,** never the file's own date and never the day it was imported.
- **One read, one date:** the oldest of its files. Files more than 24 hours apart are refused, because objects and what reads them would no longer match.
- **The history window only ever gets shorter:** it starts from the newest file and ends at the oldest. A window drawn too long could call a
  table broken when it isn't.
- **An old export can't look fresh.** Today a saved read's age is counted from when it was *saved*. That is right for a live read and wrong for
  a file, so **the build changes the age to count from when the answers were true.** Past `max_age_hours`, it is not checked.
- **An older export never replaces a newer read.** It is refused with both dates. Importing the same files twice changes nothing.
- **A date in the future** (more than 10 minutes ahead of this computer) is refused.

`max_age_hours` stays at 168 (7 days). An organization that exports monthly can set 744 for that warehouse, and the date is always shown.

## 5. How it is marked

Every saved read gets a `how`: made up, exported by an admin or, later, read live. The view shows it wherever the warehouse's answers are used:

```text
Finance warehouse (SQL Server, exported by an admin on 2026-12-29 14:05 UTC)
  The files passed Countersign's checks. Countersign didn't run the SQL itself, and can't tell whether a file was edited.
```

| Where | What it shows |
|---|---|
| **Coverage** | the line above, for each warehouse |
| **"What built it?" and the table's page** | "from an admin's export, 2026-12-29" beside each answer that used it |
| **`scan_lineage.py`, the Status screen** | the short form, with the date |
| **`--counts`** | "exported by an admin" and the date; still no name |

- **The six statuses don't change.** A table traced through exported answers is Traced. dbt manifests and load records are also files that somebody
  supplied, and they count today. The mark lets a reader judge.
- **Who exported it is never asked for or saved.**
- **Made-up answers get a mark too:** "(made up)". The view doesn't say so for warehouses today.

## 6. The build

One commit, with no new package and no new setting:

- **Code:** `--export-sql` and `--import`, one new module for the file checks, the read's `how` and its age, and the marks.
- **Import is the owner's to run,** by hand. It refuses in CI. The pipeline tests it on made-up files in a temporary folder only.
- **Countersign never deletes the files.** After an import it says they can be deleted.
- **Unchanged:** the ledger, the policy and FEC fingerprints, the FEC picture, and the demo's statuses and counts.

**Two new safety checks:**

1. Every printed statement is a fixed one in the fixed wrapper: one `SELECT`, named columns, no text or person column.
2. Planted code, literals and names in a file (an extra column, a missing header, a long value, a line break) are refused, and appear nowhere: not in a
   saved read, the graph, the view or a message.

**Tests:** the same made-up answers as files and as recorded answers give the same graph; every refusal in sections 3 and 4; an empty answer; a missing
file; and both tools' ways of writing CSV.

## 7. Risks

1. **The SQL has never run on a real warehouse.** A wrong column name would show as an error to the client's admin, a poor first impression.
   **Try it in your own Snowflake trial or a local SQL Server before you hand it to anyone.** That needs no code that connects.
2. **I couldn't confirm** how SQL Server Management Studio encodes a CSV, or whether it always quotes a comma inside a name. A file that comes out
   wrong is refused, not misread. The same try-out settles it.
3. **The files name an organization's tables.** They stay in the git-ignored `scans/`, and never go to AI, the ledger or git.
4. **On SQL Server, much will stay "nothing recorded",** with no possible builders to help yet.

**Pages searched (2026-12-25; read as search summaries, not in full):**
[SSMS headers](https://learn.microsoft.com/en-us/answers/questions/1194052/export-query-results-as-csv-with-headers),
[SSMS commas](https://learn.microsoft.com/en-us/answers/questions/1326578/how-to-export-csv-file-with-a-comma-in-the-data-by),
[Snowflake worksheets](https://docs.snowflake.com/en/user-guide/ui-snowsight-query).

## 8. Questions, with my recommendation

1. **CSV, one file for each question, with the four added columns?** Yes.
2. **Refuse a file with any extra column, and stop the whole import on one bad file?** Yes.
3. **Leave procedures out until the loop has run on a real SQL Server?** Yes.
4. **Do exported answers count toward Traced, with the mark?** Yes. The stricter choice is "couldn't check" until a live read, which would make the
   export much less useful.
5. **Keep 7 days as the default age, counted from the export?** Yes, with a longer one for a warehouse that exports less often.
6. **The folder `scans/warehouse_files/`?** Yes. Git already ignores it, and Claude is already denied it.
