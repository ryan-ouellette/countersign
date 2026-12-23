# C8d: writing signed work to the catalog

**Status: approved by the owner on 2026-12-22, with all twelve recommendations (section 17) and the seven calls in section 2.2.**
**P1 is done** (2026-12-22): the seven calls match OpenMetadata's own API description (below). **All four commits are built, so C8d, C8e and C8 are done.** **P2 is
done** (2026-12-22): a new metric is Approved at once, and the owner approved what that changes (below and section 6). The plan builds on `docs/plans/catalog.md` section 15 (the outline of C8d) and section 3 (the split), and on C8b and C8c
(`catalog_openmetadata.md`, `catalog_links.md`).

**What P1 settled.** The file calls itself 2.0.0-SNAPSHOT, a label left in the 2.1.2 build; its metric fields match the release we read.

| To confirm | What the file says |
|---|---|
| the seven calls of section 2.2 | all there, with the same methods, paths, `fields` and body parts. A name in the address is the "fully qualified name", which for a metric is its name |
| a formula in DAX (section 10.3) | the languages are SQL, Java, JavaScript, Python and External, so the measure's formula goes as **External** |
| the status words (section 6) | Draft, In Review, Approved, Archived, Deprecated, Rejected, **Unprocessed**. It doesn't say which one a new metric gets: P2 |
| the names of the rights (section 2.3) | `Create`, `EditDescription`, `EditCustomFields` exist, and so does a separate `EditStatus`. There is no right for just the type, unit or formula |
| a name in use gives 409; `test` inside a patch | **not said.** The code relies on neither: any 4xx is a refusal, and the read-back is the real guard. The first real write shows it |
| who approved (section 9) | there are calls for tasks (`GET /api/v1/tasks`) and workflow runs. Not added: I ask for that call before commit 3 |

**What came out differently in commit 1:** the `write` capability stays false until commit 2, because no command can write yet; a right that depends
on a condition counts as missing when it is needed, and as too much when it isn't.

**What came out differently in commit 2** (`docs/catalog_writes.md` explains the result to an owner):

- A write that the catalog clearly refused, or that never arrived, is logged as `refused` with the reason code `not_written`. `created` comes with
  commit 3.
- After any write the entry shows NOT CHECKED until the catalog is read again, because the newest read is older than the write. An undo needs that
  read too.
- When the catalog stores something else than the signed text, the run stops there and says "written, but not as signed".
- A metric with no custom properties at all is refused for a custom property: Countersign never writes `extension` as a whole. Fill one in by hand
  first.
- Whoever signed an entry can always revoke it, with no catalog read. So can an owner of a Power BI model the metric is for.
- `prepare` keeps the fields signed before, because a new signature replaces the whole entry.

**What P2 showed, and what it changed** (approved by the owner on 2026-12-22, before commit 3):

- With MetricApprovalWorkflow suspended, a new metric is **Approved** at once, and still is after its description is edited. My guess,
  Unprocessed, was wrong, so nothing is added to the status map.
- **Countersign never presents a status its own create caused as a person's approval.** Such a metric counts as a problem, "Approved by
  catalog default, nobody signed off", in the write report and in `scan_catalog.py --checks`, and isn't counted as certified, until a
  person changes the status in the catalog. Section 6 has the clearing rule.
- **A text written into an approved metric** gets a note in the write report: "nobody has approved the new text in the catalog". A note, not
  a problem.
- Countersign still sets no status, and the calls stay the seven of section 2.2.

**What came out differently in commit 3:**

- `draft_catalog.py` saves only drafts that pass their checks, straight into the metric's entry file. It needs a measure in a public model that
  links to the metric. Fields signed before are kept when the entry is signed again; to drop one, revoke the entry first.
- An AI draft is signed only as the AI wrote it: its text and citations must match the draft log, and each source must still say the same.
- Approvals are counted only when made after the text was signed. No saved read holds approvals, so every signed metric says "no approval by a
  person" until the live call has its own yes. `review_catalog.py person` makes the hash.
- The Collibra payloads take the writer's own changes (`MetricChange`, `NewMetric`). The ID of a new asset is only known from Collibra's answer, so
  its fields are a second step.

**What your real run showed (commit 4, C8e, 2026-12-22).** Eight signatures (ledger 112), and four writes to the catalog: MET-0003's
description, MET-0004's denominator, a new metric (MET-0006 Independent expenditures supporting) and then its two remaining fields. In the
model: two new measures with their descriptions, endings and link annotations.

- The catalog took the seven calls as planned. The formula went in as `External`, and the new metric came back **Approved** at once.
- "Approved by catalog default, nobody signed off" showed in the write report and in the first read after it. It **cleared with the read made
  while the metric was In Review**.
- Your catalog's last checks: **51 passed, 5 failed, 9 not checked, 1 nothing to check**. Two failures are your catalog's, the missing metric
  tables of `fec` and `fec-archive`; the other three are the made-up Contoso model's unsigned links. The made-up catalog: 70 / 13 / 6 / 4, as expected.
- The AI provider was busy and timed out; a lighter model of the same provider wrote the drafts.
- Power BI Desktop added a trailing space to three blank description lines. No signature noticed, because spacing may differ.
- `match` says "the same calculation, unit and column" of a measure that also has a filter. A person has to look at the filter.
- **Two fixes.** An AI draft that cites its metric's own catalog text was reported as "changed since signing" once that same entry had been
  written; it now says so only when something else changed. And the bulk summary says "catalog entries", not "catalog_entrys".

**Question 9, settled on 2026-12-23** (missed during the real run). Desktop showed an **empty** cell, not $0, for a candidate with no opposing
spending. The formula was changed, not the description, because the signed dbt metric and MET-0002 say $0 too. It adds 0 only when there is some
spending, so visuals still leave out candidates with none. Two descriptions were signed again (ledger 114). The made-up catalog's checks are now
69 / 13 / 7 / 4: whether a formula with an `IF` fits its metric's type is for a person.

After C8d, a person can sign what a catalog metric should say, and Countersign writes exactly that into the catalog. A Power BI
measure with no metric can become a new one: checked for a match, signed lightly, created, linked, then signed in full.

**Who does what.** Only the owner runs `sign`, `revoke`, `--live`, `--write` and `--undo`, dry runs of `sign` and `revoke` included.
Claude builds and tests on the made-up catalog, a fake server and throwaway projects. Nobody's status is ever set by Countersign.

**"(to confirm)"** marks something about OpenMetadata 2.1.2 that nothing in this repo proves. Section 13, step P1 settles most of them
with one file. Until then the code isn't built on them.

## 0. What I found

