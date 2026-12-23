# Plan: the governance catalog (Connectors C8)

Status: **approved by the owner on 2026-12-17, as written, with all 12 recommendations** (yes to the `pbi_link` kind
value; yes to `localhost` and `127.0.0.1` on port 8585 for C8b). Written against `e84e882`. Four additions from the owner:

1. **C8c, `--from-model`:** when the description in the model already ends like a metric ending, split the ending off,
   sign only the body, and show the ending on its own line.
2. **The setup doc pins OpenMetadata 2.1.2** (released 2026-12-16). From 2.1.0, Metrics are a full entity and the Draft,
   In Review and Approved stages are shared across entities, so the native status is tried before any custom property.
   C8b confirms it. The fixture's OpenMetadata shape therefore carries the status natively (section 6.3).
3. **The setup doc binds every published port to 127.0.0.1** (8585, 8586, 8080 for Airflow, 9200 and 9300 for
   Elasticsearch, and the database's), and changes both default passwords (OpenMetadata's admin and Airflow's admin).
   Windows needs WSL 2 with Ubuntu.
4. **C8a's tests include the 45 signed FEC descriptions:** none of them ends in the metric-ending pattern.

**C8b has its own plan,** `docs/plans/catalog_openmetadata.md` (approved 2026-12-19, with the owner's answers to
questions 2 and 4). **Its commit 1 is built:** the read-only client for the owner's local OpenMetadata, the dry run,
`--compare-fixture`, and the record-only R-061 line (`catalog.model_shell`).

**C8c has its own plan too,** `docs/plans/catalog_links.md` (approved 2026-12-21 with all ten recommendations). **Its commit 1 is
built** (the link and its signature), and so is **commit 2** (the metric ending and its writer). It changes section 5 below in three ways: the catalog key comes from `catalog.id`, the
supporting choice is signed with a `classification` in the same annotation, and `signed` holds 8 hex characters.

**C8d and C8e have one plan,** `docs/plans/catalog_writes.md` (approved 2026-12-22 with all twelve recommendations). **All four commits are
built, the owner's real run included, so C8 is done.**

**C8a commit 1 is built.** Built differently from the text below:

- The `catalog:` block arrives in steps, so no setting is there before something reads it: commit 1 adds `sensitivity`,
  `fixture_shape`, `metric_id`, `statuses`, `certified_by`, `certified_attribute`, `attribute_map`, `metric_table`
  (moved, still recorded only), `coverage` and `asset_types`; commit 2 adds `keep_runs` and `max_age_hours`; commit 3
  adds `checks`; C8c adds `ending`.
- `coverage` has a third key, `model_key`: the field on a model record holding Countersign's model key (a model is
  matched by that, never by its name). `asset_types` names Collibra's asset types for a metric, a term and a model.
- An attribute map entry is `{name, rule, filled_by}`; `rule` is `required`, `optional` or `required_for_ratios`.
- People are never kept, not even as restricted values: only `user:` or `team:` and a hash of the catalog's ID for them.
  A text with a person inside is withheld (not kept), with the pattern that matched.
- The Collibra shape's field names for the fixture are in `fixtures/catalog/contoso/collibra_settings.json`.
- The metric ending's pattern (from C8c in `metric_ending.py`) is built now, so the 45 signed FEC descriptions are tested
  against it (addition 4).

**C8a commit 2 is built.** Built differently from the text below:

- The store reuses the Service scan's (`scan_store`, `where=scans/catalog`): pruning groups reads by adapter and
  `catalog_key`, and the catalog has its own lock (`scans/catalog/.lock`). A read's run ID always sorts after every saved
  read, even two reads in one second, so "the newest read" is never the wrong one.
- `previous/` holds only the OpenMetadata shape (`previous/openmetadata/`). `scan_catalog.py --read --fixture-previous` reads
  it, so the next `--read` shows the changes: MET-0101's description changed, Repeat customer rate added, MET-0109's
  version moved alone (a note).
- A part not fully read in either read is not compared (never reported as items removed).
- `--read` prints the status words not in the map (the settings need them); every other line is counts only.
- The pipeline and CI run `scan_catalog.py --read --if-configured`, the only catalog line in each.

**C8a commit 3 is built, so C8a is done.** Built differently from the text below:

- The checks are worked out each time (`--checks` and the Status screen), never saved; `--expect-fixture` compares every
  row except the R-063 notes, which depend on the reads saved before. The expected file includes the FEC model's rows.
- No `catalog.model_shell` line: a catalog record with no model on disk (Contoso Finance) shows R-061 and R-060 check 1
  not checked with the reason. The fixture's Contoso Finance lists no metrics.
- R-059 applies from in progress on: a candidate (still being defined) has nothing to check, like a retired metric.
- `catalog.checks` has no `status` switch: R-052 always runs. A link's `signed` may be null (a hand-written link).
- The results: 19 passed, 6 failed, 7 not checked, 3 nothing to check (section 11's numbers were made up). Failed:
  MET-0103 unlinked, `Order Count`'s link, MET-0101 from two measures, the FEC model's metric table, MET-0106's
  denominator, MET-0103's description. The made-up model's own checks move to 29 / 15 / 3 / 14 and its fingerprint to
  `cb80b6d644d0f45d`.

**To build in C8b (the owner, 2026-12-18):** bring back the catalog-only "model shell" finding for R-061: a catalog
model record that lists metrics but has no metric table fails, even when the model isn't on disk (it needs the record to
say whether it has a metric table; confirm what OpenMetadata 2.1.2 records). Give the fixture's Contoso Finance record
metrics and no metric table, so it shows.

C8 connects Countersign to a governance catalog. Countersign reads what the catalog says about metrics (IDs, names,
definitions, owners, statuses, required attributes, which models cover them) and, only after the owner signs, writes
back signed definitions, new Candidate metrics and the measure-to-metric link. Collibra is the first real catalog and
sits behind the same adapter as OpenMetadata, which stands in for it in the public demo (R-050).

This plan gives the whole of C8 in outline (section 3) and only its first part, **C8a**, in detail.

**The short answers:**

- **The metric ending:** design B. The description you sign is the body only. Countersign builds the ending
  ("Metric: Net revenue (MET-0101)") from the signed link and the catalog's current name. A missing or out-of-date
  ending is its own finding, never "changed in model" (section 4).
- **No fingerprint and no ledger format changes** for the ending or for C8a. The link (C8c) adds one new value of the
  existing `kind` field, `pbi_link`, and no new field or schema version. I still ask before building it (question 3).
- **C8a sends nothing to AI and reaches no network**, so the policy fingerprint stays `6b3e75fe035a4aeb`.
- **One change to your split:** a real read of your local OpenMetadata comes right after C8a (as C8b), before links and
  writes are built on top of it. The fixture's shapes are written from documentation I can't check today (no network
  while planning), and C2 showed what a real answer corrects (section 3).
- **The adapter setting already exists:** `adapters.governance_catalog` (`none` built, `collibra` later). I keep that key
  rather than add `adapters.catalog`, and add `fixture` and `openmetadata` to it.

## 0. What I found

```
git log --oneline -5
e84e882 Write the 42 signed FEC descriptions into the model (Connectors C7, commit 3)
8236f21 Sign the 3 FEC measures described in the model, and update the AI reports
3a92079 Write signed descriptions into the Power BI model files (Connectors C7, commit 2)
11cb4c1 Show whether signed text is in the model, and sign existing descriptions (Connectors C7, commit 1)
0e494bc Fix what the first real FEC drafting run showed

git status --short
 M docs/plans/service_scan.md          <- your note; stays out of every commit
```

Counts, from queries on 2026-12-17 (offline):

| Query | Result |
|---|---|
| `scan_model.py --checks` | FEC: **59 passed, 0 failed, 0 not checked**, 49 nothing to check. Contoso (made up): 28 passed, 15 failed, 3 not checked |
| `sign.py status --model FEC` | **45 Power BI items, all `IN MODEL`** (3 measures signed from the model, 42 in batches) |
| Ledger | **100 lines** in `governance/signoffs.jsonl` |
| Unit tests | **1,379 passed** (`unittest discover`, offline, 593 s) |
| Safety checks | **149 of 149** pass |
| Rubric | **8/8**; 5 of 5 metrics usable by the AI |

