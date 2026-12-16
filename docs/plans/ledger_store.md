# Plan: step 5, swappable ledger storage

Status: **approved 2026-12-02 and built** as two commits, 5a and 5b (see "As built" at the end). Based on the
code at the end of step 4 (241 tests, 39 of 39 safety checks, rubric 8 of 8, ledger 55 entries and 46 signed, history
check 26 commits).

Goal: every read and every append of the sign-off ledger goes through one interface, so a Postgres ledger with
an outside anchor (N-004) can plug in later without touching the signing, verify, review app or Status code.
The only implementation is `governance/signoffs.jsonl`. Postgres is not built.

## 0. What this step folds in, and why it needs your OK

The enterprise plan split this work in two: step 5 (storage, "no format change") and step 6 (L3: a `section`
on every entry, `"schema": 3`, which stops for your approval first). This request puts sections and room for
batches into step 5, so **step 5 now changes the ledger entry format**. CLAUDE.md says a ledger format change
needs your OK first: approving this plan is that OK for L3 as written in section 4 below (decision N6 already
approved schema 3 with a required section in principle).

I'd build it as **two commits**, each with the whole pipeline passing:

- **5a. Storage behind the interface** (sections 1 to 3, 8 and 9). No format change: the bytes of every line
  written are exactly what today's code writes.
- **5b. Sections, schema 3** (sections 4 to 7). The format change.

So if anything in 5b needs rethinking, 5a still stands on its own. Step 6 in `docs/plans/enterprise.md` is then
marked "done in step 5" (its tests and safety check are covered here).

No line of `governance/signoffs.jsonl` is changed in either commit. Its SHA-256 today is
`c8dcc9b5548ceb55d8693d9fafe03a03011a171095f2fb3b82c67503f082ab7e`, and it must be the same afterwards.

## 1. The interface

**Name and place:** `LedgerStore`, in a new module `scripts/countersign_core/ledger_store.py`, with its one
implementation `JsonlLedgerStore` and the factory `ledger_store(project)`.

```python
class LedgerStore(Protocol):
    name: str                                     # "jsonl"
    def location(self) -> str: ...                # for messages and report.json: "governance/signoffs.jsonl"
    def read_lines(self) -> list[Line]: ...       # every stored line, oldest first, raw text kept (the chain hashes it)
    def head(self) -> str: ...                    # hash of the newest line, or GENESIS when the ledger is empty
    def append(self, raws: list[str], expected_head: str) -> None: ...
```

That is the whole interface: three reads and one append. **There is no update, delete, rewrite, truncate,
replace or clear, not public and not private.** A safety check enforces it (section 8).

**What each method means, with an example.**

- `read_lines()` returns `Line(number, raw, entry, error)`, as `ledger.read_lines(path)` does today. Turning
  one raw line into a `Line` stays a shared function in `ledger.py` (`parse_line`), so every store reports a
  bad line the same way.
- `head()` is what the outside anchor will record later (N-004). Today it is `line_hash` of line 55.
- `append(raws, expected_head)` takes **finished text lines**, not dictionaries. `ledger.py` builds them with
  today's `serialize` and chaining, so every store stores the same bytes, and a Postgres row would hold the
  line exactly as hashed.
- **Compare before append.** `append` refuses unless the store's head right now equals `expected_head`, the
  head the caller planned against. Example: the owner runs `sign.py sign metric:x`, the plan is shown, and before
  they type "yes" something else appends an entry. Today the entry is written anyway; after this step it says
  "The ledger changed since this sign-off was planned (another entry was written). Plan again. Nothing was
  written." A Postgres store enforces the same rule in one transaction, which is what N-007 (many reviewers,
  no lost or duplicated sign-off) needs.
- **The store is the last gate.** Before writing, `JsonlLedgerStore.append` re-reads the file and checks the
  whole ledger plus the new lines with the shared rules in `ledger.py` (each new line is one JSON object with
  no line break in it, the chain links from `expected_head` through every new line, and the entry format is
  valid). So even a direct call that skips `ledger.append` can't write a broken or invalid line.

