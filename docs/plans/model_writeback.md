# Plan: write signed descriptions into the Power BI model files (Connectors C7, R-048)

Status: **approved by the owner on 2026-12-16, with all 12 recommendations.** Written against `0e494bc`. All three commits are
built. The owner wrote the 42 FEC descriptions on 2026-12-17 and checked them in Desktop: 45 of 45 signed and in the model, the
checks 59 passed, 0 failed, 0 not checked, and only the three table files changed. From that run, the dry run's diff now shows
indents as spaces, and every item has at least one line under its `@@`, so the output doesn't depend on how a terminal draws tabs.

Built differently from the text below: the write log is read by a small module of its own (`countersign_core/model_write_log.py`), so
the Status screen and the exposure report never load the writer; and a backup's manifest names the signed fingerprint and signer, not
the batch, which the ledger already holds.

After C7, the owner can run one command that puts each signed description into the model's TMDL files. It shows the exact lines
first, makes a backup, changes nothing but description lines, and can be undone. C7 also lets the owner sign a description that is
already in the model, without an AI draft. No AI, no network and no Power BI Service is involved.

**The main answer: writing your 42 descriptions voids none of your signatures.** No fingerprint and no ledger format has to change
(section 2).

## 1. Expected numbers

Now, from queries on 2026-12-16:

| | Result |
|---|---|
| `git status` | `main`, level with `origin/main`; only your note in `docs/plans/service_scan.md` is uncommitted |
| `scan_model.py --checks --where FEC` | 17 passed, 42 failed, 0 not checked, 49 nothing to check |
| `sign.py status --model fec` | 42 signed, not yet in the model; 3 unsigned; 45 in all |
| Ledger | 97 entries, 42 of them Power BI items in 4 batches (30, 8, 3 and 1) |

`sign.py status --model FEC` fails today: the model key is `fec`, and case matters. Commit 1 accepts either.

I tried the write on a scratch copy of the project, outside the repo: your 42 signed texts, inserted the way section 4 describes.
The rows marked "measured" come from that copy; the rest are estimates.

| | Now | Commit 1 | Commit 2 | Commit 3 |
|---|---|---|---|---|
| Unit tests | 1,304 | about 1,340 | about 1,420 | about 1,420 |
| Safety checks | 139 | 141 | 149 | 149 |
| Rubric | 8/8 | 8/8 | 8/8 | 8/8 |
| Policy fingerprint | `6b3e75fe035a4aeb` | same | same | same |
| FEC checks | 17 / 42 / 0 / 49 | same | same | **59 passed, 0 failed, 0 not checked, 49 nothing to check** (measured) |
| FEC items signed and in the model | 0 | 3, once you sign the three measures | same | **42 (measured), plus those 3 = 45** |
| FEC content fingerprint | `f959800161869121` | same | same | `4b4e013c76103986` (measured) |
| Made-up model's fingerprint | pinned | same | same | same |

- The policy fingerprint stays because nothing new goes to AI.
- The new FEC fingerprint is right only if no signed text changes. If you re-sign `amendment_indicator` first, it will be another
  value, and I'll pin the one your write gives.
- The ledger has 97 entries until you sign. Signing the three measures makes 100; a new `amendment_indicator` makes 101.

## 2. What a signature covers, and how "in the model" is decided

Two fingerprints exist, and they differ on exactly this point:

| | Covers the description in the file? | Used for |
|---|---|---|
| The reader's item fingerprint (C5, `pbip_model.py`) | **Yes** | telling that a saved draft is out of date; the model's content fingerprint |
| The signed definition (C6, `pbi_items.py`): what your 42 ledger entries hold | **No** | the signature |

Each of your 42 entries points to a snapshot in `governance/signed/` with the item's definition (name, type, hidden, folder, hashes
of formulas and queries), **the signed text**, its evidence, and a hash of the description the file held when you signed (none, for
all 42). The file's own description sits outside the definition, on purpose, so C7 could write it. On the scratch copy, all 42
moved from "signed, not yet in the model" to "signed".

**Nothing to change:** no fingerprint, no schema version, no new ledger field, no rewritten entry.

### The statuses

