# Plan: record the first live Power BI Service scan (Connectors, end of C1b)

Status: **approved 2026-12-07 as written, built** (answers at the end). The R-037 follow-up became step C1c. Phase outline:
`docs/plans/connectors.md`. Parent plans: `docs/plans/service_scan.md` (C1) and `docs/plans/service_scan_client.md` (C1b).

## In one paragraph

The owner ran the real client (`adapters.service_scanner: powerbi_admin_api`) against a 30-day trial tenant by hand.
The second attempt, on 2026-12-08, was complete. This step records that in the docs, adds the owner's setup lessons
to the tenant checklist, and writes down one gap it found: a person's username can sit inside a data source path or a
table's query, where the R-037 classification doesn't look. **Docs only: no code, test, setting, safety check or
policy change.** Everything about the scan comes from the owner's summary (counts and the run ID); I don't open
`scans/service/` or `.env`, and nothing here names the tenant, its domain, its IDs or any person.

## 1. Where the milestone is recorded

### `docs/plans/connectors.md`

C1 row, "What it adds" column, before:

> Read a tenant's metadata through the admin scanner APIs and save the scan with a record of which parts it has. Built against a made-up fixture tenant; the real API client is built and tested with the network blocked

After:

> Read a tenant's metadata through the admin scanner APIs and save the scan with a record of which parts it has. Built against a made-up fixture tenant; the real API client is built, tested with the network blocked, and ran complete against the trial tenant on 2026-12-08 (below)

C2 row, "What it adds" column, before:

> Run C1 against the trial tenant once; then hourly scans of changed workspaces (`modifiedSince`) merged into the latest full scan

After:

> The first live run is done (2026-12-08, below). Still to do: check the fixture against what the real tenant returned, then hourly scans of changed workspaces (`modifiedSince`) merged into the latest full scan

New section after the table (before the "Source connectors" line):

> ## First live scan (2026-12-08)
>
> The owner ran `scan_service.py --live` by hand against the trial tenant (two Pro workspaces with public demo
> content only): run `20261208T012506Z-powerbi_admin_api-bca840`, 2026-12-08 01:25 UTC. One batch, complete in
> 32 seconds. Found: 2 workspaces, 2 semantic models (6 tables, 69 columns, 32 measures, 0 roles), 1 report,
> 0 dashboards, 0 dataflows, 2 data sources, 1 person (classified restricted). Missing parts: none. Partial parts:
> none. Calls: sign-in 1, modified 1, getInfo 1, scanStatus 1, scanResult 1. Nothing was sent to AI. An earlier
> attempt stopped cleanly at sign-in (`AADSTS7000215`, the secret's ID copied instead of its value): no Power BI
> call, nothing saved, no secret printed. The committed demo stays on `fixture`; the real adapter is set only on
> the owner's machine. Lessons are in `docs/setup/powerbi-trial-tenant.md`.

New section after that one:

> ## Follow-up: identities inside paths and expressions (R-037)
>
> R-037 classifies the people the scan names as people (owners, users, role members) as restricted. The first live
> scan showed that a person can also hide inside other text. A CSV uploaded in the browser is stored in the
> uploader's OneDrive, whose address is built from their username, so the username turns up in the data source's
> connection URL (`datasourceInstances[].connectionDetails.url`) and in the table's M expression
> (`tables[].source[].expression`). For example, a file uploaded by a made-up user at `contoso.example` comes back
> as `https://contoso.example/personal/jordan_contoso_example/Documents/fec_ie_2024.csv` in both places, and
> neither field is classified today. Nothing leaks now, because saved scans stay in the git-ignored
> `scans/service/` and nothing from a scan reaches AI, but a later step that shows connection strings (C4) or
> drafts from expressions (C6) would carry the name along. The owner decided (2026-12-07) that this is the next
> step, C1c, built while the trial tenant is still up so it can be tested against the real uploaded CSV. It gets
> its own plan first.

A C1c row ("Identities inside paths and expressions", R-037, not planned yet) goes in the table above C2.

### `docs/plans/service_scan.md` (line 3 only)

Before:

> Status: **approved 2026-12-03, split into C1a and C1b** (answers at the end). **C1a built**; C1b waits for the owner. Phase outline:

After:

> Status: **approved 2026-12-03, split into C1a and C1b** (answers at the end). **C1a and C1b built**; the first live scan ran complete on 2026-12-08 (`docs/plans/connectors.md`). Phase outline:

(This line was already stale: C1b was built on 2026-12-04.)

### `docs/plans/service_scan_client.md` (line 4)

Before:

> **Built.** The client stays off (the demo uses `fixture`) until the owner starts the trial tenant.

After:

> **Built**, and proven against the trial tenant on 2026-12-08 (run `20261208T012506Z-powerbi_admin_api-bca840`, complete; `docs/plans/connectors.md`). The committed demo stays on `fixture`.

### `CLAUDE.md` ("Current work", last two lines of the paragraph)

Before:

> checklist, quieter reports). It stays off: the demo uses `fixture`. Next: the owner starts the 30-day trial tenant
> and runs the first live scan by hand, then C2. No rules run on the scan yet (C3).

