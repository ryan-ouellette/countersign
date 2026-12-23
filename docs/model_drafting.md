# AI drafts for Power BI model items: what is sent, and at what level

This page is for whoever owns a Power BI model checked by Countersign. It explains what Countersign may send to an AI
model when it drafts descriptions for the model's tables, columns and measures, what it never sends, and how a model
gets its sensitivity level. The plan is `docs/plans/model_drafting.md` (Connectors step C6).

**Built (C6):** the levels, the suggestion, what may be sent, the formula stripping, the drafting command, review, and signing
one item at a time or many at once (C6b). A description the model already holds can be signed as it is, and signed
descriptions can be written into the model's files (C7, below).

## The rule in one sentence

An AI drafts, a person signs, and only what the policy lets through leaves this machine: the model's own metadata at the
model's level, and never people, data, Power Query (M) text or connection details.

## How a model gets its level

Each model folder in `model_source.folders` (in `governance/organization.yml`) can carry a level:

```yaml
model_source:
  folders:
    - "fixtures/powerbi_model/contoso/Contoso Sales.SemanticModel"   # no level: unclassified
    - folder: "powerbi/FEC.SemanticModel"
      sensitivity: public
      owner: <signer ID>
```

- **No level** means unclassified, which counts as `sensitivity.unclassified_as` (confidential in the demo). The demo's
  ceiling for AI providers is internal, so nothing from an unclassified model is sent.
- **Countersign suggests a level** from lineage: the highest level among the dbt models the model's visible tables trace
  to. A visible table with its own source that traces to no dbt model makes the suggestion `unclassified_as`, because
  nothing says what that data is. Calculated tables and calculation groups are left out, since their rows come from the
  model's other tables. The FEC model's three tables trace to three public dbt marts, so its suggestion is public.
- **Every source of a table counts** (lineage step L1). A table that merges or appends queries, or whose SQL reads several
  tables, takes the highest level of all of them, and one source that traces to no dbt model makes the suggestion at least
  `sensitivity.unclassified_as`. Before L1 only the first dbt model found was used, so this can raise a suggestion and
  never lowers one. A table with one source gets the same suggestion as before.
- **A level at or above the suggestion** needs nothing more.
- **A level below the suggestion** needs `lowered_because:` with a sentence saying why. Without it the model is not
  checked for drafting: nothing is sent, and the Status screen says why. In this file-based demo, the commit that adds
  the reason (by a listed signer, which the commit identity guard checks) is the admin's approval. The Status screen
  shows every lowered model and its reason.
- **`restricted`** is allowed, and means nothing from the model reaches AI.
- The demo's levels are pinned (`DEMO_MODEL_LEVELS` in `scripts/countersign_core/policy_baseline.py`). A different level
  in the demo's file fails the pipeline until the pin is changed on purpose, in the same commit.

Power BI sensitivity labels could raise the suggestion later (to confirm on a real model whether PBIP files hold one).
A label never lowers a level.

## What may be sent for one item