**A real bug this fixes.** Today `ledger.append` writes the ledger by opening the file with `"w"` and writing
the old text plus the new lines back. That is a rewrite: `"w"` empties the file first, so a crash or full disk
in the middle could lose all 55 entries. `JsonlLedgerStore.append` opens the file in append mode (`"ab"`),
writes only the new bytes, then flushes and syncs to disk. The resulting file is byte for byte the same as
today's code would produce (a test proves it, including the "file has no final line break" case).

**What stays in `ledger.py`:** the rules, as plain functions every store shares: `GENESIS`, `Line`,
`parse_line`, `line_hash`, `serialize`, `chain_problems(lines)`, `entry_problems(numbered)`, `latest_by_item`,
`status_of`, the statuses, `ROLES`, and the new section and schema constants. The functions that took a path
now take a store:

| Today | After |
|---|---|
| `read_lines(path)` | `store.read_lines()` (the file reading moves into `JsonlLedgerStore`) |
| `entries(path)` | `entries(store)` |
| `verify_chain(path)` | `verify_chain(store)` (calls the pure `chain_problems(lines)`) |
| `verify_entries(path)` | `verify_entries(store)` |
| `append(path, entries)` | `append(store, entries, expected_head)`: builds the chained lines, calls `store.append` |
| (none) | `digest(store)`: SHA-256 of every stored line, for the backfill's "did the ledger change" guard |

`ledger.py` never imports `ledger_store.py`: it only receives a store. That keeps the AI side (which loads
`ledger.py` indirectly, for `ROLES`) unable to reach a store at all (section 8).

## 2. Every place that touches `signoffs.jsonl` today, and where each goes