After:

> checklist, quieter reports). The first live scan of the trial tenant ran complete by hand on 2026-12-08 (run
> `20261208T012506Z-powerbi_admin_api-bca840`, `docs/plans/connectors.md`); the committed demo stays on `fixture`.
> Next: C1c, identities inside paths and expressions (R-037), while the trial tenant is still up (not planned yet),
> then C2. No rules run on the scan yet (C3).

### Not changed, and why

- **The Status screen** (`countersign_core/status.py`) never said the client was unproven. Its headline is worked
  out at run time and already says "real tenant (read only)" when the latest scan comes from the real adapter.
- **`governance/ai_exposure_report.md`** says "Real tenant client: built; not in use". That line is generated by
  `scripts/ai_exposure_report.py` from the committed adapter, which stays `fixture`, so it stays true. Changing the
  wording would be a code change (see Q3).
- **`fixtures/powerbi_service/contoso/README.md`** says "The first live scan (Connectors step C2) checks it against
  reality." That comparison hasn't been made (it needs the scan file), so the line stays, and C2's row keeps it.
- **`docs/ci.md`** and **`run_pipeline.ps1`**: nothing about them changes (section 6).

## 2. Lessons in `docs/setup/powerbi-trial-tenant.md`

Section 1, "Before you start", two new bullets at the end:

> - Pro workspaces (shared capacity) are enough: no Fabric capacity is needed for the scan or the test content.
> - Give the admin user a generic username and display name from the start. Renaming it later doesn't change
>   OneDrive paths already built from the old name, or "configured by" on existing models.

Section 3, before:

> Copy the secret **value** (not its ID) once, straight into `.env` (step 6). Never paste it anywhere else.

After:

> Copy the **Value** column, not **Secret ID**, once, straight into `.env` (step 6). The value is shown only right
> after you create the secret. Never paste it anywhere else.

Section 7, before:

> Settings can take a while to apply. Microsoft doesn't give a time.

After:

> Settings can take a while to apply. Microsoft doesn't give a time; on the first trial tenant they worked after
> about 20 minutes (one data point, not a promise).

Section 8, three new bullets after the existing paragraph:

> - Put test content in the shared workspace, never My workspace: the scan skips personal workspaces. Microsoft's
>   built-in samples from the Learn center can leave the semantic model in My workspace, so download the sample
>   `.pbix` and upload it instead: the shared workspace → Import → Report, Paginated Report or Workbook.
> - An uploaded sample's refresh fails (it can't reach the original source). That's expected: uploading counts as
>   publishing, so the scan still returns its tables.
> - To make a model from a CSV: the shared workspace → New item → Semantic model → CSV → Upload file. The file is
>   stored in the uploader's OneDrive, so the uploader's username appears in the data source path and the table's
>   query (see the R-037 follow-up in `docs/plans/connectors.md`).

