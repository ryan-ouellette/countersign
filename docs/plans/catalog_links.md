# C8c: the metric link and the metric ending

**Status: approved by the owner on 2026-12-21, with all ten recommendations (section 16).** **Commit 1 is built** (the link and its
signature). Three small things came out differently from the text below: `status`, `verify` and the checks show a link on its own lines
and never mix it into a description's status; a batch signs links only with `--kind link`, never along with descriptions; and a measure
with a signed link is never offered another one in a batch. **Commit 2 is built** (the ending, its statuses, the writer and
undo). What came out differently:

- the model reader itself splits the ending off (`metric_ending.py`), so nothing else can forget to;
- a description that isn't signed or in the model yet has its own ending status, "waits for the signed description";
- after the template or the ID pattern changes, an ending is known by its hash in the write log, so it is out of date and voids nothing;
- a link signed again as another metric is "not in model yet" while the model still holds the one signed before, so the writer
  replaces it without `--include`;
- names and IDs are written only from a catalog whose level is public, because the model's files are in git;
- one `--include` does one thing: it puts back a description that was taken out first, and an unsigned note on the next run.

**Commit 3 is built** (check 3's automatic part, `formula_fit.py`; catalog evidence, `catalog_evidence.py`). The policy fingerprint
didn't move. What the text below doesn't say:

- check 3 has a line for every link, signed or not; a link that can't be used is not checked there too;
- a result divided or multiplied by a fixed number, or with a sign in front, is not checked. So is a format that shows no unit (a
  plain number for DOLLARS) or a currency other than dollars;
- each of the three catalog texts is cut at 600 characters on its own, so a long description never pushes the exclusions out;
- checking or signing a draft that cites the catalog needs a fresh, complete read, as signing a link does;
- a supporting measure's note in the model is no longer read as a link to another catalog by check 2 (a gap left by commit 1).

The plan builds on `docs/plans/catalog.md` sections 4
(the ending, design B), 5 (the link and its signature) and 9 (catalog definitions as evidence), all approved
2026-12-17, and on C8b (`docs/plans/catalog_openmetadata.md`).

After C8c, the owner can sign "this measure is that catalog metric". Countersign then writes the link and a line such as
`Metric: Candidates targeted (MET-0003)` into the Power BI model, and keeps that line right when the catalog changes.

**Who does what.** Only the owner runs `sign`, `revoke`, `--live` and `--write`, dry runs of `sign` and `revoke`
included. Claude builds and tests in throwaway projects, with the made-up catalog.

## 0. What I found

**The approved design holds.** Seven points need a correction or a decision now that there is a real catalog:

| # | Found | What I propose |
|---|---|---|
| 1 | **The made-up catalog has no FEC metrics.** MET-0001 to MET-0005 exist only in the owner's local OpenMetadata. The fixture holds Contoso's MET-0101 to MET-0109, and FEC's three R-060 lines are not checked: "the catalog has no record for model fec" | add them to the fixture (section 3) |
| 2 | **The catalog key is a hash of the adapter and the address.** The fixture is `2d5b5577`; the local catalog gets a different key. The key is inside a link's signature, so moving a catalog to another address would void every link | a named catalog: a new setting, `catalog.id` (section 3) |
| 3 | **An ending would leak into places that read the whole description:** the rubric, the AI request ("Current description"), evidence from other measures, draft staleness, `--from-model`, and the writer's "taken out since" test. One signed snapshot already cites another measure's description (the Opposing measure cites Total Independent Expenditures), so writing an ending there would show a false "evidence changed since signing" | one split function, used everywhere (section 6) |
| 4 | **The catalog checks may not load the ledger** (a safety check), so they can't tell a signed link from a hand-typed one | the command passes the signed links in (section 8) |
| 5 | `catalog.md` section 5 says `signed` holds "the first 8 bytes" of the fingerprint. The reader, the fixture and the example use **8 hex characters** (4 bytes) | keep the 8 characters; correct the sentence |
| 6 | `catalog.md` says Desktop keeps annotation values as written. **Nothing we have proves it for a custom annotation on a measure.** Desktop kept its own JSON-valued ones on the model, which is weak evidence | a Desktop step before the real run is committed (section 13) |
| 7 | No command shows a metric's stable ID, and the fixture needs the owner's five | `scan_catalog.py --metrics` (section 3) |

**Already there from C8a:** the ending's pattern (`ending_regex`, `ends_like_ending` in `catalog.py`), the reader for
`Countersign_MetricLink`, and the owner's test that none of the 45 signed FEC descriptions ends like an ending
(`tests/test_catalog.py`). C8c keeps that test and runs it on the configured template.

**The ledger needs no change.** It doesn't check `kind` against a list, so `pbi_link` is a new value in an existing field:
schema 3, no new field, and all 100 entries stay valid.

**How the numbers below were worked out.** I copied the repo's committed files to a scratch folder outside it, added five
made-up FEC metrics and three annotations there, and ran today's reader and checks. The lines C8c adds are counted by hand.

**Commit 4 is built** (the owner's real run, 2026-12-22). Three links and one supporting choice were signed in one batch, and three
endings and four annotations were written: 14 lines added to one file, none changed. **Desktop kept every byte when it opened and saved
the model,** which settles row 6 of section 0 (custom annotations on a measure). The catalog checks came out as expected, 50 / 16 / 6 / 4
(76 rows), and the FEC model fingerprint is now `d67f08ee14addc11`.


## 1. Expected numbers

| | Now | Commit 1 | Commit 2 | Commit 3 | Commit 4 (your run) |
|---|---|---|---|---|---|
| Unit tests | 1,535 | about 1,575 | about 1,625 | about 1,660 | about 1,662 |
| Safety checks | 163 | 166 | 169 | 170 | 170 |
| Rubric | 8/8 | same | same | same | same |
| Policy fingerprint | `6b3e75fe035a4aeb` | same | same | same | same |
| Ledger entries | 100 | 100 | 100 | 100 | **104** (3 links, 1 supporting choice) |
| FEC items in the model | 45 of 45 | same | same | same | same, plus 3 links, 3 endings, 1 choice |
| FEC model checks (passed / failed / not checked / nothing) | 59 / 0 / 0 / 49 | same | same | same | same |
| FEC model fingerprint | `4b4e013c76103986` | same | same | same | `d67f08ee14addc11` (measured) |
| Contoso model fingerprint | `cb80b6d644d0f45d` | same | same | same | same |
| Catalog checks on the fixture | 19 / 7 / 6 / 3 (35 rows) | 29 / 18 / 6 / 6 (59) | 29 / 18 / 6 / 8 (61) | 31 / 19 / 6 / 9 (65) | **50 / 16 / 6 / 4 (76)** |
| Catalog checks on your local catalog | 12 / 8 / 6 / 2 (28 rows) | | | | about **31 / 8 / 7 / 1 (47)** |

"Now" for the unit tests is what the test loader finds today (I counted; I didn't run them). The model fingerprint moves
because it covers the whole description, as it did for C7. No signed fingerprint moves.

**Why failures rise in commit 1.** The FEC metrics arrive before their links, so four fail check 1. Contoso's three
hand-written links also fail, because nobody signed them (section 8). Your run turns the FEC ones green.

## 2. Where this sits in the requirements

| Requirement | After C8c |
|---|---|
| R-024 catalog first as evidence | built for Power BI drafts of a public model |
| R-056 signed link | built |
| R-057 saved choice (business or supporting) | built |
| R-060 | checks 1, 2 and 4 on signed links; check 3's automatic part. Whether the words fit stays with a person |
| R-061 | unchanged; FEC still fails on purpose (section 5) |

## 3. Which catalog the FEC links point at

The problem: CI reads only the fixture, the real links come from the local OpenMetadata, and a signature goes into a
committed, append-only ledger. So a link can't be "local only", and CI has to be able to check it.

| Option | For | Against |
|---|---|---|
| One link per catalog key | each catalog is exact | a measure has one signature and one annotation, so it needs a second item ID and annotation; you sign everything twice |
| Keep the real links out of the committed model | nothing local in git | the ledger entries are in git anyway, so CI would show signed links that aren't in the model. The demo never shows its own feature |
| **The fixture mirrors your local FEC metrics (recommended)** | you sign once; CI, the demo and your catalog check the same link | the fixture has to be kept in step by hand |

**What the recommendation needs:**

1. **`catalog.id`**, a short name for the catalog in `organization.yml` (letters, digits, hyphens; `null` in the template).
   The key becomes a hash of `catalog:<id>`. For `demo` that is `adce0b99`. With `null` it stays the address hash, and
   `sign.py` refuses to sign a link until the setting is filled in. The committed file says `demo`, for both adapters.
2. **Five FEC metrics and two model records (`fec`, `fec-archive`) in the fixture,** in both answer shapes and in the
   "previous" copy, matching the table in `docs/setup/openmetadata-local.md`. Made-up IDs in commits 1 to 3.
3. **`scan_catalog.py --metrics`:** display ID, name, status and stable ID from the newest saved read. No people, no
   descriptions, no call. You run it once and paste the five IDs; commit 4 puts them in the fixture before you sign. They
   are random UUIDs and say nothing about your machine.

```
Metrics in read 20261230T101500Z-openmetadata-a1b2c3, catalog adce0b99 (made up)
  MET-0001  Total independent expenditures       Approved   370336f8-b9a0-4d04-8987-7ac7187f2ea1
  MET-0003  Candidates targeted                  In Review  ca0430c7-dc91-497e-bd0c-3d27145c3602
```

**Side effects.** Contoso's three annotations change their `catalog` value to `adce0b99` (annotations are in no fingerprint).
Each adapter's "changed since the last read" starts over once, since reads are grouped by catalog key.

**If two catalogs share a name by mistake,** their stable IDs still differ. Every link then says "no longer in the
catalog", not checked. It can't pass quietly.

**A made-up catalog never decides anything real.** Signing a link, writing an ending and using catalog evidence all refuse
a stand-in read, except in test projects, by the same rule as stand-in build results (`runtime.stand_ins_allowed`).
Reading and checking against the fixture stay allowed, and are labelled "stand-in" as today. So for your run,
`adapters.governance_catalog` is `openmetadata` in your local file, and stays uncommitted.

## 4. The FEC links

| Measure | Signed as | Metric type, unit | Status in your catalog |
|---|---|---|---|
| Total Independent Expenditures | MET-0001 Total independent expenditures | SUM, DOLLARS | Approved |
| Independent Expenditures Opposing | MET-0002 Independent expenditures opposing | SUM, DOLLARS | Approved |
| Candidates Targeted | MET-0003 Candidates targeted | COUNT, COUNT | In Review |
| `_Rows` | supporting measure, no metric | | |

MET-0004 (Share of spending opposing) has no measure, and MET-0005 covers `fec-archive`, which isn't on disk.

**R-060 for `fec` once these are signed and written,** the same on the fixture and on your catalog:

| Check | Result |
|---|---|
| 1. Every metric the catalog lists has a measure | 3 passed, **1 failed: MET-0004**. A true finding: the catalog promises a measure the model doesn't have |
| 2. Every link is one the catalog lists | 3 passed |
| 3. The formula fits the metric's type and unit | 3 passed (section 9) |
| 4. One measure per metric | 3 passed |

They differ elsewhere. The fixture also has Contoso's metrics and its deliberate failures; your catalog has no
`contoso-sales` record, so those lines are not checked there.

## 5. The FEC metric table (R-061)

**I recommend leaving FEC without one,** as the demo of the finding. It fails for a true reason, and the made-up Contoso
model already shows a pass. Adding one is the model developer's work, never Countersign's. If you want it later: a
two-column dbt seed (`METRIC_ID`, `METRIC_NAME`), `export_marts.py` writes it to Parquet, and you add the table in
Desktop. That is a new governed model with its own descriptions to sign, so it would be its own small step.

## 6. The link item

### 6.1 What is signed

As approved, one signed definition per measure. Its ID uses the lineageTag, so renaming the measure voids nothing:

```json
{"kind": "pbi_link", "item": "pbilink:fec:7f2b4a9f-7cba-4223-b28c-5b9dadea2350", "model": "fec",
 "lineage_tag": "7f2b4a9f-7cba-4223-b28c-5b9dadea2350", "catalog": "adce0b99",
 "metric": "ca0430c7-dc91-497e-bd0c-3d27145c3602", "classification": "business_metric"}
```

A supporting measure has `"classification": "supporting_measure"` and no `catalog` or `metric`. **Not covered:** the measure's
name, the metric's name, display ID and status, and the formula (the measure's own signature covers that).

### 6.2 R-057: one annotation, not two

The supporting choice goes in the **same** annotation, with a `classification` key:

```
		annotation Countersign_MetricLink = {"v":1,"catalog":"adce0b99","metric":"0b6f...0003","id":"MET-0003","signed":"sha256:9e41c0d2"}
		annotation Countersign_MetricLink = {"v":1,"classification":"supporting_measure","signed":"sha256:51d7aa03"}
```

A measure is one or the other, so one annotation can't contradict itself, and the writer is allowed to touch one line
instead of two. No key means a business metric; `v` stays 1. An annotation with both a metric and `supporting_measure` is
invalid, so not checked.

**A signed choice wins over the convention** (hidden, or in a Helpers folder) in the description rules, R-061 and the counts.
With no signed choice, the convention applies as today.

### 6.3 Signing

New options on `sign.py sign`; `status`, `verify` and `revoke` learn the new kind.

| Command | Does |
|---|---|
| `sign --link "<measure>" --metric MET-0003` | one link. `<measure>` is the item ID you already use (`pbi:fec:measure:...`); the stable ID comes from the newest read |
| `sign --link "<measure>" --supporting` | one supporting choice |
| `sign --batch --kind link --model fec` | every proposal in the model, shown in full, with `reviewed` and the typed count |
| `revoke "pbilink:fec:<lineageTag>"` | as for any item |

**What a batch proposes:** for each measure without a signed link, the metric whose display name is the same words (case,
spaces and underscores aside), among those the catalog lists for that model. A measure that is supporting by the convention
is proposed as supporting. Nothing else is guessed and no AI is involved: a measure with no match, or two, is listed as
"no proposal: sign it on its own with --metric".

```
Batch: 4 links in fec, catalog adce0b99, read 20261230T101500Z
  1  Total Independent Expenditures      -> MET-0001 Total independent expenditures (Approved)
  2  Independent Expenditures Opposing   -> MET-0002 Independent expenditures opposing (Approved)
  3  Candidates Targeted                 -> MET-0003 Candidates targeted
       note: In Review in the catalog. A link doesn't need an approved metric
  4  _Rows                               -> supporting measure, no metric (hidden, in Helpers)
Under each line: the measure's formula, its signed description, and the metric's definition from the catalog.
Type reviewed, then the count:
```

**Signing refuses when:** the model isn't public (Contoso can't be signed), the signer isn't the model's owner or has no
allowed role, the measure has no lineageTag or shares one, the read is missing, older than `catalog.max_age_hours`,
incomplete or a stand-in, the metric isn't in it, or anything changed between the screen and the write. **It warns when** the
catalog doesn't list the metric for this model, another measure already links to it, or its status is retired or not in the
map (Rejected). Items with a warning are left out of a batch until you add them with `--include`, as in C6b.

### 6.4 Statuses

| Status | Means |
|---|---|
| `LINK SIGNED` | signed, and the model's annotation matches |
| `LINK NOT IN MODEL YET` | signed, no annotation in the file: run `apply_model.py` |
| `LINK CHANGED IN MODEL` | the annotation names something other than what was signed |
| `LINK NOT SIGNED` | an annotation nobody signed, or whose signature was revoked |
| `LINK NOT CHECKED` | no such measure any more, a shared or missing lineageTag, another catalog's key, no usable read, or the metric isn't in the catalog |

Only the first counts as signed and in place. `LINK CHANGED IN MODEL` counts as an edited item in `verify`, as a changed
description does today. `status` also counts visible measures with no link and no choice.

**The catalog's status never matters to a link.** Signing doesn't wait for it, and Countersign never changes it:

| In the catalog | The link | The ending |
|---|---|---|
| Approved, In Review, Draft | signed; the status is a note | as usual |
| Rejected (not in the map) | signed; note "status Rejected isn't in the map: not checked" | as usual |
| Deprecated | signed; note "retired in the catalog: consider revoking" | as usual |
| No display ID yet | signed | not checked: there is no ID to write |
| No longer there | not checked, with the last read that had it | left alone until you revoke the link |

## 7. The metric ending

### 7.1 One split, used everywhere

`split_ending(text)` gives the body and the ending. Every reader of a description uses it:

| Place | Change |
|---|---|
| `status`, `verify`, Status screen, writer | compare the **body** with the signed text; report the ending on its own line |
| Rubric (`scan_model.py --checks`) | judges the body only, so an ending can't help a short text reach 60 characters |
| AI request, same-model evidence, evidence re-check, draft staleness | the body only. No ending ever goes to AI |
| Drafts, hand-edited ones included | a text that ends like an ending is refused |
| `sign.py sign --from-model` | signs the body and shows the ending apart, "not part of what you sign" |

**`sign.py` refuses a body that ends like an ending,** in a draft or after the split (two endings in a row): "the text ends
like a metric ending; leave it out, Countersign adds it from the signed link".

The template is a new setting, `catalog.ending: "Metric: {name} ({id})"`, after one blank line. Only `{name}` and `{id}`, each
exactly once. A name or ID with a line break, or a withheld one, makes no ending: not checked.

### 7.2 What `status` says

| The model holds | Description | Ending line |
|---|---|---|
| body + the right ending | `IN MODEL` | metric ending in model |
| body only, link signed | `IN MODEL` | **metric ending missing** |
| body + another ending | `IN MODEL` | **metric ending out of date** (both shown) |
| body + an ending, no signed link | `IN MODEL` | **metric ending without a signed link** |
| anything else | `CHANGED IN MODEL` | not checked: the description changed |
| any of these, with no usable read | unchanged | not checked: no catalog read in the last 24 hours |

These lines are reported as "not in the model yet" is today, and never count as passed. The Status screen gets a "Metric
links" group with the same words and counts per model.

### 7.3 A rename, step by step (made up)

The catalog renames MET-0001 to "Total outside spending", and you run a new read.

`sign.py status --model fec`, before the write (the Status screen says the same):

```
  IN MODEL         pbi:fec:measure:Independent Expenditures:Total Independent Expenditures  by <signer> on 2026-12-16
                     metric ending out of date: the model says "Total independent expenditures (MET-0001)",
                     the catalog says "Total outside spending (MET-0001)"
  LINK SIGNED      pbilink:fec:09112ee9-d2a0-490b-a282-3fc22d99fe65 -> MET-0001 Total outside spending
```

`apply_model.py --model fec`:

```
Dry run: 1 measure in 1 file. Endings: 0 to add, 1 to replace, 0 to remove. Links: 0 to add, 0 to replace, 0 to remove.
  -	/// Metric: Total independent expenditures (MET-0001)
  +	/// Metric: Total outside spending (MET-0001)
Nothing written. To write: add --write
```

After `--write`: "metric ending in model". No signature moved and nothing was signed again. If only the display ID changes, the
annotation's `id` is out of date too, and the same write replaces both.

**On the committed demo,** the fixture keeps the old name, so a renamed ending would fail CI. Do the rename as a demo: read, look
at `status` and the dry run, then rename back. For a rename you mean to keep, tell me and I change the fixture in the same commit.

## 8. The writer and undo (`apply_model.py`)

Same command and safeguards as C7: dry run by default, `--write` with a typed count (**measures**, not lines), a backup, the
write log, and stops for an open Desktop, CI, a changed ledger, or a signer who isn't the owner. New:

| Case | What it writes |
|---|---|
| Link signed, body in the model | the ending and the annotation |
| Link signed, body missing or unsigned | the annotation only; "the ending waits for a signed description" |
| Link signed, body changed in the model | nothing for that measure, and says why |
| Supporting choice signed | the annotation only |
| Link revoked | removes its ending and annotation |
| An ending or annotation nobody ever signed | listed; removed only with `--include "<measure>"` |
| No usable read, a stand-in read, or the metric is gone | endings are left alone ("not checked"); descriptions still write |

**Where it goes.** The ending is two `///` lines under the body. The annotation goes at the end of the measure's block, after a
blank line, as Desktop places its own. The scratch copy read back correctly, and only the changed measure's status moved.

**The proof before a file is replaced,** in memory, is C7's, widened by one line:

1. leave out the `///` blocks and the one `Countersign_MetricLink` line of the listed measures (with the blank line before it,
   if the writer adds or removes that): the rest is byte for byte the same;
2. read again by the C5 reader: each listed measure has its signed body, expected ending and expected link, and nothing else
   about the model changed;
3. the file is still under `model_source.max_file_kb`.

Desktop's own annotations are never touched. If one of these fails, nothing is written.

**Undo** puts back each measure's `///` block and annotation as they were, unless either changed since. Undoing a write doesn't
revoke a signature: `status` then says "metric ending missing" and "not in the model yet".

**The write log** (`governance/model_writes.jsonl`) gains hashes of the body, the ending and the annotation, before and after.
Never a text. Its three existing lines stay valid. It isn't the ledger.

### How the checks learn what is signed

A new module, `countersign_core/pbi_links.py`, joins the ledger, the models and the newest read. It is on the person side: no AI
script may load it. `scan_catalog.py --checks` and `scan_model.py --checks` call it from one named function each and pass
plain results on; reading the catalog or a model never loads it.

**Two new lines, and one change:**

| Line | Passes | Fails |
|---|---|---|
| `catalog.link.signed` (R-056) | the link or choice is signed and in the model | an annotation nobody signed, or that differs from the signed one; signed but not in the model |
| `catalog.link.ending` | the ending is right | missing, out of date, or without a signed link |
| `catalog.coverage.unlinked_metric` (check 1) | now only a **signed** link in the model counts | |

Checks 2 and 4 keep looking at every link found, signed or not, because they look for mistakes. The effect on Contoso: MET-0101
now fails check 1, because its links are hand-written.

## 9. Check 3: does the formula fit the metric?

Automatic part only, from two facts the catalog gives and two the model gives. It never judges the words, and never uses AI.

| Compared | Passes | Fails |
|---|---|---|
| Metric type with the formula's outermost calculation | SUM with `SUM`/`SUMX`; COUNT with `COUNT`, `COUNTA`, `COUNTROWS`, `DISTINCTCOUNT`; AVERAGE, MIN, MAX alike; RATIO or PERCENTAGE with `DIVIDE` or `/` | the formula is clearly another type |
| Unit with the format string | DOLLARS with a currency format; PERCENTAGE with `%`; COUNT with a whole number | the format clearly says another unit |

- `CALCULATE([Other Measure], ...)` follows the other measure, at most ten steps and never in a circle.
- Sums added or subtracted from each other are still a sum.
- **Anything else is not checked, with why:** variables, `IF`, `SWITCH`, iterators over a mixed formula, a type or unit not in the
  table, no format string. AVERAGE against a `DIVIDE` is also not checked: many averages are written that way.
- One part failing fails the line. One part not checked, with the other fine, is not checked.

Findings name the types, never the formula.

| Measure | Metric | Result |
|---|---|---|
| FEC's three | MET-0001 to 0003 | 3 passed |
| Contoso `Net Revenue`, `Order Count` | MET-0101, MET-0109 | 2 passed |
| Contoso `Margin %` | MET-0101 Net revenue | **failed**: a ratio linked to a SUM; a percentage linked to DOLLARS |

The setting `catalog.checks.definition_fit` becomes a real switch, `true` in the demo and template. **Whether the definition's
words match the formula stays with a person:** a reserved line, `catalog.coverage.definition_words`, always "not built" and out
of the roll-up. When you sign a link, the screen shows the formula beside the definition.

## 10. Catalog definitions as evidence (R-024)

- **Which:** for a measure whose model file holds a valid link, that metric's description, calculation and exclusions, as
  `catalog:MET-0001` (or the stable ID when it has no display ID). First in the list, ahead of dbt.
- **As what:** the existing kind `evidence`, at the level in `catalog.sensitivity`. Public only, for a public model only.
- **Policy fingerprint: stays `6b3e75fe035a4aeb`.** No new kind and no new detector. `catalog.sensitivity` sits outside the
  fingerprint, so the demo's value (`public`) is pinned in `policy_baseline.py`, like the model levels.
- **How the AI side gets it:** a narrow module, `countersign_core/catalog_evidence.py`, returns the metric's ID, name and those three
  texts from a saved read. Never owners, reviewers, notes, tags or a withheld value. It can't reach the catalog or the ledger.
- **The AI side can't read the ledger,** so it can't prove a link is signed. It relies on the annotation being well formed. The
  review screen (person side) does check, and marks evidence from an unsigned link "link not signed".
- **No catalog evidence** when the read is too old, incomplete or a stand-in. The dry run says so, and drafting goes on.
- **dbt metrics** (`draft_metric.py`, the MCP server) don't get it in C8c. Nothing signed joins a dbt metric to a catalog metric
  yet; matching by name would be a guess. So **Claude Desktop needs no restart**.

## 11. Not checked, never a quiet pass

| Case | Shows |
|---|---|
| No read, too old, incomplete, or the metrics part is missing | links, endings and checks 1 to 4 not checked, with why |
| The annotation isn't valid JSON, has an unknown key, or two annotations on one measure | that link not checked |
| The measure is gone, has no lineageTag, or shares one | that link not checked |
| The metric is gone, or the link names another catalog | that link and its ending not checked |
| The description changed since signing | its ending not checked |
| A formula, type, unit or format the rules can't read | check 3 not checked |
| The ledger can't be read or doesn't verify | every line that needs a signature not checked |

## 12. Safety checks, tests, docs

**Safety checks: 7 new, 5 changed**

| New (commit) | Proves |
|---|---|
| Links are signed by people only (1) | `pbi_links` is a person-side module; no AI script or MCP tool reaches it |
| A stand-in or old read signs nothing (1) | refused before the screen, and nothing is appended |
| `--metrics` names no person (1) | and prints no description, with the fixture's planted people |
| Only the ending and the one annotation change (2) | byte comparison on copies of both models, CRLF and LF |
| No ending reaches AI (2) | a model with endings: none in a request, evidence or draft |
| An ending never hides a changed body, or voids a signed one (2) | every row of 7.2 |
| Catalog evidence is public and nameless (3) | restricted, withheld and non-public texts never built into a request |

**Changed:** "only description lines change" (allows the one annotation line); the reserved definition-fit check (now the
words line); "no AI script loads a catalog module" (now: only `catalog_evidence` and the store it reads); "a catalog
read never reaches the ledger" (still true for reads; `--checks` may read the ledger, in one function, and must leave it
unchanged); findings name no person or formula (covers the new lines).