| Case | `sign.py status` shows | Counts as signed |
|---|---|---|
| Signed, and the file holds the signed text | `IN MODEL` (today: `SIGNED`) | yes |
| Signed; the file has no description, or still the one it had at signing | `NOT IN MODEL YET` (as today) | no |
| Signed; the file's description is something else | **`CHANGED IN MODEL`** (new; today it is mixed in with `EDITED`) | no |
| Signed; the item itself changed (type, formula, folder and so on) | `EDITED` (as today) | no |
| Signed under an older rubric; revoked; can't be read | `OLD RUBRIC`, `REVOKED`, `NOT CHECKED` (as today) | as today |
| Never signed | `unsigned` (as today) | no |

The Status screen shows the same cases in words: "signed and in the model", "signed, not yet in the model", "description changed in
the model since signing", and so on. If both the item and its description changed, it is `EDITED`, and the reason names both.

### When two texts count as the same

You leaned to an exact match, apart from line endings and trailing spaces. Today's rule is slightly wider: **every letter and mark
must match, and any run of spaces or line breaks counts as one space.** I recommend keeping it. If Desktop ever splits a long
description over two `///` lines, the strict rule would turn signed items into "changed" although no word changed. With today's
rule they stay `IN MODEL`, with the note "same words, different line breaks".

## 3. Signing a description that is already in the model

For the three FEC measures, and any description a person wrote in Desktop:

```powershell
python scripts\sign.py sign "pbi:contoso-sales:measure:Sales:Net Revenue" --signer <your signer ID> --from-model
python scripts\sign.py sign --batch --model contoso-sales --kind measure --signer <your signer ID> --from-model
```

```
  ok   pbi:contoso-sales:measure:Sales:Net Revenue  signed on 2026-12-17
         description: Revenue from completed orders, in US dollars, after returns. Excludes tax and shipping.
         SIGNED FROM THE MODEL: no draft, no evidence cited
Type yes to sign these 1 item(s):
```

- **Same rules as any signature:** public model, the owner, an allowed role, no person inside, the description rules, and refused
  if the item or text changes between the screen and the write. One ledger entry each.
- **It is `IN MODEL` at once.** There is nothing to write.
- **No new ledger field.** The existing `note` says "signed from the model, no draft", and the snapshot's `basis` is `from_model`
  with no evidence.
- **Line breaks in the text are kept** in the snapshot. A text with control characters is refused.
- **Figures are a warning here, not an error.** The rule that a description may state no figure its evidence doesn't is for AI
  text. `Total Independent Expenditures` says "the 2024 cycle", so it gets that warning. Single sign-off shows it. A batch leaves
  the item out until you add it with `--include`. For your three, sign them together by name: no batch needed.
- `--from-model` never mixes with drafts. If the item also has a newer unsigned draft, the screen says so.

It also settles `CHANGED IN MODEL`: if someone improved the text in Desktop, you sign that text with `--from-model`.

### Signing `amendment_indicator` again

This works today, and C7 needs nothing for it. **Do it before the write:**

1. Edit `description:` in `drafts/powerbi/fec/pbi-ed91ca553d.yml`.
2. Run `review_model.py check`, then `review_model.py review`, with the item's ID.
3. Sign it on its own with `sign.py sign "<item>"`. A batch skips it, because it already has a signature.

The ledger gets a new entry, the old one stays, and the writer uses the newest. After the write the saved draft counts as out of
date, since the file's description changed. From then on, edit the text in Desktop and sign it with `--from-model`.

## 4. What is written

A description sits in `///` lines right above its object, indented like it. For a column:

```
Before                              After
	column 'Order Date'             	/// The day the customer placed the order.
		dataType: dateTime          	column 'Order Date'
                                    		dataType: dateTime
```

| In the text | Written as |
|---|---|
| Quotes, apostrophes, backslashes, `//` | as they are: TMDL has no escaping in `///` lines |
| Accents and other non-ASCII characters | as they are, in UTF-8 |
| A line break | a new `///` line. A blank line in the middle is `///` alone |
| Blank lines at the start or end | none: the signed text has none |
| A long text | one line. The writer never wraps |

