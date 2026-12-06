# Plan: the Countersign review app (step 2.4)

Status: approved 2026-11-26, with decisions A to E and F to H below. Building starts 2026-11-27 in a
fresh session. Amended 2026-11-26 with decisions I to M (signer roles, two approvals, separation of
duties, the AI never signs). Of the two ledger changes in decision L, the owner approved L1 (`signer_role`)
on 2026-11-26; L2 (policy entries) stays a proposal until the Collibra connector is planned.

Goal: The owner never signs by hand-editing YAML again. The app is a thin Streamlit layer. Every button calls
a function in `scripts/countersign_core/`, the same core the CLI (`scripts/sign.py`) and the MCP server use.

## Decisions

| | Decision |
|---|---|
| A | Streamlit is a named exception to the network rule, like `load_fec.py`: bound to 127.0.0.1 only, usage stats off, and the app imports nothing from the AI gateway. Pin only `streamlit` in `requirements.txt`, after confirming its release. |
| B | Each signed definition is stored as its own file, named by its fingerprint: `governance/signed/<fingerprint>.json`. It is not stored inside the ledger line. `verify` checks that each snapshot's hash matches its name. For the 46 imported entries, the app falls back to `git show`. |
| C | Remove the YAML `certified`, `certified_by` and `certified_on` fields and the CSV `reviewed_by`/`reviewed_on` columns. List exactly which items need re-signing before making the change (done below). Removing the rubric rules for those fields must not raise the rubric version: it goes up only when a rule gets stricter. |
| D | A "Run dbt build" button in the app, with a spinner while it runs. |
| E | Rejected drafts move to `drafts/rejected/` (gitignored like `drafts/`), with the reason recorded in `governance/draft_log.jsonl` (committed). |
| F | Update the comment in `fct_independent_expenditures.sql` too, so 8 items need re-signing for decision C (section 5). |
| G | Every seed a governed model depends on must be covered. **Filing reviews** are covered row by row: a model that depends on `filing_reviews` counts as signed only when every filing review is signed, and the report names any unsigned or edited review. **Any other seed** (today `committee_interest_groups`, which feeds `dim_committees`) has its contents included in the fingerprint of the models that depend on it, so adding a row voids that model's signature. Tests for both (section 7). Section 5a has the details. |
| H | One-time backfill of snapshots for the 46 imported entries, writing a file only when the current definition hashes to the entry's existing fingerprint (section 4). |
| I | **Allowed signers.** Each organization picks which roles may sign in Countersign, from Business Analyst, Business Owner and Product Owner. `governance/signers.yml` gets `allowed_roles`, and each signer gets a `role` and an `admin` flag. Sign and revoke refuse anyone whose role isn't allowed. The owner rule still applies on top. The Review and Status screens show the role (section 3a). Since step 4 of `docs/plans/enterprise.md`, `allowed_roles` lives in `governance/organization.yml` (`signing.allowed_roles`). |
| J | **Two approvals.** An allowed signer signs in Countersign (V3), then the approver accepts in Collibra (V1). Countersign never marks anything certified or approved in Collibra: the future connector ships metadata and the signature, and reads back the approval status (section 3a). |
| K | **Separation of duties** (the Countersign signer can't also be the Collibra approver): off by default (changed 2026-11-29, enterprise plan decision N12; recorded as `toggles.separation_of_duties` in `governance/organization.yml`). Only an admin can switch it, with an organization default and per-model overrides, and each change is a signed ledger entry. Enforcing it needs the Collibra connector, so it is planned here but not built yet (section 3a). |
| L | **Ledger format.** L1, approved 2026-11-26: an optional `signer_role` field on new sign and revoke entries. L2, still a proposal: a new `policy` entry for separation-of-duties settings, decided when the Collibra connector is planned. Neither changes `REQUIRED_FIELDS` or any existing line, so the 46 existing entries and the chain stay valid (section 3a). |
| M | **The AI never signs.** `signers.yml` lists people only, and no MCP tool, gateway call or agent can reach signing, revoking or policy changes. Safety checks enforce it (section 7). |

## What shapes the design

1. **Approve and sign are separate steps.** Approving puts the metric into the YAML file. Signing needs
   that YAML to have passed a `dbt build`, because the sign-off check refuses files changed since the last
   build. So the flow is: approve, build, sign.
2. **The ledger holds only fingerprints.** Showing what changed since signing needs the signed definition
   itself, hence the snapshots in decision B.
3. **The drafting checks live in `draft_metric.py`, which imports `ai_gateway`.** The app must never load
   the AI gateway, so the checks that don't involve AI move into the core first.
4. **Streamlit runs a local web server**, which is why decision A is needed.
5. **The YAML `certified` fields would disagree with the ledger** after every sign-off made in the app,
   which is why decision C is needed.

## 1. Core modules (no Streamlit imports)

| Module | Functions | Notes |
|---|---|---|
| `countersign_core/drafts.py` (moved from `draft_metric.py`) | `list_drafts()`, `load_draft(name)`, `check_draft(text)`, `save_draft(name, text)`, `apply_draft(name)`, `reject_draft(name, reason, who)` | The checks are the existing metric and evidence checks. `reject_draft` moves the file to `drafts/rejected/` and logs a reject line. `draft_metric.py` and the MCP server import from here, so their behaviour doesn't change. |
| `countersign_core/inbox.py` | `build_inbox(project)` | One list made from: drafts waiting; items edited since signing; items failing the rubric; items that are unsigned or revoked; items signed under an older rubric. A broken chain or a bad snapshot shows as a banner. |
| `countersign_core/review.py` | `review_item(project, item_id)`, `review_draft(project, name)`, `signed_definition(project, item_id)`, `diff(old, new)` | Gathers everything the Review screen shows. `signed_definition` reads the snapshot only: every entry has one since the backfill, so there is no git fallback (decided 2026-11-27); a missing snapshot shows as "signed definition not stored". SQL and macro changes are named by file, not by line. |
| `countersign_core/snapshots.py` | `write_snapshot(project, item)`, `read_snapshot(project, fingerprint)`, `verify_snapshots(project)`, `plan_backfill(project)`, `backfill(plan)` | Decisions B and H, section 4. |
| `countersign_core/lineage.py` and `items.py` (changes) | `upstream_seeds(project, model)`, plus seed contents in model definitions | Decision G, section 5a. |
| `countersign_core/signing.py` (additions) | `signer_for(identity)`, `sign_reviewed(project, refs, expected, confirmed=...)` | Section 3. `commit()` writes snapshots before appending to the ledger. `signer_for` (in `identity.py`, re-exported) returns the signer ID and role; the admin flag comes with L2. `sign_reviewed` refuses unless `confirmed=True`. `reject_draft` takes who from the git identity the same way. |
| `countersign_core/identity.py` (changes) | `load_signers`, `allowed_roles(project)`, `role_problems(project, signer)` | Decision I, section 3a. `plan_sign` and `revoke` add the role check to the identity check. |
| `countersign_core/policy.py` (later, with the Collibra connector) | `separation_of_duties(project, model)`, `plan_policy(project, scope, enabled, signer, reason)`, `commit_policy(plan)` | Decision K, section 3a. Planned, not built. |
| `countersign_core/dbt_state.py` (addition) | `run_build(project)` | Runs `dbt build` in `fec_semantic` with `PYTHONUTF8=1` and returns the exit code and the log tail. |

## 2. Screens

### Inbox
**Shows:** one table, with a filter by kind (Drafts / Edited / Rubric failures / Unsigned / Older rubric /
Revoked). Each row has the item ID, the reason in plain words and the date. Counts and any red banner
appear at the top: a broken chain, a snapshot whose hash doesn't match its name, or build results older
than the files.

**Buttons:**
- "Open" → Review screen (`review_item` or `review_draft`)
- "Refresh" → `build_inbox`
- "Run dbt build" → `run_build` with a spinner, then refresh

### Review
**For a draft:** the draft YAML on the left; on the right, its evidence grouped by what each piece was
used for, each with its ID, location and excerpt. Conflicts appear in an amber box at the top. Errors and
warnings from `check_draft` appear as red and grey boxes. Best guesses (step 3) will use the same
highlighting.
- "Edit" → a text area, then "Save and re-check" → `save_draft` + `check_draft`. An edited evidence
  excerpt is flagged, so cited text can't be quietly rewritten.
- "Approve (add to the layer, uncertified)" → `apply_draft`. The screen then says "Run dbt build, then
  sign", and the item shows in the Inbox as unsigned.
- "Reject" → asks for a reason → `reject_draft`

**For a governed item** (model, dimension, entity, metric or filing review):
- the current definition, and the diff from the signed version when it was edited
- rubric problems
- the tests that cover it, with pass/warn/fail from the last build
- for a model, each of its dimensions and entities with their status
- ledger history: signer, date, rubric version and any warned tests

Buttons:
- the signer's name and role in the header, and for each ledger entry the role recorded with it
  ("role not recorded" for entries signed before roles existed)
- "Check" → a `plan_sign` dry run that lists every check
- "Sign" → section 3. Signing a model includes its unsigned dimensions and entities as separate
  entries, listed before you confirm.
- "Revoke" → asks for a reason → `revoke`

### Status
- **Governance:** the `governance.evaluate` table of models and metrics, with rubric results, signed
  status and AI usability. For an unusable metric, the reason comes from `waiting_on_models` and
  `waiting_on_items`.
- **Ledger:** `verify` results: chain status, snapshot check and counts by status.
- **Signers:** the allowed roles, then each signer with their role and admin flag, marking any signer whose
  role isn't allowed. Once decision K is built, the separation-of-duties setting: the organization
  default, each per-model override, and the ledger entry that set it.
- **Safety:** the latest `governance/ai_safety_report.json` and the summary in `ai_exposure_report.md`.

Buttons: "Refresh"; "Run safety checks" runs `scripts/check_ai_safety.py` as a subprocess.

## 3. Signing from the app

- **Same checks as `sign.py`:** the app calls `plan_sign`, which checks identity, owner, rubric, tests,
  freshness and the chain. The app adds no signing logic of its own.
- **Same identity rule, with no signer picker:** `signer_for(git_identity())` looks up the signer in
  `governance/signers.yml` from git `user.name` and `user.email`. If they don't match a listed signer, or
  their role isn't allowed, every Sign button is disabled with the reason shown. The header always shows
  who is signing and their role.
- **What you saw is what you sign:** when the Review screen is shown, it stores the fingerprints it
  displayed. "Sign" calls `sign_reviewed(expected)`, which plans again. It refuses if any fingerprint
  changed ("changed while you were reviewing; reload") or if any check fails, and only then commits.
- **A deliberate confirm:** Sign stays disabled until you tick "I have reviewed the definition, its
  evidence and its tests". After signing, the app shows the entries it wrote and reminds you to commit
  `governance/signoffs.jsonl` and `governance/signed/`. Committing stays the owner's job.
- **The MCP server stays unable to sign:** new safety checks confirm it can't reach `drafts.apply_draft`,
  `signing`, `snapshots` or `run_build`.

## 3a. Signer roles, two approvals and separation of duties (decisions I to M)

### Allowed signers (decision I)

`governance/signers.yml` becomes:

```yaml
# Roles this organization lets sign in Countersign. Choose from: Business Analyst, Business Owner, Product Owner.
allowed_roles: [Business Analyst, Business Owner, Product Owner]
signers:
  signer-one:
    name: Test Signer
    email: <unchanged>
    role: Business Owner
    admin: true
```

The owner's role and the three allowed roles are a proposal for this repo; the owner picks the real values.

- `plan_sign` and `revoke` refuse, with the reason shown, when: the signer has no role; the role isn't one
  of the three known roles; the role isn't in `allowed_roles`; or `allowed_roles` is missing or empty.
- The owner rule stays: an allowed role lets you sign only items you own (reviews: any allowed signer).
- The role is checked at sign-off. Changing someone's role later doesn't void what they already signed;
  the Status screen marks any signer whose role is no longer allowed.
- `admin` gives no extra signing rights. It only allows changing the separation-of-duties setting
  (decision K).
- Adding roles changes no item fingerprint and no existing ledger entry.

### Two approvals (decision J)

1. **Countersign (V3):** an allowed signer signs the item. It becomes signed in the ledger, and a metric
   can be used by the AI once it and everything it depends on are signed, as today.
2. **Collibra (V1):** the Collibra connector (later) ships the definition and its Countersign signature.
   The approver accepts it in Collibra.

Countersign never marks anything certified or approved in Collibra and never sets an approval status
there. It only reads that status back, so the Status screen can show "signed in Countersign, waiting for
Collibra approval" or "approved in Collibra". Collibra stays the source of truth.

### Separation of duties (decision K, planned, not built)

The rule: the person who signed an item in Countersign can't also be its approver in Collibra.

- **Off by default** (changed 2026-11-29, enterprise plan decision N12). With no policy entries in the ledger,
  it is off for every model.
- **Who can change it:** only a signer with `admin: true`, through a `sign.py policy` command (and later
  an admin-only control in the app). Each change is a signed ledger entry (proposal L2 below).
- **Scope:** an organization default, plus per-model overrides. A per-model override applies to the model
  and to its dimensions, entities and metrics. Removing an override returns the model to the default.
- **Enforcement** needs the connector, because Countersign can't see who approved in Collibra. When the
  connector reads an approval, it compares the Collibra approver with the Countersign signer (matched
  through a Collibra user field added to `signers.yml` then). If the rule is on and they are the same
  person, Countersign reports a violation and doesn't show the item as approved. It never changes
  anything in Collibra.
- Built with the Collibra connector, not in this plan's build order.

### Ledger changes (decision L: L1 approved, L2 still a proposal)

Both are additions. `REQUIRED_FIELDS`, the hash chain and every existing line stay as they are, so the 46
existing entries remain valid and `verify` keeps passing.

**L1. `signer_role` on new entries (approved 2026-11-26, built in step 4 on 2026-11-27).** Each new sign
and revoke entry records the signer's role at the time, for example `"signer_role": "Business Owner"`,
with `"schema": 2`. Entries without a `schema` key are schema 1: the 55 entries written before roles,
which stay byte-for-byte unchanged and show as "role not recorded". From the first schema 2 entry on,
every entry must be schema 2 with a role; `verify` fails an entry that drops back to schema 1, a schema 2
entry with no role, an unknown schema number and a role outside the three. Roles are checked against
that fixed list, never against today's `signers.yml`. A role doesn't affect status.

**L3. Sections, `"schema": 3` (approved 2026-12-02, built in enterprise step 5b).** Every new entry also
records `"section"` (`metadata` for everything signed today; `service_governance` and `waivers` reserved, with
no approved format yet) and uses only fields from a closed list, so rule results and scans can't be written.
Schema 1 and 2 entries count as `metadata` and are never rewritten. Schema numbers never go down. Details:
`docs/plans/ledger_store.md`.

**Known limit of the chain.** Each entry's `prev` hashes the whole line before it, so a change to any
field of an entry (its role included) breaks the chain at the next entry. The newest entry has no entry
after it, so an edit to the last line is not caught by the chain; git history is the anchor for that
line, and since enterprise step 5 `sign.py check-append` checks it in the pipeline and CI. An external anchor,
such as a signed tag on each ledger commit, would close the gap fully. Not built.

**L2. `policy` entries for separation of duties (proposal, not approved; decide with the Collibra connector).** One new action, written only by `sign.py policy`:

```json
{"action": "policy", "item": "policy:separation_of_duties", "setting": {"enabled": false},
 "fingerprint": "sha256:<hash of the canonical setting>", "reason": "...", "signer": "<signer-id>",
 "signer_role": "Business Owner", "signer_admin": true, "git_name": "...", "git_email": "...",
 "signed_on": "...", "signed_at": "...", "rubric_version": 1, "rubric_hash": "...", "prev": "..."}
```

- A per-model override uses `"item": "policy:separation_of_duties/model:<name>"`. Removing an override is
  an entry with `"setting": {"enabled": null}`.
- The latest entry for each policy item wins, the same way items work today.
- Policy items aren't governed items: they never show in item status, the Inbox or rubric results.
- `verify` checks that each policy entry was signed by someone with `signer_admin: true`.

### The AI never signs (decision M)

- `signers.yml` lists people only: each entry needs a name, a git email and an allowed role. No service
  account, bot or agent identity.
- Signing, revoking and policy changes need a person's git identity on this machine plus a deliberate
  confirm. No MCP tool, gateway call or drafting code can reach `signing`, `snapshots`, `policy` or
  `run_build` (safety checks in section 7).
- The AI drafts; the Collibra approver is a person too.

## 4. Signed-definition snapshots (decision B)

- **File:** `governance/signed/<hex>.json`, where `<hex>` is the fingerprint without the `sha256:`
  prefix (colons aren't allowed in Windows file names).
- **Content:** exactly the canonical JSON that the fingerprint hashes, with no trailing newline. So the
  SHA-256 of the file's bytes equals its name. Canonical JSON has no line breaks, so git's line-ending
  conversion can't alter it. Identical definitions share one file.
- **Order:** `commit()` writes all snapshots first and appends to the ledger second, so a ledger entry
  never points at a missing snapshot. Revoke entries need no snapshot.
- **`verify` adds three checks:**
  - each snapshot's hash matches its name (a failure, and fails `--strict`)
  - each non-imported sign entry has its snapshot (a failure)
  - snapshots no entry refers to (reported, not a failure)
- **Fallback for the 46 imported entries:** the app shows `git show` of each source file from the last
  commit before the entry's `signed_at`, and a `git diff` from that commit to now. This is approximate:
  the import was made from files that were not all committed yet. Any item signed again gets a real
  snapshot.
- **One-time backfill (decision H):** `sign.py backfill-snapshots`. For each imported sign entry with
  no snapshot, it computes the item's current definition. It writes a snapshot only if the SHA-256 of the
  file it is about to write equals the entry's existing fingerprint. Then it reads the file back and
  checks the hash again. Entries whose item has changed since import are listed and skipped; those keep
  the git fallback.
  - The backfill writes no ledger entry and signs nothing. It only stores definitions the ledger already
    vouches for by hash.
  - It lists what it will write and asks for confirmation, like the old import did.
  - Run it **before** decisions C and G, while all 46 fingerprints still match. That way every one of
    the 46 gets an exact snapshot, including the 9 items that will change.
  - After the backfill, the git fallback is needed only for an imported entry whose item changed before
    the backfill ran. Today there are none.

## 5. Removing the in-file signature fields (decision C)

### Exact items that will need re-signing

Measured on a scratch copy of the project at the current ledger state (46 signed), applying each change
in order:

| Change | Items whose fingerprint changes |
|---|---|
| Remove `certified`, `certified_by`, `certified_on` from the three marts YAML files | none |
| Remove `reviewed_by`, `reviewed_on` from `filing_reviews.csv`, from `filing_reviews.yml` and from `column_types` in `dbt_project.yml` | none |
| Delete `tests/assert_filing_reviews_signed.sql` | 7: `review:1707511`, `review:1763978`, `review:1766323`, `review:1766664`, `review:1767013`, `review:1778759`, `review:1798067` |
| Update the comment in `fct_independent_expenditures.sql` that says exclusions "must be signed (reviewed_by, reviewed_on)" | 1 more: `model:fct_independent_expenditures` |

**Decided (F):** update the comment, so these 8 items need re-signing. With decision G (section 5a),
`model:dim_committees` changes too, so **9 items in total** need re-signing:
- `review:1707511`, `review:1763978`, `review:1766323`, `review:1766664`, `review:1767013`,
  `review:1778759`, `review:1798067`
- `model:fct_independent_expenditures`
- `model:dim_committees`

Make decisions C and G in the same step, so the owner re-signs once. Before changing anything, re-measure the
list on a scratch copy and show it.

### Other changes in the same step
- `rubric.yml`: remove the two `when_certified` sections and keep `version: 1`. Reword the version
  comment to "raise this when a rule gets stricter". The rubric hash changes, but status uses only the
  version, so no item becomes "signed under an older rubric".
- `sign.py import-yaml` and `Item.yaml_signature`: removed, since there is nothing left to import.
- Drafting (`stamp_governance`, `apply_draft`): stop adding `certified` fields to drafts. `apply_draft`
  refuses a draft that carries them.
- `check_governance.py` / `governance.py`: drop the YAML-versus-ledger notes.
- The filing reviews description in `filing_reviews.yml` and the `CLAUDE.md` ground rule about
  `certified: true` blocks: reworded to point at the ledger.

## 5a. Seeds a model depends on (decision G)

Today an unsigned review row still removes rows from the fact table, and `assert_filing_reviews_signed`
was the only warning. Other seeds aren't covered at all: lineage stops at seeds, so a new row in
`committee_interest_groups.csv` changes `dim_committees` without voiding its signature.

Current dependencies, measured through each model's full upstream `ref()` chain:

| Model | Seeds it depends on | Covered by |
|---|---|---|
| `dim_candidates` | none | |
| `dim_committees` | `committee_interest_groups` (header only, no rows yet) | contents in the model's fingerprint |
| `fct_independent_expenditures` | `filing_reviews` (7 rows) | row-by-row signatures |

**Row-signed seeds.** `filing_reviews` is the only one, named in one place in the core. Each row is its
own item, as today.
- `governance.evaluate`: a model counts as signed only when the model, all its dimensions and entities,
  **and every row of every row-signed seed upstream of it** are signed.
- An unsigned or edited review makes the model unsigned. That makes every metric on it unusable by the
  AI, and the report names each such review, e.g. "review:1778759 (edited since signing)".
- `plan_sign` for the model reports unsigned reviews but doesn't sign them along with the model. A review
  is a decision about a filing, so it's signed on its own.

**Content-signed seeds** (every other seed). A model's definition gets a `seeds` section: for each such
seed upstream of it, the seed's columns, its rows, and its seed config. The config is its
`column_types` in `dbt_project.yml` and any config in its YAML file.
- Rows are taken as parsed and sorted, so quoting, line endings and row order don't count. Adding,
  removing or changing a row does count.
- The seed's files join the model's source files, so the sign-off freshness check covers them.
- `upstream_seeds` follows the same `ref()` chain as the SQL lineage, so a seed reached through an
  upstream model counts too.

## 6. Layout and running the app

- `scripts/review_app/app.py` is the entry point, with page setup and navigation. Each screen has its own
  file: `inbox.py`, `review.py`, `status.py`. They only lay out components and call the core. Keeping
  them under `scripts/` means the safety scan covers them.
- `.streamlit/config.toml`: `server.address = "127.0.0.1"`, `server.headless = true`,
  `browser.gatherUsageStats = false`.
- Run it with `streamlit run scripts/review_app/app.py`, plus a `.claude/launch.json` entry for the
  browser pane.
- `Project()` reads an optional `COUNTERSIGN_ROOT` environment variable, so tests can point the app at a
  temporary copy of the project.

## 7. Tests

1. **Core unit tests** (`unittest`, in temporary copies of the project):
   - `build_inbox` finds each kind of entry
   - `reject_draft` moves the file and logs the reason
   - after `apply_draft` the item is unsigned, and signing is refused until the build is fresh
   - `diff` against the signed snapshot shows the change
   - snapshot checks: hash matches name; a tampered snapshot is reported; a missing snapshot is reported;
     converting a snapshot to CRLF can't happen because it has no line breaks
   - `signer_for` maps the owner's identity and returns nothing for an unknown one
   - **roles:** signing and revoking are refused for a signer with no role, an unknown role, a role not
     in `allowed_roles`, or when `allowed_roles` is missing; allowed when the role is listed. The owner
     rule still applies. Changing a role changes no fingerprint and no ledger status.
   - L1: new entries carry `signer_role`; the 46 existing entries still verify
   - (with the Collibra connector) separation of duties: off with no policy entries; a non-admin can't
     change it; a per-model override beats the default; removing it restores the default
   - `sign_reviewed` refuses when a fingerprint changed after display
   - after decisions C and G: exactly the 9 listed items show as edited, and the rubric version stays 1
   - **row-signed seed:** an unsigned review, and separately an edited review, make
     `fct_independent_expenditures` unsigned and every metric on it unusable. The report names the review.
     `dim_candidates` and `dim_committees` are unaffected.
   - **content-signed seed:** adding a row to `committee_interest_groups.csv` changes only
     `model:dim_committees`, and a signed `dim_committees` becomes "edited since signing". Changing its
     `column_types` in `dbt_project.yml` also counts. Reordering rows or converting the file to CRLF
     changes nothing.
   - a seed reached through an upstream model is covered, tested with a scratch model that refs a seed
   - **backfill:** writes a snapshot only for an unchanged item, and each file hashes to its name. It
     skips and lists an item edited since import. It writes no ledger entry. Running it twice writes
     nothing new.
2. **Screen tests** with Streamlit's built-in test tool (`streamlit.testing.v1.AppTest`, no browser):
   - each screen renders without errors
   - the Inbox lists the planted entries
   - ticking the box and clicking Sign writes ledger entries and snapshots, and with a wrong identity the
     button is disabled
   - Approve and Reject work
   - Status shows the usable metrics
   These tests skip if Streamlit isn't installed.
3. **Safety checks:**
   - the app imports nothing from `ai_gateway` or the drafting code that calls AI
   - `.streamlit/config.toml` binds to 127.0.0.1 with usage stats off
   - the MCP server can't reach apply, sign, snapshot, policy or build code
   - `signers.yml` lists only people with an allowed role, and nothing under `scripts/` that imports
     `ai_gateway` imports `signing` or `policy`
4. **Manual:** run the app in the browser pane and walk one draft through approve, build and sign, plus
   one revoke, with screenshots.

All automated tests run in `run_pipeline.ps1`.

## 8. Build order

1. Move the drafting checks into `countersign_core/drafts.py`, with no change in behaviour.
2. Snapshots: write them on commit, read them back, add the checks to `verify`, and add
   `backfill-snapshots`. The owner runs the backfill themself while all 46 fingerprints still match.
3. Decisions C and G together: re-measure the 9-item list on a scratch copy and show it, make the
   changes, and have the owner re-sign the 9 items (in the app later, or with `sign.py` now).
4. Signer roles (decision I): `signers.yml`, the role check in `plan_sign` and `revoke`, and their unit
   tests, plus `signer_role` on new entries (L1, approved). Done 2026-11-27: The owner is Business Owner; allowed
   roles are the three; the admin flag waits for L2.
5. Inbox and Review core functions, plus the `signing.py` additions, with their unit tests. Done 2026-11-27.
   Left for later: hashes of cited evidence excerpts in the draft log (so Review can flag an edited excerpt),
   and `run_build`, which comes with its button in step 7.
6. Confirm the Streamlit release and pin it (decision A). Done 2026-11-27: `streamlit==1.67.0`, the current
   stable release (Python 3.11 and up); the install added 11 packages and changed none. `.streamlit/config.toml`
   sets 127.0.0.1, headless, usage statistics off and CORS and XSRF protection on. Two safety checks enforce
   these settings and that only `scripts/review_app/` imports Streamlit. `run_app.ps1` (step 7) passes the same
   settings as flags.
7. Status screen (read-only), then Inbox, then Review with signing. Roles show on Review and Status.
   Part 1 done 2026-11-27: `run_app.ps1`, `scripts/review_app/app.py` and the Status screen, over the read-only
   `countersign_core/status.py`. Refresh is its only control; the "Run safety checks" button was left off
   because it would rewrite the safety report. The Inbox, then Review with signing, each start only when
   The owner asks, with a plan for their approval.
8. Screen tests, safety checks, the manual walk-through, and the `CLAUDE.md` Key files table.

Later, with the Collibra connector (not in this build order): separation of duties (decision K) and its
policy entries (L2, which still needs the owner's OK).

Steps 2 and 3 change what the owner has signed: stop and show the owner what will change before each one. Step 4
changes who may sign and, with L1, the ledger entry format: stop and show the owner first.

Each step ends with `run_pipeline.ps1 -SkipLoad` passing.