**Tests (all offline, in throwaway projects):**

- *Commit 1:* the definition and ID; single and batch signing; every refusal and warning; proposals (match, none, two); revoke and
  sign again; duplicate lineageTags; statuses; all 100 ledger entries still verify; `catalog.id` set and `null`.
- *Commit 2:* every row of 7.2; the split (Desktop joins lines, an ending in the middle, two endings, another template);
  `--from-model` with an ending; add, replace, remove, undo; a measure with and without other annotations; first and last in the
  file; a revoked link; **none of the 45 signed descriptions ends like an ending**.
- *Commit 3:* one test per row of section 9's tables; a circular measure; evidence order and levels; pinned policy fingerprint.
- *Commit 4:* the FEC model's pins, and the fixture's rows.

**Docs:** a new `docs/metric_links.md` (for a non-technical reader), `docs/catalog_checks.md`, `docs/model_drafting.md`,
`docs/model_checks.md`, both setup docs, the fixture READMEs, `docs/plans/catalog.md` (the "8 bytes" sentence and what this
plan changes), `docs/plans/connectors.md`, `CLAUDE.md`, and the comments in `organization.yml` and its template.

## 13. Your run (commit 4)

After commits 1 to 3. I never run steps 1, 3, 6 or 8.

**1. Read your catalog and give me the IDs.** In your local `organization.yml`, `governance_catalog` is `openmetadata`; keep that
change out of the commit.