Section 9, "What you might see", first bullet, before:

> - **"sign-in failed"** with an `AADSTS` code: the tenant ID, client ID or secret in `.env` is wrong, or the secret
>   expired (steps 2, 3 and 6).

After:

> - **"sign-in failed"** with an `AADSTS` code: the tenant ID, client ID or secret in `.env` is wrong, or the secret
>   expired (steps 2, 3 and 6). **`AADSTS7000215`** (invalid client secret) almost always means the secret's ID was
>   copied instead of its value (step 3). Nothing was called or saved; fix `.env` and run again.

## 3. Requirement statuses

I agree with all four. I won't edit the requirements docs.

| Req | Your view | Mine |
|---|---|---|
| R-073 read-only Service scan | partly built → **built** (proven 2026-12-08) | Agree. Built (C1a, C1b) and a complete real scan with only read calls |
| N-005 secrets | stays **partly built** | Agree. `.env` on one machine; Key Vault and a federated credential or certificate are the enterprise version |
| N-013 scale | stays **partly built** | Agree. One batch of 2 workspaces says nothing about 2,000 in an hour; changed-only scans are C2 |
| R-037 identities | stays **partly built**, new note | Agree. Suggested note: "Named people are classified; identities inside paths and expressions (connection URLs, M expressions) are not yet. Follow-up in `docs/plans/connectors.md`." |

One thing to know: my local copy of `Requirements/01` still lists all four as "not started", so it's older than
your live doc. Your live doc wins; I'm only noting it.

## 4. The R-037 follow-up