| # | Found | What I propose |
|---|---|---|
| 1 | **Nothing signed says what a catalog metric should hold.** The ledger signs dbt metrics, Power BI descriptions and links. No signed thing joins a dbt metric to a catalog metric (`catalog_links.md` section 10) | a new signed item, the **catalog entry**: the exact values, field by field, and where each came from (section 3) |
| 2 | **MET-0004's denominator is covered by signed text.** The prompt says no signed text covers it, but the signed definition of `metric:share_of_spending_opposing` holds `denominator: total_independent_expenditures` | write it (section 5) |
| 3 | **Four of the five catalog descriptions already equal the signed dbt text**, in the made-up catalog. Only MET-0003 differs ("Candidates."). The owner's live MET-0001 may differ slightly; the first dry run will show it | one description to write, not five |
| 4 | **dbt labels differ from the catalog's display names** (MET-0002: "Independent expenditures opposing candidates"; MET-0004: "Share of independent expenditures opposing candidates"). Writing them would make a metric ending out of date and break the exact name match for the new share measure | renames of existing metrics are out of scope (section 7) |
| 5 | **All five say `exclusions: None.`, and that isn't true:** the signed descriptions name exclusions. No signed text covers the exclusions field on its own | left as it is, unless the owner wants to sign a text (question 4) |
| 6 | **OpenMetadata doesn't hand out a metric ID.** `metricId` is a custom property typed by hand. The spec's "the catalog assigns its ID" doesn't happen here | the owner types MET-0006. Countersign never makes one up |
| 7 | **The outline's "never sets a status, except creating a Candidate" is wrong now.** The catalog decides a new metric's status | create, read back, report what the catalog says (section 6) |
| 8 | **A new metric's status while the workflow is suspended can't be told offline.** One hint: the real data model records, which have no approval workflow, hold `Unprocessed`, a status that isn't in our map | the owner looks, before commit 3 (step P2) |
| 9 | **The outline also writes "the reports that use a metric".** Nothing in Countersign knows that yet | out of C8d |
| 10 | **"The approver is in the workflow history" holds only when a person approved.** A metric the workflow approved by itself has no approver, and `updatedBy` alone doesn't prove an approval | not checked, never "0 cases" (section 9) |
| 11 | **The read client can't write, by design.** Its self-check demands eight calls, all GET, and its transport refuses anything else | leave it alone; a separate module writes (section 2) |
| 12 | **A gap in something already signed.** The signed description of *Independent Expenditures Opposing* says it shows $0 rather than blank. As far as I know, its formula (`CALCULATE` over a `SUM`) gives a **blank** when no row matches. The dbt metric does give 0 | not touched here. It is signed, so the owner decides (question 9). The new share measure is written so it can't copy the problem |

**The ledger needs no new field.** `kind` isn't checked against a list, so two new values (`catalog_entry`, `catalog_shell`) fit schema 3, as
`pbi_link` did, and all 104 entries stay valid. A new kind of signed item is still the owner's call: question 1.

**How the numbers were worked out.** I copied the committed files to a scratch folder outside the repo, changed the made-up catalog and the
FEC model there step by step, and ran today's reader and checks. Rows that need a signature, and rows of a check that doesn't exist yet,
are counted by hand and say so.

## 1. Expected numbers

| | Now | Commit 1 | Commit 2 | Commit 3 | Commit 4 (your run) |
|---|---|---|---|---|---|
| Unit tests | 1,687 | about 1,735 | about 1,810 | about 1,880 | about 1,885 |
| Safety checks | 170 | 174 | 179 | 184 | 184 |
| Rubric | 8/8 | same | same | same | same |
| Policy fingerprint | `6b3e75fe035a4aeb` | same | same | same | same |
| Ledger entries | 104 | 104 | 104 | 104 | **112** |
| FEC model checks (passed / failed / not checked) | 59 / 0 / 0 | same | same | same | **61 / 0 / 0** |
| FEC model fingerprint | `d67f08ee14addc11` | same | same | same | changes, then pinned |
| Contoso model fingerprint | `cb80b6d644d0f45d` | same | same | same | same |
| Catalog checks (passed / failed / not checked / nothing to check) | 50 / 16 / 6 / 4 | same | same | same | **70 / 13 / 6 / 4** |

Unit test and safety check counts for later commits are estimates. The policy fingerprint stays because drafting uses content kinds that are
already allowed (`model_metadata`, `expression`, `evidence`), and nothing in `ai_policy.yml` or the `sensitivity` block changes.

**The eight new ledger entries:** two catalog entries (MET-0003, MET-0004), two measure descriptions, one shell, two links, one full entry.

**The catalog checks, step by step:**