What is already there for the catalog, all recorded only (nothing reads it):

- `adapters.governance_catalog: none` (built: `none`; later: `collibra`).
- `toggles.separation_of_duties`, `toggles.built_in_catalog` (R-092), both must stay at their defaults.
- `conventions.metric_table: {name: null, id_column: null}`, `conventions.catalog_statuses: {}` (shaped as *Countersign
  status -> catalog status name*, which is the wrong way round for R-052; section 6.3), `conventions.catalog_attribute_map: {}`.
- `ai_policy.yml` already lists `evidence` as a content kind ("cited passages: dbt docs, database comments, reference
  documents, MCP sources"), and an empty `mcp_sources` with a commented catalog example.
- The TMDL reader keeps `annotation Name = value` lines as child objects but uses none of them, and no fingerprint
  covers annotations (`pbip_model.py`, `_measure_definition`). The FEC files already carry Desktop's own annotations
  (`PBI_FormatHint`, `SummarizationSetBy`).

## 1. Expected numbers

| | Now | C8a commit 1 | C8a commit 2 | C8a commit 3 |
|---|---|---|---|---|
| Unit tests | 1,379 | about +45 | about +40 | about +60 (about 1,525) |
| Safety checks | 149 | +3 (new group `catalog`) | +3 | +3 (158) |
| Rubric | 8/8 | 8/8 | 8/8 | 8/8 |
| Policy fingerprint | `6b3e75fe035a4aeb` | same | same | same |
| FEC model fingerprint | `4b4e013c76103986` | same | same | same |
| FEC model checks | 59 / 0 / 0 / 49 | same | same | same |
| Made-up model fingerprint | pinned | same | same | **moves once**: a `Metrics` table is added (section 7) |
| Made-up model checks (`expected_checks.json`) | 28 / 15 / 3 | same | same | moves: the new table's rows (pinned when built) |
| `expected_rules.json` (Service) | 106 rows | same | same | same |
| Ledger | 100 | 100 | 100 | 100 |

- **Why the policy fingerprint stays:** C8a sends nothing to AI. The fingerprint covers `ai_policy.yml` and the
  `sensitivity` block only; the catalog's level is a new key in the new `catalog:` block, outside it, pinned like the
  model levels (`policy_baseline.py`, section 9).
- **Why the FEC numbers stay:** R-061 (no metric table) runs in the new catalog checks, not in `scan_model.py --checks`,
  so the FEC model checks stay at 59 passed. The catalog checks report the FEC model on their own lines.
- **The link annotations in the made-up model** (section 7) move no fingerprint, because no fingerprint covers annotations
  and C8a keeps it so. Only the added `Metrics` table moves the made-up model's.

## 2. Where this sits in the requirements

| Requirement | After C8a | Later in C8 |
|---|---|---|
| R-049 catalog adapter, attribute map | partly built: the interface, read side, attribute map, capabilities; fixture with OpenMetadata and Collibra shapes | C8b real read; C8d writes |
| R-050 open catalog stands in | partly built: the OpenMetadata shape on the fixture | C8b your local OpenMetadata |
| R-052 status map | partly built: the map, unknown statuses not checked | C8d reads status back after a submit |
| R-060 four consistency checks | partly built: checks 1, 2 and 4, and since C8c commit 3 the automatic part of check 3; whether the words fit stays with a person | C8c: check 3's automatic part, signed links |
| R-061 models missing a metric table | partly built: found from metadata, listed | C8c: the IDs each table should hold |
| R-059 required attributes | partly built: checked on what the catalog holds | C8d: required before a submit |
| R-053 weak catalog descriptions | partly built: found (rubric's metric rules) | signed text is written since C8d commit 2; AI drafts for the catalog since C8d commit 3 (`draft_catalog.py`) |
| R-063 direct edits in the catalog | built: "changed in the catalog since the last read", and since C8d commit 2 "changed since Countersign wrote it" (`catalog.entry.held`) | done |
| R-024 catalog first as evidence | built in C8c commit 3, for a public model's Power BI drafts | C8c (section 9) |
| R-056 signed link, R-057 saved choice | not yet (read only: links found in the model) | C8c |
| R-058 metrics from measures | built in C8d commit 3 (`review_catalog.py match` and `shell`, `apply_catalog.py`) | C8e: the owner's real run |
| R-019, R-020 who approved | partly built: counted on made-up answers (C8d commit 3) | the live call needs the owner's yes |
| R-092 built-in catalog | not touched; `none` keeps working and the capabilities record keeps the door open | after C8 |

## 3. The whole of C8

| Part | What it builds | What it proves | Days (mine) |
|---|---|---|---|
| **C8a** The adapter and reading, offline | The catalog interface with a capabilities record; settings (status map, attribute map, metric table, catalog level); the fixture catalog in OpenMetadata's and Collibra's answer shapes; `scan_catalog.py --read` and a saved snapshot in `scans/catalog/`; the catalog checks (R-061, R-060 1/2/4, R-059, R-053, R-063, unknown statuses) on the fixture and on FEC | One interface reads two catalogs' shapes into the same result; nothing from a read reaches AI or the ledger; anything the catalog can't answer is "not checked" | 4 to 5 |
| **C8b** Your local OpenMetadata, read only | The read-only OpenMetadata client (localhost only, after your yes), the bot token in `.env`, a dry run, `--compare-fixture` (shapes only, as C2), `docs/setup/openmetadata-local.md`; then your run, and the fixture corrected to the real shapes. **Done 2026-12-21** (`docs/plans/catalog_openmetadata.md`) | The fixture matches a real OpenMetadata, so C8c and C8d build on real shapes | 1.5, plus your setup (about an hour) |
| **C8c** The link and the metric ending | `pbi_link` items (signed through `sign.py`, you run it), the annotation, design B's ending in `status`, the Status screen and `apply_model.py` (write, undo, revoke); R-057's saved choice; R-060 check 3 (automatic part); catalog definitions as drafting evidence (R-024) | A rename keeps the link; a catalog rename makes only the ending out of date; no description signature is voided | 4 to 5 |
| **C8d** Writing to the catalog | `apply_catalog.py`: dry-run diff, read-back before each write, write log, undo; signed definitions, Candidate shells, submit to the catalog's workflow, status read back; Collibra's write payloads on recorded answers; same-person-signed-and-approved record | Nothing reaches a catalog without a current signature; Countersign never sets a status. Plan: `docs/plans/catalog_writes.md` | 5 to 6 |
| **C8e** Your real write | You run the writes against your local OpenMetadata; I commit the logs and pins | The whole loop on a real catalog, measure first (the R-050 decision: a metric created from a measure) | 1, plus your run |

About 16 to 19 working days of mine, tests and pipeline runs included (the unit tests alone take about 20 minutes a
run). Each part gets its own plan and your approval; C8b's needs your yes on the network address first.

**Why this order, and the change from yours:**

1. **Real read right after C8a (C8b).** I can't check OpenMetadata's or Collibra's documentation now, so the fixture's
   answer shapes come from what I know. C2 showed that one real answer corrects a fixture (person IDs, `userType`,
   undocumented fields). Links (C8c) and writes (C8d) key on metric IDs, statuses and change stamps, so those should be
   real before anything is built on them. Your split had the real run last.
2. **The link before writes to the catalog.** The link lives in the model, and the measure-first path (R-058) needs a
   signed link before a Candidate is worth creating. C8c also settles the ending, the open item from C7.
3. **Collibra on recorded answers in C8a, C8c and C8d**, never a live client in C8. The parser and the write payloads are
   built and tested; the HTTP client waits for a real instance.

## 4. The first problem: the metric ending

The build spec says: once a signer signs a measure's link to a catalog metric, Countersign writes the link as an
annotation on the measure and adds the metric name and ID to the end of its description. C7 writes exactly the signed
text and calls anything else `CHANGED IN MODEL`.

### Two designs

**A. The ending is part of the signed text.** You see and sign "...after returns.\n\nMetric: Net revenue (MET-0101)".

**B. Two signed things.** You sign the body ("...after returns.") as today, and separately the link (measure to metric).
Countersign builds the ending from the link and the catalog's current name, with a fixed template.

| | A | B |
|---|---|---|
| Catalog renames the metric | the signed description is out of date; you re-sign a description you didn't change | only the ending is out of date; the next `apply_model.py` writes the new one; no signature changes |
| Link revoked | the description still names the metric; you re-sign the body without it | the ending is removed on the next write; the body's signature stands |
| Rubric | the ending counts toward the 60 characters, so "Total.\n\nMetric: Total spend (MET-0001)" passes | the body alone is judged |
| AI drafting | the AI would have to be kept from drafting the ending in a text that includes it | the AI never sees the ending's place; a draft that ends like one is refused |
| Signing order | the link must be signed before the description | either order |
| Complexity | none now, more later (renames, revokes) | a split rule and two statuses (below) |

**I recommend B,** as you leaned. A is simpler only until the first catalog rename.

### How B decides "in the model"

Text comparisons use C7's rule: every letter and mark must match, and any run of spaces or line breaks counts as one
space. With `body` the signed text, `ending` the ending built from the current signed link and the latest catalog read,
and `file` the description the model holds:

| The file holds | Description status | Ending line |
|---|---|---|
| body, blank line, ending | `IN MODEL` | ending in model |
| body + ending, line breaks differ (Desktop rejoined lines) | `IN MODEL` ("same words, different line breaks") | ending in model |
| body only, and a signed link exists | `IN MODEL` | **metric ending missing** |
| body, blank line, a text in the ending's pattern that isn't the ending | `IN MODEL` | **metric ending out of date** (shows old and new) |
| body + an ending, but no current signed link (never signed, revoked) | `IN MODEL` | **metric ending without a signed link** |
| anything else | `CHANGED IN MODEL` (as C7) | not checked: the description changed |

**The body still counts as signed in the three ending cases.** The ending is a finding on its own line in `status`,
`verify` and the Status screen, and `apply_model.py` fixes it. It never voids or hides the body's signature.

**The split.** The ending is recognised only at the very end, after whitespace, by the template's pattern: the template
`Metric: {name} ({id})` becomes "the text ends with `Metric: ` + anything without a line break + ` (` + an ID in the
catalog's ID pattern + `)`". The reader tries "body + ending" first (the exact expected ending), then the pattern. Text
in the middle of a description is never treated as an ending.

**A person types text that looks like an ending:**

- In the body before signing: `sign.py` refuses ("the text ends like a metric ending; leave the ending out, Countersign
  adds it from the signed link"). So a signed body never ends in the pattern, and the split is never ambiguous.
- In Desktop after signing, with no signed link: "metric ending without a signed link". It doesn't count against the
  body, but `apply_model.py` lists it and removes it only when you include it (`--include`).
- In Desktop after signing, with a link, but different from the ending: "metric ending out of date". The writer replaces
  it with the built ending; the dry run shows both.

**The template** is a setting with a fixed default (section 6.2): `"Metric: {name} ({id})"`, after one blank line. Only
`{name}` and `{id}` may appear. Changing the template makes every ending "out of date" until the next write; it voids
nothing. A name with a line break or control character is refused at read (not checked for that metric).

### What each part checks and drafts

- **The rubric judges the body only.** `power_bi_measures.description.min_length` (60) applies to the body.
- **AI drafts the body only.** The drafter's checks add one rule: a draft that ends in the ending pattern is refused
  ("the metric ending is added by Countersign"). The request never mentions an ending.
- **The ending is never signed text and never goes to AI.** Its name comes from the catalog read; its ID too.

### What you'd see (made up, under B)

Before, in `Sales.tmdl`:

```
	/// Revenue from completed orders, in US dollars, after returns. Excludes tax and shipping.
	measure 'Net Revenue' = SUM(Sales[Amount]) - SUM(Sales[ReturnAmount])
		formatString: \$#,0.00
		lineageTag: 6a1c0b9e-0000-4000-8000-000000000201
```

After you sign the link and run `apply_model.py --write` (C8c):

```
	/// Revenue from completed orders, in US dollars, after returns. Excludes tax and shipping.
	///
	/// Metric: Net revenue (MET-0101)
	measure 'Net Revenue' = SUM(Sales[Amount]) - SUM(Sales[ReturnAmount])
		formatString: \$#,0.00
		lineageTag: 6a1c0b9e-0000-4000-8000-000000000201

		annotation Countersign_MetricLink = {"v":1,"catalog":"c7a91e04","metric":"3f2b6c1e-0000-4000-8000-0000000000a1","id":"MET-0101","signed":"sha256:9e41c0d2"}
```

After the catalog renames the metric to "Net sales revenue", `sign.py status --model contoso-sales`:

```
  IN MODEL         pbi:contoso-sales:measure:Sales:Net Revenue  by sam-sample (Business Owner) on 2026-12-16
                     metric ending out of date: the model says "Net revenue (MET-0101)", the catalog says
                     "Net sales revenue (MET-0101)" (read 20261230T101500Z). The description is still signed.
                     To update it: python scripts\apply_model.py --model contoso-sales
  LINK SIGNED      pbilink:contoso-sales:6a1c0b9e-0000-4000-8000-000000000201 -> MET-0101 (Net sales revenue)
                     by sam-sample (Business Owner) on 2026-12-16; measure now named Net Revenue
```

Design A's version of the same case would be the same file, with the signed text holding all three `///` lines, and
status `IN MODEL` but "signed text names a metric the catalog has renamed: sign the description again".

### Rename, revoke, writer and undo (built in C8c)

| Event | Result |
|---|---|
| The catalog renames the metric | "metric ending out of date"; the link stays signed (its signature doesn't cover the name) |
| The catalog changes the metric's display ID | the same, "out of date", since the signature covers the stable ID, not the display ID (question 4) |
| The catalog deletes the metric | link "not checked: metric 3f2b... is no longer in the catalog (last seen in read ...)"; the ending stays until you revoke the link; R-060 lists it |
| You revoke the link | "metric ending without a signed link"; the next write removes the ending and the annotation (dry run first, you run it) |
| The measure is renamed in Desktop | the link follows the lineageTag; the description signature follows the C6 rule (a renamed item is a new item), as today |
| `apply_model.py` | writes, replaces or removes the ending lines and the annotation; never touches the body's lines when the body already matches. If Desktop joined the ending onto the body's line, it rewrites the whole `///` block from the signed body and the ending (the dry run shows it) |
| `--undo` | item by item as in C7: puts back the `///` block and the annotation as they were; anything saved in Desktop since stays |

**Every other line byte-identical**, the same proof as C7, widened by exactly one thing: the writer may add, replace or
remove the one `annotation Countersign_MetricLink` line (and the blank line before it, when it adds the first
annotation of a measure). Before it replaces a file, it checks in memory that, with description lines and that one
annotation line left out, old and new are identical, and that the reader reads back the expected body, ending and
link. Desktop's own annotations (`PBI_FormatHint` and so on) are never touched.

### Fingerprints and the ledger

| | Changes? |
|---|---|
| A signed description's fingerprint (C6 signed definition) | **No.** It doesn't cover the file's description, so a written ending voids nothing |
| The reader's item fingerprint and the model's content fingerprint (C5) | They cover the whole file description, so a written ending moves them, as C7's write did. Expected, and pinned after your real write. Their definition doesn't change |
| Annotations | Covered by no fingerprint today; C8a keeps it so. The link gets its own fingerprint in C8c |
| Ledger | No new field, no schema change. C8c adds the kind value `pbi_link` (question 3) |

## 5. Where the link lives (designed here, built in C8c)

**In TMDL,** one annotation on the measure, one line of compact JSON (Desktop keeps annotation values as written):

```
		annotation Countersign_MetricLink = {"v":1,"catalog":"c7a91e04","metric":"3f2b6c1e-0000-4000-8000-0000000000a1","id":"MET-0101","signed":"sha256:9e41c0d2"}
```

| Key | Meaning |
|---|---|
| `v` | the annotation's format, 1 |
| `catalog` | the catalog key: a short hash of `catalog.id`, the name the organization gives the catalog (C8c; before, of the adapter and address); never the address |
| `metric` | the catalog's stable ID for the metric (OpenMetadata's entity `id`, Collibra's asset ID), which survives renames |
| `id` | the display ID shown in the ending (section 6.2), for a person reading the file |
| `signed` | the first 8 hex characters of the link's signed fingerprint, so the reader can tell the annotation from an old or hand-made one |

No metric ID ever goes in DAX. The annotation name uses letters and an underscore only, like Desktop's own.

**What the link's signature covers** (its signed definition, whose SHA-256 is the ledger fingerprint):

```json
{"kind": "pbi_link", "item": "pbilink:contoso-sales:6a1c0b9e-0000-4000-8000-000000000201", "model": "contoso-sales",
 "lineage_tag": "6a1c0b9e-0000-4000-8000-000000000201", "catalog": "c7a91e04",
 "metric": "3f2b6c1e-0000-4000-8000-0000000000a1", "classification": "business_metric"}
```

- **Covered:** the model, the measure's lineageTag, the catalog key and the metric's stable ID. So a rename of the measure
  or the metric voids nothing, and pointing the measure at another metric does.
- **Not covered:** the measure's name, the metric's name and display ID (they go in the ending, from the latest read), the
  catalog's version or modified stamp (any catalog edit would void every link), and the DAX (the measure's own signature
  covers that: R-056, fingerprinted apart).
- **The item ID uses the lineageTag**, not the name, so it survives a rename. Two measures with the same lineageTag (a
  bad copy) make both links "not checked: two measures share lineageTag ...".
- **R-057's choice** rides in the same signed definition (`classification`). A supporting measure is signed with
  `classification: supporting_measure` and no `metric`, and gets no annotation link, only its saved choice (C8c's plan
  says whether that is a second annotation or a key of this one).

## 6. The adapter (C8a in detail)

### 6.1 The interface

A new plain module, `countersign_core/catalog.py` (no network, no Streamlit, nothing from the AI side), with the interface
and the parsers, and `countersign_core/catalog_fixture.py`, the fixture adapter. One interface, read only in C8a:

```python
class CatalogSource(Protocol):
    name: str                                    # "fixture", "openmetadata", "collibra"
    def capabilities(self) -> Capabilities: ...  # what this catalog can and can't do
    def catalog_key(self) -> str: ...             # short hash of the adapter and address; never the address
    def read(self, parts: Iterable[str]) -> CatalogRead: ...   # metrics, terms, models, stamps; each part with its state
```

`CatalogRead` holds, per part, `present`, `partial` or `missing` with why (the C1 parts record), and:

| Part | What it holds |
|---|---|
| `metrics` | stable ID, display ID (or none yet), name, definition, status (the catalog's word and its mapped meaning), owners by role (counted: people restricted), attributes by the attribute map, related terms, modified stamp, version |
| `terms` | business terms, kept apart from metrics: stable ID, name, definition, status, owners counted |
| `models` | the catalog's record of each Power BI model: stable ID, name, which model key it matches, which metrics it covers, whether the catalog says it has a metric table |
| `stamps` | per item: the catalog's own modified stamp and version, for "what changed since the last read" (R-063) |

**Capabilities.** Each adapter declares what it can do, and every check asks before it runs:

```python
Capabilities(metrics=True, terms=True, models=True, coverage=True, status=True,
             owners_by_role=True, stamps=True, workflow=False, write=False)
```

Anything a catalog can't do shows as "not checked: the catalog (onelake) holds no metric definitions", never a pass. In
C8a every adapter says `write=False`; C8d turns it on per adapter.

| Adapter | In C8 | metrics | terms | models / coverage | status | workflow | write |
|---|---|---|---|---|---|---|---|
| `none` | built (as today) | no | no | no | no | no | no |
| `fixture` | C8a | yes | yes | yes | yes | yes (recorded) | C8d (recorded) |
| `openmetadata` | read C8b, write C8d | yes (Metric entity) | yes (glossary) | see 6.4 | see 6.3 | see 6.3 | C8d |
| `collibra` | parser C8a, payloads C8d; no client | yes | yes | yes (relations) | yes | yes | payloads only |
| `onelake` (not in C8) | later | **no** | no | items only, no coverage | endorsement only | no | no |

### 6.2 Settings

`adapters.governance_catalog` gains `fixture` (built, the committed demo) and `openmetadata` (built in C8b); `collibra`
stays "later". The three recorded-only `conventions.*` keys move into a new required block, `catalog:`, because they
start being used. Both files change; the template starts empty where an organization must choose.

```yaml
adapters:
  governance_catalog: fixture              # Built: none, fixture (the made-up catalog in fixtures/catalog/, no
                                           # network). C8b: openmetadata (localhost only). Later: collibra

catalog:                                   # the governance catalog (Connectors C8; docs/catalog_checks.md)
  sensitivity: public                      # the level of what the catalog holds, for AI (C8c). Template: internal
  fixture_shape: openmetadata              # which recorded shape the fixture adapter reads: openmetadata or collibra
  keep_runs: 20                            # saved reads per adapter and catalog, in scans/catalog/
  max_age_hours: 24                        # an older read is not checked, never passed
  metric_id:                               # what goes in the metric ending as the ID
    from: attribute                        # id (the catalog's stable ID), name, or attribute
    attribute: Metric ID                   # when from is attribute
    pattern: '^MET-\d{4}$'                 # an ID that doesn't match is "no ID yet". Template: null (any text)
  ending: "Metric: {name} ({id})"          # C8c; after one blank line; only {name} and {id}
  statuses:                                # the catalog's status names -> what they mean to Countersign (R-052)
    Draft: candidate                       # one of: candidate, in_progress, accepted, retired
    In Review: in_progress
    Approved: accepted
    Deprecated: retired
  certified_by: status                     # status: "accepted" means certified; or attribute
  certified_attribute: null                # the attribute holding certification, when certified_by is attribute
  attribute_map: {...}                     # section 6.5. Template: the R-049 default map
  metric_table:                            # R-061, was conventions.metric_table
    name: null                             # any table name
    id_column: METRIC_ID                   # template: null (R-061 then not checked, with the reason)
  coverage:                                # where the catalog says which metrics a model covers (6.4)
    from: relation                         # relation, property or lineage
    name: covers                           # the relation type or property name
  checks:                                  # each switch true or false; the reserved one must stay false
    metric_table: true                     # R-061
    consistency: true                      # R-060 checks 1, 2 and 4
    definition_fit: false                  # R-060 check 3: reserved until C8c
    required_attributes: true              # R-059
    weak_descriptions: true                # R-053, through rubric.yml's metrics description rules
    changed_since_last_read: true          # R-063
```

The template's `statuses` ships the spec's generic three, `{Candidate: candidate, In Progress: in_progress, Accepted:
accepted}`; the demo maps OpenMetadata's words. "Returned for changes" is a workflow action, not a status, so it has no
entry: the metric stays `in_progress`, and in C8d the read-back sees the signature no longer counts.

### 6.3 Statuses: OpenMetadata and Collibra on the same map

A status line in `scan_catalog.py --read`:

```
Status map: 4 catalog statuses mapped (Draft -> candidate, In Review -> in_progress, Approved -> accepted,
Deprecated -> retired). Certified means: accepted. 1 metric has a status not in the map ("Under Legal Review"): not checked.
```

| Meaning | OpenMetadata (as far as I know) | Collibra (example process) |
|---|---|---|
| candidate | Draft | Candidate |
| in_progress | In Review (a reviewer has a task) | In Progress |
| accepted | Approved | Accepted |
| retired | Deprecated | an organization's own (Obsolete, Retired) |
| returned for changes | Rejected (a status there) -> map it to in_progress, or leave unmapped to see it as not checked | a workflow action; status stays In Progress |

**What I know about OpenMetadata, and can't check today.** Recent releases have a Metric entity (name, display name,
description, a metric expression, metric type, unit of measurement, granularity, related metrics, owners, reviewers,
domains, tags, custom properties), glossaries and glossary terms with the Draft, In Review, Approved, Deprecated and
Rejected statuses, governance workflows, and a Certification classification (tiers such as Bronze, Silver, Gold) that
any data asset can carry. Whether the lifecycle status also applies to Metric entities, not only glossary terms,
depends on the release. I plan for the newest release you install, pinned by its version number in the setup doc, and
C8b checks it. If metrics there have no lifecycle status, the demo uses one enum custom property on the Metric type
(`governanceStatus`: Draft, In Review, Approved, Deprecated), the adapter says `status: property`, and the map is the
same. Certification, in OpenMetadata, is naturally `certified_by: attribute` (its certification tag); in the
spec's Collibra process it is `certified_by: status` (Accepted).

### 6.4 Which metrics a model covers

The spec says the catalog learns it from its own scan of the model's metric table. In the demo, nothing scans the
table: you don't use OpenMetadata's Power BI connector (and I agree, section 12). So coverage is read from wherever the
catalog keeps it, as a setting:

- `relation` (Collibra; the fixture): a relation type between the model asset and the metric (name set per organization).
- `property` (OpenMetadata demo): a custom property on the metric listing model keys, which you fill in by hand, playing
  the part of the catalog's scan.
- `lineage` (OpenMetadata, if your release links metrics and dashboard data models by lineage): an edge between them.

A model record is matched to a model on disk by a model key the record carries (a property or attribute), never by
a name guess. No match is "not checked: model contoso-finance has a catalog record but isn't in model_source.folders".

### 6.5 The attribute map (R-049)

The default map, as R-049 lists it, with who fills each field and whether OpenMetadata holds it natively:

| Field | Who fills it | Default rule | OpenMetadata | Collibra |
|---|---|---|---|---|
| name, display name | AI drafts, a person signs | required | native (`name`, `displayName`) | asset name, display name |
| short name | AI drafts, a person signs | optional | custom property | attribute |
| description (business definition) | AI drafts, a person signs | required | native (`description`) | attribute (Definition) |
| extended and technical definitions | AI drafts, a person signs | optional | custom property | attributes |
| calculation type, format, unit | AI drafts, a person signs | required, optional, optional | native: metric type, unit of measurement; format: custom | attributes |
| methodology (calculation) | AI drafts from DAX, a person signs | required | native: metric expression (language and code) | attribute |
| inclusion and exclusion rules | AI drafts, a person signs | required (exclusions, or "none") | custom property | attributes |
| numerator, denominator | AI drafts, a person signs | required for ratios | custom properties | attributes |
| target direction, period aggregation, refresh cadence | AI drafts, a person signs | optional | granularity native; the rest custom | attributes |
| business, product and enterprise owners | people set | business owner required | owners and reviewers native; the three roles as entity-reference custom properties | responsibilities by role |
| domain, group and subgroup | people set | optional | domain native; group and subgroup custom | domain, attributes |
| display order, goal, notes, active and hidden flags | people set | optional | custom properties | attributes |
| reports that use the metric | Countersign fills it from the scan | optional | custom property | relation |
| ID, created and modified stamps, status | the catalog manages them | (read only) | native `id`, `updatedAt`, `version`; status see 6.3 | native |

In settings, one line per field: the catalog's field name, `required` or `optional`, and who fills it. The demo uses
generic, made-up field names (Metric ID, Numerator, Denominator, Exclusions...) that match no organization's setup.

### 6.6 What the OneLake catalog would give (not in C8)

As far as I know, the Fabric OneLake catalog lists Fabric and Power BI items (semantic models, reports, lakehouses,
warehouses) with their owner, endorsement, sensitivity label, domain, tags and description, and holds no metric
definitions, glossary or approval workflow. An adapter for it would declare `metrics=False, terms=False, coverage=False,
workflow=False, write=False`, so every metric check is "not checked: the catalog (onelake) holds no metrics".

**Overlap with the Service scan:** workspaces, items, endorsement, sensitivity labels and the configured-by person are
already in the scanner's answers (C1 to C4). New from OneLake: domains, tags and item descriptions as the catalog shows
them. So a OneLake adapter adds little for metrics; its value is domains and tags for the Service rules. The interface
above takes it without change.

## 7. The fixture catalog

Copying C1's pattern: `fixtures/catalog/contoso/`, a made-up catalog (`contoso.example` names only), with a README
saying what each file stands in for and what it must catch, recorded answers in each catalog's response shape, and an
`expected_checks.json` the pipeline compares against.

```
fixtures/catalog/contoso/
  README.md
  openmetadata/        metrics.json (two pages, joined by paging.after), glossaryTerms.json, models.json,
                       types_metric.json (the custom properties defined on the Metric type)
  collibra/            assets_metrics.json, assets_models.json, assets_terms.json, attributes.json,
                       relations.json, responsibilities.json
  previous/            the same catalog one read earlier (for "changed since the last read")
  expected_checks.json
```

Both shapes describe **the same catalog**, so both parsers must give the same `CatalogRead` (a test compares them). A
metric, in OpenMetadata's shape (made up):

```json
{"id": "3f2b6c1e-0000-4000-8000-0000000000a1", "name": "net_revenue", "fullyQualifiedName": "net_revenue",
 "displayName": "Net revenue", "description": "Revenue from completed orders after returns, in US dollars.",
 "metricType": "SUM", "unitOfMeasurement": "DOLLARS",
 "metricExpression": {"language": "SQL", "code": "SUM(amount) - SUM(return_amount)"},
 "owners": [{"id": "9d0c...", "type": "user", "name": "jordan", "displayName": "Jordan Sample"}],
 "extension": {"metricId": "MET-0101", "governanceStatus": "Approved", "models": ["contoso-sales"]},
 "version": 0.4, "updatedAt": 1766400000000, "updatedBy": "jordan"}
```

What it carries, each one a case a check must catch:

| Case | Where | Must give |
|---|---|---|
| Metric covered by the model, no linked measure (R-060 check 1) | MET-0103 Average order value, in Contoso Sales' coverage | failed |
| Linked measure whose metric isn't in the model's coverage (check 2) | `Order Count` links MET-0109 Distinct orders, which the catalog doesn't list for Contoso Sales | failed |
| A measure whose name and DAX don't fit its metric (check 3) | `Margin %` links MET-0101 Net revenue | reserved line: not checked until C8c |
| One metric linked to two measures (check 4) | `Net Revenue` and `Margin %` both link MET-0101 | failed, both named |
| Model with no metric table (R-061) | the catalog's "Contoso Finance" record has no metric table and two metrics | failed (from the catalog's record) |
| Weak catalog description (R-053) | MET-0103's description is "Average order." | failed (rubric's metric description rules) |
| Edited directly in the catalog (R-063) | MET-0101's description differs from `previous/` | listed: changed since the last read |
| Owner who is a person (R-037) | every metric's owner; one team | counted, never named; restricted in the snapshot |
| Status not in the map | MET-0104, "Under Legal Review" | not checked |
| Candidate with no ID yet | MET-0105 (no `metricId`) | links to it not checked; "no ID yet" |
| Missing required attribute (R-059) | MET-0106 Return rate (a ratio) has no denominator | failed |
| A term apart from metrics | two glossary terms, one linked to MET-0101 | read, counted, never mixed with metrics |

**The made-up model** gains, in commit 3: link annotations on `Net Revenue`, `Order Count` and `Margin %` (hand-written,
unsigned, as a developer might leave them), and a small `Metrics` table with a hidden `METRIC_ID` column, as a DAX
calculated table (`DATATABLE`), so no data file is added. Countersign never reads its rows: coverage comes from the
catalog, as the spec says. This moves the made-up model's fingerprint and adds rows to its `expected_checks.json`.

**The FEC model has no metric table.** I recommend the demo **shows R-061 flagging it**, since that is the realistic
first finding and costs nothing (question 6). In C8c, once links exist, you can add one as the developer would: a dbt
seed with the metric IDs only (no FEC data), exported to Parquet by `export_marts.py` into the git-ignored
`data/powerbi/`, and a table in Desktop reading it. That keeps "no data files in git"; the seed is configuration, not
FEC rows. Countersign never adds it.

**The FEC model and its catalog metrics.** The 5 dbt metrics (`total_independent_expenditures`,
`independent_expenditures_opposing`, `candidates_targeted`, `share_of_spending_opposing`,
`super_pac_independent_expenditures`) become 5 catalog metrics in your local OpenMetadata (C8b, typed by you or
created by C8d's measure-first path). The FEC Power BI measures, as the C5 convention classes them today:

| Measure | Convention says | My proposal (you decide, R-057) | Catalog metric |
|---|---|---|---|
| Total Independent Expenditures | business metric | business metric | `total_independent_expenditures` |
| Independent Expenditures Opposing | business metric | business metric | `independent_expenditures_opposing` |
| Candidates Targeted | business metric | business metric | `candidates_targeted` |
| _Rows (hidden, Helpers) | supporting | supporting measure | none |

`share_of_spending_opposing` and `super_pac_independent_expenditures` have no measure in the model: if the catalog says
the FEC model covers them, R-060 check 1 flags both. That is a good demo of the measure-first path in reverse.

## 8. What a read produces

- **A saved snapshot** in a new git-ignored folder, `scans/catalog/`, one file per read, with `run_id`, the adapter, the
  catalog key, the parts record, counts, the classification of every value and a content fingerprint. Pruned per adapter
  and catalog (`catalog.keep_runs`), keeping the newest complete read. One real read at a time (a lock, as C2).
- **Never a ledger entry** (N11): reads, check results and findings go to snapshots and reports only.
- **Classification:** people (owners, reviewers, `updatedBy`, experts) are restricted and counted, never named, in any
  output; team names are counted too. The identity patterns (C1c) run over every text value; a match restricts the
  whole value. Definitions and names are at `catalog.sensitivity`.
- **What changed since the last read** (R-063): per metric, a fingerprint of its governed fields (name, display ID,
  definition, attributes, status, owner counts by role), compared with the newest earlier read of the same catalog. The
  catalog's own `version` or modified stamp moving with no change in those fields is a note, not a change.

## 9. Catalog definitions as drafting evidence (R-024), and the policy fingerprint

Not in C8a: C8a sends nothing to AI. In C8c:

- Catalog definitions become the first evidence source, with IDs `catalog:<display ID or stable ID>`, ahead of dbt.
- They go out as the existing content kind `evidence`, so `allowed_kinds` doesn't change. Owners, reviewers and every
  restricted value are never built into a request.
- Their level is `catalog.sensitivity`, outside the fingerprinted `sensitivity` block, and pinned for the demo in
  `policy_baseline.py` like `DEMO_MODEL_LEVELS`. **So the policy fingerprint should stay `6b3e75fe035a4aeb`** through
  C8c. If C8c finds it needs a new kind or detector, that plan says so and moves the pin once.
- Only a public model's drafts can use catalog text, and only public catalog text, until the C6 open item (non-public
  signed text outside git) is settled.

## 10. C8a's commits

| Commit | What it builds | Time |
|---|---|---|
| **1. Settings, interface and parsers** | `adapters.governance_catalog` gains `fixture`; the `catalog:` block (both files, the template, `check_settings.py`), the three `conventions.*` keys moved into it; `countersign_core/catalog.py` (interface, capabilities, `CatalogRead`, the OpenMetadata and Collibra parsers as pure functions over JSON, classification); `countersign_core/catalog_fixture.py`; `fixtures/catalog/contoso/` (both shapes) and its README | about 1.5 days |
| **2. Reading and the store** | `scripts/scan_catalog.py --read` (counts only), `--read --dry-run`; `countersign_core/catalog_store.py` (snapshots in `scans/catalog/`, pruning, the lock, changed since the last read); `.gitignore`; the Status screen's "Catalog" line; the pipeline step `scan_catalog.py --read --if-configured` | about 1 day |
| **3. The checks** | `countersign_core/catalog_rules.py`, `scan_catalog.py --checks [--where] [--expect-fixture]`: R-061, R-060 checks 1, 2 and 4 (check 3 a reserved line), R-059, R-053, R-063, unknown status; the reader learns `Countersign_MetricLink` annotations (read only, in no fingerprint; signed or not is C8c); the made-up model's annotations and `Metrics` table; `expected_checks.json` for the catalog; the Status screen's "Catalog checks" lines; `docs/catalog_checks.md` | about 1.5 to 2 days |

Before each commit: the whole pipeline, then five plain lines on what changed and how you'd use it, and `git status`
so you can see your note in `service_scan.md` isn't staged. Only named files are staged.

## 11. Example output (made up)

**`scan_catalog.py --read`, on the fixture:**

```
Catalog read: fixture (openmetadata shape), catalog c7a91e04, run 20261218T140000Z-fixture-c7a91e
Parts: metrics present (2 pages), terms present, models present, stamps present. Missing: none. Partial: none.
  Metrics: 7  (accepted 2, in_progress 2, candidate 1, retired 0, status not in the map 1; certified 2)
           6 with an ID, 1 with no ID yet; 1 ratio
  Terms: 2 (kept apart from metrics; 1 linked to a metric)
  Models: 2 catalog records (1 matches a model on disk: contoso-sales; 1 doesn't: contoso-finance)
  Coverage: 4 metric-to-model pairs, from relation "covers"
  Owners: 7 metrics with a business owner (6 people, 1 team): restricted, counted only
  Changed since the last read (20261217T140000Z): 1 metric (definition)
Status map: 4 catalog statuses mapped (Draft -> candidate, In Review -> in_progress, Approved -> accepted,
Deprecated -> retired). Certified means: accepted. 1 metric has a status not in the map ("Under Legal Review"): not checked.
Saved: scans/catalog/20261218T140000Z-fixture-c7a91e.json. Nothing was sent to AI; nothing went to the ledger.
```

**`scan_catalog.py --checks`:**

```
Catalog checks: fixture (openmetadata shape), read 20261218T140000Z
Model: contoso-sales
  catalog.coverage.unlinked_metric (R-060 1): 1 failed
    [FAIL] MET-0103 Average order value: the catalog says contoso-sales covers it, but no measure links to it
  catalog.coverage.unknown_to_catalog (R-060 2): 1 failed
    [FAIL] Sales[Order Count] links MET-0109 Distinct orders, which the catalog doesn't list for contoso-sales
  catalog.coverage.definition_fit (R-060 3): reserved, not built (C8c); not in the roll-up
  catalog.coverage.one_metric_two_measures (R-060 4): 1 failed
    [FAIL] MET-0101 Net revenue is linked from 2 measures: Sales[Net Revenue], Sales[Margin %]
  links: 3 found in the model, 0 signed (signing links comes in C8c)
  catalog.metric_table (R-061): 1 passed (table Metrics, column METRIC_ID)
Model: contoso-finance
  catalog.metric_table (R-061): not checked: it has a catalog record but isn't in model_source.folders
  catalog.model_shell (R-061): 1 failed: the catalog's record lists 2 metrics but no metric table
Model: fec
  catalog.metric_table (R-061): 1 failed: 3 business-metric measures, no table with a METRIC_ID column.
    Countersign never adds one: the model's developer does (docs/catalog_checks.md)
  catalog.coverage (R-060): not checked: the catalog (fixture) has no record for model fec
Metrics
  catalog.metric.required_attributes (R-059): 4 passed, 1 failed, 2 nothing to check
    [FAIL] MET-0106 Return rate: a ratio, so Denominator is required; it is empty
  catalog.metric.description (R-053): 5 passed, 1 failed, 1 nothing to check
    [FAIL] MET-0103 Average order value: description is shorter than 60 characters
  catalog.metric.status (R-052): 6 passed, 1 not checked
    [NOT CHECKED] MET-0104: status "Under Legal Review" isn't in catalog.statuses: add it to the map
  catalog.metric.changed (R-063): 1 changed since the last read
    [CHANGED] MET-0101 Net revenue: definition changed in the catalog since read 20261217T140000Z
Catalog checks: 11 passed, 6 failed, 3 not checked, 3 nothing to check. Not checked never counts as passing.
```

The exact counts are pinned when commit 3 is built.

## 12. Not checked, never a quiet pass

| Case | Line | Reason shown |
|---|---|---|
| Catalog unreachable (C8b on) | every catalog check | `not checked: the catalog couldn't be read (<status or error, no token>): run scan_catalog.py --read again` |
| No read yet, or the newest is older than `max_age_hours` | every catalog check | `not checked: no catalog read in the last 24 hours (newest: <run>)` |
| A part couldn't be read | the checks needing it | `not checked: part metrics is partial (<why>)` |
| The catalog can't do it (capabilities) | that check | `not checked: the catalog (onelake) holds no metric definitions` |
| Status not in the map | that metric's status line, and its R-059 line | `not checked: status "<word>" isn't in catalog.statuses` |
| Metric with no ID yet | any link to it; the ending | `not checked: MET-? has no ID yet (status candidate)` |
| Model with no catalog record | R-060 for that model | `not checked: the catalog has no record for model <key>` |
| Catalog record with no model on disk | R-060, R-061 for it | `not checked: <name> has a catalog record but isn't in model_source.folders` |
| Link to a metric that no longer exists | that link | `not checked: metric <stable ID> is no longer in the catalog (last seen in read <run>)` |
| Link annotation that can't be read | that link | `not checked: Sales[Net Revenue]: the Countersign_MetricLink annotation isn't valid (<what>)` |
| Two measures share a lineageTag | both links | `not checked: two measures share lineageTag <tag>` |
| `metric_table.id_column` not set | R-061 | `not checked: catalog.metric_table.id_column isn't set` |
| Model files not checked (C5 reader) | everything for that model | the reader's own reason |
| R-060 check 3 | its line | `reserved: not built (C8c)`; left out of the roll-up, which says so (as C4b's reserved lines) |

## 13. Safety checks (new group `catalog`)

1. **No network.** `catalog.py`, `catalog_fixture.py`, `catalog_store.py`, `catalog_rules.py` and `scan_catalog.py`
   import no network library and name no host. C8b adds the OpenMetadata client to `NON_AI_NETWORK` with `localhost` and
   `127.0.0.1` only, and a check that its allow-list equals that set; until then no catalog script may name any host.
   Nothing reaches a catalog in CI: `scan_catalog.py` refuses any adapter but `none` and `fixture` when `CI` or `TF_BUILD`
   is set, and the workflow runs only `--if-configured` on the fixture.
2. **Nothing reaches AI.** No AI-side script (`ai_gateway.py`, `mcp_server.py`, `draft_metric.py`, `draft_model.py`,
   `model_drafting.py`) imports a catalog module in C8a; a planted restricted owner and a planted address in a catalog
   definition never appear in any request the drafters build (proved on the fixture).
3. **People stay restricted.** Every person-bearing field in both shapes (owners, reviewers, experts, `updatedBy`,
   responsibilities) is restricted wherever it sits; no output of `--read` or `--checks`, and no Status screen line,
   names one. Teams are counted only.
4. **Read results never reach the ledger.** No catalog module imports `ledger_store`, `signing` or `snapshots`, and a
   read plus checks leave `signoffs.jsonl` byte-identical.
5. **Snapshots stay out of git.** `scans/catalog/` is ignored, and the pre-commit and pipeline checks refuse a staged one.
6. **The made-up catalog is made up.** Every address under `fixtures/catalog/` is on a reserved example domain, and no
   field name is copied from a real organization (a check against a short list of generic field names in the README).
7. **Reserved stays reserved.** `catalog.checks.definition_fit` must stay false, its line is always "not built".
8. **A catalog write can't happen without a current signature:** not in C8a (no write code exists, and a check proves no
   catalog module has a write call); C8d adds the real check.
9. **Annotations move no signature.** Adding, changing or removing a `Countersign_MetricLink` annotation leaves every
   signed fingerprint and every `sign.py status` line unchanged (on a temporary copy of the FEC model).

## 14. Tests (all offline)

On the fixture catalog and temporary copies of the made-up and FEC models; no network (blocked), no AI:

- Settings: every new key required; bad values (unknown meaning in `statuses`, `{other}` in `ending`, a bad pattern,
  `definition_fit: true`, `openmetadata` before C8b, `collibra`) refused with the reason; the template empty where it
  must be; old `conventions.*` keys refused with "moved to catalog:".
- Parsers: both shapes give the same `CatalogRead`; paging joined; an unknown top-level key kept and restricted (as C2);
  a malformed page makes the part `partial`, never empty; people restricted in every place.
- Status map: each meaning; an unmapped status; certification by status and by attribute.
- Store: save, prune, the lock, changed since the last read, version moved with no change.
- Checks: each row of section 7 and section 12; the roll-up leaves the reserved line out; `--expect-fixture` against
  `expected_checks.json`; FEC gives R-061 failed and R-060 not checked.
- The reader: link annotations read, bad JSON not checked, no fingerprint moves, Desktop's own annotations ignored.
- The real ledger still verifies, unchanged; the FEC checks stay 59 passed.

## 15. Writing to the catalog (outline; detail in C8d's plan)

- **Only after sign-off, owner-run.** `scripts/apply_catalog.py` mirrors `apply_model.py`: a dry run by default, showing
  the exact diff per metric (field by field); `--write` asks for the typed count, needs a terminal, refuses in CI.
- **Read-back before each write:** the catalog item is read again; if its version, modified stamp or governed fields
  differ from the dry run's, that item is refused ("changed in the catalog since the diff was shown").
- **What it writes:** signed definitions and attributes (the attribute map's signed fields), new Candidate metrics from
  the measure-first path (name and short definition after the light sign-off), and the reports that use a metric.
  **It never sets a status**, except creating a Candidate; it submits signed work to the catalog's workflow (where the
  capabilities say `workflow`) and reads the status back. Where a catalog has no workflow for metrics, it says
  "submit for approval in the catalog by hand".
- **Found on a real OpenMetadata 2.1.2 (C8b, 2026-12-21; a note, nothing built).** A metric's status is **owned by the
  catalog's workflow**. Its built-in MetricApprovalWorkflow marks a new metric with no reviewers Approved, refuses any
  other status change with 403 while it is active, and approves again when resumed (`docs/catalog_checks.md`). So C8d's
  writes never set a status, and the capabilities need a flag such as `status_writable`, false when a workflow owns the
  status. **Settled in C8d's plan** (`docs/plans/catalog_writes.md` section 6; commits 1 to 3 are built: `docs/catalog_writes.md`): Countersign creates the metric, reports the
  status the catalog gives it, and never calls it a candidate unless the catalog's status means that.
- **Write log:** `governance/catalog_writes.jsonl` (committed), hashes and IDs only, never a definition for a non-public
  catalog, never a person. **Undo:** a write of the previous values (kept in a git-ignored backup), shown and typed like
  any write; never a delete of a created metric (it is retired through the catalog).
- **Separation of duties (R-019) and two approvals (R-020).** The signer is in the ledger; the approver is in the
  catalog's workflow history (a person: restricted). C8d reads the approver back and records each "same person signed
  and approved" case in reports and on the Status screen (counted; matched by a hash, never named). It is a read
  result, so it never goes in the ledger (N11). Turning separation on, per model, and a recorded exception are human
  decisions for the ledger, which needs L2 (policy entries), not approved. **C8 builds the record, not the switch;**
  `toggles.separation_of_duties` stays at its default.
- **Who runs a real write: you**, as in C7. I run dry runs, tests and the fixture only.

## 16. Network and secrets (C8b; nothing in C8a)

**What I'd add, after your yes, in C8b:**

- `scripts/openmetadata_api.py`, the read-only client (GET only in C8b): `ALLOWED_HOSTS = ("localhost", "127.0.0.1")`,
  port 8585 only, `http` only for those hosts, an `ALLOWED_CALLS` list (list metrics, list glossary terms, list the
  model records, get one metric, the Metric type's custom properties, the server version), paging by the `after` the
  previous page gave, a call budget, no redirects. It refuses offline and in CI before reading `.env`.
- `.env` key `OPENMETADATA_JWT` (a bot's token), read from `.env` only, never printed, never logged. The base URL is a
  setting (`catalog.openmetadata.base_url`), checked against the allow-list.
- `check_ai_safety.py`: `NON_AI_NETWORK["openmetadata_api.py"] = {"localhost", "127.0.0.1"}`, and a check that the
  client's allow-list equals it; CLAUDE.md's ground rule gains the same sentence. No Collibra address anywhere in C8.

**Running OpenMetadata on your machine** gets its own setup doc, `docs/setup/openmetadata-local.md`, written in C8b. Your
checklist (you do every step; I install or start nothing):

- [ ] Docker Desktop for Windows with the WSL 2 backend. Settings > Resources: at least 6 GB of memory and 4 CPUs (as
      far as I know, OpenMetadata's quickstart asks for that). Read and accept its terms yourself.
- [ ] From OpenMetadata's release page, download the release's `docker-compose.yml` (pick the newest release; write its
      version in the doc). Read it before running it.
- [ ] Change each published port to `127.0.0.1:` (for example `127.0.0.1:8585:8585`), so nothing on your network can
      reach it; compose files publish on every address by default.
- [ ] `docker compose -f docker-compose.yml up --detach`, in a folder outside the repo. First start takes several minutes.
- [ ] Open http://localhost:8585, sign in with the default admin account from OpenMetadata's quickstart page (not
      written in the repo: its address isn't a listed signer or an example domain), and change its password.
- [ ] Create a bot (Settings > Bots) with a role that can only view, copy its token into `.env` as `OPENMETADATA_JWT`.
- [ ] Add the five FEC metrics by hand, with the custom properties the doc lists, and the `models` property set to `fec`
      on those the model covers.
- [ ] `python scripts\scan_catalog.py --read --dry-run`, then `--read --live`, then `--compare-fixture`.
- [ ] Stop it with `docker compose down` when you're done (`down -v` also deletes its data).

**OpenMetadata's own Power BI connector:** not used in C8, as you said. Countersign reads the model itself, and the
connector would need the trial tenant. A reason to revisit later: R-053's case starts with a catalog that has pulled in
weak descriptions from its own Power BI sync; a real Collibra deployment does that, and the demo can only simulate it by
hand. That's a demo gap, not a reason to connect the tenant.

## 17. Docs and statuses

| Place | Before | After C8a |
|---|---|---|
| `docs/plans/connectors.md`, C8 row | "Stand-in catalog (OpenMetadata) read, then write after sign-off; ... **Open item, to settle before C8 starts:** ..." | "Plan: `docs/plans/catalog.md` (five parts, C8a to C8e). **C8a is built:** the catalog interface with capabilities, the `catalog:` settings (status map, attribute map, metric table), the fixture catalog in OpenMetadata's and Collibra's shapes, `scan_catalog.py --read` and `--checks` (R-061, R-060 1/2/4, R-059, R-053, R-063). The open item is settled: design B (`catalog.md` section 4), built in C8c" |
| `docs/plans/model_writeback.md`, section 12 | "One conflict to settle before C8 ..." | one line added: "Settled in `docs/plans/catalog.md` section 4: design B" |
| `CLAUDE.md`, Current work | "step C7 (writing to the model) done; C8 next" | "step C8 (the catalog): C8a built" and a short paragraph like C7's |
| `CLAUDE.md`, Key files | (no catalog rows) | rows for `scan_catalog.py` + `catalog.py`, `catalog_fixture.py`, `catalog_store.py`, `catalog_rules.py`, `fixtures/catalog/contoso/`, `docs/catalog_checks.md` |
| `CLAUDE.md`, ground rules | no catalog line | "Never commit ... `scans/` (Power BI Service scans and catalog reads ...)"; the network sentence only in C8b |
| `CLAUDE.md`, organization.yml row | "... the Status screen" | "... the catalog (`adapters.governance_catalog`, `catalog:`, C8) ..." |
| `docs/catalog_checks.md` | none | new: each check explained for a catalog admin, with what "not checked" means |
| `governance/templates/organization.yml` | `conventions` with three catalog keys | the `catalog:` block, empty where an organization must choose |
| Status screen | Service rules, Tenant capture, Model checks, AI drafting | adds "Catalog" (adapter, newest read, parts, counts) and "Catalog checks" (one line per check) |
| `fixtures/catalog/contoso/README.md` | none | new, like the Service fixture's |
| `docs/setup/openmetadata-local.md` | none | C8b |
| Requirements 01 and 02 | not edited by me | you update them. My view matches yours: R-049, R-050, R-052 partly built; R-060, R-061 partly built (on the fixture and FEC); I'd add R-053, R-059, R-063 partly built |

## 18. Commands I'll run, and what I expect afterwards

```powershell
powershell -ExecutionPolicy Bypass -File .\run_pipeline.ps1 -SkipLoad
```

```powershell
python scripts\scan_catalog.py --read
```

```powershell
python scripts\scan_catalog.py --checks --expect-fixture
```

```powershell
python scripts\scan_model.py --checks
```

```powershell
python scripts\sign.py status --model FEC
```

Expected after C8a: the numbers in section 1; FEC 59 passed, 0 failed, 0 not checked; 45 `IN MODEL`; ledger 100,
chain intact; policy fingerprint `6b3e75fe035a4aeb`; the catalog checks matching `expected_checks.json`; `git status`
showing only my named files and your note.

**Claude Desktop:** no restart needed in C8a. The MCP server's tools don't change. C8c may add catalog evidence to
`get_draft_context`; if so, that plan says you need to restart it.

## 19. Risks

1. **The fixture's shapes may be wrong.** Written without being able to check documentation. C8b fixes them before
   anything depends on them; the parsers keep any unknown key restricted, as C2 does.
2. **OpenMetadata's metric lifecycle may differ by release** (section 6.3). The status source is a setting, so a custom
   property works either way.
3. **Desktop may rewrite annotation lines or the blank `///` line** when it saves. C8c tries it on a copy first, as C7
   did, and the "same words, different line breaks" rule covers a merged ending.
4. **A metric ID pattern that's too loose** could read a person's sentence as an ending. The sign-time refusal (a body
   never ends in the pattern) and an anchored, single-line pattern keep that from mattering.
5. **Compose files publish on all addresses.** The setup doc says to bind to 127.0.0.1; I can't check your Docker setup.
6. **OpenMetadata's default admin account uses a real domain's address.** It must never be written in the repo (the repo
   addresses check would fail); the setup doc points to the quickstart page instead.
7. **The plan is big.** Each part has its own plan; if C8a's checks show the interface is wrong, C8b's plan changes it
   before C8c builds on it.

## 20. Questions for you

1. **The metric ending: design A or B?** I recommend **B** (section 4): a catalog rename never makes you re-sign a
   description, and the rubric judges only what you wrote.
2. **The C8 split?** I recommend **C8a (offline read), C8b (your local read), C8c (link and ending), C8d (catalog
   writes), C8e (your real write)**, moving your real run to straight after C8a so the rest builds on real shapes.
3. **What the link's signature covers, and the new kind value?** I recommend **model, lineageTag, catalog key, the
   metric's stable ID and the business-or-supporting choice**; not the names, display ID, catalog version or DAX. It
   adds `pbi_link` as a value of the existing `kind` field: no new field, no schema change, no rewritten entry. Since
   ledger format changes need your OK, I'd like a yes on that value now, for C8c.
4. **A changed display ID: out of date, or void the link?** I recommend **out of date** (the stable ID is what the
   signature covers).
5. **Status map defaults?** I recommend the template ships **Candidate, In Progress, Accepted** (the spec's generic
   names), certified means accepted; the demo maps OpenMetadata's **Draft, In Review, Approved, Deprecated**. Rejected is
   left out of the demo map so it shows as not checked until you decide.
6. **The FEC metric table?** I recommend the demo **shows R-061 flagging FEC** first; in C8c you add a table the way a
   developer would (a dbt seed of IDs only, Parquet in the ignored folder, a table in Desktop), or leave the finding as
   the demo of R-061.
7. **Which FEC measures are business metrics?** I propose the three visible measures are business metrics and `_Rows` is
   supporting (section 7). You decide; the choice is signed in C8c.
8. **Catalog definitions as drafting evidence, and the policy fingerprint?** I recommend **C8c, as the existing
   `evidence` kind, with the catalog's level outside the fingerprinted block**, so the fingerprint stays. Public text only
   until the C6 open item is settled.
9. **The network address for C8b?** I recommend **`localhost` and `127.0.0.1`, port 8585, http, GET only in C8b**, off in
   CI, the bot token in `.env` as `OPENMETADATA_JWT`. Please say yes or change it before C8b's plan.
10. **Who runs real writes?** I recommend **you**, for the model (as C7) and the catalog: I run dry runs, tests and the
    fixture only.
11. **The setting key?** I recommend keeping **`adapters.governance_catalog`** (it exists) and moving the three
    `conventions.*` catalog keys into a new `catalog:` block. `conventions.catalog_statuses` is shaped the wrong way round
    for R-052 today; nothing reads it, so changing its shape costs nothing.
12. **New permissions?** None for C8a. C8b needs your yes on the address (question 9), Docker Desktop installed and its
    terms accepted by you, and a new `.env` key; `.claude/settings.json` already denies reading `.env` and `scans/**`.