None of the 42 signed texts has a line break or a non-ASCII character; the longest has 319 characters. Desktop already left a
130-character description on one line when you saved the model in C5. Nothing longer has been through Desktop yet.

**Everything else stays byte for byte.** The writer works on bytes, not on parsed text. A new line takes the line ending of the
line below it (CRLF in your files, LF in a Linux checkout), and a byte-order mark stays first. Before it replaces a file, it checks
the new version in memory:

1. with the description lines it changed left out, old and new are identical;
2. read again by the C5 reader, each item holds exactly its signed text, and nothing else about the model changed;
3. the file is still under `model_source.max_file_kb`.

If one of these fails, nothing is written. On the scratch copy, every other line of your three files stayed identical.

**Never written:** formulas, queries, names, types, formats, folders, hidden flags, relationships, roles, synonyms, AI
instructions, annotations, lineage tags, `.pbi/`, any data file, the Service.

## 5. The command

A new script, **`scripts/apply_model.py`**, named after `draft_metric.py apply`. Not an option of `scan_model.py`: that script
is read only, the pipeline runs it, and safety checks hold it to that.

```powershell
python scripts\apply_model.py --model fec                         # dry run: the diff and the summary
python scripts\apply_model.py --model fec --write                 # the same, then asks for the count and writes
python scripts\apply_model.py --backups                           # what can be undone
python scripts\apply_model.py --undo 20261217T150210Z-fec         # dry run of an undo; add --write to do it
```

`--model` is required. `--table`, `--kind`, `--item` and `--limit` narrow the set. `--include "<item>"` is explained below.

**Which items.** Only those that are `NOT IN MODEL YET`, signed under the current rubric version, pass the description rules today
and belong to a public model. Every other item is listed with its reason (section 8) or counted as already in the model.

**Text that was taken out again.** If the write log says C7 wrote this text before and the file no longer holds it, someone removed
it or undid the write. The item is left out, and `--include "<item>"` adds it back. An undo is never quietly reversed.

**How a real write runs:**

1. It checks who you are through the identity source: a listed signer, with an allowed role, who owns the model.
2. It refuses if Power BI Desktop is running.
3. It prints the diff and the summary, then asks you to type the number of descriptions. There is no `--yes`, and it needs a
   terminal.
4. It reads everything again: each file's hash, each item, each signature, the ledger. A file where anything differs is refused
   as a whole, and the others go on.
5. It backs up every file it is about to change, and reads the backup back to check it.
6. It writes each new file next to the old one and swaps it in with one rename, so a crash leaves the old file or the new one,
   never half a file.
7. It reads the model again, logs the write, and prints the new status counts and the undo command.

If a later file can't be replaced, the files already written stay: each is complete and backed up. The command says which were
written and which weren't.

**Is Desktop open?** It looks for the process `PBIDesktop.exe` with Windows' own `tasklist`. I checked the name against your
installed Store version (2.161). It can't tell which file is open, so any running Desktop stops the write. I know of no lock file
next to a `.pbip`, and `.pbi/` is off limits. If `tasklist` can't run, the answer is "not checked" and the write is refused. The
docs still say: close Desktop first, and keep it closed until the write is done.

**Who runs it: you.** I agree with your lean. It changes a signed artifact, and the log names the person who did it. I run the dry
run, the tests and the made-up model in temporary copies.

## 6. Backup, log and undo

**Backups** go to `backups/model/<model>/<backup ID>/`, a new git-ignored folder: an exact copy of each file, plus a manifest. The
setting `model_writeback.keep_backups` says how many to keep per model (demo: 20). The newest is never removed.

**The write log** is a new file, `governance/model_writes.jsonl`, committed to git. It isn't the audit log: that one holds AI
requests, stays on your machine, and only the gateway writes it. It gets one line per file for each write, undo or refusal of a
real attempt. Dry runs aren't logged. All its lines belong in git, because they hold item IDs, hashes and the signer, never a
description. For a model that isn't public, a refusal is logged with the model key, the reason and a count, and no item IDs.

**The exposure report** gets a section "Writes to Power BI models", counted from that log: writes, descriptions, undos, refusals.

**Settings**, every key required like the rest:

