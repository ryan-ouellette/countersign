# Build the FEC model in Power BI Desktop (Connectors C5)

This is the real demo model for C5: a small Power BI semantic model on the public FEC data, saved as a PBIP project in
the TMDL format, so `scripts/scan_model.py` can read it. You build it by hand. Claude Code never opens Desktop and never
accepts anything for you. It takes about one to two hours. No Power BI Service, tenant or account is needed: Desktop is
free and works offline.

The plan is `docs/plans/model_pbip.md` (section 13). Once you've saved the model (step 10), commit 3 adds it to
`model_source.folders` and runs the checks.

**How it was built (2026-12-13).** The owner changed the plan: Claude Code wrote the PBIP project from the Parquet
schemas only (DuckDB `DESCRIBE`, no rows) following the steps below, and the owner opened it in Desktop, refreshed,
saved and closed it. What Desktop changed on that save: the report moved to the folder format (`definition/pages/`);
auto date/time added three hidden `LocalDateTable_*` tables, a `DateTableTemplate_*` table and three date
relationships; `election_cycle` and `file_num` got `summarizeBy: sum` (automatic); `amount` became `double`; the
compatibility level went to 1606; the model's annotations are written flush left; CRLF line endings (git stores LF;
the reader's fingerprint is the same either way). Desktop left `Candidates.tmdl` untouched, so `election_year` still has
no summarize setting. No `Copilot/` folder (free Desktop). `.pbi/` holds the cache and local settings; git ignores it.

**What the checks find:** 14 files read, 7 tables (3 from Parquet, 4 calculated date tables), 69 columns, 4 measures,
5 relationships, 2 synonyms, nothing restricted. 15 passed, 43 failed, 1 not checked, 49 nothing to check. Every table
traces to its mart (`dbt: fct_independent_expenditures`, `dim_candidates`, `dim_committees`); `election_cycle` fails
as a year column set to Sum; `election_year` is not checked; the 3 tables and 38 visible columns have no description
(C6 drafts them) and the "Opposing" measure is blank on purpose. The content fingerprint is pinned in
`tests/test_fec_model.py`.

**Year columns fixed before C6 (2026-12-13, C6 commit 0).** Both year columns were set to Don't summarize in the TMDL by
hand, the way Desktop writes it: `summarizeBy: none` and `annotation SummarizationSetBy = User` on `election_cycle` and
`election_year`. The summarize setting is part of each column's fingerprint, so fixing it after a description is signed
would void that signature. The checks now find **17 passed, 42 failed, 0 not checked, 49 nothing to check**: the 42 are
the missing descriptions. The owner opens and saves the model in Desktop afterwards to confirm Desktop changes nothing;
if it rewrites either column, the pin in `tests/test_fec_model.py` shows it.

**Descriptions written (2026-12-17, C7).** The owner wrote the 42 signed descriptions into the three table files with
`scripts/apply_model.py`, then opened, checked and saved the model in Desktop: all 45 items are signed and in the model, the checks
find **59 passed, 0 failed, 0 not checked, 49 nothing to check**, and Desktop changed no other file.

**Links and endings written (2026-12-22, C8c).** The owner wrote three metric endings and four signed link annotations into
`Independent Expenditures.tmdl` (14 lines added), then opened and saved the model in Desktop, which kept the file byte for byte. The
checks still find 59 passed, 0 failed, 0 not checked.

**Two measures added (2026-12-22, C8e).** *Share of Spending Opposing* and *Independent Expenditures Supporting* were added to
`Independent Expenditures.tmdl`; the owner signed and wrote their descriptions, endings and links, then opened and saved the model in
Desktop. Desktop added a trailing space to three blank `///` lines, which voids no signature. The model has 6 measures, and the checks find
**61 passed, 0 failed, 0 not checked, 49 nothing to check**.

**The opposing measure shows $0 (2026-12-23).** *Independent Expenditures Opposing* showed an empty cell for a candidate with no opposing
spending, although its signed description and the dbt metric say $0. The formula now adds 0 whenever there is any spending, and stays blank
when there is none, so visuals don't list every candidate. The owner checked it in Desktop and signed that measure and *Share of Spending
Opposing* (whose formula uses it) again. Desktop also moved `report.json` to its format 3.5.0.

## Why Parquet

Desktop can't read the DuckDB file (`data/fec.duckdb`) without an ODBC driver. An ODBC driver needs administrator
rights to install and a data source name to set up, and while Desktop holds the DuckDB file open, `dbt build` can't
write to it. So `scripts/export_marts.py` copies the three dbt marts to Parquet files in `data/powerbi/`
(git-ignored), and Desktop reads those with its built-in Parquet connector. The pipeline runs the export after every
`dbt build`, so the files stay current.

## Why the data folder has no user name in it

Desktop saves every query's text in the model's files, and a Power Query parameter's current value is saved too (in
`definition/expressions.tmdl`). A path like `C:\Users\<your name>\...` would end up in git. The data folder here is
`C:\Development\Countersign\data\powerbi`, which names no one. Countersign checks every value against its identity
patterns anyway: a user folder in any value is classified restricted, and a safety check (commit 3) fails if the
committed FEC model has one.

## Steps

1. **Install Power BI Desktop** (free) if it isn't installed: from the Microsoft Store or Microsoft's download page.
   Read and accept its terms yourself.
