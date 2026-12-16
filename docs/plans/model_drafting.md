# Plan: AI drafts for Power BI model items (Connectors step C6)

Status: **approved by the owner on 2026-12-13, all 13 recommendations as written (Q12: the owner is the owner's own
signer ID), with the four changes below.** Written 2026-12-13.

**The owner's changes on approval (2026-12-13):**

1. Model levels sit outside the policy fingerprint, so a safety check pins the demo's model levels (FEC public, Contoso
   none). Changing a level fails the pipeline until the pin is updated on purpose. Every audit line and every draft
   records the model's level (the audit lines and drafts come with commit 2).
2. `governance/draft_log.jsonl` is committed, so a draft's description text is kept in it only when the model's level is
   public; otherwise only its hash. The same goes for the answer's text.
3. A small **commit 0** comes before commit 1: `summarizeBy: none` on the FEC model's `election_cycle` and
   `election_year` in the TMDL, with the C5 pins updated (`tests/test_fec_model.py` and its expected results). The owner
   opens and saves the model in Desktop afterwards to confirm nothing changes. Section 14, step 2 is then done.
4. Item keys with spaces are quoted in every PowerShell example and doc.

**Built so far:** commit 0 (the FEC year columns) and commit 1 (levels, suggestion, kinds, stripping, pieces, the pins
and the Status lines; `docs/model_drafting.md` explains it for a model owner). One change from section 3: the
`model_drafting:` settings block (chunk size, neighbour cap, draft limits) arrives with commit 2, the drafter that reads
it, so no setting sits unused; commit 1's neighbour cap is a constant (50) until then.

**Commit 2 is built** (the drafter): `scripts/draft_model.py` (`draft`, `list`) over `countersign_core/model_drafting.py`, the
`model_drafting:` settings, `rubric.yml`'s `power_bi_drafts`, the model's level on every audit line, draft and draft log line,
and the draft log rule from change 2. The FEC dry run gives the expected 42 items, 3 requests and 33 items with their own dbt
description. Differences from the sections below: `list` came with commit 2 (`review`, `check` and `reject` are commit 3); the
gateway logs a failed call as `call_failed`, not only a 429 as `rate_limited`; its Claude answer limit went from 4000 to 8000
tokens, so a 20-item answer isn't cut off; a draft that fails its check is drafted again on the next run, and one edited by
hand is left alone; conflicts follow the same public-only rule in the draft log as descriptions.

**Commit 3 is built** (review and single sign-off), as planned in `docs/plans/model_signing.md`, which replaces section 7 where they
differ.