```yaml
model_writeback:
  enabled: true          # false: apply_model.py only does dry runs (the template ships false)
  keep_backups: 20       # per model, 1 to 1000
```

### Undo

`--undo <backup ID>` puts back, for each item in that backup, the description it had before. It works item by item, not by copying
the whole file back, so anything saved in Desktop since then survives. If nothing else changed, the file is byte for byte the
backup. An item whose description is no longer what that write put there is left alone and listed. An undo makes its own backup,
asks for the count and is logged.

**I read the status after an undo differently from you.** You expected "changed in model" or "never signed". After undoing your
first write, the 42 go back to `NOT IN MODEL YET`. The signature still stands, because you approved that text and the ledger isn't
rewritten; the file just doesn't hold it. Either way, they don't count as signed.

R-048 calls the undo "a new signed change". The undo command can't sign, so that part stays yours:

| You want to | After the undo |
|---|---|
| only take the text out for now | nothing |
| withdraw your approval | `sign.py revoke` for each item |
| approve the older text that came back | `sign.py sign "<item>" --from-model` |

## 7. Examples (made up)

**Dry run.** The diff shows only description lines. Lines around them aren't shown, because they may hold a formula.

```
Write descriptions to contoso-sales (dry run: nothing is written)
--- definition/tables/Sales.tmdl
+++ definition/tables/Sales.tmdl
@@ above line 34 @@ pbi:contoso-sales:column:Sales:Order Date
+	/// The day the customer placed the order.
@@ line 70 @@ pbi:contoso-sales:column:Sales:Amount
-	/// Amount
+	/// The order's total in US dollars, before returns. Excludes tax and shipping.

Left out:
  pbi:contoso-sales:column:Sales:Region: the item changed since it was signed (data type): review and sign it again
  pbi:contoso-sales:measure:Sales:Net Revenue: its description in the model isn't the signed text. Never overwritten: sign the
    new text with --from-model, or clear it in Desktop and run this again

Summary: 2 descriptions in 1 file: 1 to add, 1 to replace. 2 left out (1 edited since signing, 1 changed in model). 5 already in
the model.
Dry run: nothing written. To write: add --write
```

**A backup manifest**, `backups/model/contoso-sales/20261217T150210Z-contoso-sales/manifest.json`:

```json
{"backup_id": "20261217T150210Z-contoso-sales", "model": "contoso-sales", "made_for": "write", "run_by": "sam-sample",
 "files": [{"file": "definition/tables/Sales.tmdl", "sha256_before": "sha256:5d1c...", "sha256_after": "sha256:a07e...",
            "items": [{"item": "pbi:contoso-sales:column:Sales:Amount", "signer": "sam-sample", "batch_id": "batch:3f9c2a7d10be4c55",
                       "before": "sha256:91ab...", "after": "sha256:c3d0..."}]}]}
```

**A write log line:**

```json
{"at": "2026-12-17T15:02:10+00:00", "event": "written", "model": "contoso-sales", "model_level": "public", "file": "definition/tables/Sales.tmdl", "backup_id": "20261217T150210Z-contoso-sales", "run_by": "sam-sample", "items": [{"item": "pbi:contoso-sales:column:Sales:Amount", "before": "sha256:91ab...", "after": "sha256:c3d0...", "signed": "sha256:77e2..."}]}
```

**Status after the write, then after an undo:**

```
  IN MODEL         pbi:contoso-sales:column:Sales:Amount  by sam-sample (Business Owner) on 2026-12-16, in batch:3f9c2a7d10be4c55
  CHANGED IN MODEL pbi:contoso-sales:measure:Sales:Net Revenue  by sam-sample (Business Owner) on 2026-12-16
```

```
Undone: 2 descriptions in 1 file put back as they were (backup 20261217T151530Z-contoso-sales).
  NOT IN MODEL YET pbi:contoso-sales:column:Sales:Amount  by sam-sample (Business Owner) on 2026-12-16, in batch:3f9c2a7d10be4c55
```

## 8. Refused, with the exact reason

Never a quiet pass. Each shows in the output, and a real attempt also goes in the write log.