2. **Turn on the PBIP and TMDL save options** if your Desktop still lists them. Go to File > Options and settings >
   Options > Preview features, and tick "Power BI Project (.pbip) save option" and "Store semantic model using TMDL
   format". Restart Desktop. Newer versions may have both on already, with no preview item; then skip this step.
   (To confirm: tell Claude Code which it was.)
3. **Export the marts** from the project folder:

   ```powershell
   .\.venv\Scripts\python.exe scripts\export_marts.py
   ```

   It prints three file names and their row counts, which come from queries on DuckDB.
4. **Make the parameter.** In a new blank report, go to Home > Transform data. In the Power Query window, choose
   Manage parameters > New parameter. Name it `DataFolder`, type Text, current value
   `C:\Development\Countersign\data\powerbi`.
5. **Add the three tables.** Choose Home > New source > Blank query, three times. For each one, open Advanced Editor
   and paste one of these, then rename the query:

   ```
   let Source = Parquet.Document(File.Contents(DataFolder & "\fct_independent_expenditures.parquet")) in Source
   ```

   Name that one `Independent Expenditures`. Then do the same with `dim_candidates.parquet` (name it `Candidates`) and
   `dim_committees.parquet` (name it `Committees`). The link to each dbt mart comes from the file name, so the friendly
   table names are fine. Choose Close & Apply.
6. **Relationships.** In Model view, link `Independent Expenditures[spender_id]` to `Committees[committee_id]`, and
   `Independent Expenditures[candidate_id]` to `Candidates[candidate_id]`. Make both many to one, with a single filter
   direction. On the fact table, hide `ie_id`, `spender_id` and `candidate_id`.
7. **Measures**, on `Independent Expenditures`, mirroring the dbt metrics (numbers still come from queries):
   - `Total Independent Expenditures = SUM('Independent Expenditures'[amount])`
   - `Independent Expenditures Opposing = CALCULATE([Total Independent Expenditures], 'Independent Expenditures'[support_oppose] = "Oppose")`
     (check the values in `support_oppose` first, and use the one the data has)
   - `Candidates Targeted = DISTINCTCOUNT('Independent Expenditures'[candidate_id])`

   Put all three in a display folder `Spending`. Give two of them a description (Properties > Description) and leave
   one blank on purpose, so the checks have something to find. Add a hidden helper measure in a display folder
   `Helpers`, for example `_Rows = COUNTROWS('Independent Expenditures')`.
8. **Leave the year columns alone.** Leave `election_year` (Candidates) and `election_cycle` (Independent
   Expenditures) on whatever summarization Desktop picks, so we can see what it writes in the files. The demo's
   organization settings check year columns as well as ID columns (your decision, 2026-12-13).
9. **Synonyms and AI instructions.** In Model view, select `amount`, and under Properties > Synonyms add `spend` and
   `spending`. If your Desktop offers "Prep data for AI" (it needs Copilot, which free Desktop may not have), add a
   short AI instruction. After saving (step 10), look at whether a `Copilot\` folder appears next to `definition\`
   inside `FEC.SemanticModel`, and tell Claude Code the file names in it. Only the names, not what's in them: this
   confirms where AI instructions are stored in a PBIP project.
10. **Save as a PBIP project.** Choose File > Save as, pick "Power BI project files (*.pbip)", and save as
    `C:\Development\Countersign\powerbi\FEC.pbip`. Close Desktop.
11. **Check what git sees:**

    ```powershell
    git status --short powerbi
    ```

    Expect `FEC.pbip`, `FEC.SemanticModel/` and `FEC.Report/`, and no `.pbi` folder. Desktop also writes its own
    `.gitignore`. If a `.pbi` path is listed, stop and tell Claude Code: it holds a copy of the data. The pre-commit
    hook would refuse it anyway. Then tell Claude Code the model is saved, and it carries on with commit 3. It reads
    only the allow-listed files.

## After writing signed descriptions (C7)

`scripts/apply_model.py` writes the signed descriptions into these files (`docs/model_drafting.md`). After a write, check that Desktop
shows them and changes nothing else:

- [ ] Open `powerbi\FEC.pbip`. In Model view, click a table, a column and the measure "Independent Expenditures Opposing". Each shows its
      description under Properties.
- [ ] Look at that measure's description, the longest one: nothing is cut off.
- [ ] Save, then close Desktop.
- [ ] `sign.py status --model fec` still shows every item as in the model.
- [ ] `scan_model.py --checks --where FEC` gives the same counts as before you opened Desktop.
- [ ] `git diff --stat powerbi` lists the three table files only.

If a status says "changed in model" or "edited", or git lists another file, stop and look before committing.

## After writing metric links and endings (C8c)

The same command writes signed metric links and the metric endings (`docs/metric_links.md`). After that write:

- [ ] Before opening Desktop, tell Claude Code the write is done. It keeps a scratch copy of the table file to compare with.
- [ ] Open `powerbi\FEC.pbip`. It opens with no error or upgrade message.
- [ ] In Model view, click each measure with a metric. Its description ends with a blank line, then `Metric: ... (MET-000n)`.
- [ ] `_Rows` has its old description and no metric line.
- [ ] Change nothing. Save, then close Desktop.
- [ ] `sign.py status --model fec`: every item in the model, and each metric ending in the model.
- [ ] `sign.py status --kind link`: every link signed.
- [ ] `scan_model.py --checks --where FEC` gives the same counts as before.
- [ ] `git diff --stat powerbi` lists only `Independent Expenditures.tmdl`.

Desktop may change the spacing inside the link's note. That is fine: Countersign compares its values. If a status says a link or an
ending changed, stop there.