| After | Passed | Failed | Not checked | Nothing to check | How known |
|---|---|---|---|---|---|
| now | 50 | 16 | 6 | 4 | run |
| MET-0003's description | 51 | 15 | 6 | 4 | run |
| MET-0004's denominator | 52 | 14 | 6 | 4 | run |
| the two new measures, not linked | 52 | 14 | 6 | 4 | run (R-061's line says 5 measures instead of 3) |
| the new metric, linked, signed and complete, status In Review (set by a person) | 67 | 13 | 6 | 4 | run, then 6 signature rows by hand |
| the new check "the catalog holds what was signed" (section 8), 3 entries | **70** | **13** | **6** | **4** | by hand |

**Until a person changes the new metric's status** from the one the catalog gave it, the last row reads **69 / 14 / 6 / 4**: its status line
(R-052) fails (section 6).

## 2. The write client

### 2.1 A separate module

`scripts/openmetadata_write_api.py`. The read client keeps its rule, "GET only", and its safety checks unchanged. The new module may import the
read client's token holder, message scrubber and answer types, but has its own allow-list, its own sending function and its own token.

- **Same limits:** `http`, `localhost` or `127.0.0.1`, port 8585, no proxy, no redirect, a timeout, an answer size cap, a call budget.
- **Refused offline and in CI before `.env` is read.** `CI`, `TF_BUILD` and `COUNTERSIGN_OFFLINE` all count.
- **Token:** `OPENMETADATA_WRITE_JWT`, from `.env` only. If it is the same token as `OPENMETADATA_JWT`, it stops: the read bot never writes.
- **Only `scripts/apply_catalog.py` may load it.** No AI-side script, the MCP server, the review app, the pipeline or `scan_catalog.py`.
- **A write is never retried.** After a timeout, it reads the metric back to find out what happened (section 4.4).

### 2.2 Every call, for your approval

**This is a new kind of network call. Approved by the owner on 2026-12-22.**

| Name | Method and path | Sent | Used for | Proved? |
|---|---|---|---|---|
| `version` | GET `/api/v1/system/version` | nothing | the release is 2.1.x, or stop | yes (C8b) |
| `whoami` | GET `/api/v1/users/loggedInUser` | nothing | a bot, not an admin, or stop | yes (C8b) |
| `permissions` | GET `/api/v1/permissions?limit=1000` | nothing | exactly the rights in section 2.3, or stop | yes (C8b) |
| `metricById` | GET `/api/v1/metrics/{id}?fields=owners,reviewers,domains,tags,extension` | nothing | the read-back before and after each write | in the API description |
| `metricByName` | GET `/api/v1/metrics/name/{name}?fields=(the same)` | nothing | is a new metric's name free; did a create that timed out happen | in the API description |
| **`createMetric`** | **POST** `/api/v1/metrics` | JSON with these keys only: `name`, `displayName`, `description`, `metricType`, `unitOfMeasurement`, `metricExpression` (`language`, `code`) | one new metric | in the API description; that a name in use gives 409, to confirm |
| **`patchMetric`** | **PATCH** `/api/v1/metrics/{id}` | a JSON Patch list: `test`, `add`, `replace`, and `remove` only in an undo, on the paths below only | one metric's signed fields | in the API description |

**The only paths a patch may hold:** `/description`, `/extension/exclusions`, `/extension/numerator`, `/extension/denominator`,
`/extension/dataSource`. The four `extension` names come from `catalog.attribute_map`, and must be defined on Metric in the last live read.

**Never sent, whatever the settings say:**

| Never | Why |
|---|---|
| `entityStatus`, `/entityStatus` | the status belongs to the catalog |
| `owners`, `reviewers`, `domains`, `tags` | people and grouping belong to people |
| `/extension` as a whole | it would wipe `metricId` and `models` |
| `/extension/metricId`, `/extension/models` | the catalog's ID and coverage aren't Countersign's |
| `displayName`, `name` in a patch | renames are out of scope (section 7) |
| PUT | it creates or replaces, so a mistake could overwrite a metric. As far as I know it also skips a bot's change to a description that isn't empty |
| DELETE | a metric is retired in the catalog, by a person |

**A guard inside the patch.** For a field that has a value today, the patch starts with
`{"op": "test", "path": "/description", "value": "Candidates."}`. OpenMetadata then refuses the whole patch if someone changed it in the
moment between the read-back and the write (to confirm). If 2.1.2 doesn't support `test`, the read-back alone guards it, and the docs say so.

### 2.3 The writer bot's rights

| Right on Metric | Why |
|---|---|
| `ViewAll` | the read-back |
| `Create` | one new metric |
| `EditDescription` | the description |
| `EditCustomFields` | exclusions, numerator, denominator, data source |

**Nothing broader.** As far as I know, changing the calculation type, the unit or the formula of an existing metric needs `EditAll`, which
would also let the bot change owners and status. So Countersign sets those three **only when it creates a metric**. On an existing metric it
shows a difference and says "change it by hand in the catalog". Question 5.

`apply_catalog.py --write` reads the bot's rights first. **Anything more than those four on Metric, or anything beyond viewing elsewhere,
stops the write** and names the operations. The read bot only gets a warning for this; a bot that can write gets a stop.

### 2.4 Capabilities

`Capabilities` gains `status_writable` (default false). "write" stays false on every adapter except `openmetadata`.

| Adapter | `write` | `workflow` (Countersign can submit) | `status_writable` |
|---|---|---|---|
| none | no | no | no |
| fixture | no, except in a test project | no | no |
| openmetadata | yes | no: the workflow starts by itself, and there is no "submit" call that we know of | **no: a workflow owns it** |
| collibra | payloads only, no client | payload only | no |

`status_writable` is false everywhere in C8d. No code reads a true value. The flag is there so that a later adapter has to say so out loud, and
a safety check proves that nothing sends a status either way. Where `workflow` is no, a finished write ends with:

```
Submit for approval in the catalog by hand: MET-0003, MET-0004. Countersign never sets a status.
```

## 3. What gets signed: the catalog entry

A **catalog entry** is a small file that says "these fields of this metric should hold these values". A person signs it; only signed values are
written. It is the first signed thing that joins dbt's definitions, or a measure's, to a catalog metric, so the person decides the join.
Countersign only offers one when the names are the same.

| | Shell (light sign-off) | Entry (full sign-off, or a few fields) |
|---|---|---|
| Item ID | `catalogshell:<model>:<lineageTag>` | `catalogentry:<catalog key>:<stable ID>` |
| `kind` in the ledger | `catalog_shell` | `catalog_entry` |
| When | the metric doesn't exist yet | the metric exists |
| Holds | name, display name, a short definition; calculation type, unit and formula, read from the measure | any fields of `attribute_map` marked `ai_drafts`, except the names |
| Also signed | the measure it comes from, and the near matches the person looked at and turned down | where each value came from |

**Why the shell holds the last three.** They're read from the measure, not written by AI, and creating the metric is the only moment the writer
bot may set them (section 2.3).

**"Full" isn't a flag.** An entry is full when it covers every required attribute that Countersign may fill in. `status` says how many:

```
catalogentry  MET-0003 Candidates targeted     SIGNED, IN CATALOG            1 of 8 fields signed (description)
catalogentry  MET-0004 Share of spending opp.  SIGNED, NOT IN CATALOG YET    1 of 8 fields signed (denominator)
```

**Where a value may come from** (`from` in the entry):

| `from` | Meaning | Extra check |
|---|---|---|
| `dbt:<metric>` | the signed dbt definition, copied | the dbt metric is signed now, and the text is the same |
| `measure:<key>` | a signed Power BI description, copied without its ending | the description is signed now |
| `formula` | read from the measure by `formula_fit.py`, no AI | the formula hasn't changed |
| `ai_draft` | drafted by AI with cited evidence | the drafter's checks, as in C6 |
| `best_guess` | drafted by AI with nothing to cite | `--confirm-best-guess`, as today |
| `typed` | the person wrote or edited it | the checks below |

**Checks before signing, every value:** the rubric's metric rules for a description (at least 60 characters, no vague phrase); no person inside
(identity patterns); no text that ends like a metric ending; figures only if the source has them; a fresh, complete, real read of
the catalog; the metric still exists. A shell's name must be free. Nothing is signed for a catalog or model that isn't public, because
signed text is kept in git (the same limit as Power BI items).

**Who may sign.** Any role in `signing.allowed_roles`, as today. The signer must own the Power BI model the metric is for: a shell's own model, or
a configured model the catalog lists for the metric. MET-0005 is listed only for `fec-archive`, which isn't configured, so nobody can
sign an entry for it here.

| Step | Signed by | Command | In bulk (R-093)? |
|---|---|---|---|
| Light sign-off | Business Analyst, Business Owner or Product Owner who owns the model | `sign.py sign --catalog ...` | yes, `--batch --kind catalog-shell` |
| Full sign-off | the same | `sign.py sign --catalog ...` | yes, `--batch --kind catalog-entry` |
| The approval | a person in the catalog, never Countersign | in the catalog | no |

The bulk rules don't change: `signing.bulk.roles` (the demo: Business Owner), 50 at most, best guesses and warnings left out. In the demo
one person does all of it.

### 3.1 The commands

| Command | AI? | What it does |
|---|---|---|
| `review_catalog.py match` | no | lists measures with no metric, with the same or near names in the catalog |
| `review_catalog.py prepare MET-0003 --field description --from-dbt candidates_targeted` | no | writes an entry from signed text |
| `review_catalog.py shell "<measure>" --not MET-0001 MET-0002 MET-0005` | no | writes a shell from the measure's name, signed description and formula |
| `review_catalog.py review`, `check`, `reject` | no | the same as `review_model.py` |
| `draft_catalog.py draft --where MET-0006` | **yes, through the gateway** | drafts the empty fields of an existing metric |

Entry files wait in the git-ignored `drafts/catalog/`. Reading a dbt definition or a measure's text never calls a model.

## 4. `scripts/apply_catalog.py`

### 4.1 The dry run

The default. **No network, no token:** it compares the signed entries with the newest saved read.

```
Catalog writes (adapter openmetadata, catalog demo): DRY RUN, nothing is sent
Read 20261228T140000Z-openmetadata-aaaaaa, 0.2 hours old

MET-0101 Net revenue        In Review, version 0.3
  description     signed 2026-12-28, from dbt:net_revenue
    - Revenue.
    + Total order value after discounts and returns, in US dollars. Orders that were cancelled are not counted.
MET-0106 Return rate        In Review, version 0.1
  denominator     signed 2026-12-28, from dbt:return_rate
    - (empty)
    + orders_shipped

2 metrics, 2 fields. Already right: 1 field. Left out: 0.
Status: Countersign never sets one. Workflow approval is up to the catalog.
Nothing was sent. To write: python scripts/apply_catalog.py --write
```

(Made-up names and texts.)

Options, as in `apply_model.py`: `--item`, `--limit`, `--include`, `--backups`, `--undo ID`.

### 4.2 The write

In this order. The first five stop everything before a call is made.

1. Not in CI, not offline, a terminal is there, and `catalog.writeback.enabled` is true.
2. The adapter is `openmetadata`. The made-up catalog is written only in a test project.
3. The ledger is intact and its head hasn't moved. The person running it is a listed signer who signed, or owns the model for, each item.
4. The saved read is complete, real and under `catalog.max_age_hours` (24).
5. The diff is shown, and the person types the number of metrics.
6. The writer's version, bot and rights checks pass (section 2.3).
7. For each metric: read back, compare, back up, write, read back again, log.

**One metric is one patch**, so a metric never ends up half written. After an unexpected failure it stops. What is done stays done, and is logged.

### 4.3 The read-back

Before each write the metric is read by its ID. It is refused, alone, when:

| Refused when | Said as |
|---|---|
| a field to be written holds something else than the diff showed | "changed in the catalog since the diff was shown: read again" |
| its version or any other governed field moved | the same, naming the field |
| its status changed | the same: someone is working on it |
| it is gone, or a person is now inside a text | with the reason |

After the write it is read again. "Written" is only said when the catalog now holds the signed text. If the catalog stored something else, such
as trimmed spaces or added markup, the line says so and it counts as **not** written right. The version and status are shown before and after:

```
MET-0106 Return rate: written. Version 0.1 -> 0.2. Status: In Review (unchanged)
```

If the metric is Approved after the write, the line adds "nobody has approved the new text in the catalog": an edit leaves the status as it is
(P2), so Approved is about the text before. That is a note too.

If the status did change, it says "the catalog changed the status from Approved to In Review by itself". That is a note, not a failure.

### 4.4 When the answer never comes

A write that timed out may have happened. It is never sent again. Countersign reads the metric back (a new one by name) and reports
**written**, **not written**, or **not known** if that fails too. "Not known" ends the run with exit code 1 and tells the person to read again.

### 4.5 The log, the backup and undo

**`governance/catalog_writes.jsonl`** is committed. One line per event: `written`, `created`, `undone`, `refused`, `left_out`, `not_known`.

```json
{"at":"2026-12-28T14:05:11+00:00","event":"written","catalog":"adce0b99","run_by":"<signer ID>","backup_id":"20261228T140511Z","items":[{"metric":"3f2b6c1e-0000-4000-8000-0000000000a6","id":"MET-0106","entry":"sha256:...","version":[0.1,0.2],"fields":{"denominator":["sha256:...","sha256:..."]}}]}
```

IDs and hashes only: never a text, a name, a formula or a catalog person. A `created` line also holds the status word the catalog gave the
new metric, because the checks need it (section 6). `run_by` is the signer ID, as in the model write log. Short values
such as a denominator's name could be guessed from a hash; that is fine here because only a public catalog can be written.

**The backup** goes to the git-ignored `backups/catalog/`: the previous values of the written fields, nothing else, `keep_backups` of them.

**Undo is a new write of the previous values**, with the same diff, typed count, read-back and log. It refuses a field that no longer holds
what Countersign wrote. A field that was empty before is emptied again: this is the one use of `remove`, and it removes a value, never a metric.
Undo adds no ledger entry, so the signed entry then shows "SIGNED, NOT IN CATALOG", and isn't written again without `--include`.

**A created metric can't be undone:**

```
MET-0006 Independent expenditures supporting was created by this write. Countersign never deletes a metric.
To retire it, set it to Deprecated in the catalog, by hand.
```

### 4.6 Settings

```yaml
catalog:
  writeback:                 # writing signed entries into the catalog (C8d, scripts/apply_catalog.py)
    enabled: true            # false: dry runs only. The template has false
    keep_backups: 20         # backups/catalog/ (git-ignored): 1 to 1000
  approvals:                 # who approved in the catalog (section 9)
    signers: {}              # signer ID -> the hash of that person's catalog user; empty: not checked
```

## 5. What the FEC demo writes

| Metric | Field | Now | Signed text to write | Check |
|---|---|---|---|---|
| MET-0001 | none | equals the signed dbt text | nothing. If the live text differs, the dry run shows it and the owner decides | passes already |
| MET-0002 | none | equals the signed dbt text | nothing | passes already |
| **MET-0003** | `description` | "Candidates." | the signed description of `metric:candidates_targeted`, word for word (below) | R-053 failed, then passed |
| **MET-0004** | `extension.denominator` | empty | `total_independent_expenditures`, from the signed `metric:share_of_spending_opposing` | R-059 failed, then passed |
| MET-0005 | none | equals the signed dbt text | nothing: Rejected, and its model isn't configured | not checked |

> Number of distinct FEC candidate IDs named in at least one independent expenditure, for or against, under the same rules as
> total_independent_expenditures. Rows with a blank candidate ID are not counted. FEC issues a separate ID for each office sought, so this
> counts candidacies, not people.

**Why the dbt text and not the measure's.** The measure's signed description also passes R-053, and a signed link already joins it to MET-0003.
But the dbt text says what is left out, which is what a catalog definition is for. `--from-measure` stays available.

**Failures: fixed or kept.**

| Failure | Fix or keep | Why |
|---|---|---|
| MET-0003's description (R-053) | **fix** | the point of the demo. MET-0103 still shows the failure |
| MET-0004's denominator (R-059) | **fix** | signed text exists. MET-0106 still shows the failure |
| MET-0004 has no measure (R-060 1) | **fix** | the new share measure (section 10) |
| MET-0005 Rejected (R-052, not checked) | keep | shows a status that isn't in the map |
| FEC has no metric table (R-061) | keep | Countersign never adds one |
| `fec-archive` has no metric table (R-061) | keep | the record-only line needs an example |
| `exclusions: None.` on all five | keep for now | no check fails; question 4 |
| All Contoso failures | keep | they're the made-up catalog's examples |

## 6. A new metric's status

**What we know:** a new metric is **Approved** at once, with the workflow running (no reviewers) and with it suspended (P2). Nobody approved it.

| Option | Good | Bad |
|---|---|---|
| A. Leave the workflow suspended, accept what the catalog sets, and count it as a problem until a person changes it | nothing to set up; MET-0003 to MET-0005 keep their statuses; the same code works on any catalog | in the demo no person approves in the catalog |
| B. Create with a reviewer, so the workflow makes it In Review | the closest to a real approval | Countersign would send a person or team, which it never does. The workflow must run again |
| C. Resume the workflow, with reviewers set up by hand | real approvals, and section 9 has something to read | resuming approves metrics again, so MET-0003, MET-0004 and MET-0005 must have reviewers first, and may still move |

**A is what the demo does**, with C written down as the setup for a real catalog.

**The write report** after a create:

```
Independent expenditures supporting: created (no ID yet). Version 0.1.
PROBLEM: Approved by catalog default, nobody signed off. Countersign never sets a status: in the catalog, set it to In Review by hand,
then read the catalog once while it's In Review.
```

The run then ends with exit code 1, because it left a problem.

**`--checks`:** the metric's status line (R-052, `catalog.metric.status`) fails with the same words, and the read's certified count leaves the
metric out and says so. R-059 still looks at it, as at every accepted metric.

**When it clears.** Countersign sees that a status changed, never that a person changed it. So:

| # | Rule |
|---|---|
| 1 | The problem stays until a **saved read** shows the metric in another status than the one it was given, and one that doesn't count as accepted, such as In Review |
| 2 | Approved again after that: the line passes, with the note "its status changed since Countersign created it; who approved it isn't recorded" |
| 3 | Changed and changed back between two reads: Countersign misses it, and the problem stays. So **read once while it's In Review** |
| 4 | Each read carries over what the one before saw. If the saved reads are lost, the problem comes back |

**Known gap:** a workflow that is resumed may move the status too, and that clears the problem as well. OpenMetadata has a call that lists a
metric's versions, which may say who changed what. It would be an eighth call, so it is left out.

**Other cases:**

| The catalog gave | A later read says | Status line |
|---|---|---|
| Draft or In Review | the same, or anything that isn't accepted | as for any metric |
| Draft or In Review | Approved, and no read saw a change in between | not checked: "Countersign can't tell whether a person or the catalog approved it" |
| a word that isn't in the map | the same | not checked, as for any metric |
| not known: no answer came to the create, and a metric with that name is there now | Approved | the problem, as above |

A metric Countersign didn't create, such as MET-0001, isn't covered: its status line stays as it is.

### 6.1 Setup for option A (the demo)

| Where | What to do | Why |
|---|---|---|
| Govern, workflows, MetricApprovalWorkflow | check that it still says suspended. Change nothing | resuming it approves the metrics again |

### 6.2 Setup for option C (a real catalog, or if you want to try it)

Don't do this before the demo's numbers are pinned: they will change. The UI's words may differ (to confirm).

| # | Where | What to do | Why |
|---|---|---|---|
| 1 | Settings, Team & User Management, Users | have a second person, or a second made-up local user, who isn't the signer | two approvals by two people |
| 2 | the page of each metric (MET-0001 to MET-0005) | Reviewers: add that person | a metric without a reviewer is approved by itself |
| 3 | Govern, workflows, MetricApprovalWorkflow | resume it | it owns the status again |
| 4 | each metric's page | look at its status, and write it down | resuming may move or approve them |
| 5 | a new metric's page, right after Countersign creates it | add the reviewer | Countersign sends none. **The workflow may approve it first.** To avoid that, suspend it, create, add the reviewer, resume |
| 6 | the reviewer's task in OpenMetadata | approve or reject | the second approval |

## 7. Names

**Renaming an existing metric is out of scope.** The writer never sends a name for one, so a C8d write can't make a metric ending out of date.
If the signed dbt label differs from the display name, `prepare` says so and does nothing.

A person can still rename a metric in the catalog. Then the next read shows it, `catalog.link.ending` fails, and `apply_model.py` puts the
ending right, as in C8c. To make that visible, `apply_catalog.py` ends every run with a line about endings, worked out from the read-back:

```
Metric endings: 1 is out of date in the model (MET-0002 was renamed in the catalog).
Next: scan_catalog.py --read --live, then apply_model.py --model fec
```

## 8. After the write: does the catalog still hold what was signed?

One new check in `scan_catalog.py --checks`, **`catalog.entry.held`** (R-049, R-063), one line per signed field set:

| Result | When |
|---|---|
| passed | the catalog holds every signed value (spacing may differ) |
| failed | signed and not in the catalog yet; or changed in the catalog since Countersign wrote it, naming the fields |
| not checked | no fresh, complete read; the metric is gone; a value was withheld; the snapshot is missing |

It adds no line while nothing is signed, so commits 1 to 3 keep 50 / 16 / 6 / 4. As with links, the command passes the signed facts in,
because the catalog checks may not read the ledger. A direct edit in the catalog never voids the signature and is never overwritten without
`--include`. Statuses in `sign.py status --kind catalog`: IN CATALOG, NOT IN CATALOG YET, CHANGED IN CATALOG, NOT CHECKED.

## 9. Who approved (R-019, R-020)

**What it counts:** metrics where the person who signed the entry in Countersign also approved the metric in the catalog. Separation of duties
stays off, and nothing is blocked. C8d builds the record, not the switch.

**How they're matched.** The ledger knows a signer by signer ID. The catalog knows a person by its own ID, which Countersign keeps only as a
hash. `catalog.approvals.signers` joins the two: signer ID to hash. A small command makes the hash from an ID typed by the owner and saves
nothing. Without that setting the answer is "not checked". People who aren't signers are never matched or named.

**Which approval counts.** Only a finished approval step that names a person. `updatedBy` on a version isn't enough: the owner's own admin
token set In Review and Rejected by hand on this catalog, and that isn't an approval.

| Case | What the Status screen shows |
|---|---|
| **the demo today: the workflow is suspended** | "Signed and approved by the same person: not checked. The catalog records no approval by a person for 3 signed metrics" |
| the workflow approved by itself | the same: "approved by the catalog's workflow, no person recorded" |
| approved by someone who isn't the signer | counted under "approved by another person" |
| approved by the signer | "Signed and approved by the same person: 1 (separation of duties is off)" |
| `approvals.signers` is empty | "not checked: catalog.approvals.signers isn't set" |

**Never "0 cases" when nothing could be read.** Counts only, never a name, and never in the ledger (decision N11).

**The live call isn't in section 2.2.** I don't know which 2.1.2 call lists finished approval tasks. Commit 3 builds the matching and the
lines on made-up answers. The one GET it needs goes to the **read** client, and I'll ask for a separate yes once P1 shows it.

**Returned for changes** can't be read yet either, for the same reason. An entry signed again replaces the earlier one, as today.

## 10. The measure-first path on FEC (R-058)

### 10.1 Two new measures

| Measure | Formula | Format | What happens |
|---|---|---|---|
| Share of Spending Opposing | `DIVIDE([Independent Expenditures Opposing] + 0, [Total Independent Expenditures])` | `0.0%` | the match check finds MET-0004, same words: **linked, not created** |
| Independent Expenditures Supporting | `CALCULATE([Total Independent Expenditures], 'Independent Expenditures'[support_oppose] = "support")` | dollars, as its neighbours | no metric has this name, and the owner turns down three near ones: **becomes a new metric** |

**Why `+ 0`.** MET-0004's signed definition says "shows 0 when a slice has spending but none of it opposes; shows no value when there is no
spending at all". The opposing measure is blank in the first case, so a plain `DIVIDE` would be blank too. With `+ 0` it is 0, and dividing by
a blank total still gives a blank. I checked that R-060 check 3 still reads it as a ratio shown as a percentage.

**How they get into the model, as in C5:** I write the TMDL by hand into `Independent Expenditures.tmdl`, after `_Rows`, with new lineage tags,
the display folder Spending and no description. The owner opens the model in Desktop, looks at the numbers, saves and closes. **No signed item
changes:** in the scratch copy all 45 signed FEC items, 4 links and 3 endings stayed as they were, with 2 unsigned items added.

### 10.2 The match check

`review_catalog.py match` compares each unlinked business measure with **every** metric in the catalog, whatever its status or model. No AI.

| Result | Rule | What a person does |
|---|---|---|
| **same name** | the same words as the display name, name or a synonym, ignoring case, spaces and underscores | sign the link; a shell is refused |
| **near** | at least half of the longer name's words are the same, or the calculation, unit and column are the same | look; link it, or name it in `--not` |
| **none** | neither | make a shell |

A shell can't be prepared while a near match hasn't been turned down with `--not`. Those IDs are part of what is signed. An old, partial or
made-up read gives "not checked", and then no shell can be made: a missing page could hide the metric. Whether two definitions mean the same
stays a person's judgement, as in C8c.

```
fec: 2 business measures have no signed metric
  Share of Spending Opposing             SAME NAME  MET-0004 Share of spending opposing (In Review)
      Next: sign the link. A new metric is refused.
  Independent Expenditures Supporting    NEAR       MET-0001 Total independent expenditures (Approved): 2 of 3 words
                                         NEAR       MET-0002 Independent expenditures opposing (Approved): 2 of 3 words
                                         NEAR       MET-0005 Super PAC independent expenditures (Rejected): 2 of 4 words
      Next: link one of them, or shell "..." --not MET-0001 MET-0002 MET-0005
Compared with 5 metrics in read 20261228T140000Z-openmetadata-aaaaaa (complete, 0.1 hours old)
```

### 10.3 The path, step by step

| Spec step | In Countersign | Who |
|---|---|---|
| 1 Name | the rubric already refuses names such as "Measure 1" | the developer |
| 2 Detect, 3 Classify | `match` lists business measures without a signed link | no one |
| 4 Look for a match | `match` | the signer |
| 5 Draft | the measure's description, with today's `draft_model.py` | AI drafts, the owner signs |
| 6 Light sign-off, shell | `shell`, `sign.py sign --catalog`, `apply_catalog.py --write` | the owner |
| the ID | typed into `metricId`, with `models: fec` and the owner team | the owner, in the catalog |
| 7 Link | `sign.py sign --link`, `apply_model.py --write` | the owner |
| 8 Full sign-off | `draft_catalog.py`, `sign.py sign --catalog`, `apply_catalog.py --write` | AI drafts, the owner signs |
| Approval | in the catalog | a person there |

**The short definition isn't drafted twice.** The shell uses the measure's own signed description. AI is asked only for what is still
empty at step 8: exclusions and the data source, plus a longer definition if the person wants one.

**Once created, the shell is done.** The write log ties its item ID to the new metric's stable ID. From then on the metric is signed as a
`catalogentry`. A signed shell that was created is never offered again.

**The formula's language.** The five metrics hold SQL. The new one holds the measure's DAX. As far as I know OpenMetadata's list of languages
has no DAX, so it would be sent as `External` (to confirm, P1).

## 11. Collibra: payloads only

A neutral list of changes comes first, and each adapter turns it into calls:

```
Change(metric="...", field="denominator", before=None, after="orders_shipped")
Create(name="...", fields={...})
```

`catalog_writes.py` holds the changes. `catalog_openmetadata_write.py` and `catalog_collibra_write.py` are pure functions that return method,
path and body. **The Collibra one is loaded by tests only.** No Collibra address, client or token exists in the repo.

| Change | Collibra call, as far as I know |
|---|---|
| a new metric | POST `/rest/2.0/assets` with name, display name, domain and asset type. **No status** |
| a field that was empty | POST `/rest/2.0/attributes` |
| a field that had a value | PATCH `/rest/2.0/attributes/{id}` |
| submit | POST `/rest/2.0/workflowInstances` with a workflow ID from the settings |

They're checked against made-up recorded answers beside the fixture, so they prove our logic, not Collibra's. An attribute's own ID is needed
for the third row; today's parser drops it, so the payload builder reads it from the recorded pages.

**For later:** writing owners, status and lineage back. The change list has room for `owner`, `status` and `relation` kinds. In C8d they are
**named and refused**: an adapter that gets one says "not built". Writing owners means sending people, and writing a status breaks today's rule,
so each needs its own decision.

## 12. Not checked, never a quiet pass

| When | What it says |
|---|---|
| no read, a partial read, one over 24 hours old, or a made-up one | nothing can be matched, signed or written |
| the match check couldn't see every metric | not checked, and no shell can be made |
| a custom property isn't defined in the catalog | that field is left out, with "not set up" |
| the bot's rights can't be read | the write stops |
| no answer to a write, and the read-back fails | not known, exit code 1 |
| the catalog's status isn't in the map | not checked, with the word |
| no approval by a person is recorded | not checked, never "0 cases" |
| a new metric has no ID yet | its ending is not checked, as in C8c. Its link can still be signed |
| the source of a signed value has changed (the dbt metric was edited, the description signed again) | the entry stays signed, with a note: "its source changed since signing" |

## 13. Your run

I never run a step marked **you**. Your console joins long lines, so each command saves its output. Open the file, or paste it to me.

### Before I build (you, about ten minutes)

**P1. Save OpenMetadata's own API description**, before commit 1. It settles nearly every "(to confirm)". It lists calls and field names,
nothing about your catalog. As far as I know your server has it at the address below; if not, its API page (`/docs`) links to it. Then
tell me it's there. `Requirements/` is git-ignored.

```powershell
Invoke-WebRequest http://127.0.0.1:8585/swagger.json -OutFile Requirements\openmetadata-2.1.2-api.json
```

**P2. See what status a new metric gets**, before commit 3.

| # | What to do | Why |
|---|---|---|
| 1 | check that MetricApprovalWorkflow is still suspended | the case we'll be in |
| 2 | Explore, Metrics, Add Metric: Name `zz_status_test`, Description `Test only.`, nothing else | a throwaway metric |
| 3 | write down the status on its page | the answer to section 6 |
| 4 | edit its description, save, and look at the status again | whether an edit moves it |
| 5 | delete it, by hand | it's yours; Countersign never deletes |

**Done on 2026-12-22:** Approved right away, and still Approved after the edit. The test metric was deleted.

### The writer bot (you, right before the real run)

The same screens as steps 5 to 7 of `docs/setup/openmetadata-local.md`.

| Where | Field | What to enter | Why |
|---|---|---|---|
| Settings, Access Control, Policies, Add Policy | Name | `Countersign metric writer` | the container |
| | Rule 1: Name, Resources, Operations, Effect | `View everything`, All, `ViewAll`, Allow | the read-back, and the rights check |
| | Rule 2: Name, Resources, Operations, Effect | `Write metric text`, **Metric only**, `Create` `EditDescription` `EditCustomFields`, Allow | the only writes. Never All, EditAll, Delete, EditOwners or a status right |
| | Condition | leave empty | applies always |
| Settings, Access Control, Roles, Add Role | Name | `Countersign Writer` | the bot's role |
| | Policies | `Countersign metric writer`, and no other | any other could add rights |
| Settings, Bots, Add Bot | Email | a made-up address: `countersign-writer`, an at sign, then `contoso.example` | the form needs one |
| | Name | `countersign-writer` | how its edits show in the catalog's history |
| The bot's page | Roles | `Countersign Writer` only | a write stops for an admin or for wider rights |
| | Token | the **shortest expiry offered** that covers the run, such as 7 days | it can write |
| Countersign's `.env` | `OPENMETADATA_WRITE_JWT=` | the token | read from there only. Turn off clipboard history first (step 8.7 of the setup doc) |

**Leave the read bot as it is.** After the run, revoke the writer's token on its page and empty the `.env` line.

### Tokens and dates

The read bot's token expires **2027-01-20**, and every read warns from 2027-01-13. **Aim to do the real write by 2027-01-13.** If it slips: open
`countersign-reader`, generate a new 30-day token and replace the `OPENMETADATA_JWT` line. Nothing else changes: links and entries name the
catalog by `catalog.id`, never by a token or address. The writer's token is made on the day, so its date doesn't matter.

### Part A: fix two existing metrics

Set `governance_catalog: openmetadata` in your local `organization.yml`; it's never staged.

**1. Read (you).**

```powershell
python scripts\scan_catalog.py --read --live | Out-File -Encoding utf8 c8e-01-read.txt
```

**2. Prepare the two entries.** No AI, no network. Expect two files in `drafts\catalog\`, one field each.

```powershell
python scripts\review_catalog.py prepare MET-0003 --field description --from-dbt candidates_targeted | Out-File -Encoding utf8 c8e-02-prepare-0003.txt
```

```powershell
python scripts\review_catalog.py prepare MET-0004 --field denominator --from-dbt share_of_spending_opposing | Out-File -Encoding utf8 c8e-03-prepare-0004.txt
```

**3. Sign (you), dry run first.** Expect 2 items. The real one asks for `reviewed`, then `2`, so it isn't saved to a file.

```powershell
python scripts\sign.py sign --batch --kind catalog-entry --signer <your signer ID> --dry-run | Out-File -Encoding utf8 c8e-04-sign-dry.txt
```

```powershell
python scripts\sign.py sign --batch --kind catalog-entry --signer <your signer ID>
```

**4. Write (you), dry run first.** Expect **2 metrics, 2 fields**. Type `2`.

```powershell
python scripts\apply_catalog.py | Out-File -Encoding utf8 c8e-05-apply-dry.txt
```

```powershell
python scripts\apply_catalog.py --write
```

**5. Read again and check (you).** On your live catalog MET-0003 now passes R-053 and MET-0004 passes R-059. Your live totals differ from the
table in section 1, because the Contoso metrics are only in the made-up catalog.

```powershell
python scripts\scan_catalog.py --read --live | Out-File -Encoding utf8 c8e-06-read.txt
```

```powershell
python scripts\scan_catalog.py --checks | Out-File -Encoding utf8 c8e-07-checks.txt
```

**6. Optional: try the undo (you).** `--backups` lists the ID. To write it again, repeat step 5's read, then step 4 with
`--include MET-0004`, then step 5.

```powershell
python scripts\apply_catalog.py --backups | Out-File -Encoding utf8 c8e-08-backups.txt
```

```powershell
python scripts\apply_catalog.py --undo <backup ID> --item MET-0004 --write
```

### Part B: a metric from a measure

**7. The two measures.** I add the TMDL and say so. Then you, in Desktop:

- [ ] Open `powerbi\FEC.pbip` and refresh.
- [ ] Put each new measure on a card. The share matches the governed number: run `mf query --metrics share_of_spending_opposing` inside
      `fec_semantic\`. Supporting plus opposing is a little under the total, because some rows have no code.
- [ ] Remove the cards, save, close Desktop.

**8. Look for matches.** Expect the output in section 10.2.

```powershell
python scripts\review_catalog.py match --model fec | Out-File -Encoding utf8 c8e-09-match.txt
```

**9. Draft and sign the two measure descriptions (you).** The first command sends nothing and shows counts only. Review each draft
with `review_model.py review`, then sign.

```powershell
python scripts\draft_model.py draft --where FEC --kind measure --provider gemini --dry-run | Out-File -Encoding utf8 c8e-10-draft-dry.txt
```

```powershell
python scripts\draft_model.py draft --where FEC --kind measure --provider gemini | Out-File -Encoding utf8 c8e-11-draft.txt
```

```powershell
python scripts\sign.py sign --batch --model fec --kind measure --signer <your signer ID> --dry-run | Out-File -Encoding utf8 c8e-12-sign-dry.txt
```

```powershell
python scripts\sign.py sign --batch --model fec --kind measure --signer <your signer ID>
```

**10. The shell: light sign-off (you sign).** Expect a name, a display name, your signed description, SUM, DOLLARS and the formula.

```powershell
python scripts\review_catalog.py shell "pbi:fec:measure:Independent Expenditures:Independent Expenditures Supporting" --not MET-0001 MET-0002 MET-0005 | Out-File -Encoding utf8 c8e-13-shell.txt
```

```powershell
python scripts\sign.py sign --batch --kind catalog-shell --signer <your signer ID> --dry-run | Out-File -Encoding utf8 c8e-14-sign-dry.txt
```

```powershell
python scripts\sign.py sign --batch --kind catalog-shell --signer <your signer ID>
```

**11. Create it (you).** Expect **1 new metric**. Type `1`. Expect the problem "Approved by catalog default, nobody signed off".

```powershell
python scripts\apply_catalog.py | Out-File -Encoding utf8 c8e-15-create-dry.txt
```

```powershell
python scripts\apply_catalog.py --write
```

**12. See the problem, then settle it (you).** Read and check first: the new metric's status line fails with the same words.

```powershell
python scripts\scan_catalog.py --read --live | Out-File -Encoding utf8 c8e-16a-read.txt
```

```powershell
python scripts\scan_catalog.py --checks | Out-File -Encoding utf8 c8e-16b-checks.txt
```

In OpenMetadata, on the new metric's page: `metricId` is `MET-0006`, `models` is `fec`, Owners is `FEC Analysts`, and **set its status to In
Review**. If the page doesn't let you change the status, use the function in step 8 of `docs/setup/openmetadata-local.md` with this metric's name.

**Read once while it's In Review.** This read is what clears the problem. If you approve the metric before it, Countersign never sees the change
and the problem stays.

```powershell
python scripts\scan_catalog.py --read --live | Out-File -Encoding utf8 c8e-16-read.txt
```

Only after that read may you approve it, if you want to. The numbers in section 1 are for In Review.

```powershell
python scripts\scan_catalog.py --metrics | Out-File -Encoding utf8 c8e-17-metrics.txt
```

**13. Sign the two links (you).** Expect the share with MET-0004 and supporting with MET-0006, both the same words. Type `reviewed`, then `2`.

```powershell
python scripts\sign.py sign --batch --kind link --model fec --signer <your signer ID> --dry-run | Out-File -Encoding utf8 c8e-18-links-dry.txt
```

```powershell
python scripts\sign.py sign --batch --kind link --model fec --signer <your signer ID>
```

**14. Write the model once (you), with Desktop closed.** Expect **2 measures in 1 file**, each with a description, an ending and a link. Type `2`.
Then open and save in Desktop, as in C8c.

```powershell
python scripts\apply_model.py --model fec | Out-File -Encoding utf8 c8e-19-model-dry.txt
```

```powershell
python scripts\apply_model.py --model fec --write
```

**15. The full sign-off (you sign).** AI drafts what is empty: exclusions and the data source. Review and edit it first.

```powershell
python scripts\draft_catalog.py draft --where MET-0006 --provider gemini --dry-run | Out-File -Encoding utf8 c8e-20-draft-dry.txt
```

```powershell
python scripts\draft_catalog.py draft --where MET-0006 --provider gemini | Out-File -Encoding utf8 c8e-21-draft.txt
```

```powershell
python scripts\review_catalog.py review MET-0006 | Out-File -Encoding utf8 c8e-22-review.txt
```

```powershell
python scripts\sign.py sign --catalog MET-0006 --signer <your signer ID>
```

**16. Write it (you).** Expect **1 metric, 2 fields**. Type `1`.

```powershell
python scripts\apply_catalog.py | Out-File -Encoding utf8 c8e-23-apply-dry.txt
```

```powershell
python scripts\apply_catalog.py --write
```

**17. The last read and checks (you).** For FEC, only the missing metric table still fails, and `fec-archive`'s record.

```powershell
python scripts\scan_catalog.py --read --live | Out-File -Encoding utf8 c8e-24-read.txt
```

```powershell
python scripts\scan_catalog.py --checks | Out-File -Encoding utf8 c8e-25-checks.txt
```

```powershell
python scripts\sign.py status | Out-File -Encoding utf8 c8e-26-status.txt
```

**18.** Revoke the writer's token. Move the `c8e-*.txt` files to `Requirements\`: they hold catalog text and don't belong in git. I put the new
metric and texts in the made-up catalog, pin the numbers, run the pipeline once, and commit when you say so.

**The order matters in one place.** Part A changes two catalog texts, and a draft that cites a catalog text goes stale when it changes. So the
existing metrics are fixed first and drafting comes after.

## 14. Safety checks, tests, docs

**Safety checks: 14 new.**

| Commit | Check |
|---|---|
| 1 | the write client sends only the seven calls of section 2.2, to the two hosts, on port 8585, through one sending function; no PUT or DELETE anywhere |
| 1 | no body can hold a status, a person, a tag, a domain, an ID, coverage or a whole `extension`, whatever the settings say |
| 1 | offline mode and CI refuse before `.env` is read; the two tokens never mix, and neither is ever shown |
| 1 | only `apply_catalog.py` can load the write client; the AI side, MCP server, review app and pipeline can't |
| 2 | only signed values are written: an unsigned, edited or revoked entry writes nothing |
| 2 | a metric that changed after the diff is refused, and the others are written |
| 2 | the write log holds no text, name, formula or catalog person; backups are git-ignored |
| 2 | undo puts back the previous values, never deletes a metric, and adds no ledger entry |
| 2 | a made-up, old, partial or non-public catalog is never written outside a test project |
| 3 | no shell for a measure with the same name in the catalog, or a near match nobody turned down |
| 3 | no AI-side script can prepare, sign or write an entry; `draft_catalog.py` only drafts |
| 3 | "same person signed and approved" names no one, isn't in the ledger, and is never 0 when nothing could be read |
| 3 | Collibra payloads name no host, hold no status, and are loaded by tests only |
| 3 | a status Countersign's own create caused is never shown as a person's approval: a problem in the write report and the checks, not certified, until a read sees it changed |

Two existing ones change: `NON_AI_NETWORK` gains `openmetadata_write_api.py` with the same two hosts, and the pinned AI-side script list
gains `draft_catalog.py`.

**Tests.** `tests/fake_openmetadata.py` gains a version that remembers: POST and PATCH change its metrics, it bumps versions, answers 403, 409,
412 and timeouts, and can change a metric between the diff and the read-back. The main cases: each refusal in section 4.3; a timeout that did
and didn't write; a partial run; `test` failing; an entry whose dbt source changed; a shell created while someone takes its name; undo of an
empty field; every status case of section 6; a workflow that changes the status after a write; Collibra's four payloads; the real ledger
still verifies, unchanged. No fixed date is compared with the clock.

**Docs.** New: `docs/catalog_writes.md` (for an owner, not a developer). Changed: `docs/setup/openmetadata-local.md` (the writer bot, renewal,
option C), `docs/catalog_checks.md` (the new check, approvals), `docs/metric_links.md`, `docs/plans/catalog.md` section 15,
`docs/plans/connectors.md`, `.env.example`, `CLAUDE.md`. Requirements 01 and 02 stay yours to update.

**Ground rules in `CLAUDE.md` that change, for your yes:**

| Now | Becomes |
|---|---|
| "`scripts/openmetadata_api.py` ... GET only" | the same, plus: "`scripts/openmetadata_write_api.py` (C8d) may reach the same two hosts and port, only through its `ALLOWED_CALLS`: GET, one POST and one PATCH on metrics" |
| "nothing is written to the catalog" | "the catalog read writes nothing; only `apply_catalog.py --write`, run by the owner, writes, and only signed values" |
| "Only the owner writes to a model" | "... to a model or a catalog", with `apply_catalog.py --write` and `--undo` named |
| none | "Countersign never sets a catalog status and never deletes a metric" |

## 15. Commits

| Commit | Contents |
|---|---|
| **1. The write client** | `openmetadata_write_api.py`, the allow-list, the token key, the rights check, `status_writable`, the fake server that remembers, the setup doc's writer bot. No command uses it yet |
| **2. Entries and the writer** | the `catalog_entry` item, `review_catalog.py` (prepare, review, check, reject), signing and batch, `apply_catalog.py` with diff, read-back, log, backup and undo, `catalog.entry.held`, the Status screen |
| **3. Measure first** | `match` and `shell`, `catalog_shell`, creating a metric, `draft_catalog.py`, approvals on made-up answers, Collibra payloads |
| **4. Your real run (C8e)** | the two measures in TMDL, your signatures and snapshots, the write logs, the fixture and the pins |

This is your split with one change: **signing the entry sits in commit 2**, because without it nothing signed covers a catalog field.
Commit 1 waited for P1, commit 3 for P2; both are done. One full pipeline run before each commit, named files only, and never your local `organization.yml`
change, `Requirements/` or your note in `docs/plans/service_scan.md`.

## 16. Risks

1. **I haven't seen 2.1.2 accept these writes.** Everything "(to confirm)" could differ. P1 comes first for that reason, and the first real
   write is one description and one denominator, both undoable.
2. **A status may not be a person's.** A new metric is Approved by default, and an edit leaves an old approval standing (P2, section 6).
   **A write may move a status** too. An active workflow may review or approve a metric again after an edit. Countersign reports it and can't prevent it.
3. **Create can't be undone by Countersign.** The match check, the light sign-off and the typed count come before it.
4. **Bots and people edit the same text.** The read-back and `test` close most of the gap. If `test` isn't supported, a moment remains.
5. **The writer bot's rights could be wider than you set,** through the organization's default policy. The write stops and names them.
6. **The made-up catalog and yours drift apart** unless the fixture is updated after the run, as in C8c. Keep your Docker volume.
7. **Signed catalog text stays in git for good,** in the snapshots. That's why only a public catalog can be signed.
8. **Two more commands to learn.** `review_catalog.py` and `draft_catalog.py` follow `review_model.py` and `draft_model.py`, option for option.

## 17. Questions for you

1. **A new kind of signed item, the catalog entry and its shell?** I recommend **yes**. No new ledger field and no new schema, only two new
   values of `kind`. The alternative, writing from the measure's link alone, can't cover a denominator, an exclusion or a metric with no
   measure (section 3).
2. **The calls in section 2.2?** I recommend **yes to all seven**: five GET, one POST, one PATCH, on metrics only, in a separate module. Nothing
   is built before this yes.
3. **What does the demo write?** I recommend **MET-0003's description and MET-0004's denominator, both from signed dbt text**, and keeping
   the other deliberate failures (section 5).
4. **`exclusions: None.` on the five metrics?** I recommend **leaving it for now**. It's inaccurate, but no check fails, and fixing it means you
   sign five new texts. It would make a good first bulk sign-off later.
5. **The writer bot's rights?** I recommend **view, create, edit description and edit custom properties, on Metric only**. The price: the
   calculation type, unit and formula are set only when a metric is created, so the light sign-off also shows those three (sections 2.3 and 3).
6. **How does a new metric arrive?** I recommend **option A: leave the workflow suspended, accept the status the catalog gives, and report it**,
   with option C written down for a real catalog (section 6). P2 showed Approved: reported as a problem until a person changes it.
7. **Renames?** I recommend **out of scope**, with a line that tells you to run `apply_model.py` when an ending is out of date (section 7).
8. **The two new measures?** I recommend **Share of Spending Opposing (links to MET-0004) and Independent Expenditures Supporting (becomes
   MET-0006)** (section 10).
9. **The opposing measure that says $0 but shows blank?** I recommend **checking it in Desktop during step 7, and deciding then**. Adding `+ 0` to
   its formula makes the description true, but voids its signature and makes every candidate show up in visuals. Changing the description
   to say "blank" is smaller (section 0, row 12).
10. **Who approved?** I recommend **building the count on made-up answers now, and asking you for the one live GET once P1 shows it**. Until then
    the demo says "not checked" (section 9).
11. **P1 and P2: can you do these two before I build?** P1 before commit 1, P2 before commit 3 (section 13).
12. **Four commits, with signing the entry in commit 2, and the real write by 2027-01-13?** I recommend **yes** (sections 13 and 15).