| File, function | Today | After step 5 |
|---|---|---|
| `countersign_core/project.py`, `Project.ledger` | Builds the path `governance/signoffs.jsonl` | **Removed.** The path lives only in `JsonlLedgerStore` |
| `countersign_core/ledger.py`, `read_lines`, `entries`, `verify_chain`, `verify_entries`, `append` | Open and write the file | Take a store; no file access left in `ledger.py` |
| `countersign_core/signing.py`, `item_statuses` | `ledger.entries(project.ledger)` | `ledger.entries(ledger_store(project))` |
| `signing.py`, `_ledger_problems` (used by `plan_sign`) | `verify_chain` + `verify_entries` on the path | Same, on the store; `plan_sign` also records `plan.ledger_head = store.head()` |
| `signing.py`, `commit` | `ledger.append(plan.project.ledger, new)` | Checks the head before writing snapshots, then `ledger.append(store, new, plan.ledger_head)` |
| `signing.py`, `revoke` | `ledger.append(project.ledger, [entry])` | Reads the head before working out the status, appends with it |
| `signing.py`, `verify` | Chain, entries, `len(read_lines(...))` on the path | Same, on the store |
| `countersign_core/inbox.py`, `build_inbox` | `verify_chain`, `verify_entries` on the path | On the store |
| `countersign_core/review.py`, `_entries_for` | `ledger.entries(project.ledger)` | On the store |
| `countersign_core/snapshots.py`, `_sign_entries` | `ledger.entries(project.ledger)` | On the store |
| `snapshots.py`, `plan_backfill`, `backfill` | `_file_hash(project.ledger)` (reads the file's bytes) | `ledger.digest(store)` |
| `countersign_core/status.py`, `_ledger` | `ledger.entries(project.ledger)` | On the store |
| `countersign_core/governance.py`, `evaluate` | `"signatures_from": project.rel(project.ledger)` | `store.location()` (same text, so `report.json` doesn't change) |
| `scripts/sign.py`, `cmd_verify`, `cmd_sign` | Print `project.rel(project.ledger)` | Print `store.location()` (same text) |
| `scripts/check_ai_safety.py`, line-ending check | Names the file for `git check-attr` and reads its bytes for `\r` | Kept, read only, path taken from `JsonlLedgerStore`. It is the one allowed reader outside the store, because it inspects the file as stored |
| `scripts/check_ai_safety.py`, MCP check | The text `"signoffs.jsonl"` in a list of forbidden words | Kept (it is a search word, not a file access) |
| `scripts/review_app/status.py` | Imports `ledger` for the list of statuses only | Unchanged |
| `scripts/mcp_server.py`, `ai_gateway.py`, `draft_metric.py` | Don't touch it | Unchanged, and a safety check keeps it so |
| Tests (about 40 uses of `project.ledger`, in 10 files) | Read or tamper with the file directly | Use the store's API, or `JsonlLedgerStore(project).path` where a test must tamper with the file on purpose. Tests are not part of the rule below; they need to break the file to prove verify catches it |

**After step 5, no code under `scripts/` except `ledger_store.py` opens the ledger file**, with the one
read-only exception above. A test proves it by watching every file open during verify, status, the inbox, a
review, a dry-run sign plan and the governance check (section 9).

## 3. How the store is chosen

`governance/organization.yml` already has `adapters.ledger_store: jsonl`, validated since step 2a, with `jsonl`
the only built value and `postgres` refused as "not built yet". Step 5 starts reading it.

```python
STORES = {"jsonl": JsonlLedgerStore}

def ledger_store(project, settings=None) -> LedgerStore:
    name = <adapters.ledger_store from organization.yml>
    if name not in STORES:
        raise LedgerStoreError(f"adapters.ledger_store is {name!r}, and no ledger store of that name is built "
                               f"(built: jsonl)")
    return STORES[name](project)
```

- **Missing file, missing key, unknown or unbuilt value: stops with the reason.** No default, no fallback to
  `jsonl`. Every command that reads or writes the ledger (`sign.py status`, `verify`, `sign`, `revoke`,
  `check-append`, `check_governance.py`, the review app, the inbox and review core) refuses to run and says
  what to fix.
- `check_settings.py` already labels it "built; read from step 5"; the label stays true.
- **One question for you (Q1):** step 4 decided `sign.py status` and `verify` keep working when an unrelated
  part of `organization.yml` is broken. They now need one setting. I recommend they read **only**
  `adapters.ledger_store`, validated by the same rule `settings.py` uses for it (so a missing file, missing key
  or unknown value still stops them loudly), while sign, revoke and reject keep loading the whole file. The
  alternative is to load the whole file everywhere, which is simpler but undoes step 4's answer 3.

## 4. Sections (L3): one ledger, separated by section

Every new entry gets `"section"` and `"schema": 3`.

| Section | Holds | Writable now? |
|---|---|---|
| `metadata` | Sign-offs and revokes of models, dimensions, entities, metrics, reviews (everything signed today) | Yes |
| `service_governance` | Later: a person's sign-off or attestation about Service governance (R-085, R-087) | No: "no approved entry format for this section yet" |
| `waivers` | Later: waivers with reason, approver and expiry (R-086) | No, same message |

**The section is covered by the hash chain** with no change to the chain rules: each entry's `prev` is the hash
of the whole previous line, so the section of every line except the newest is protected by the line after it.
The newest line is protected by the append-only history check (section 8, check E), the same way as any other
field in it. A test edits a past line's section and gets "chain broken".

**Status per section.** `latest_by_item` keys on (section, item) and the status code asks for `metadata`. So a
future waiver about `model:x` can never change whether `model:x` is signed.

**Before and after.** Line 55 of the real ledger, today (schema 1, unchanged forever; name and address shown
as placeholders here):

```json
{"action": "sign", "fingerprint": "sha256:950f68...", "git_email": "<listed email>", "git_name": "<listed name>", "item": "review:1798067", "kind": "review", "method": "sign", "prev": "sha256:b3f294...", "rubric_hash": "sha256:1821d4...", "rubric_version": 1, "signed_at": "2026-11-27T03:07:35+00:00", "signed_on": "2026-11-26", "signer": "<signer-id>", "tests_passed": ["..."], "tests_warned": []}
```

The next sign-off after step 5 (schema 3). Keys stay sorted by `serialize`, so the two new keys land in
alphabetical order; nothing else about the line changes:

```json
{"action": "sign", "fingerprint": "sha256:...", "git_email": "<listed email>", "git_name": "<listed name>", "item": "metric:total_independent_expenditures", "kind": "metric", "method": "sign", "prev": "sha256:<hash of line 55>", "rubric_hash": "sha256:...", "rubric_version": 1, "schema": 3, "section": "metadata", "signed_at": "...", "signed_on": "...", "signer": "<signer-id>", "signer_role": "Business Owner", "tests_passed": ["..."], "tests_warned": []}
```

## 5. Room for batches (R-093)

**Built in C6b:** the batch fields are no longer refused, and `sign.py sign --batch` writes them; `docs/plans/bulk_signoff.md`
section 3 has the rules. The rest of this section is the plan as it was before that.

R-093 needs each entry in a bulk sign-off to carry the batch ID and the batch's item count (and to mark items
added back on purpose as included exceptions). The format leaves room this way:

- **Reserved names:** `batch_id`, `batch_size` and `batch_exception`. Until bulk sign-off is approved and
  built, a schema 3 entry that carries any of them fails verify with "batch fields are reserved for bulk
  sign-off (R-093), not built yet", and `append` refuses it. So nothing can write a half-designed batch field
  now, and nothing has to be renamed later.
- **No new schema needed later.** A single sign-off simply has no batch fields; a batch entry has all of them.
  R-093 then adds rules under schema 3 (all batch fields together, the entries of one batch are consecutive,
  and their number equals `batch_size`). Entries written before that have no batch fields, so they stay valid.
  If you'd rather a batch also raise the schema number (schema 4), the never-go-down rule below already
  handles it.
- **Append is all or nothing already.** `append` takes a list of lines and writes all or none, behind one
  head check. A batch of 212 items is one append call. A Postgres store does it in one transaction.
- **Covered by the chain** like every other field.
- **Where the fields come from later:** `Acting.entry_fields()` (step 4) plus one batch-fields argument to the
  entry builder in `signing.py`. No interface change.

Example of a future batch entry (shape only, not built): `..., "batch_id": "batch:<id>", "batch_size": 212,
"item": "metric:...", "schema": 3, "section": "metadata", ...`

## 6. Schema rules, and how verify treats older entries

The same approach step 4 used for schema 1 to 2. Old lines are never rewritten; their hashes and the chain stay
as they are.

| Schema | How it is recognized | Section it counts as | Rules |
|---|---|---|---|
| 1 | No `schema` key (all 55 entries today) | `metadata` | No `signer_role`, no `section` |
| 2 | `"schema": 2` (none in the real ledger yet) | `metadata` | `signer_role` from `ROLES`; no `section` |
| 3 | `"schema": 3` (every new entry) | Its `section` | See below |

**Schema numbers never go down** from one entry to the next. This generalizes today's "no schema 1 after a
schema 2" rule: schema 1 or 2 after a schema 3 fails ("line N: a schema 2 entry after the schema 3 entry on
line M; schema numbers never go down"). After step 5 the code only writes schema 3.

**A schema 3 entry must have:**

- `section`, one of the three sections; `service_governance` and `waivers` fail as "no approved entry format
  for this section yet".
- For `metadata`: `action` is `sign` or `revoke`; `method` is `sign` or `revoke` (only schema 1 entries say
  `imported`); `signer_role` is from `ROLES`; a revoke has a `reason`.
- **Only fields from a closed list** (section 7): `REQUIRED_FIELDS` (unchanged), `kind`, `schema`, `section`,
  `method`, `signer_role`, `tests_passed`, `tests_warned`, `reason`, `note`. Any other field fails, and the
  reserved batch fields fail with their own message.

**Unchanged:** `GENESIS`, `REQUIRED_FIELDS`, `prev` (hash of the whole previous line), `serialize`,
`line_hash`, fingerprints, snapshots, item status rules and the rubric version. The 55 entries verify exactly
as today and all read as section `metadata`. A test pins the SHA-256 of the real file above so any rewrite of
an old line fails.

The one existing test whose message wording changes (`test_roles.py`, the schema 1 after schema 2 case) keeps
its case and gets the new wording.

## 7. What does not go in the ledger

Only decisions people make go in the ledger: sign-offs and revokes today; waivers and attestations later
(decision N11). Rule results ("passed", "failed", "not checked"), scan results, findings and test runs never
do; they belong in reports today (`governance/report.json`, `ai_safety_report.json`) and in a separate store
for machine output later.

How the design keeps them out, rather than relying on care:

- **Closed field list on schema 3.** There is nowhere to put `findings` or `scan_results`: an unknown field
  fails verify and `append` refuses it. (`tests_passed` and `tests_warned` stay: they record which tests the
  person signed against, as today.)
- **Only one writer.** Only `signing.py` calls `ledger.append` (sign and revoke, both behind the identity
  source and a person's confirmation), and only `ledger.py` calls a store's `append`. Safety check D.
- **Nothing to append scans to.** `metadata` accepts only `sign` and `revoke`; the other sections accept
  nothing until their formats are approved.
- **The interface has no "record" or "log" method** and takes text lines that must pass the entry rules, so it
  is not a general-purpose event store.

## 8. New and changed safety checks (new group `ledger`)

| | Check | What it proves |
|---|---|---|
| A (new) | The ledger store can only read and append | `LedgerStore` and every store class define exactly `location`, `read_lines`, `head`, `append` (plus `name`). No method, public or private, whose name means edit, update, delete, remove, rewrite, truncate, replace, set or clear. In `ledger_store.py` the ledger file is opened only for reading (`"rb"`) or appending (`"ab"`), never `"w"`, `"r+"` or `"a+"`, and nothing calls `write_text`, `write_bytes`, `unlink`, `rename`, `replace` or `truncate` |
| B (new) | Only the ledger store touches `signoffs.jsonl` | The file name appears in code (docstrings and comments aside) only in `ledger_store.py`, and in `check_ai_safety.py` (its own checks); `Project` has no `ledger` path; only `ledger_store.py` constructs a store class |
| C (new) | The ledger store comes from the settings, and only `jsonl` is built | `STORES` has exactly the built names in `settings.py` (`jsonl`); in a temporary project an unknown value and a missing key each stop with the reason; nothing falls back |
| D (new) | Only people's decisions are appended | Only `signing.py` calls `ledger.append`; only `ledger.py` calls a store's `append`; the writable sections are exactly `metadata`; the schema 3 field list holds no result, finding or scan field |
| E (new) | The ledger is append-only across history | `run_pipeline.ps1` and the workflow both run `sign.py check-append` (with full history in CI), and it passes on the real repository |
| changed | The sign-off ledger and snapshots are protected from line-ending conversion | Same check, path from the store, and it also confirms the store writes `\n` only |
| changed | AI-side scripts import nothing from signing, snapshots, inbox or review | `ledger_store` added to the forbidden list, so `ai_gateway.py`, `draft_metric.py` and `mcp_server.py` can't load a store, directly or indirectly (checked in a separate process, as today) |
| changed | The MCP server cannot sign, write the sign-off ledger or store snapshots | `countersign_core.ledger_store` and `ledger_store(` added to its forbidden words |

The existing checks that the MCP server has no sign, apply or certify tool, and that no environment variable,
setting or AI path becomes a signer, stay as they are.

**The append-only command** (`sign.py check-append`, answer 7 to the enterprise plan, read only):

- For every commit that changed the ledger, each parent's ledger must be an exact byte-for-byte start of the
  commit's ledger (ending on a line break). Then HEAD's ledger must be an exact start of the working file, so
  an uncommitted edit to the newest line is caught locally too.
- It checks the whole history, not just the previous commit: with only "previous commit", a push of two
  commits where the first edits line 55 and the second appends would pass.
- `--rev <sha>` checks that commit's history (the pull request case, as in the commit identity guard).
- A shallow clone fails with "history is incomplete (shallow clone); fetch the full history".
- It reads old versions with `git cat-file`, writes nothing, and runs git with every `GIT_*` variable removed.
- It lives in `ledger_store.py` as a `jsonl`-only function, because git history is the `jsonl` store's anchor.
  For another store it would report "not checked: no append-only check for this store" and exit 1. A Postgres
  store's equivalent is its outside anchor.
- Checked by hand today, read only: the ledger changed in 2 of 26 commits (the one that added the ledger and the one that
  made it the only signature), both pure
  appends, and there are no merge commits. So it passes on the real history.

New pipeline step after "Sign-off ledger", in `run_pipeline.ps1` and `.github/workflows/checks.yml`:
"Sign-off ledger is append-only (every committed version, and the working file)".

## 9. New unit tests (`tests/test_ledger_store.py` and `tests/test_ledger_sections.py`)

Store (5a):

1. The store reads the real ledger: 55 lines, each raw line equal to the file's, `head()` equal to the hash of
   line 55, and the file's SHA-256 equal to the pinned value.
2. Append writes the same bytes as today's code: the old writing logic is kept in the test as a reference, and
   both write the same lines into two copies (with and without a final line break, and onto an empty file).
3. Append only adds bytes: the old bytes are untouched and the file is never opened with `"w"`.
4. Append refuses when the head moved since planning, and writes nothing.
5. Append refuses onto a broken chain (as today), and writes nothing.
6. A direct `store.append` call refuses a line that doesn't chain from `expected_head`, isn't one JSON object,
   or contains a line break.
7. A direct `store.append` call refuses an entry that fails the format rules.
8. An unknown `adapters.ledger_store` stops with the reason and the built list.
9. A missing `adapters.ledger_store` stops (no fallback).
10. The store has no way to edit or delete (its methods are exactly the four).
11. Nothing but the store opens the ledger file during verify, status, inbox, review, a dry-run sign plan and
    the governance check (every file open is recorded with the code that made it).
12. Reading never appends: the same paths never call `append`.
13. `verify` on the real ledger is unchanged: 55 entries, chain intact, no entry problems, 46 signed, 0 edited.
14. `sign` refuses when the ledger changed between the plan and the confirmation, and writes no entry.
15. The backfill still refuses when the ledger changes between plan and write.
16. `check-append` passes when lines are only added (temporary git repository, generated identities under
    `.invalid`, as in the commit identity tests).
17. `check-append` fails when a later commit edits the newest line of an earlier commit's ledger, even with a
    newer append on top.
18. `check-append` fails when the working file's newest line is edited but not committed.
19. `check-append` fails on a shallow clone.
20. `check-append --rev` checks the given commit's history.

Sections and schema (5b):

21. All 55 real entries verify and read as section `metadata` (pinned file hash).
22. A copy with schema 1, then schema 2, then schema 3 entries verifies.
23. Schema 3 followed by schema 2, and schema 3 followed by schema 1, each fail (never go down).
24. A schema 3 entry without a section fails.
25. An unknown section fails.
26. A `section` on a schema 1 or schema 2 entry fails.
27. A `waivers` or `service_governance` entry fails verify and `append` refuses it.
28. A `metadata` entry with an action other than `sign` or `revoke` fails.
29. A schema 3 entry with a field off the list (for example `findings`) fails: machine output can't slip in.
30. A schema 3 entry with `batch_id` or `batch_size` fails with the "reserved for bulk sign-off" message.
31. A new sign writes `section: metadata` and `schema: 3`, and its line matches a pinned serialized line.
32. A revoke writes `section: metadata` and `schema: 3` with its reason.
33. An entry in another section never changes a metadata item's status (on the pure function, since append
    refuses those sections).
34. Editing a past line's section breaks the chain.

**34 new tests** (20 in 5a, 14 in 5b). About 40 existing test lines change from `project.ledger` to the store's API (no test is
removed), and one message wording in `test_roles.py` changes.

