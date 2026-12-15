# Plan: review and single sign-off of Power BI descriptions (Connectors C6, commit 3)

Status: **approved by the owner on 2026-12-14** (all six recommendations, plus two additions: the Status screen counts signed
items whose cited evidence changed since signing, as a note; and the missing home for non-public signed text is an open item
in the C6 row of `docs/plans/connectors.md`). **Built.** Two details differ from the text below: the signed definition also keeps
a hash of each cited text, which that count needs; and for a model that isn't public, a rejection's reason is only a hash in the
committed log (the words stay in the rejected file). **Added by the owner on 2026-12-14:** a draft that cites evidence that isn't
public can't be signed, and its draft log line keeps only hashes, even in a public model. It fills in section 7 of
`docs/plans/model_drafting.md` (approved 2026-12-13) after reading the code as it stood at `153778e`.

After this commit the owner can read a Power BI draft beside its evidence, edit it, re-check it, reject it with a reason, or
sign it into the same ledger as the dbt items. Nothing is written to the Power BI model (that is C7), no AI is called, and the
ledger format doesn't change.

## 1. What changes from the approved outline

Reading the code turned up five things the outline didn't settle or got wrong. Each has a recommendation, and the choices
are repeated as questions in section 10.

1. **`review`, `check` and `reject` can't live in `draft_model.py`.** That script loads the AI gateway. A safety check proves
   that no AI-side script loads the ledger store, signing or review code, and a useful review needs the ledger (is this item
   signed, and what did the signed text say?). *Recommended:* a separate script, `scripts/review_model.py`, that never imports
   the gateway. The safety check then stays exactly as strict as it is.
2. **Snapshots are committed to git, like the draft log.** The outline stored an item's whole definition in
   `governance/signed/`, including its description and its DAX. That would put a non-public model's text in git, which your
   change 2 stopped for the draft log. *Recommended:* (a) a snapshot holds a hash of the DAX, never the DAX; (b) only items of
   a **public** model can be signed for now. Any other level is refused with the reason, until you decide where non-public
   signed text should live. FEC is public, so nothing you want to sign is blocked.
3. **A measure's meaning can change without its own DAX changing.** `Independent Expenditures Opposing` is
   `CALCULATE([Total Independent Expenditures], ...)`. If someone rewrites the total, the opposing measure means something else,
   but its own text is the same, so the outline would still call it signed. dbt items already cover their upstream code.
   *Recommended:* a measure's or calculated column's signed definition also holds the hashes of the measures it refers to,
   followed all the way down.
4. **Evidence must be checked again when signing.** A draft file can be edited, and its sources can change after drafting.
   *Recommended:* at `check` and at signing, each cited ID must be one the draft log records for that draft, and its excerpt
   must equal the source as it is now. Otherwise: "its evidence changed since it was drafted: draft it again".
5. **Two reference passages aren't evidence.** A document's title line and its "Source: ... Sensitivity: ..." line are offered
   to the AI as passages today, so a draft could cite a title and count as cited. *Recommended:* leave both kinds out of
   `reference_passages` in this commit. It changes what is sent, not the policy or its fingerprint.

## 2. What is signed

A signature says: "this description is approved for this item, as the item is now". The signed definition of, for example,
`"pbi:fec:column:Candidates:party"` (the text is made up):

```json
{"kind": "pbi_column", "item": "pbi:fec:column:Candidates:party", "model": "fec",
 "definition": {"table": "Candidates", "name": "party", "dataType": "string", "summarizeBy": "none", "hidden": false,
                "displayFolder": null, "synonyms": [], "expression_sha256": null},
 "description": "Political party of the candidate, with parties grouped in plain words.",
 "basis": "cited", "evidence": ["dbt:dim_candidates.party"], "edited_by_person": false,
 "model_description_sha256": null}
```

- Its SHA-256 is the ledger fingerprint, and the snapshot holds exactly these bytes, as for dbt items.
- The item's current description in the model file is **not** in `definition`, so C7 can write the approved text without
  voiding the signature.
- A table's definition holds its kind, hidden flag, synonyms and the fingerprints of its Power Query text (never the text). A
  measure's holds its format string, folder, hidden flag, `expression_sha256` and the hashes of the measures it refers to.
- `edited_by_person` is worked out from the hash of the AI's text saved in the draft.
- Any change to the item voids the signature, including reformatting its DAX. That is stricter than needed and safe.