The paragraph is in section 1 above, under `connectors.md`. It describes the problem only, with a made-up
`contoso.example` example (no email address, so the repo address check isn't involved). No design.

## 5. Keeping your local changes out of the commit

**`governance/organization.yml`** stays out completely. Your local diff is more than the adapter switch: an editor
also re-wrapped three comment lines (`ai_providers`, `service_scanner`, `allowed_roles`). All of it stays local.

**`docs/plans/service_scan.md`** has your uncommitted note at the end (lines 542 to 547). My change is line 3 only,
far from it, so the two are separate hunks. I'll stage only my hunk:

```powershell
git diff -U0 docs/plans/service_scan.md
```

saved to a patch file in my scratch folder (outside the repo), then keep only the hunk that starts at line 3 and run
`git apply --cached --unidiff-zero <that file>`. Your note stays in the working tree, untouched and unstaged. I'll
show you `git diff --cached docs/plans/service_scan.md` (my line only) and `git diff docs/plans/service_scan.md`
(your note only) before committing.

**Everything else is staged by name**, never `git add -A` or `git add .`:

```powershell
git add CLAUDE.md docs/plans/connectors.md docs/plans/service_scan_client.md docs/plans/first_live_scan.md docs/setup/powerbi-trial-tenant.md
```

Then I show you, before committing:

```powershell
git status
```

```powershell
git diff --cached --stat
```

Expected: six files staged (the five above plus `docs/plans/service_scan.md`); `governance/organization.yml` and
`docs/plans/service_scan.md` still listed as modified and not staged. If any generated report shows up as
modified after the pipeline, I stop and tell you instead of committing.

## 6. The pipeline

- `run_pipeline.ps1` calls `scan_service.py --if-configured` (line 50). With `powerbi_admin_api` that prints "real
  tenant scans run only by hand ... The pipeline never reaches a tenant" and returns without scanning or saving.
  Nothing in this step changes that.
- CI uses the committed `organization.yml`, which stays on `fixture`, refuses the real client in CI before `.env`,
  and names no `POWERBI_` variable. Unaffected.

**Which setting to run the pipeline with. Recommendation: `fixture`, temporarily.** With your local
`powerbi_admin_api`, the pipeline's last step rewrites the committed `governance/ai_exposure_report.md` from the
real tenant: adapter `powerbi_admin_api`, "this adapter uses it", and the latest saved scan's content fingerprint,
2 workspaces and 1 person. That would put something derived from the real scan file into a committed file, and the
report would differ from what CI produces. With `fixture`, the pipeline saves one more fixture scan, the report
stays as committed (fingerprint `3f4f3f7102a8`, 3 workspaces, 5 people), and git stays clean apart from my docs.

How, without touching your uncommitted file myself: you change the one word `powerbi_admin_api` back to `fixture`
before I run the pipeline, and back again after I commit. (Or say so, and I change exactly that one word each way
with an edit, leaving the re-wrapped comments alone.) Side effect: on your machine the newest saved scan becomes
that fixture run, so the Status screen shows it as latest until your next `--live` run. Your real scan stays in
`scans/service/` (30 runs are kept).

## 7. Commands and expected numbers

With `organization.yml` on `fixture` (section 6):

```powershell
$env:PYTHONUTF8 = "1"; $env:COUNTERSIGN_OFFLINE = "1"; powershell -ExecutionPolicy Bypass -File .\run_pipeline.ps1 -SkipLoad
```

Offline mode makes certain that nothing reaches a model or Microsoft, whatever the setting.

Expected afterwards, the same as C1b because only docs change:

| What | Expected |
|---|---|
| Unit tests | 435, all passing |
| AI safety checks | 74/74 |
| Rubric | 8/8 |
| Policy fingerprint | `86981843dfb0b0b4`, unchanged |
| `git status` | only my six files, plus your two local changes; no generated report modified |

Then stage as in section 5, show you `git status`, and commit with:

```
Record the first live Power BI Service scan and the tenant setup lessons (Connectors C1b)

The real client ran complete against the trial tenant on 2026-12-08. The plans, CLAUDE.md and the setup
checklist now say so, the checklist gets the owner's lessons from the setup, and connectors.md records a
gap found by the scan: usernames inside data source paths and M expressions aren't classified (R-037).
```

No attribution lines. No push until you ask.

## 8. Questions for me

1. **Plan file.** You asked me to save this plan in `docs/plans/`, so I created `docs/plans/first_live_scan.md`;
   it's the only file changed so far. Commit it with the docs? **Recommendation:** yes, like the other plans.
2. **Your note in `docs/plans/service_scan.md`.** It describes the quieter reports, which C1b built. Keep it out?
   **Recommendation:** keep it out as you said; if you want it in, it should move to `service_scan_client.md`,
   which is where C1b is described.
3. **Exposure report wording.** "Real tenant client: built; not in use" is true for the committed demo. Saying
   "proven 2026-12-08" there would be a code change in `ai_exposure_report.py`. **Recommendation:** leave it; the
   plans record the milestone.
4. **Where the R-037 follow-up goes in the order.** **Recommendation:** its own step before C4 (connection rules
   would display the URLs) and well before C6 (drafting from expressions). It could also go first, as C1c, while
   the trial tenant still has the uploaded CSV to test against; the trial clock (30 days) argues for that.
5. **Retention of the real scan.** It holds a username in unclassified fields, on your machine only, git-ignored.
   **Recommendation:** keep it for C2 (checking the fixture against reality) and delete it with the trial (setup
   doc step 10 already says to).

## Answers (owner, 2026-12-07)

| # | Question | Answer |
|---|---|---|
| 1 | Commit this plan file | Yes |
| 2 | Owner's note in `service_scan.md` | Stays out of the commit |
| 3 | Exposure report wording | Leave it |
| 4 | Where the R-037 fix goes | Next, as C1c, while the trial tenant is still up; noted in `connectors.md`, not planned yet |
| 5 | The real scan | Kept until the trial ends |

The owner switches `organization.yml` to `fixture` for the pipeline run and back afterwards.