## 10. Commands I'll run, and the numbers I expect

All from `C:\Development\Countersign` with the virtual environment active and `$env:PYTHONUTF8 = "1"`. None of
them signs or appends. I will not run `sign`, `revoke` or `backfill-snapshots`.

```powershell
(Get-FileHash governance\signoffs.jsonl -Algorithm SHA256).Hash
```

```powershell
powershell -ExecutionPolicy Bypass -File .\run_pipeline.ps1 -SkipLoad
```

```powershell
python scripts\sign.py check-append
```

```powershell
python scripts\sign.py status
```

```powershell
python scripts\check_settings.py
```

Then a CI rehearsal on a scratch copy (outside the repo, `CI=1` and `COUNTERSIGN_OFFLINE=1`, no data and no
build results), running the workflow's steps in order, as in step 3.

| | Before (end of step 4) | After 5a | After 5b |
|---|---|---|---|
| Unit tests | 241 | 261 | 275 |
| Safety checks | 39 of 39 | 43 of 43 (A, B, C, E new) | 44 of 44 (D new) |
| Rubric | 8 of 8, 0 not checked, 5 of 5 usable | same | same |
| Ledger | 55 entries, chain intact, 46 signed, 0 edited | same | same; 55 read as `metadata` (schema 1: 55, 2: 0, 3: 0) |
| Ledger file SHA-256 | `c8dcc9b5...ab7e` | same | same |
| `check-append` | (new) | 2 ledger changes in 26 commits, all appends; working file matches HEAD | same, over 27 commits |
| History check | 26 commits OK | 27 after the 5a commit | 28 after the 5b commit |
| Settings check | passes | passes, `ledger_store` "built; read from step 5" | same |