**Ledger entry:** schema 3, section `metadata`, `kind` `pbi_table`, `pbi_column` or `pbi_measure`, all fields that exist today.
`tests_passed` and `tests_warned` are empty, since Power BI items have no dbt tests. For a best guess, the existing `note`
field says "best guess, confirmed by the signer".

## 3. Status of a Power BI item

Worked out from the latest ledger entry, its snapshot and the model files. Drafts are git-ignored, so status never needs one.

| Status | When | Counts as signed |
|---|---|---|
| signed | the item matches the snapshot, and the model file holds the signed text | yes |
| signed, not yet in the model | the item matches, but the model file's description is missing or still the text it had at signing | **no**, until C7 writes it |
| edited since signing | the item changed, or its description in the model was changed to something else | no |
| signed under an older rubric | as signed, under a lower rubric version | as today |
| revoked, unsigned | as today | no |
| not checked | the model can't be read, or the snapshot is missing or altered | no |

To tell the second status from the third, the signed definition also holds `model_description_sha256`: the hash of the description the
file had when it was signed (or null when it had none).

**Renames.** An item's key holds its names, so renaming a column in Desktop makes a new, unsigned item. The old entry is
reported as "signed, but no longer in the model" in `verify` and `status`, as a warning. Following a rename through the
`lineageTag` is left for later.

## 4. The commands

`scripts/review_model.py` (no gateway, no signing):

```powershell
python scripts\review_model.py review "pbi:fec:column:Candidates:party"
python scripts\review_model.py check "pbi:fec:column:Candidates:party"
python scripts\review_model.py reject "pbi:fec:column:Candidates:party" --reason "Says the party is the one on the ballot; the source doesn't."
```

- **`review`** only reads. It shows the item, its current description if any, the draft with a mark at character 200, cited or
  best guess, whether a person edited it, and each cited excerpt beside what it supports. Each dbt source is marked signed or
  not signed in Countersign, so evidence nobody has signed is easy to see. Then conflicts, the check result worked out fresh,
  the status, the text signed earlier if any, and the exact sign command.
- **`check`** is for after you edit `description:` in the draft file. It re-runs every check and rewrites only the file's header
  and its `check:` value. Your text is never changed.
- **`reject`** moves the draft to `drafts/powerbi/<model key>/rejected/` and logs who (from the identity source, never typed),
  the reason and the model's level. A reason with a person inside it is refused. The next `draft` run drafts the item again.

Signing stays in `sign.py`, and you run it yourself:

```powershell
python scripts\sign.py sign "pbi:fec:column:Candidates:party" --signer <your signer ID>
python scripts\sign.py sign "pbi:fec:column:Independent Expenditures:image_number" --signer <your signer ID> --confirm-best-guess
python scripts\sign.py status --kind pbi
python scripts\sign.py revoke "pbi:fec:column:Candidates:party" --signer <your signer ID> --reason "..."
```

- Before the "type yes" prompt, `sign` prints each description, its basis and its evidence.
- What you are shown is what is signed: if the draft, the item or the ledger changes between the prompt and the write, nothing
  is written.
- A best guess is refused without `--confirm-best-guess`, even with `--yes`.
- Several IDs in one command still work: one ledger entry each, no batch fields.
- `status` without `--kind` keeps today's dbt list and adds one line of counts per Power BI model. `verify` keeps today's "46
  signed" line and adds a Power BI line.
- `sign.py sign` on an item with "signed, not yet in the model" and a newer draft shows both texts and says it replaces the
  earlier one.

## 5. What must be true to sign

All of these; a check that can't run is "not checked" and blocks signing like a failure.

| Check | If not |
|---|---|
| The model is configured, readable and its level is public | refused, with the level or the reading problem |
| The item is in the model, and it and its text have no person inside | refused; the name isn't shown |
| It has a draft, made for the item as it is now | "draft it first", or "the item changed since it was drafted: draft it again" |
| The draft's checks pass, run fresh (never the saved result): rubric, vague phrases, figures, length, cited or best guess | each problem listed |
| Every citation is in the draft log for this draft, and its excerpt matches the source now | "its evidence changed since it was drafted" |
| dbt sources are cited and there is a dbt manifest | not checked: "run dbt parse inside fec_semantic" |
| A best guess is confirmed with its own flag, and best guesses are on in `rubric.yml` | refused |
| The signer is confirmed by the identity source, has an allowed role, and is the model's `owner` when one is set | refused, as for dbt items |
| The ledger chain and entries are valid | refused, as today |