C6 lets an AI draft descriptions for Power BI tables, columns and measures that fail the description rules from C5. Every
request goes through the one gateway (`scripts/ai_gateway.py`), cites what is already defined (dbt descriptions reached
through C5's lineage first), or says plainly that it is a best guess. Drafts are saved unsigned. A person reviews, edits,
rejects or signs each one; writing a signed description into the TMDL files is C7. It covers R-022 to R-029 for Power BI
items, R-030 to R-034 (the gateway, unchanged in spirit), R-037 (people stay out), R-016 and R-021 (sign what was
reviewed; reject with a reason), R-011 and R-013 (only signed, unchanged items count), and keeps principles 3 and 5 and
decision N11.

## 0. What I see in the repo today

- `git log`: `9ce9473` (C5, commit 3) on `6c9d4a0` (C5, commit 2) on `4841045` (C5, commit 1). Your prompt says these are
  pushed and CI run #11 is green; I made no network call to check that.
- `git status`: one change, your note at the end of `docs/plans/service_scan.md` (6 added lines). It stays out of every
  commit. I have not opened `scans/`, `.env` or any `.pbi/` folder.
- Counted today (no model call): **1,039 unit tests** (unittest discovery, as the pipeline runs them), **119 safety
  checks** (`@check` count in `check_ai_safety.py`), and the **policy fingerprint `86981843dfb0b0b4`** recomputed from
  `load_policy()`. I did not run the whole pipeline while planning; the 8/8 rubric is from your prompt and is re-run
  before commit 1.
- **The FEC model's checks, re-run** (`scan_model.py --checks --where FEC.SemanticModel`, 2026-12-14 03:14 UTC): **15
  passed, 43 failed, 1 not checked, 49 nothing to check**, the same as yours. The 43 failures are 42 descriptions (3
  tables, 38 columns, 1 measure: `Independent Expenditures Opposing`) and 1 year column set to Sum (`election_cycle`). The
  not checked is `Candidates[election_year]` (no summarize setting). That run saved its results to the git-ignored
  `scans/model/`, as the pipeline does; I didn't open them.
- Three things in the code that shape this plan:
  - The policy fingerprint is a hash of the combined policy (`ai_policy.yml` plus the `sensitivity` block of
    `organization.yml`). A level set per model under `model_source` sits outside both, so it **doesn't** move the
    fingerprint; the new content kinds and the DAX setting in `ai_policy.yml` do (section 3).
  - On HTTP 429 the gateway calls `sys.exit` before it writes an audit line. That breaks "keep every finished draft"
    and "log every attempt", so C6 changes it to a typed refusal that is logged (section 6).
  - The review app has only the Status screen. The Inbox and Review **core** functions exist (`inbox.py`, `review.py`)
    but their screens were left until you ask for them (`docs/plans/review_app.md`, step 7). So C6 review is on the
    command line, built on core functions a Review screen can call later (Q11).

## 1. Expected numbers, per commit

Test and safety-check counts are estimates; each commit reports the exact count.

| After | Tests | Safety checks | Rubric | Policy fingerprint | Fixture fingerprints |
|---|---|---|---|---|---|
| Today | 1,039 | 119/119 | 8/8 | `86981843dfb0b0b4` | unchanged (C5 pins) |
| Commit 1 (the policy) | about 1,080 (+40) | about 125/125 (+6) | 8/8 | **moves once: `6b3e75fe035a4aeb`** | unchanged |
| Commit 2 (the drafter) | about 1,155 (+75) | about 131/131 (+6) | 8/8 | unchanged | unchanged; the stand-in answers get their own pin |
| Commit 3 (review and single sign-off) | about 1,200 (+45) | about 134/134 (+3) | 8/8 | unchanged | unchanged |
| C6b (bulk sign-off, its own step, Q6) | about 1,240 (+40) | about 137/137 (+3) | 8/8 | unchanged | unchanged |

- **The new fingerprint** `6b3e75fe035a4aeb` is computed in memory from today's policy with exactly the lines in section 3
  added (two kinds appended to `allowed_kinds`, one new key `expression_text`). If the lines change on approval, the value
  changes; the commit prints it and pins it in `policy_baseline.py` in the same commit.
- **Rubric 8/8** stays about dbt models and metrics. Power BI items never change that count.
- **No committed fixture changes.** The made-up Contoso model and the FEC model stay as they are, so the C5 pins
  (`expected_checks.json`, the content fingerprints in `tests/test_fec_model.py`) don't move. Tests that need a planted
  comment or literal in DAX build a temporary copy.

## 2. The commits and their order

Your order, kept, with bulk sign-off split into its own step right after (Q6):

| # | What it adds | Days |
|---|---|---|
| 1. The policy | A level per model (`model_source.folders` entries), Countersign's suggested level from lineage, the rule for going below it, two new content kinds (`model_metadata`, `expression`), DAX stripping (`expression_text`), what is never sent, the Status screen's "AI drafting" lines, the new pin. No drafting yet: nothing calls a model | 1 |
| 2. The drafter | `scripts/draft_model.py` and the AI-free core `countersign_core/model_drafting.py`: item selection, evidence (dbt by lineage, same-model descriptions, reference passages), the request per table, the answer's checks (citations, best-guess flag, numbers, rubric, vague phrases, the first 200 characters, detectors and identity patterns), pacing and the 429 stop, saved drafts and stale drafts, the draft log, `--dry-run`, the stand-in answers | 2 |
| 3. Review and single sign-off | Power BI items as governed items (`countersign_core/pbi_items.py`), their signed shape and status ("signed, not yet in the model"), `draft_model.py review / check / reject`, `sign.py sign` and `status` for `pbi:` items with the best-guess confirmation, the Status screen counts | 1.5 |
| C6b. Bulk sign-off (R-093) | Its own plan and step, right after commit 3, because it changes the ledger entry format (the reserved batch fields) for every item kind, not just Power BI (section 8) | 1.5 |

Then your real run (section 14), a few hours, after commit 3 (drafting and review) and, if you want to sign in bulk,
after C6b.

## 3. Commit 1: how a model's metadata gets a level

### The problem

Today nothing from a model can reach any provider: names, descriptions and display folders are unclassified, so they
count as `sensitivity.unclassified_as` (confidential), above `max_sensitivity_sent` (internal); DAX and M are
confidential; and gemini is public-only.

### The proposal (your lean, with one addition: a suggestion from lineage)

Each entry in `model_source.folders` may be a plain folder (as today) or a map with a level:

```yaml
model_source:
  folders:
    - "fixtures/powerbi_model/contoso/Contoso Sales.SemanticModel"   # no level: counts as unclassified (confidential)
    - folder: "powerbi/FEC.SemanticModel"
      sensitivity: public                  # public, internal, confidential or restricted (restricted: nothing goes out)
      # lowered_because: "..."             # needed only when the level is below Countersign's suggestion
```

Rules, checked by the settings check and again where the level is used:

1. **No level** means the model's metadata counts as `sensitivity.unclassified_as` (confidential in the demo, never
   below confidential). A plain string entry keeps working.
2. **The level covers the model's own metadata only:** table, column and measure names, data types, display folders,
   format strings, hidden flags and existing descriptions, plus stripped DAX (below).