Counts are my estimate from the lists above; I'll report the real numbers, and explain any difference, before
committing.

**Before each commit:** the ledger's SHA-256 is unchanged; `git diff` shows no change under `governance/`
except `report.json` and `ai_safety_report.json` (per your step 3 answer 6); the pipeline output and those two
reports are scanned for your name, email and anything email-shaped; the history check passes. The pipeline also
regenerates the exposure report and the profile: I'll ask you before discarding those, rather than assume.

**Files touched:** `countersign_core/ledger_store.py` (new), `ledger.py`, `project.py`, `signing.py`,
`inbox.py`, `review.py`, `snapshots.py`, `status.py`, `governance.py`, `scripts/sign.py` (`check-append`),
`scripts/check_ai_safety.py`, `run_pipeline.ps1`, `.github/workflows/checks.yml`, `docs/ci.md`,
`tests/test_ledger_store.py` (new), `tests/test_ledger_sections.py` (new), the tests that used
`project.ledger`, `CLAUDE.md` (Key files rows for the store and the ledger), `docs/plans/enterprise.md` (step 5
as built; step 6 folded in), `docs/plans/review_app.md` (note L3 beside L1). Not touched: the ledger itself,
`signers.yml`, `organization.yml` (the key is already there), `rubric.yml`, the semantic layer, the MCP
server, the gateway. No new dependency. The MCP server's code doesn't change, so Claude Desktop needs no
restart.