```powershell
python scripts\scan_catalog.py --read --live
```

```powershell
python scripts\scan_catalog.py --metrics
```

Paste the five IDs. **2.** I put them in the fixture, run the tests, and tell you to go on.

**3. Sign the four, dry run first.**

```powershell
python scripts\sign.py sign --batch --kind link --model fec --signer <your signer ID> --dry-run
```

```powershell
python scripts\sign.py sign --batch --kind link --model fec --signer <your signer ID>
```

Expect 3 links and 1 supporting choice. Type `reviewed`, then `4`. If you prefer one at a time:

```powershell
python scripts\sign.py sign --link "pbi:fec:measure:Independent Expenditures:Candidates Targeted" --metric MET-0003 --signer <your signer ID>
```

**4. Check, then dry run the write.** `status` should show 4 "not in model yet" and 3 endings missing.

```powershell
python scripts\sign.py status --model fec
```

```powershell
python scripts\apply_model.py --model fec
```

Expect **4 measures in 1 file: 3 endings and 4 annotations to add, 14 lines added, none removed.** Read the diff.

**5. Close Desktop. 6. Write,** and type `4`:

```powershell
python scripts\apply_model.py --model fec --write
```

**7. Desktop checklist** (also goes in `docs/setup/powerbi-desktop-fec.md`):