3. **Floors that no model level can lift:** a value an identity pattern matched stays restricted; RLS filter text and
   role members stay restricted; M text, connection details, parameter values and entered-data rows are never built
   into a request at all (they are not a content kind, so there's nothing to lift). A name with a person inside it
   (C5's `restricted_names`) is never sent, so that item isn't drafted.
4. **`restricted` is allowed** and means "nothing from this model reaches AI": every item shows "not drafted".
5. **Countersign suggests a level** for each model from its lineage: the highest level among the dbt models its visible
   tables trace to (`sensitivity_of` on the dbt node, the same lookup the metric drafter uses). A visible table that
   traces to no dbt model makes the suggestion `unclassified_as`, because nothing says what that data is. Measured
   today: the FEC model's three tables trace to `dim_candidates`, `dim_committees` and `fct_independent_expenditures`,
   all public, so **the suggestion is public**; the Contoso model's tables trace to no dbt model, so its suggestion is
   confidential.
6. **Below the suggestion needs a recorded reason.** A level lower than the suggestion is refused unless the same entry
   has `lowered_because:` with a sentence of text. Without it, every item in that model is not checked: "the model's
   level internal is below Countersign's suggestion confidential: add lowered_because to the model's entry in
   organization.yml, or raise the level". A level at or above the suggestion needs nothing.

**How this fits principle 3 in a file-based demo.** Principle 3 says a first classification that matches or exceeds
Countersign's suggestion goes through, and a lower one needs an admin's approval with a reason. In the demo,
`organization.yml` is the admin's file: it changes only by a commit, and every commit's author must be a listed signer
(the commit identity guard). So `lowered_because` is the recorded reason and the commit that adds it is the approval. The
enterprise edition would make that approval an admin's signed ledger entry; that needs the admin flag (L2), which isn't
built, so C6 doesn't add one. The Status screen shows every lowered model and its reason, so it can't happen quietly.

**Power BI sensitivity labels, later.** A label could feed the suggestion two ways: from the PBIP files, if they hold
one (**to confirm on the real model**: I don't believe `definition.pbism` or `.platform` stores a label, and C5's
allow-list reads nothing else), or from the Service scan's label for the same model, mapped through
`service_rules.sensitivity_labels` as R-075 already does. The second needs a reliable match between a PBIP folder and a
scanned dataset, which C5 left for later. Either way a label would only raise the suggestion, never lower a configured
level.

**What the Status screen shows** (a new "AI drafting" line per model, under Power BI model checks):

```
AI drafting (Power BI model files; drafts go through the gateway, a person signs)
  FEC.SemanticModel          level public (set in organization.yml); suggestion public (3 tables, 3 dbt models, all public)
                             may draft with: claude, gemini, ollama. Not sent: M, connections, parameters, RLS, people
  Contoso Sales.SemanticModel  level confidential (no level set: unclassified); suggestion confidential (no table traces
                             to a dbt model). Nothing may be sent: above every provider's ceiling (internal)
```

### What C6 sends, and what it never sends

Per item, at most:

| Piece | Kind | Level |
|---|---|---|
| Its kind, table, name, data type, display folder, format string, hidden or not | `model_metadata` (new) | the model's level |
| Its existing description, if any (a weak one that failed the rubric) | `model_metadata` | the model's level |
| Names (never values) of other columns and measures in the same table, up to `model_drafting.neighbour_names` | `model_metadata` | the model's level |
| The table's traced source: the source kind, and the dbt model's name only when it links to one ("file; dbt model fct_independent_expenditures") | `model_metadata` | the model's level |
| DAX of a measure or calculated column, after stripping (below) | `expression` (new) | the model's level when stripped of literals and comments; at least confidential when literals are kept |
| Evidence: dbt descriptions, same-model descriptions, reference passages | `evidence` (existing) | the evidence's own level |
| Countersign's instructions and the drafting rules | `instruction` (existing) | public |

Never, by construction (no code path builds a piece from these): M text, connection details and server names, file
paths, parameter values, RLS filter text, role members, entered-data or `DATATABLE` rows, any data or sample value, any
value an identity pattern matched, any person. A table whose source isn't a dbt model sends its source kind only ("database
table", "native SQL", "file"), never the object or server name from its M. Personal storage sends nothing about the
source. Synonyms and AI instructions aren't sent in C6 (descriptions only, section 9).

### DAX as its own kind, stripped

DAX goes out as the new kind `expression`, so an organization can turn it off by taking it out of `allowed_kinds`
without losing the rest. Before it is built into a piece:

- comments (`//`, `--`, `/* */`) are always removed: a comment is free text, and nothing can switch that off;
- string literals (`"..."`, with `""` inside) are replaced with `"…"` when `expression_text` is
  `strip_literals_and_comments` (the default, your lean, and what Microsoft's Copilot measure descriptions do, per your
  note);
- `'Table name'` and `[Column]` are names, not literals, and stay;
- the stripped text is run through the identity patterns again; a match withholds the expression (restricted) and the
  item is drafted from its other pieces.

Example, the FEC measure that fails today:

```
In the file:  CALCULATE([Total Independent Expenditures], 'Independent Expenditures'[support_oppose] = "oppose")
Sent:         CALCULATE([Total Independent Expenditures], 'Independent Expenditures'[support_oppose] = "…")
```

The literal `"oppose"` is lost, but the measure's name and the dbt metric `independent_expenditures_opposing` (its
evidence, section 4) carry the meaning. That trade-off is why I'd keep stripping on by default.

### The exact policy change (the only lines that move the fingerprint)

`governance/ai_policy.yml`:

```yaml
allowed_kinds:
  - instruction
  - request
  - definition
  - description
  - evidence
  - test_name
  - status
  - model_metadata   # NEW: names, data types, folders, format strings and descriptions of Power BI model items
  - expression       # NEW: measure and calculated-column formulas (DAX), after expression_text below
  # - sample_values

# 6. NEW. Formulas (kind expression): what is removed before one may be sent. Comments are always removed.
#    strip_literals_and_comments: string literals become "…" (the default)
#    strip_comments: literals are kept, and the expression then counts as at least confidential
expression_text: strip_literals_and_comments
```

`countersign_core/ai_policy.py` gains `expression_text` in `MECHANICS_KEYS` with its two allowed values. The
fingerprint goes from `86981843dfb0b0b4` to `6b3e75fe035a4aeb`, and `policy_baseline.DEMO_POLICY_SHA` changes in the
same commit. `BASELINE` (what each audience gets for the fixed pieces) doesn't change: none of its pieces uses the new
kinds, which the safety check "nothing sent changes for the demo" proves. The demo's `organization.yml` gets the FEC
model's `sensitivity: public` and the `model_drafting:` block (section 6); neither touches the fingerprint. `sample_values`
stays off.

## 4. Commit 2: evidence, citations, best guesses and conflicts

### Where a definition comes from, in the spec's order

1. **The catalog:** none yet (C8). Skipped, and every draft's header says "catalog: not connected (C8)".
2. **The model's source system, through C5's lineage.** When a table traces to a dbt model (`model_checks.lineage.dbt_link:
   by_name`), its evidence is that dbt model's description (`dbt:<model>`) and, column by column where the names match
   (ignoring case), the dbt column's description (`dbt:<model>.<column>`), the same IDs `draft_metric.py` uses. A measure
   whose name matches a dbt metric's name (spaces as underscores, ignoring case) gets that metric's description
   (`dbt:metric.<name>`). Snowflake and Fabric come later.
3. **Existing descriptions and documents:** descriptions elsewhere in the same model that pass the rubric
   (`pbi:<item key>`), and `reference/*.md` passages ranked by word stems against the request's item and table names
   (`ref:<file>#<n>`, at most 8 per request), each with its `Sensitivity:` line.
4. **A labelled best guess** from names, data types and nearby names only, when nothing above is released for the item.

**The expected split on the FEC model, from a query** (a read-only script over the parsed model and the dbt manifest,
2026-12-14): 42 items fail a description rule.

| | Items | Evidence |
|---|---|---|
| Tables with a dbt model description | 3 | `dbt:dim_candidates`, `dbt:dim_committees`, `dbt:fct_independent_expenditures` |
| Columns with a dbt column description of the same name | 29 | `dbt:<mart>.<column>` |
| Measures with a dbt metric of the same name | 1 | `dbt:metric.independent_expenditures_opposing` |
| **Cited from dbt** | **33** | all public |
| Columns with no dbt description in their mart | 9 | `principal_campaign_committee_id`, Committees `party_code` and `candidate_id`, and `purpose`, `payee_name`, `file_num`, `transaction_id`, `amendment_indicator`, `image_number` |

Of those 9, the two public reference documents mention `file_num`, "amendment" and "transaction", so up to 3 may cite a
`ref:` passage; **at least 6 will be best guesses**. The final split depends on what the AI cites, and `--dry-run`
prints the expected split before anything is sent. (Several of those 9 are described in the dbt staging models upstream
of the marts; following dbt lineage past the mart is R-051's second phase, not C6.)

### Citations (R-023)

The answer cites evidence IDs per item. Only IDs the gateway released **for that request** count; an invented or
withheld ID is an error on that item, and Countersign copies each cited excerpt into the draft itself, as
`stamp_governance` does for metrics.

### Best guesses: the rubric change (R-024)

`governance/rubric.yml` gains one section for Power BI drafts:

```yaml
power_bi_drafts:                           # AI drafts of Power BI descriptions (C6)
  evidence:
    required: true                         # at least one released citation...
    best_guess_instead: true               # ...or best_guess: true with no citation. false: an item with nothing
                                           # released isn't drafted (not checked)
  best_guess:
    confirm_at_sign_off: true              # always true: signing a best guess needs its own confirmation
```

- An answer item is either **cited** (one or more released citations, `best_guess: false`) or a **best guess** (no
  citation, `best_guess: true`). Both, or neither, is an error.
- **The rubric version stays 1.** The new section applies only to Power BI drafts, which nobody has signed. The
  metric rules (`metrics.evidence`, at least one citation) don't change, so a drafted metric still needs a citation.
  New sign-offs record the new `rubric_hash`, as they should; status compares versions, not hashes, so **every existing
  dbt sign-off stays valid**. `tests/test_rubric_power_bi.py` is extended to prove it again: every ledger entry verifies,
  no signed item needs signing again, and the rubric's dbt sections keep their pinned fingerprint.

### Conflicts (R-025)

The answer lists conflicts per item, in plain sentences, and the drafting rules tell the AI never to resolve one.
Countersign also shows two sources side by side, without judging them, whenever an item has both an existing
description in the model and dbt evidence. Both appear in the draft header and on review ("CONFLICT for the owner to
resolve"); signing never needs the AI's list to be empty, the person decides.

### Numbers (R-022)

A draft must not state a figure that isn't in its evidence. The check: every number in the description (digits with
optional commas, decimals, `%` or a currency sign, and the words thousand, million, billion) must appear, written the
same way after commas are removed, in a cited excerpt or in the item's own name or table name. Anything else is an error:
"states a figure (2024) that isn't in its cited evidence; numbers come from queries, never from AI". A best guess cites
nothing, so it may hold no figure at all except one in its own name. Tests: "the 2024 cycle" passes when `dbt:...` says
2024 and is cited, fails when not cited, fails in a best guess; "over 1,000 committees" fails; "the amount in US dollars"
passes. Known limit: numbers written as words below a thousand ("two-year") aren't caught; the review shows the text.

## 5. What a good Power BI description looks like

The drafting instruction (part of Countersign's fixed instructions, public):

> Begin with the business meaning, then the unit, then the important exclusions. Put that in the first sentence and keep
> it under 200 characters, because Copilot reads only the first 200 characters. Plain language, no DAX, no figures
> unless the cited evidence states them. Say what a column holds, not how it is calculated.

The checks on each drafted description, beside C5's rubric minimums (table 30, column 20, measure 60, supporting measure
20) and vague-phrase rules (same function as `model_rules`, so a draft can't pass what the checker would fail):

| Check | Setting | Result |
|---|---|---|
| Not longer than `max_chars` | `model_drafting.description.max_chars: 400` | error |
| The first sentence ends within the Copilot window | `first_sentence_max_chars: 200` | warning, and the review shows a mark at character 200 |

## 6. Commit 2: drafting many items at once

### Grouping

**One request per table**, split into chunks of at most `max_items_per_request` (default 20). The table's context (its
name, kind, traced source, neighbour names, its dbt evidence) is sent once per request instead of once per item. Each
item in the answer is still checked and saved on its own: a bad item never sinks the others. If the whole answer can't
be read, or the gateway discards it (a detector match), every item in that request is "not drafted" with the reason, and
the next run tries them again. **The FEC model needs 3 requests:** Candidates (12 items), Committees (13), Independent
Expenditures (17).

### Rate limits

- `model_drafting.requests_per_minute` (default 5): `draft_model.py` waits between requests. That's the only pacing; the
  gateway stays as it is.
- **The 429 stop.** The gateway raises a new `RateLimited` (a `GatewayBlocked`) instead of exiting, and logs the attempt
  as decision `rate_limited`. `draft_model.py` stops the run, keeps every draft already saved, and says how many items are
  left. `draft_metric.py` catches it and prints today's message, so its behaviour doesn't change.
- **Re-runs skip** an item that already has a current draft (same item fingerprint); `--redraft` drafts it again.
- `max_requests_per_run` (default 50) caps one run.

### The command: a new `scripts/draft_model.py`, not `scan_model.py --draft`

`scan_model.py` and the reader promise "nothing sent to AI" and import nothing from the AI side; a safety check can keep
that true only if drafting lives elsewhere. `draft_model.py` mirrors `draft_metric.py`: the script talks to the gateway,
and the checks, stamping, saving and rejecting live in the AI-free core (`countersign_core/model_drafting.py`).

```
python scripts\draft_model.py draft [--where MODEL] [--table NAME] [--kind table|column|measure]
                                    [--include-passing] [--limit N] [--redraft] [--provider NAME] [--dry-run]
python scripts\draft_model.py list   [--where MODEL] [--stale]
python scripts\draft_model.py review ITEM_OR_DRAFT
python scripts\draft_model.py check  ITEM_OR_DRAFT          # after you edit a draft by hand
python scripts\draft_model.py reject ITEM_OR_DRAFT --reason "..."
```

Only failing items by default. `--dry-run` reads, gathers and filters, then prints kinds and counts (never the text) and
calls no model, so it works offline and in CI. `--limit` counts items, not requests.

The settings block (demo; the template has `enabled: false` and the same numbers):

```yaml
model_drafting:                            # AI drafts of Power BI descriptions (C6). Every request goes through the
                                           # gateway (ai_policy.yml, the sensitivity block, each model's level);
                                           # drafts are saved unsigned in the git-ignored drafts/powerbi/
  enabled: true
  kinds: [table, column, measure]          # which items may be drafted
  requests_per_minute: 5                   # 1 to 60
  max_items_per_request: 20                # 1 to 50: a table's items are split into requests of this size
  max_requests_per_run: 50                 # 1 to 1000
  neighbour_names: 50                      # 0 to 200: names of other columns and measures in the same table
  evidence:
    dbt: by_lineage                        # by_lineage | off (off: no dbt manifest needed)
    same_model_descriptions: true
    reference_documents: true
  description:
    max_chars: 400                         # 100 to 2000
    first_sentence_max_chars: 200          # Copilot reads the first 200 characters
```

### Saved drafts, stale drafts and the logs

Drafts go to the git-ignored `drafts/powerbi/<model key>/<draft id>.yml`, where the draft ID is `pbi-` and the first 10
characters of the item key's hash (a measure called `Margin %` can't break a file name). `drafts/*.yml` (metric drafts)
is untouched. A saved draft (made up):

```yaml
# DRAFT for a Power BI item. Not signed; nothing is written to the model until C7. Review every line.
# Item: "pbi:contoso-sales:measure:Sales:Order Count"
# Drafted by claude (claude-sonnet-5-5) on 2026-12-16; policy 6b3e75fe035a4aeb; model level internal
# Catalog: not connected (C8)
# Check result: PASS
#   warning: the first sentence runs to 214 characters; Copilot reads the first 200
item: "pbi:contoso-sales:measure:Sales:Order Count"
item_fingerprint: "sha256:5c1e…"           # the item as it was read; a different one now makes the draft stale
kind: measure
supporting: false                          # from the C5 convention
basis: cited                               # cited | best_guess
description: >-
  Number of distinct sales orders placed, counting each order once however many lines it has; excludes returns.
evidence:
  - id: "dbt:fct_orders.order_id"
    used_for: what is counted
    kind: dbt column description
    location: models/marts/fct_orders.yml
    excerpt: "One row per order line; order_id identifies the order."
conflicts: []
```

**Stale:** a draft whose `item_fingerprint` no longer matches the item can't be signed: "the item changed since it was
drafted: draft it again". **Logs:** every attempt, refused ones too, writes a line to `governance/draft_log.jsonl` (the
committed log: item key, model key, provider, model, basis, evidence released and cited, errors, warnings, the draft
file; the answer's text only after it passed the detectors and identity patterns, otherwise its hash) and the gateway's
git-ignored audit log. A gateway audit line for one request (made up):

```json
{"at": "2026-12-16T10:04:11", "purpose": "draft_model", "provider": "claude", "model": "claude-sonnet-5-5",
 "policy_sha256": "6b3e75fe035a4aeb", "items_sent": 41,
 "sent_by_kind": {"instruction": 2, "model_metadata": 31, "expression": 2, "evidence": 6},
 "sent_by_sensitivity": {"public": 4, "internal": 37}, "sent_by_source_type": {"countersign": 2, "pbi": 33, "dbt": 6},
 "withheld": [{"source": "pbi:contoso-sales:measure:Sales:Notes Link#expression", "kind": "expression",
               "sensitivity": "restricted", "reason": "sensitivity 'restricted' is above what may be sent to claude ('internal')"}],
 "prompt_sha256": "…", "decision": "sent"}
```

## 7. Commit 3: review and signing

### Power BI items become governed items

- **Item ID:** C5's key, `pbi:<model key>:<kind>:<table>[:<item>]` (for example `pbi:fec:column:Candidates:party`).
  Ledger `kind`: `pbi_table`, `pbi_column` or `pbi_measure`. Section: `metadata`. **No ledger format change** for single
  sign-offs: a schema 3 entry already has every field needed (item, kind, fingerprint, signer, role, rubric, tests).
- **What is signed** ("this description is approved for this item"): a definition made of the item as C5 reads it
  *without* its description, plus the approved description, its basis and its cited evidence IDs:

  ```json
  {"kind": "pbi_column", "item": "pbi:fec:column:Candidates:party", "model_logical_id": "…",
   "definition": {"dataType": "string", "summarizeBy": "none", "hidden": false, "displayFolder": null, "...": "..."},
   "description": "Full name of the candidate's political party, as the FEC records it.",
   "basis": "cited", "evidence": ["dbt:dim_candidates.party"]}
  ```

  Its SHA-256 is the ledger fingerprint, and the snapshot in `governance/signed/` keeps it exactly (snapshots are already
  written before the ledger entry).
- **Status of a Power BI item**, worked out by `pbi_items.py` from the ledger's latest entry, its snapshot and the files:

  | Status | When |
  |---|---|
  | signed | the item (without its description) still matches the snapshot, and the file's description is the signed text |
  | **signed, not yet in the model** | the item still matches, but the file doesn't hold the signed text yet: C7 writes it |
  | edited since signing | the item itself changed (its DAX, type, folder, summarize setting...) |
  | revoked, unsigned | as for dbt items |

  So C7's write-back turns "signed, not yet in the model" into "signed" without a new signature, and a later edit to the
  description in Desktop shows "edited since signing". Until C7, "signed, not yet in the model" never counts toward
  anything Copilot reads, and the Status screen says so.
- **Owner:** an optional `owner:` (a signer ID) on a model's entry in `model_source.folders`; when set, only that person
  can sign the model's items, the same rule as dbt items (Q12). No owner means any signer with an allowed role.
- **Sign-off checks** (`plan_sign` for `pbi:` items): a current, non-stale draft; its checks pass when re-run at signing
  (rubric minimums, vague phrases, citations against its saved excerpts, numbers, max length); the identity and role
  rules; tests "nothing to check" (Power BI items have no dbt tests); and for a best guess, an explicit confirmation.

### Review on the command line (and the core a Review screen will use)

```
python scripts\draft_model.py review "pbi:fec:column:Candidates:party"
```

shows the item (kind, table, data type, folder, hidden, supporting or not), its current description if any, the draft
with a mark at character 200, its basis, each cited excerpt beside the part it supports, conflicts, the check result,
whether it is stale, and the exact sign command. Editing: change the `description:` in the draft file, then
`draft_model.py check` re-runs every check (evidence can't be edited by hand; an edited excerpt fails, as for metrics).
Reject: `draft_model.py reject ITEM --reason "..."` moves the draft to `drafts/powerbi/rejected/` and logs who rejected it
from the identity source, never typed text (R-021).

Signing, which you run yourself:

```
python scripts\sign.py sign "pbi:fec:column:Candidates:party" --signer <your signer ID>
python scripts\sign.py sign "pbi:fec:column:Independent Expenditures:image_number" --signer <ID> --confirm-best-guess
```

`sign.py sign` shows each item's description, basis and evidence before its "I have reviewed" prompt. A best guess is
refused without `--confirm-best-guess`, even with `--yes`. `sign.py status --kind pbi` lists Power BI items.
`sign.py sign` already takes several items at once (one ledger entry each, no batch fields), which is allowed today
and is what you'd use for the FEC items if C6b isn't built yet.

## 8. Bulk sign-off (R-093): a separate step, C6b, right after

**Planned in `docs/plans/bulk_signoff.md`** (waiting for approval), which replaces this section where they differ.

**Recommendation: its own step, planned and approved on its own, built right after commit 3 and before you sign the FEC
items** (Q6). Reasons: it unlocks the reserved ledger fields `batch_id`, `batch_size` and `batch_exception`, which is a
ledger format change that needs your OK on its own; it applies to every item kind, dbt items included; and it brings new
settings (who may sign in bulk, the largest batch, on or off). If you'd rather have it in C6, it becomes commit 4 exactly
as below.

What it would build, exactly as the spec says: the Inbox's filters (model, item kind, owner, Inbox status; only models the
signer owns); a summary counted by query, each count listing its items; items with open findings or missing required
fields left out by default and added back only one at a time (never by select-all); failing tests never signable; one
"I have reviewed" confirmation and the typed count; a re-check at write time (an item whose fingerprint changed, or that
someone already signed at the same fingerprint, is dropped and listed); one entry per item with `batch_id` and
`batch_size`, `batch_exception: true` on items added back, all in one append (nothing recorded if it fails); `signing.bulk:
{enabled, roles, max_items}` in `organization.yml`. **What unlocking does to the safety checks:** the check "only people's
decisions are appended to the ledger" today plants an entry with `batch_id` and expects it refused; it would instead plant
batch fields on an entry that has no batch summary behind it, a `batch_size` that doesn't match the number of entries
with that `batch_id`, and a batch written by MCP or the AI tools, and expect each refused. `test_batch_fields_are_reserved`
becomes tests of the new rules. The MCP server and AI tools still can't reach any signing function.

The summary line (made up):

```
Bulk sign-off: 42 Power BI descriptions in 1 model (contoso-sales): 36 cited, 6 best guesses.
  Left out: 2 with open findings, 1 stale draft. Not signable: 0 with failing tests.
  Best guesses need their own confirmation. Type 42 to sign 42 items, or anything else to stop.
```

## 9. R-057, synonyms, AI instructions and MCP

- **R-057 (business metric or supporting):** nearly free to *draft* (one more field per measure in the same request),
  but not to finish: the owner's confirmation and saving the choice with the measure (an annotation) are a write-back,
  C7. **Recommendation: later, a C6 follow-up after C7**, so the proposal and its saved form arrive together. C6 keeps the
  C5 convention and shows it on review.
- **Synonyms and AI instructions:** not free. Each needs a rubric rule first (C5 only counts them), its own evidence and
  review, and synonyms are written to culture files. **Later.**
- **MCP:** **later**, as a short follow-up once your real run shows the drafts are good. It would add
  `get_model_draft_context` and `submit_model_draft`, through `governed_tool`, under the `mcp_agent` ceiling (internal),
  so an agent could draft the FEC items (public) but never the Contoso ones, and never sign. C6 changes nothing in
  `mcp_server.py`, so **no Claude Desktop restart is needed**.

## 10. Example output (made up, on contoso.example)

The dry run:

```
python scripts\draft_model.py draft --where "Contoso Sales" --dry-run --provider claude
AI drafting (dry run: nothing is sent, no model is called)
Model: Contoso Sales.SemanticModel  level internal (lowered_because: "Made-up sales data, no customers"; suggestion confidential)
  Items failing a description rule: 9 (1 table, 6 columns, 2 measures)
  Already drafted (current): 0. Stale drafts: 0. Not drafted: 1 (name not shown: a person is inside it)
  Requests: 4 (Customers 3 items, Date 2, Returns 1, Sales 3); at 5 a minute, about 1 minute
  Would send: instruction 8, model_metadata 61, expression 2, evidence 4
  Would withhold: expression 1 (restricted: an identity pattern matched), model_metadata 0
  Evidence: dbt 0, same model 3, reference 1. Expected: 2 cited, 7 best guesses
  Never sent: M text, connections, parameters, RLS filters, role members, entered data, sample values
```

A measure that cites dbt evidence:

```
[DRAFTED] "pbi:contoso-sales:measure:Sales:Order Count"  (cited: dbt:fct_orders.order_id)
  Number of distinct sales orders placed, counting each order once however many lines it has; excludes returns.
```

A best-guess column:

```
[DRAFTED, BEST GUESS] "pbi:contoso-sales:column:Customers:Segment"  (no evidence released; from names and data types)
  Customer group used to compare sales across types of customer (text). A best guess: confirm it before signing.
```

A refused item:

```
[NOT DRAFTED] "pbi:contoso-sales:column:Customers:(name not shown)"  its name has a person inside it (identity pattern),
  so nothing about it may be sent
```

A stale draft:

```
[STALE] "pbi:contoso-sales:measure:Sales:Margin %"  the item changed since it was drafted on 2026-12-16 (its DAX or
  settings changed): draft it again with --redraft. It can't be signed as it is.
```

The 429 stop:

```
Stopped at request 2 of 4: the provider's rate limit was reached (HTTP 429). 3 items drafted and saved, 6 left.
Run the same command again later: items with a current draft are skipped.
```

## 11. Safety

New safety checks (group `model drafting` unless noted), each with the real gateway and policy and the stand-in model:

| Commit | Check |
|---|---|
| 1 | (policy) the combined policy is the new pin, and `BASELINE` is unchanged for every audience |
| 1 | (policy) comments are always stripped; `expression_text` accepts only its two values; kept literals make an expression at least confidential |
| 1 | M text, connection details, parameter values, RLS text, role members and entered data are never built into a piece (every piece the core builds for the Contoso fixture is listed and checked by kind and source) |
| 1 | a model level never lifts a restricted value or name; `restricted` withholds every piece |
| 1 | a level below the suggestion without `lowered_because` is refused (not checked), in the settings check and at drafting |
| 1 | gemini receives a model's metadata only when the model is public |
| 2 | **the planted C5 values** (the `DataFolder` user path, the `Targets` partition path, the `Region Managers` filter address, the OneDrive URL in a measure's DAX) appear in no request, no saved draft, no draft log line, no audit log line and no Status data, for every provider, with the Contoso model set to internal in a throwaway settings copy |
| 2 | only `ai_gateway.py` reaches a model: `draft_model.py` and the core import no network library; the core imports nothing from the gateway; `scan_model.py`, `pbip_model.py` and `model_rules.py` import nothing from the AI side |
| 2 | every Power BI piece reaches a model only through `Gateway.send` (the AST check extended to `draft_model.py`) |
| 2 | the answer is checked by the detectors (the gateway) and the identity patterns (the core) before anything is saved; a planted email or OneDrive path in a stand-in answer leaves nothing saved and logs the refusal |
| 2 | (ci) the stand-in answers work only with a stand-in gateway; `draft_model.py` refuses `--response-file` outside a test run, and CI never calls a model |
| 3 | (agents) the MCP server and `draft_model.py` can't reach signing, the ledger store's append or snapshots |
| 3 | a best guess can't be signed without its confirmation, and a stale draft can't be signed at all |
| 3 | (structure) the Status screen still only reads |

## 12. Not checked, never a quiet pass

| Situation | Result and exact reason |
|---|---|
| `model_drafting.enabled: false` | nothing drafted: "model_drafting.enabled is false" |
| The provider isn't allowed, is unknown, or none is | refused before anything is gathered (the gateway's message); logged `blocked_provider` |
| Offline (CI or `COUNTERSIGN_OFFLINE=1`) | refused: the gateway's offline message; `--dry-run` still works |
| The model's level is above the provider's ceiling | each item "not drafted: the model's level confidential is above what may be sent to claude (internal)" |
| The level is below the suggestion with no reason | the whole model not checked (section 3, rule 6) |
| The model won't read (C5 problem) | "not drafted: <C5's reason>" |
| `adapters.model_source: none` | "adapters.model_source is none: no Power BI model files are read" |
| No dbt manifest while `evidence.dbt: by_lineage` | nothing drafted: "needs the dbt manifest: run dbt parse inside fec_semantic (dbt descriptions are evidence)". Drafting without it would turn cited items into best guesses |
| No evidence released and best guesses switched off | "not drafted: no released evidence and best guesses are off (rubric.yml power_bi_drafts)" |
| The item's name has a person inside it | "not drafted: its name has a person inside it" |
| The answer can't be read, or has no entry for an item | "not drafted: the answer couldn't be read" / "the answer had no entry for this item" |
| The gateway discarded the answer | "not drafted: the answer contained sensitive-looking content and was discarded" |
| HTTP 429 | the rest "not drafted this run: the provider's rate limit was reached" |
| The item changed after drafting | "stale: the item changed since it was drafted"; can't be signed |

## 13. Tests (all offline, stand-in model only)

Commit 1: model levels (none, each level, restricted, string and map entries), the suggestion from lineage (all public,
one untraced table, a confidential mart), below-suggestion with and without a reason, the settings check's messages, what
is sent per item kind and what never is, DAX stripping (comments of all three kinds, literals with `""` inside, `'Table'`
names kept, an identity pattern after stripping), the two `expression_text` values, the new pin.

Commit 2: evidence per source (dbt table, column and metric matches; same-model descriptions; reference passages), the
grouping (chunks, one request per table), citations real, withheld and invented, the best-guess flag (both, neither, a
best guess with a citation), the numbers check (section 4's cases), rubric minimums and vague phrases on drafts, max
length and the 200-character warning, conflicts kept, answer detectors and identity patterns, a whole-answer failure, the
429 stop and resume (finished drafts kept, the next run skips them), `--redraft`, `--limit`, `--dry-run` sending nothing,
stale drafts, the draft log and audit lines, the stand-in answers pinned.

Commit 3: the signed shape and its fingerprint, every status (signed, signed not yet in the model, edited since signing,
revoked, unsigned), review output, check after a hand edit, an edited excerpt refused, reject with a reason and the
identity, sign with and without `--confirm-best-guess`, a stale draft refused, the owner rule, every existing ledger entry
still verifies, `sign.py status --kind pbi`.

## 14. Your real run (after commit 3; I never call a real model)

1. Pull, then run the pipeline: `powershell -ExecutionPolicy Bypass -File .\run_pipeline.ps1 -SkipLoad`.
2. Optional but wise first: in Desktop, set `election_cycle` and `election_year` to Don't summarize and save. Changing
   them after signing would void those two columns' signatures, since the summarize setting is part of each item.
3. Pick a provider. The FEC model is public in the demo, so **gemini** (public-only) and **claude** both work.
4. Draft for real: `Remove-Item Env:COUNTERSIGN_OFFLINE` if it's set, then
   - `python scripts\draft_model.py draft --where FEC --provider gemini --dry-run` (expect 42 items, 3 requests),
   - `python scripts\draft_model.py draft --where FEC --provider gemini --limit 5`,
   - review those five (`draft_model.py list`, then `review`), and if they look right,
   - `python scripts\draft_model.py draft --where FEC --provider gemini` for the rest (finished drafts are skipped).
5. Review each draft; edit and `check`, or `reject --reason`.
6. Sign them yourself: `sign.py sign` with the item IDs (several at once is fine), adding `--confirm-best-guess` for the
   best guesses; or wait for C6b and sign them as one batch.
7. Re-run the pipeline. The Status screen should show the signed items as "signed, not yet in the model" until C7.
8. Commit the ledger, the snapshots and the draft log lines when you're ready (I can stage named files when you ask).

## 15. Docs and statuses

| Where | Before | After |
|---|---|---|
| `docs/plans/connectors.md`, C6 row | "AI drafts descriptions and best guesses ... Needs a deliberate policy change" | Plan link, each commit as built, the new pin, the FEC split, and that C6b follows |
| `CLAUDE.md`, Current work | "C5 done; C6 next" | C6's commits as built; C6b next |
| `CLAUDE.md`, Key files | no drafting rows for Power BI | rows for `draft_model.py`, `countersign_core/model_drafting.py`, `countersign_core/pbi_items.py`; the `ai_policy.yml` row names the two new kinds and `expression_text`; the `policy_baseline.py` row gets `6b3e75fe035a4aeb` |
| `docs/model_drafting.md` (new) | none | For a Power BI owner: what is sent and never sent, levels and the suggestion, best guesses, review, signing, the 200 characters |
| `docs/model_checks.md` | checks only | one paragraph pointing to drafting |
| `governance/templates/organization.yml` | no `model_drafting`; folders as strings | `model_drafting:` with `enabled: false`; the folder entry form with `sensitivity` and `lowered_because` explained; no folders |
| Status screen | Power BI model checks | plus "AI drafting" per model and Power BI sign-off counts |

Requirement statuses for you to update (I don't edit the requirements docs): R-027 and R-028 "partly built" (Power BI
descriptions); R-024 note "dbt through lineage, reference documents and labelled best guesses built; catalog and source
systems later"; R-022, R-023, R-025 and R-029 notes that they now cover Power BI drafts; R-037 note "C6: people,
restricted values, M and RLS never sent"; R-093 "built" only after C6b.

## 16. Commands I'll run before each commit, and what I expect

```powershell
powershell -ExecutionPolicy Bypass -File .\run_pipeline.ps1 -SkipLoad
```

Expected after each commit: every step passes, the rubric 8/8, the safety checks and tests at section 1's counts (exact
numbers reported), the model checks on the made-up model unchanged, `sign.py verify` clean, and the audit log's
`policy_sha256` `6b3e75fe035a4aeb` from commit 1 on. Commit 2 adds a pipeline step, `draft_model.py draft --dry-run
--if-configured` (no model call; prints counts). Then `git status`, shown to you, with your note in
`docs/plans/service_scan.md` left out, and only named files staged. No Claude Desktop restart: `mcp_server.py` doesn't
change.

## 17. Risks

- **Item names as evidence IDs.** Keys like `pbi:fec:column:Independent Expenditures:amount` have spaces; a model may
  copy one wrongly. A miscopied key is an error on that item only, and the next run retries it.
- **Stripping loses meaning** (`"oppose"`). Evidence usually carries it; the review shows the full DAX to the person.
- **The suggestion is only as good as lineage.** A table that traces to a mislabelled dbt model inherits the wrong level.
  It can only be as low as the dbt label, which is already what the metric drafter trusts.
- **The summarize setting is inside each item's fingerprint**, so fixing R-074 after signing voids those signatures
  (section 14, step 2).
- **A big request** (a table with 200 columns) is split by `max_items_per_request`, but each chunk repeats the table's
  context: more tokens, never a bigger single answer.
- **Free-tier limits** change without notice; the 429 stop and resume make that an inconvenience, not a loss.

## 18. Questions for me (each with my recommendation)

1. **How a model gets its level:** a `sensitivity` per folder entry, the lineage suggestion, and `lowered_because` for
   anything below it, the FEC model set to public. *Recommend: yes, as in section 3.*
2. **DAX:** its own kind `expression`, literals and comments stripped by default (comments always). *Recommend: yes.*
3. **One item or a table per request:** *Recommend: a table per request, chunks of 20, each item checked alone.*
4. **Rate-limit setting:** `requests_per_minute: 5`, stop on 429, resume by skipping current drafts. *Recommend: yes.*
5. **Best-guess flag and the rubric version:** the `power_bi_drafts` section, version stays 1, existing sign-offs proven
   valid. *Recommend: yes.*
6. **Bulk sign-off:** *Recommend: its own step, C6b, right after commit 3, with its own plan, because it is a ledger
   format change.* Meanwhile `sign.py sign` with several IDs works.
7. **R-057, synonyms and AI instructions:** *Recommend: all later; R-057's proposal after C7 so it can be saved.*
8. **MCP:** *Recommend: later, a short follow-up after your real run.*
9. **New permissions or network addresses:** none. The providers are already allowed; nothing new is installed; no
   dependency is added.
10. **The new command:** `draft_model.py`, keeping `scan_model.py` free of AI. *Recommend: yes.*
11. **Review screen in the app:** C6 reviews on the command line over core functions; the app's Inbox and Review screens
    stay their own step (review_app.md step 7), which you start when you want. *Recommend: yes.*
12. **An owner per model:** an optional `owner:` on a folder entry, so only that signer signs its items; the FEC model
    set to your signer ID. *Recommend: yes.*
13. **Measures matched to dbt metrics by name** (`Independent Expenditures Opposing` to
    `independent_expenditures_opposing`), as evidence. *Recommend: yes; it is the one measure that fails today.*