| Piece | Kind | Level |
|---|---|---|
| Its kind, table, name, data type, display folder, format string (a measure's; for a date column only whether it shows dates without a time), hidden or not | `model_metadata` | the model's level |
| Its current description, if any | `model_metadata` | the model's level |
| The names (never values) of other columns and measures in its table | `model_metadata` | the model's level |
| Its table's source kind ("file", "native SQL"), and the dbt model's name only when the table links to one | `model_metadata` | the model's level |
| The formula (DAX) of a measure or calculated column, stripped (below) | `expression` | the model's level when string literals are stripped; at least confidential when they are kept |

Any piece with a person inside it (an email, a OneDrive path, a user folder: the identity patterns) is restricted and
withheld, whatever the model's level. An item whose own name, or whose table's name, has a person inside it isn't sent
at all. The gateway then applies the allow-list, each audience's ceiling (gemini always public only) and the detectors,
and logs every request.

## What is never sent

Power Query (M) text, connection details, server and database names, file paths, parameter values, row-level security
filter text, role members, entered-data rows, data values and sample values. These are never built into a request, so no
level or setting can send them. A table whose source has a person inside its path sends nothing about its source.

## Formulas (DAX)

`expression_text` in `governance/ai_policy.yml` says what is removed from a formula before it may be sent:

- comments (`//`, `--`, `/* */`) are always removed;
- `strip_literals_and_comments` (the default) also replaces each string literal with `"…"`, because a quoted literal
  is where a customer name or a person tends to sit. Microsoft's own Copilot measure descriptions ignore literals and
  comments too.
- `strip_comments` keeps literals, and the formula then counts as at least confidential.

`'Table name'` and `[Column]` are names, not literals, and stay. For example:

```
In the file:  CALCULATE([Total Independent Expenditures], 'Independent Expenditures'[support_oppose] = "support")
Sent:         CALCULATE([Total Independent Expenditures], 'Independent Expenditures'[support_oppose] = "…")
```

An organization can stop sending formulas altogether by taking `expression` out of `allowed_kinds`.

## Drafting

Start with a dry run. It prints counts only, sends nothing, reads no `.env`, and saves and logs nothing:

```powershell
.\.venv\Scripts\python.exe scripts\draft_model.py draft --where FEC --provider gemini --dry-run
```

Without `--dry-run` the same command asks the AI model. It drafts each visible table, column and measure whose description
fails the checks (`docs/model_checks.md`). `--table "Independent Expenditures"`, `--kind column` and `--limit 5` narrow it
(put a name with a space in quotes), and `--include-passing` adds items that already pass. One request covers one table, and
requests are spaced out. If the provider's rate limit is reached the run stops, keeps every finished draft and says how many
items are left; the same command carries on from there. If the provider is busy (HTTP 503) or doesn't answer in time, the
gateway tries again after 15, 30 and 60 seconds, then the run stops the same way with the provider's own message.

**What a draft may rest on.** For a measure with a metric link in the model file, the catalog's definition of that metric comes
first (next paragraph). Then the description of the dbt model, column or metric the item traces to by name, then good descriptions elsewhere in the same model, then passages from `reference/`. Each keeps its own sensitivity level. **For a
public model only public evidence is used**: anything else, a source with no level included, is never put in the request, and the
dry run lists it with its level. (The text of a public model's drafts can end up in git, and the AI may repeat a source without
citing it.) A draft
either cites evidence that was really sent for it, or is marked as a best guess, never both. Countersign copies the cited text
in itself, so the AI can't reword a source. If dbt evidence is on and there is no dbt manifest, nothing is drafted, because
items that should cite dbt would quietly turn into best guesses.

**The catalog's definition.** It goes in as `catalog:MET-0001` and holds the metric's name, description, calculation and
exclusions from the newest saved catalog read, and nothing else: no owner, reviewer, note, tag or withheld value. It is used only
when the model and `catalog.sensitivity` are both public. A read that is too old, incomplete or made up gives none; the dry run says
why, and drafting goes on without it. The AI side can't read the ledger, so it takes the link in the model as it stands. Whether that
link is signed is shown when you review the draft. dbt metrics don't get catalog evidence yet, because nothing signed joins a dbt
metric to a catalog metric.

**What is checked, item by item.** The description rules from the model checks, a real citation or the best guess mark, the
maximum length, and figures: a draft may state no figure that isn't in what it cites or in the item's own name. A first
sentence longer than 200 characters is a warning, because Copilot reads only the start. Conflicts the AI noticed are kept for
the owner. A draft that fails is saved with its reasons and is drafted again next time. An answer with a person in it isn't
saved at all.

**Where drafts go.** `drafts/powerbi/` (git-ignored), one file per item, unsigned, each with the model's level. An older draft
is moved to a `replaced/` folder, never overwritten, and a draft edited by hand is left alone unless you pass `--redraft`. When
the item changes in the model, its draft becomes stale. To see them:

```powershell
.\.venv\Scripts\python.exe scripts\draft_model.py list --where FEC
```

**The two logs.** The gateway's audit log (git-ignored) gets a line for every request, with the model's level; that includes
requests that hit a rate limit or failed. `governance/draft_log.jsonl` is committed to git, so it keeps a draft's text, its
conflicts and the AI's answer only when the model's level is public and so is the evidence: a draft that cites evidence that
isn't public, and an answer to a request that included any, are kept as hashes. Otherwise it keeps a hash, problem codes and
counts. It still names the items, so treat item names as something the repo's readers can see.

## Reviewing a draft

```powershell
.\.venv\Scripts\python.exe scripts\review_model.py review "pbi:fec:column:Candidates:party"
```

It shows the item, its description in the model now, the draft with a mark at character 200, and each source beside what it
supports. For a dbt source it says whether Countersign holds a signature for it. For a catalog definition it says whether this
measure's link to that metric is signed ("link not signed" means nobody has confirmed it is the right metric). To check or sign a
draft that cites the catalog you need a catalog read newer than `catalog.max_age_hours`. `draft_model.py list` gives the item IDs; keep
them in quotes, since names may hold spaces.

- **To change the wording,** edit `description:` in the draft file, then run `review_model.py check "<item>"`. Only the
  description may be edited: a citation that isn't what the AI cited, or whose source has changed since, fails.
- **To reject it,** run `review_model.py reject "<item>" --reason "why"`. Who rejected it comes from your git identity. The
  draft is kept in `rejected/`, and the next draft run tries the item again. The log is in git, so a reason may not name a
  person, and for a model or evidence that isn't public the log keeps only a hash of it.

## Signing

Only a person signs, one command at a time:

```powershell
.\.venv\Scripts\python.exe scripts\sign.py sign "pbi:fec:column:Candidates:party" --signer <your signer ID>
```

Every check runs again first, and the text and its evidence are shown before you confirm. A best guess also needs
`--confirm-best-guess`. If the draft, its evidence or the item changes between that moment and the write, nothing is signed.

**Only items of a public model can be signed for now.** Signed text is kept in git (`governance/signed/`), and text from other
models has no home outside git yet. For the same reason, **a draft that cites evidence that isn't public can't be signed**, even
in a public model: its text may repeat the source. Levels are read from the sources themselves, both now and when the item was
drafted, and a source with no level doesn't count as public. A formula is kept only as a hash.

| Status (`sign.py status --model fec`) | What it means |
|---|---|
| signed and in the model (`IN MODEL`) | the item is as it was when signed, and the model holds the signed text. Every word must match; line breaks and spacing may differ |
| signed, not yet in the model | signed, but the model file doesn't hold the text yet. **Doesn't count as signed** |
| description changed in the model since signing (`CHANGED IN MODEL`) | the model holds some other text. **Doesn't count as signed.** Sign the new text with `--from-model` |
| edited since signing | the item or a measure its formula relies on changed; the reason says what. The signature no longer counts |
| not checked | the model or the signed text can't be read, or the item was renamed or removed |

Renaming an item makes a new, unsigned item. If a cited source changes after signing, the signature stays valid; the Status
screen counts those items so someone can look at them again.

### A description the model already holds

```powershell
.\.venv\Scripts\python.exe scripts\sign.py sign "pbi:fec:measure:Independent Expenditures:Candidates Targeted" --signer <your signer ID> --from-model
```

For a description a person wrote in Power BI Desktop. `--from-model` signs that text as it is, never a draft, and the ledger entry
says "signed from the model, no draft". The same rules apply: a public model, the owner, an allowed role, the description rules, and
no person inside. A figure in the text is a warning, not an error, since no AI wrote it. With `--batch` it picks every such
description; one with a warning is left out until you add it with `--include`.

### Many items at once

```powershell
.\.venv\Scripts\python.exe scripts\sign.py sign --batch --model fec --kind column --signer <your signer ID> --dry-run
```

`--batch` picks a set with filters instead of names: `--model`, `--kind` and `--status` (at least a model or a kind). It shows every
item in full, then what is left out and why, then a counted summary. Without `--dry-run` it then asks you to type `reviewed` and
the number of items. It works for dbt models, dimensions, entities and metrics too, never for filing reviews.

- Only items you own are picked: a Power BI model needs an `owner` in `model_source.folders`.
- **Best guesses, and drafts with warnings or conflicts, are left out.** Add one back with `--include "<item>"`, repeated for each;
  the ledger marks it as added back on purpose. An item that single sign-off would refuse can't be added back.
- If an item changes before the write, it is dropped and listed, and the rest are signed. The ledger gets one entry per item, all
  with the same batch ID. Signatures are revoked one at a time.
- `signing.bulk` in `organization.yml` says whether it is on, which roles may use it and the largest batch. A larger set is refused,
  never cut short.

## Writing signed descriptions into the model (C7, C8c)

`scripts/apply_model.py` puts signed descriptions into the model's TMDL files. It uses no AI and no network, and only the model's
owner can run a real write.

1. **Look first.** This is a dry run: it shows the exact lines, what is left out and why, and writes nothing.

   ```powershell
   .\.venv\Scripts\python.exe scripts\apply_model.py --model fec
   ```

2. **Close Power BI Desktop.** It reads a project only when it opens it, so it could save old text over the new. Nothing is written
   while any Desktop window is open, or when Countersign can't tell.
3. **Write.** It shows the same lines, asks you to type how many descriptions (or measures) there are, saves a backup, then writes.

   ```powershell
   .\.venv\Scripts\python.exe scripts\apply_model.py --model fec --write
   ```

Only description lines (`///`) and a measure's one metric link note (the annotation `Countersign_MetricLink`) change. `--table`, `--kind`, `--item` and `--limit` narrow the set.

**What is written:** only an item whose signature stands under the current rubric and whose text isn't in the file yet. Everything else
is left out with its reason. In particular:

- **A description someone changed in the model is never overwritten.** Sign the new text (`sign.py sign --from-model`), or clear it in
  Desktop and run the write again.
- **A description that was written once and taken out since** is left out until you name it with `--include "<item>"`.
- **Metric links and metric endings** (C8c): a signed link adds its note and, under the signed description, a last line such as
  "Metric: Net revenue (MET-0101)". A later run replaces them when the catalog's name or ID changes, and takes them out when you
  revoke the link. `docs/metric_links.md` explains each case. That last line is never drafted, never signed and never sent to AI.
- **A file that changed since the diff was shown** is refused as a whole; the other files go on.

**To undo:** `--backups` lists what can be undone. `--undo <backup ID>` shows what would go back; add `--write` to do it. It puts back
only the descriptions, metric endings and link notes that write changed, so anything else saved since stays. It takes no signature away: the items are then signed,
not yet in the model. An undo makes its own backup, so it can be undone too.

**What is kept:** backups in the git-ignored `backups/model/` (`model_writeback.keep_backups` per model), and one line per file in
`governance/model_writes.jsonl`, which is committed. The log holds item IDs, hashes and the signer ID, never a description, an ending or a link.
`model_writeback.enabled: false` turns writing off; the starter template has it off.

## Settings

`model_drafting:` in `governance/organization.yml`. The starter template has it switched off.

| Setting | What it does |
|---|---|
| `enabled` | false means nothing is drafted |
| `kinds` | which of table, column and measure may be drafted |
| `requests_per_minute`, `max_items_per_request`, `max_requests_per_run` | pace and size of a run |
| `neighbour_names` | how many names of other items in the table may be sent with an item |
| `evidence` | `dbt` (`by_lineage` or `"off"`), `same_model_descriptions`, `reference_documents` |
| `description` | `max_chars` (an error above it) and `first_sentence_max_chars` (a warning above it) |

Whether best guesses are accepted at all is a rubric rule: `power_bi_drafts` in `governance/rubric.yml`.