- [ ] Before opening Desktop, tell me the write is done. I keep a scratch copy of the table file to compare with.
- [ ] Open `powerbi\FEC.pbip`. It opens with no error or upgrade message.
- [ ] In Model view, click each of the three measures. The description ends with a blank line, then `Metric: ... (MET-000n)`.
- [ ] `_Rows` has its old description and no ending.
- [ ] Change nothing. Save, then close Desktop.
- [ ] `sign.py status --model fec`: 45 `IN MODEL`, 4 links signed, 3 endings in model.
- [ ] `scan_model.py --checks --where FEC`: 59 passed, 0 failed, 0 not checked.
- [ ] `git diff --stat powerbi` lists only `Independent Expenditures.tmdl`.

**If Desktop changed the annotation:** spacing or quoting inside the JSON is fine, since the reader compares its values. If it
drops or alters a value, `status` says so. Stop there; we undo and look for another form before committing.

**8. Optional: try a rename** (section 7.3). OpenMetadata's own workflow may refuse an edit for a moment, or move the metric's
status. That doesn't touch the link. Rename it back afterwards.

**9.** I pin the new fingerprint and rows, run the pipeline once, and commit when you say so.

## 14. Commits

| Commit | Contents |
|---|---|
| **1. The link and its signature** | `catalog.id`, the fixture's FEC metrics, `--metrics`, `pbi_links.py`, signing, batch, revoke, statuses, the Status screen, R-057's choice, `catalog.link.signed`, check 1 on signed links |
| **2. The ending and the writer** | `catalog.ending`, the split everywhere, `sign.py`'s refusal, `catalog.link.ending`, `apply_model.py` write, replace, remove and undo |
| **3. Check 3 and evidence** | section 9, `catalog_evidence.py`, the pinned catalog level |
| **4. The real run** | the real IDs in the fixture, your four signatures and their snapshots, the written model file, the write log, the pins |

