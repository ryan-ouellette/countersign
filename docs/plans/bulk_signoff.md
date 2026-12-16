# Plan: bulk sign-off (Connectors C6b, R-093)

Status: **approved by the owner on 2026-12-15** (all six recommendations). Written against `e180326`. **Commits 1 and 2 are built**
(sections 1, 3 and 4); nothing writes a batch yet. One detail differs: a switch for something that isn't built must stay off, so
`signing.bulk.enabled` is `false` in the demo too until commit 3 builds the command. It fills in section 8 of `docs/plans/model_drafting.md`, from R-093 and the build spec's "Signing many items at once".

After C6b, a signer can pick a set of items with filters, read every one, see a counted summary, type the count and sign them
together. The ledger still gets one entry per item. No AI is involved, MCP and the AI tools can't reach it, and nothing is
written to the Power BI model (that is C7).

**This changes what the ledger accepts** (section 3), which the owner approved. The 55 existing entries stay valid.

## 1. First change: public evidence only for a public model (built)

When the model's level is public, only public evidence goes into a request. Evidence at any other level, or with no level, is
never put in the request. The dry run lists each withheld source and its level, never its text. Withheld passages don't use
up any of the eight passage places. The draft log keeps only how many were held back, not their names. Models at other levels
follow the same ceilings as before. The earlier rules (no signing, hashes only) stay as a second line of defence.

FEC's requests don't change: all its evidence is public.

## 2. What the code showed that section 8 didn't settle

1. **"Open findings" has no exact meaning here yet.** R-093 lets a signer add back an item with open findings or missing
   fields. Single sign-off refuses any item that fails a check, so a batch that accepted one would be weaker than signing it
   alone. *Recommended:* a batch never signs anything single sign-off would refuse. "Left out, can be added back" means items
   that pass but need a closer look: **best guesses, drafts with warnings and drafts with conflicts.**
2. **Best guesses.** Section 8 had them in the batch with one shared confirmation. *Recommended:* leave them out, and add each
   one back by name. One confirmation over many guesses is where a wrong one slips through.
3. **The ledger can't prove that a summary was shown.** Section 8 wanted a check that refuses batch fields "with no batch
   summary behind them". An entry can't show that. *Recommended:* the ledger rules check the batch's shape, and a safety check
   proves that only the batch function in `signing.py` writes those fields, and only from a plan that was shown.
4. **The typed count can be higher than the number signed.** An item that changed after the summary is dropped at the write.
   `batch_size` is then the number written, and the dropped items are listed with the reason.
5. **No workspace filter.** Model files on disk don't say which workspace they belong to. The filter waits until models are
   linked to Service scans; until then it doesn't exist, rather than quietly matching nothing.

## 3. The ledger format change

Two new fields on every entry of a batch, and a third on items added back. `schema` stays 3: these names have been reserved
since enterprise step 5.

```json
{"action": "sign", "batch_id": "batch:3f9c2a7d10be4c55", "batch_size": 34, "batch_exception": true, "item": "pbi:contoso-sales:column:Customers:Segment", "...": "..."}
```

| Rule, checked by `verify` and before every append | Refused |
|---|---|
| `batch_id` and `batch_size` come together, on `sign` entries only | one without the other; either on a revoke |
| `batch_size` is a whole number and equals the number of entries with that `batch_id` | 34 claimed, 33 present |
| a batch's entries are consecutive, and its ID is never used again later | entries in between; a reused ID |
| all its entries share signer, role, `signed_at` and rubric version, and no item appears twice | a mixed batch |
| `batch_exception` is `true` or absent, and only inside a batch | `false`; alone on a single sign-off |
| `batch_id` is worked out from the ledger's head before the batch and its items and fingerprints | an ID that doesn't match its entries |

Entries without batch fields are read exactly as today. A copy of Countersign from before C6b would report batch entries as
invalid, so every machine and CI must have the new code before the first batch is signed.

## 4. Settings

New, in `organization.yml`; every key required, like the rest:

```yaml
signing:
  allowed_roles: [...]
  bulk:
    enabled: true            # false: sign.py sign --batch is refused
    roles: [Business Owner]  # who may sign in bulk; each must also be in allowed_roles
    max_items: 50            # the largest batch, 2 to 1000; a larger set is refused, never cut short
```

The template ships with `enabled: false` and `roles: []`, so an organization has to choose. `enabled: true` with no roles is
an error. Business Owner is your role in `signers.yml`. The AI policy fingerprint doesn't change: it covers only
the `sensitivity` block of this file.

## 5. Picking the set

```powershell
.\.venv\Scripts\python.exe scripts\sign.py sign --batch --model fec --kind column --signer <your signer ID>
```

| Filter | Values |
|---|---|
| `--model` | a Power BI model key or a dbt model name |
| `--kind` | `table`, `column`, `measure` (Power BI); `model`, `dimension`, `entity`, `metric` (dbt) |
| `--status` | `unsigned`, `edited`, `older-rubric`, `revoked`; without it, the first three |
| `--include "<item>"` | adds back one left-out item; repeat it for each one. There is no "include all" |

- At least one of `--model` or `--kind` is required, and item IDs can't be mixed in.
- **Only items you own.** `--signer` already says who, so there is no separate owner filter. An item whose model has no owner
  can't go in a batch; sign it on its own.