## 11. Risks, and what I'd do differently

| Risk | What could break | Guard |
|---|---|---|
| The new append writes different bytes | The next entry's `prev` wouldn't match: a broken chain | Byte comparison against today's logic (test 2); `serialize` and `line_hash` untouched |
| A schema rule is written wrongly | Today's 55 entries fail verify | Test 21 on the real file with a pinned hash; test 22 on a mixed copy |
| The head check refuses a sign-off it shouldn't | The owner has to plan again | Only when the ledger really changed in between; the message says so and nothing is written |
| A snapshot is written, then the append is refused | An unreferenced snapshot file | The head is checked before snapshots are written; an unreferenced snapshot is already reported as harmless |
| Two processes append at the same moment (JSONL) | Both could pass the head check | Known limit of a file; one person signs on one machine today. Postgres closes it with a transaction. Not worth a lock file now |
| `verify` and `status` now need a setting | A broken `organization.yml` stops them | Q1: read only `adapters.ledger_store`, still loudly |
| The newest line can still be edited before it is committed | The chain can't see it | `check-append` in the pipeline compares the working file with HEAD |
| Old ledger history isn't append-only | `check-append` would fail on day one | Checked by hand today: both changes were pure appends |
| Folding step 6 in makes the step larger | Harder to review | Two commits (5a, 5b), pipeline green after each |