One full pipeline run before each commit, and only when you ask for the commit. Named files only: never your local
`organization.yml` adapter change, `Requirements/`, or your note in `docs/plans/service_scan.md`.

## 15. Risks

1. **Desktop may rewrite or drop the annotation.** The biggest unknown. We find out in step 7, before anything is committed; the
   signature doesn't depend on it, and undo restores the file.
2. **The fixture and your catalog can drift apart.** A deleted and recreated metric gets a new ID, so its link becomes "no longer
   in the catalog" and has to be signed again. Keep your Docker volume (never `docker compose down -v`).
3. **The writer touches more than descriptions for the first time.** The proof in section 8 is the guard, on bytes, before the
   file is replaced.
4. **Signed links stay in the ledger for good,** the real metric IDs included. They're random, but they can't be taken back.
5. **Check 3 can call a good measure wrong.** It fails only on a clear mismatch, and the switch turns it off.

## 16. Questions for you

1. **Which catalog do the FEC links point at?** I recommend **the fixture mirrors your five FEC metrics with the same IDs, and
   both catalogs share one name through `catalog.id: demo`** (section 3). It puts five random IDs from your local catalog in
   git.
2. **The mapping?** I recommend **MET-0001, MET-0002 and MET-0003 to the three visible measures, and `_Rows` as supporting**
   (section 4). MET-0004 stays a failure of check 1, because no measure exists for it.
3. **A metric table for FEC?** I recommend **no: leave R-061 failing as the demo** (section 5).
4. **Where does the supporting choice live?** I recommend **the same annotation, with a `classification` key** (section 6.2).
5. **Batch signing from exact name matches?** I recommend **yes**: same words only, no AI, everything else signed one at a time
   (section 6.3).
6. **Does an unsigned link count for check 1?** I recommend **no**. It makes Contoso's MET-0101 fail, which is right: nobody
   signed its links (section 8).
7. **Refuse the made-up catalog for signing, writing endings and evidence?** I recommend **yes**, outside test projects. You then
   need a live read less than 24 hours old whenever you sign a link or write an ending (section 3).
8. **Check 3 fails on a clear mismatch, or only notes it?** I recommend **fails**, with everything unclear not checked
   (section 9).
9. **Catalog evidence for Power BI drafts only?** I recommend **yes**, leaving dbt metrics until something signed joins them to the
   catalog (section 10).
10. **Four commits, in this order?** I recommend **yes** (section 14).