- Revoked items need `--status revoked`: somebody withdrew them on purpose.
- Filing reviews are never in a batch. Each is a decision about one filing, and they are already never signed along with a
  model.
- A dbt model brings its unsigned dimensions and entities, as it does today. Each is listed and counted. If one of them can't be
  signed, the model is left out too.

## 6. What the signer sees

First every item, with the same text single sign-off shows: the description, what it replaces, its evidence, and for a dbt item
its definition and tests. An item edited since signing also shows what changed. Then the summary, counted from that list:

```
Bulk sign-off for <your signer ID> (Business Owner): 34 items in 1 model
  contoso-sales: 2 tables, 31 columns, 1 measure
  Evidence: 33 cited, 1 best guess you added back
  Left out, can be added back with --include: 5 best guesses, 2 with warnings, 1 with a conflict
  Left out, can't be signed: 1 stale draft, 3 with no draft, 1 not checked (needs the dbt manifest)
  Already signed: 4
Each left-out item is listed above with its reason.

Type reviewed if you have read every item above:
Type the number of items to sign them, or anything else to stop:
```

Both answers must be typed in a terminal. `--yes` and `--confirm-best-guess` are refused with `--batch`; adding a best guess back
by name is its confirmation. `--dry-run` prints the same and stops before the questions.

## 7. The write

`plan_batch` and `commit_batch` sit in `signing.py` next to `plan_sign` and `commit`, and use the same item checks.

1. Check every item again: identity, role, owner, rubric, tests, draft, evidence and fingerprint.
2. Drop and list any item that changed, stopped passing, or was signed by somebody else at the same fingerprint since the
   summary. Nothing else is dropped. A problem with the whole batch (identity, settings, a broken ledger) stops everything.
3. Store the snapshots, then append all entries in one write. If that fails, no entry is recorded. If another entry lands at
   that very moment, the append is refused and you run the command again.
4. Print what was signed and the batch ID, then what was dropped and why.

Single sign-off keeps its stricter rule: if anything changed, nothing is signed.

## 8. Where batches show

- `sign.py status` adds the batch ID to an item signed in one.
- `sign.py verify` and the Status screen add one line: "Batches: 1 (34 items, 1 added back on purpose)".
- The review app stays read only. Bulk sign-off there comes with its Inbox.

Signatures are still revoked one item at a time.

## 9. Safety checks

Three new, and one rewritten:

- **Rewritten:** "only people's decisions are appended to the ledger" plants one broken batch for each rule in section 3, and
  each must be refused with nothing written.
- **New:** only `signing.commit_batch` sets batch fields, and only `sign.py` calls it. The gateway, drafters, MCP server and review
  app can't reach it.
- **New:** an altered, stale, best-guess, non-public or not-checked draft is never signed in a batch unless it passes single
  sign-off and was named with `--include`.
- **New:** an item changed between the summary and the write is dropped and listed, and the rest are signed with the right
  `batch_size`.

## 10. Tests

About 50, all in throwaway projects with made-up signers:

- **Ledger:** every row of section 3, both ways; the real ledger still verifies; a single sign-off has no batch fields.
- **Settings:** each bad value; off; a role that may sign but not in bulk; one item over `max_items`.
- **Picking:** each filter, alone and together; no filter; items you don't own; unowned models; reviews; revoked items; a dbt model
  with its parts.
- **Adding back:** one best guess; an item that can't be signed; an item outside the filters.
- **Confirming:** the wrong word, the wrong count, no terminal, `--yes`.
- **Writing:** an item changed, signed by somebody else, or gone in between; all of them dropped; a failed append; two overlapping
  batches.
- **Speed:** 200 made-up items, so a slow check is found before a real batch.
- `test_batch_fields_are_reserved` becomes tests of the new rules.

Expected: about 1,285 tests, 139 safety checks, rubric 8/8, 55 ledger entries, 46 signed items, policy fingerprint unchanged.

## 11. Commits

1. **Public evidence only** (section 1). Built.
2. **Ledger rules and settings** (sections 3 and 4). Built. Nothing can write a batch yet.
3. **The batch command** (sections 5 to 8), its tests, safety checks and docs.

Each stops for your review. I never run `sign.py sign` on this project, dry runs included; you run the first real batch.

## 12. Not in this step

Signing in the review app, a workspace filter, revoking a whole batch, signing items of a model that isn't public, writing to the
model (C7), and separation of duties (L2).

## 13. Risks

- **Signing without reading.** The two typed answers slow a person down but can't prove they read. A low `max_items` is the real
  protection; the demo's 50 fits FEC's 42 items.
- **A long list is hard to read in a terminal.** Filters by kind keep a batch small.
- **Undoing a wrong batch** takes one revoke per item.

## 14. Questions for the owner (all answered yes, 2026-12-15)

1. **The ledger format** in section 3, with `schema` staying 3? *Recommend: yes.*
2. **Best guesses, warnings and conflicts** left out, and added back one at a time by name? *Recommend: yes.*
3. **A batch never signs what single sign-off would refuse**, so "open findings" never means a failed check? *Recommend: yes.*
4. **Demo settings:** on, your role only, at most 50 items; the template off with no roles? *Recommend: yes.*
5. **Leave out filing reviews, items with no owner, and revoked items unless asked for?** *Recommend: yes.*
6. **Type `reviewed`, then the count?** *Recommend: both, as the spec says.*