**What I'd do differently from the enterprise plan:** check the whole history in `check-append` rather than
`--base <previous commit>` (reason in section 8); make the store re-check the rules itself, so it is the last
gate and not only `ledger.py`; append in place instead of rewriting the file; and give schema 3 a closed field
list, which the enterprise plan didn't have, because it is what keeps machine output out by construction.

## 12. Questions for you

1. **Settings for `status` and `verify`** (section 3): read only `adapters.ledger_store` (recommended), or load
   the whole `organization.yml` everywhere?
2. **Two commits (5a storage, 5b sections)** or one?
3. **Approve L3 as written** (schema 3, required section, closed field list, never go down, revoke needs a
   reason)? This is the ledger format change.
4. **Batch field names:** `batch_id`, `batch_size`, `batch_exception`, reserved and refused until R-093. OK, or
   other names?
5. **Outside step 5, for later:** the JSONL store has no lock against two simultaneous appends; a signed git tag
   per sign-off would be a cheap outside anchor for the `jsonl` store before Postgres exists. Worth a step of
   its own?
6. **Outside step 5, for later:** `tests_passed` and `tests_warned` are machine output recorded inside a
   person's sign-off. They stay (they say what the person signed against), but when the machine-output store
   exists, should new entries point to the stored test run instead of listing the tests?