The owner of the FEC model is already set in `organization.yml`. An `owner` who isn't in `signers.yml` means nobody can sign, and
the message says so.

## 6. How it is built

| File | Change |
|---|---|
| `scripts/countersign_core/pbi_items.py` (new) | the signed definition, referenced measures, statuses, items no longer in the model. Reads the ledger, so it joins the modules AI-side scripts may not load |
| `scripts/countersign_core/pbi_review.py` (new) | the review, the fresh checks, reject. No printing, so a Review screen can use it later |
| `scripts/review_model.py` (new) | the three commands |
| `scripts/countersign_core/model_drafting.py` | the answer checks split so the same rules run on a saved draft; the two kinds of passage left out (section 1, point 5) |
| `scripts/countersign_core/signing.py`, `scripts/sign.py` | `pbi:` items go through the same plan, commit and revoke; the new flag, `--kind pbi`, the extra lines |
| `scripts/countersign_core/status.py`, the Status screen | one line of Power BI sign-off counts per model; still read only |
| `docs/` and `CLAUDE.md` | how to review and sign; statuses; this plan's result |

`load_items()` stays dbt only. The rubric, the Inbox, the MCP server and the "AI-usable metrics" count all use it, so Power BI
items can't leak into any of them. `mcp_server.py`, the policy file, `ledger.py` and the rubric version don't change.

## 7. Safety checks

New:

1. `review_model.py` and the two core modules load no gateway, and no AI-side script loads them, directly or indirectly.
2. A best guess can't be signed without its confirmation, with or without `--yes`, and not by changing `basis` in the file.
3. A stale draft, a failing draft and one with an edited or invented excerpt can't be signed.
4. An item of a model that isn't public can't be signed, and no snapshot or ledger line is written.
5. No snapshot, ledger line, review output or rejection line holds DAX, Power Query text or a planted person.
6. "Signed, not yet in the model" is never counted as signed, anywhere it is shown.
7. A rejection's "who" comes only from the identity source.

Extended: the list of modules AI-side scripts can't load; `apply_draft` and `reject_draft` as person-only names gain the Power BI
reject; the entry points that may not build an identity gain `review_model.py`; the Status screen still only reads.

## 8. Tests

About 70, all in throwaway projects with made-up signers and stand-in drafts; nothing touches the real ledger. They cover: each
status and the moves between them, including the C7 case (the signed text appears in the file); each refusal in section 5; a change
to a referenced measure; an edit, a re-check and then signing; changes between the prompt and the write; replacing a signature;
revoking; reject and redraft; a renamed item; dbt and Power BI items in one command. Two regressions: all 55 ledger entries still
verify with the same 46 items signed, and the dbt output of `sign.py status` and `verify` is unchanged.

Before asking you to commit: the full pipeline, with the policy fingerprint still `6b3e75fe035a4aeb`, 55 ledger entries and no new
file in `governance/signed/`.

## 9. What it doesn't do

No write to the model (C7), no bulk sign-off (C6b), no Review screen in the app, no real AI call. Descriptions already in the model
that pass the checks can't be signed without a draft (question 6). `scan_model.py --checks` keeps reporting the 42 missing
descriptions until C7 writes them, however many are signed.

**Risk to know about:** the sign-off proves what was signed and by whom. It can't prove that the signer read the evidence; printing
it above the prompt is as far as a command line goes.

## 10. Questions (each with my recommendation)

1. **A separate `scripts/review_model.py`** instead of adding to `draft_model.py`? *Recommend: yes.*
2. **Only public models can be signed for now, and DAX is kept only as a hash?** *Recommend: yes.* The alternative is committing
   non-public descriptions to git.
3. **A change to a referenced measure voids the signatures that depend on it?** *Recommend: yes.* The cost is more re-signing when a
   base measure changes.
4. **Changed evidence blocks signing, but doesn't void a signature already made?** *Recommend: yes.* `review` would show that the
   source has changed since. Voiding would make every dbt wording fix undo Power BI signatures.
5. **Leave title and source lines of reference documents out of evidence?** *Recommend: yes.*
6. **Sign descriptions that are already in the model, with no draft?** *Recommend: not now.* It needs its own rule for what counts as
   evidence. It fits with C7.