| Case | Stops | Message |
|---|---|---|
| Model can't be read | everything | `not checked: <the reader's reason>` |
| A file of the model can't be read | everything | `not checked: <file>: <reason>. The model has to read cleanly before a write` |
| Desktop is running | everything | `Power BI Desktop is running: close it, then run this again` |
| Can't tell whether Desktop is running | everything | `not checked: couldn't list running programs, so Desktop may be open` |
| Ledger broken, or changed since the diff | everything | `the ledger changed since the diff was shown: run this again` |
| You aren't the model's owner, or your identity isn't confirmed | everything | the identity source's reason, as when signing |
| Model isn't public | everything | `the model's level is internal: only a public model's items can be signed, so there is nothing to write` |
| Write-back is off; running in CI | everything | `model_writeback.enabled is false`; `writes never run in CI` |
| File changed since the diff | that file | `<file> changed since the diff was shown` |
| Object declared in two places | that file | `<item> is declared more than once, so its description has no single place` |
| File can't be replaced | that file | `<file> couldn't be replaced (in use?); it is unchanged` |
| Never signed | the item | `not signed` |
| Edited since signing | the item | `the item changed since it was signed (<what>): review and sign it again` |
| Revoked | the item | `its signature was revoked` |
| Older rubric | the item | `signed under rubric version 1; the rubric is at 2: sign it again` |
| Fails the rules now | the item | `its signed text fails the rubric: <problem>` |
| Snapshot missing or altered | the item | `not checked: <reason>` |
| Description differs from the signed text | the item | as in section 7 |
| Written before, gone now | the item | `written on 2026-12-17 and taken out since: add it back with --include` |

## 9. Safety checks and tests

**Commit 1, two new checks:**

1. Signing from the model refuses what any sign-off refuses (not public, a person inside, failing the rules, changed since
   shown), and the entry and snapshot say there was no draft.
2. A description changed in the model after signing is `CHANGED IN MODEL`, and never counts as signed.

**Commit 2, eight new checks:**

1. Only description lines change, on copies of the made-up model and the FEC model, with CRLF, LF and a byte-order mark.
2. The writer opens and replaces only `definition/**/*.tmdl` inside the model folder: never `.pbi/`, a data file, a link or a path
   leading out. It has one call that writes model files.
3. The writer loads no gateway and no network library, and no AI-side script, MCP server or review app can load it.
4. Only a current signature is written: unsigned, edited, changed, revoked, older-rubric, failing and tampered items are refused.
5. A write in CI is refused unless the whole project is a temporary copy, and neither the pipeline nor the workflow calls
   `--write` or `--undo`.
6. Backups are git-ignored. The write log holds no description, formula or person, and no item ID from a model that isn't public.
7. A stale plan or a running Desktop writes nothing.
8. An undo after a write gives back the exact bytes, and neither adds a ledger entry.

**Tests**, all offline in temporary copies: adding and replacing; several lines, quotes, apostrophes and accents; tables on line 1;
the round trip through the reader; every other line identical; line endings and encoding; each row of section 8; a change between
the diff and the write; a failure on the second file; backups, pruning and a damaged backup; undo, undo after a Desktop edit, and
undo of an undo; each status and the moves between them; signing from the model, single and batch; signing again; and the real
ledger still verifying with no entry changed.

**14 existing tests fail once the real FEC files have descriptions.** I ran all 1,304 tests on the scratch copy after the write, and
only those 14 failed. Three are pins in `tests/test_fec_model.py`. Eleven draft or sign from a copy of the FEC model and need its 42 gaps. Commit 2
gives those eleven a copy with the gaps put back, so commit 3 changes only the three pins. The safety checks gave 136 of 139 there:
the 3 failures come from the copy's empty git history and missing git identity, not from the write.

## 10. The commits

The times are mine, including tests and full pipeline runs, which take most of it: the unit tests alone took 21 minutes
here today, with other work running. Your reviews, signing and Desktop steps come on top.

| Commit | What | Time |
|---|---|---|
| 1. **Statuses and signing from the model** | `IN MODEL` and `CHANGED IN MODEL`; `--from-model`, single and batch; `--model` in any case. No writes | about 1 to 1.5 hours |
| 2. **The writer** | `apply_model.py`, `countersign_core/model_writeback.py`, backups, log, undo, settings, exposure report section, the eleven tests | about 2 hours |
| 3. **Your real FEC write** | after you run it and Desktop's round trip: the three TMDL files, `governance/model_writes.jsonl`, the three pins, the reports, docs | about 45 minutes |

I keep your order. Commit 1 comes first so the new status exists before anything can write. Your new signatures (ledger and
snapshots) get a commit of their own before commit 3. I stop for your OK before each commit.

**Checks before each commit**, and what I expect:

```powershell
powershell -ExecutionPolicy Bypass -File .\run_pipeline.ps1 -SkipLoad
```

```powershell
python scripts\scan_model.py --checks --where FEC
```

```powershell
python scripts\sign.py status --model fec
```

The numbers in section 1, the ledger chain intact, and 46 dbt items still signed.

**Claude Desktop:** no restart needed. The MCP server's tools don't change, and it reads only the AI settings from `organization.yml`,
which a new block doesn't affect.

## 11. Your real run, step by step

After commit 2. Steps 2 and 4 are always yours: I never run them.

1. **Status first:** `sign.py status --model fec` and `scan_model.py --checks --where FEC`. Expect section 1's "now" numbers.
2. **Sign what you still want to sign:** the three measures with `--from-model`, and `amendment_indicator` if you reword it.
   Commit those signatures.
3. **Dry run:** `apply_model.py --model fec`. Expect 42 descriptions in 3 files, 42 to add, 0 to replace, 0 left out:
   Candidates 12, Committees 13, Independent Expenditures 17. Read the diff.
4. **Close Desktop, then write:** `apply_model.py --model fec --write`, and type the count.
5. **Status:** expect 45 `IN MODEL`, and the checks at 59 passed, 0 failed.
6. **Open `powerbi/FEC.pbip` in Desktop.** It reads the files only when it opens a project.

Then this checklist, which goes in `docs/setup/powerbi-desktop-fec.md`:

- [ ] In Model view, click a table, a column and the Opposing measure. Each shows its description under Properties.
- [ ] Look at the longest one (the Opposing measure, 319 characters): nothing cut off.
- [ ] Save, then close Desktop.
- [ ] `sign.py status --model fec` still shows 45 `IN MODEL`.
- [ ] `scan_model.py --checks --where FEC` still shows 59 passed, 0 failed, 0 not checked.
- [ ] `git diff --stat powerbi` lists the three table files only. Tell me if it lists more.

7. **If Desktop rewrote something:**
   - New line breaks in a description: still `IN MODEL`, with the "different line breaks" note.
   - An altered character: `CHANGED IN MODEL`.
   - A changed type, formula, synonym or summarize setting: `EDITED`, with what changed.

   In the last two cases we stop and look before committing.
8. **Tell me, and I commit** (commit 3), after the whole pipeline passes.

**Publishing to the trial tenant (optional).** C7 doesn't publish, so the published model keeps its old text until you do. If you
publish before about Jan 3 and run a `--live` scan, it proves that descriptions survive publishing. It also answers an open
question: our recorded list of scanner fields has a description for models and measures, but none for tables or columns, perhaps
only because nothing had one. C8 needs to know that. **Worth doing, about half an hour, and nothing here waits for it.**

## 12. Not in C7

| | Cost later | Where it fits |
|---|---|---|
| Display folders, hidden flags | small: one property line each | a C7 follow-up, but they are part of the signed definition, so changing one needs a new signature |
| Business or supporting measure (R-057), metric links | medium: an annotation, plus what its signature covers | a step after C7 for R-057; metric links with C8, which supplies the IDs |
| Synonyms, AI instructions | larger: synonyms sit inside a JSON document, and no real AI instructions file has been seen yet | their own step |

None is free enough to bring along. **R-057's saved choice comes closest**, since the writer, backup and undo are then in place.

**One conflict to settle before C8.** The build spec says Countersign adds the metric name and ID to the end of a measure's
description. C7 writes exactly the signed text, so an added ending would show as `CHANGED IN MODEL`. I suggest that the ending
becomes part of the text you sign. Nothing to decide now.

Settled in `docs/plans/catalog.md` section 4 (approved 2026-12-17): design B. The signed text is the body only, and the
ending is built from the signed link, so a catalog rename never voids a description's signature.

## 13. Docs and statuses

| Place | Before | After |
|---|---|---|
| `docs/plans/connectors.md`, C7 row | "Signed metadata written to PBIP/TMDL with a dry-run diff and a backup first" | this plan, what each commit built, and your real run's counts |
| `CLAUDE.md` | "step C6b ... C7 has no plan yet" | C7's state; `apply_model.py` in Key files; `backups/` under "Never commit"; "Claude never runs `apply_model.py --write` or `--undo ... --write` on this project" |
| `docs/model_drafting.md` | "Not built yet: writing a signed description to the model (C7)" | a section on writing, undoing and signing from the model; the status table of section 2 |
| `docs/setup/powerbi-desktop-fec.md` | 17 passed, 42 failed | 59 passed, 0 failed, and the checklist |
| `docs/model_checks.md` | no mention of writing | how missing descriptions get filled |
| `docs/ci.md` | the list of what stays local | adds the write |
| `README.md` | the roadmap lists a PBIP/TMDL checker as next | built, with drafting, signing and writing back |
| `governance/organization.yml` and the template | no block | `model_writeback` (demo on, template off) |
| `.gitignore` | no `backups/` | `backups/` |
| Status screen | one count line per model | the new statuses, and the last write from the log |

**For your requirements document** (I don't edit it):

- **R-048:** "partly built (C7: descriptions written to PBIP files after sign-off, with a dry-run diff, a backup, a write log and
  undo; an undo is recorded in the write log, and the restored text is signed separately; synonyms, AI instructions, annotations,
  the modeling MCP server and the Fabric REST API not built)"
- **R-027 and R-028:** add "signed descriptions are written into the model files (C7); a description already in the model can be
  signed as it is".

## 14. Risks

- **Desktop may change more than expected on save.** Nothing longer than 130 characters has been through it. The checklist finds
  any change before we commit, and the backup is there.
- **Desktop opened during the write.** The check runs just before writing and can't hold Desktop shut. If it then saves old text
  over the new, status shows `NOT IN MODEL YET`, and you write again with `--include`.
- **A description deleted in Desktop looks like one never written.** `status` says `NOT IN MODEL YET` for both. The write log lets
  the writer tell them apart.
- **Backups are on this machine only.** Git is the second copy for FEC. For another model, the folder's own repository is.
- **The spec's order.** Its first connection rule says diff, then signature, then write. Your 42 were signed before any diff
  existed. The signature covers the exact text, and the typed count confirms the diff, so I read the rule as met. Say if you want
  the diff shown at signing too.

## 15. Questions for me (the owner), each with a recommendation

1. **Keep fingerprints and the ledger as they are,** with "in the model" decided by comparing the file with the signed text?
   *Recommend: yes.*
2. **Compare words exactly, but treat any run of spaces or line breaks as one space?** This is wider than your lean. *Recommend:
   yes, so that a rewrapped line never voids a signature.*
3. **A new status, `CHANGED IN MODEL`, never overwritten?** *Recommend: yes.* To put the signed text back, clear the description
   in Desktop and write again.
4. **You run every real write and undo; I run dry runs and temporary copies?** *Recommend: yes.*
5. **Dry run by default; `--write` plus the typed count; no `--yes`?** *Recommend: yes.*
6. **Backups in the git-ignored `backups/model/`, 20 per model?** *Recommend: yes.*
7. **A separate write log, committed, with hashes only?** *Recommend: yes.*
8. **Undo item by item, recorded in the write log, with any signature or revocation left to you?** *Recommend: yes.* The items then
   show `NOT IN MODEL YET`, and a later write leaves them out unless named.
9. **Sign existing descriptions with `--from-model`, single and batch, with a figure as a warning?** *Recommend: yes.*
10. **Refuse to write while any Power BI Desktop is open?** *Recommend: yes, since it can't tell which file is open.*
11. **Descriptions only; synonyms, R-057 and annotations later?** *Recommend: yes.*
12. **New permissions, packages or network addresses?** *None needed.*