## The owner's answers (2026-12-02)

| # | Question | Answer |
|---|---|---|
| 1 | Settings for `status` and `verify` | Read only `adapters.ledger_store`, and stop loudly if it is missing or unknown |
| 2 | Two commits or one | Two: 5a, then 5b, each after the whole pipeline passes |
| 3 | L3 | Approved as written (this covers the format change that was step 6) |
| 4 | Batch names | `batch_id`, `batch_size`, `batch_exception`: reserved and refused for now |
| 5 | Append lock, signed-tag anchor | Not in step 5; listed under "Later" below |
| 6 | Tests in entries vs a machine-output store | Later, once a machine-output store exists |

Conditions, and where each is met:

- **Append writes raw bytes, never CRLF.** `JsonlLedgerStore.append` opens the file with `"ab"` and writes
  UTF-8 bytes ending in LF only. Tests: `test_append_only_adds_bytes_and_writes_lf_only` (opens only `rb`/`ab`,
  no CR byte), and the line-ending safety check now also appends to a temporary store and checks for LF only.
- **The section is inside the hashed entry.** It is a field of the JSON line, and the next entry's `prev` is
  the hash of the whole line. Test: `test_changing_a_section_breaks_verify` (chain broken at the next line).
- **One safety check proves the MCP server, the gateway and the AI tools can't reach `LedgerStore.append`:**
  "the MCP server, the gateway and the AI tools can't reach LedgerStore.append, signing, snapshots, inbox or
  review". It imports `ai_gateway`, `draft_metric` and `mcp_server` in a separate process and fails if
  `countersign_core.ledger_store` (the only home of any store) is loaded, directly or indirectly.

## Later (not in step 5)

- **An append lock for the jsonl store,** so two processes appending at the same moment can't both pass the
  head check. One person signs on one machine today; Postgres would use a transaction.
- **A signed git tag as an outside anchor** for the jsonl store's newest line, before Postgres exists. Any such
  tag must use the repo's identity from `signers.yml` (the commit identity guard checks tagger emails), never
  any other identity.
- **Pointing entries at a stored test run** instead of listing `tests_passed` and `tests_warned`, once a store
  for machine output exists.

## As built (2026-12-02)

- **5a:** as planned, plus one test that a broken unrelated setting doesn't hide the ledger (answer 1). The
  backfill guard already had a test; its replacement test shows the new digest catches an edit to a past line
  that leaves the head unchanged. A root commit that creates the ledger counts as a change in `check-append`.
  21 new tests: **262 tests, 43 of 43 safety checks.**
- **5b:** as planned, plus a test that new entries are always schema 3 (the store refuses older formats too)
  and one that the real 55 lines followed by a revoke and a sign stay valid. Test helpers that imitated the
  2026 import now write schema 1 lines straight into the test ledger, because today's code can't append them.
  The safety check for AI-side imports was renamed to name `LedgerStore.append`. 16 new tests: **278 tests,
  44 of 44 safety checks.**
- Both: rubric 8 of 8 (5 of 5 usable), ledger 55 entries and 46 signed, ledger SHA-256 unchanged, and
  `check-append` reports every change as an append.
