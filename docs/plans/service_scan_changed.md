# Plan: check the fixture against the real tenant, then scan only changed workspaces (Connectors step C2)

Status: **approved 2026-12-07 with changes** (answers at the end): the `prune()` fix moves into commit 1, and
commit 3 waits for the owner's `--compare-fixture` output. Commit 1 (Part A), commit 2 (the setting, `modifiedSince`,
Microsoft's time, `tenant_key`, `scan_format` 2) and commit 3 (changed-only runs, the merge, stale workspaces, the
lock; `countersign_core/scan_changed.py`) built. Added before committing, at the owner's request: a top-level part
Countersign doesn't know is kept but restricted for every audience and never printed, with a safety check. The owner's tests in section 16 passed on 2026-12-09 (below), and commit 4, the fixture correction, is built
(`docs/plans/service_scan_fixture.md`). C2 is done.
Phase outline: `docs/plans/connectors.md`.
Parent plans: `docs/plans/service_scan.md` (C1), `docs/plans/service_scan_client.md` (C1b),
`docs/plans/first_live_scan.md`, `docs/plans/service_scan_identities.md` (C1c).

Requirements: N-013 (a full scan of up to 2,000 workspaces within an hour, then hourly scans of changed workspaces
only), R-073 (read-only Service scan), R-072 (a rule that can't run shows "not checked"), R-037 (people's identities,
including inside text, stay restricted). Principle 4 (AI sees metadata only).

## In one paragraph

Part A adds one command the owner runs by hand, `scan_service.py --compare-fixture`, which reads the newest real
scan and the fixture and prints only field paths, types and counts, using only words from a list kept in the repo,
so nothing from the tenant can be printed. From now on every live run also records the *shape* of Microsoft's
answers (status codes, header names, body field paths and types, never a value), so the recorded responses can be
checked too. The owner pastes the output back later and the fixture is corrected with made-up values in the real
shape. Part B adds a changed-only run, `scan_service.py --changed --live`: it asks Microsoft which workspaces
changed since the last saved scan, scans only those, swaps each one whole into a copy of that scan, drops
workspaces that no longer exist, and saves a new complete snapshot that says what kind of run built it and which
workspaces are stale. A new setting, `service_scan.full_scan_every_hours: 24`, turns a changed-only run into a full
one when a full scan is due, because some changes (access, for one) may not mark a workspace as modified. No
scheduling yet. The policy fingerprint does not move.

## 0. Where things stand (checked before planning)

- `git status --short` shows one change only: ` M docs/plans/service_scan.md` (your note at the end, lines 542 to
  547). **`governance/organization.yml` is not modified**: it is on `fixture`, as committed. I won't touch it.
- HEAD is `a453c58`. I have not opened anything in `scans/service/` or `.env`, and I won't.
- Microsoft's pages, read 2026-12-07:
  - [GetModifiedWorkspaces](https://learn.microsoft.com/en-us/rest/api/power-bi/admin/workspace-info-get-modified-workspaces):
    `modifiedSince` is an ISO 8601 UTC date-time and "must be in the range of 30 minutes (to allow workspace changes
    to take effect) to 30 days prior to the current time". Without it, every workspace ID comes back. The answer is a
    list of `{"id"}` only. 30 requests per hour. Microsoft's sample sends `modifiedSince=2020-10-02T05:51:30.0000000Z`.
  - [Run metadata scanning](https://learn.microsoft.com/en-us/fabric/governance/metadata-scanning-run): step 1 is a
    full scan (the modified call without `modifiedSince`); step 2, the incremental scan, sets `modifiedSince` "to the
    start time of the last scan". It does not define "modified" and does not say how often to scan.
  - [PostWorkspaceInfo](https://learn.microsoft.com/en-us/rest/api/power-bi/admin/workspace-info-post-workspace-info):
    1 to 100 workspaces per call, 500 per hour, 16 at once.
    [GetScanResult](https://learn.microsoft.com/en-us/rest/api/power-bi/admin/workspace-info-get-scan-result):
    500 per hour; "The scan result will remain available for 24 hours."
  - The community thread you linked refused my fetch (403), so I couldn't read it. What it says about access changes
    and deleted workspaces is your reading, not mine; the plan treats it as likely and tests it on the trial tenant
    (section 16, test 3).

## 1. Expected numbers

Today: 485 tests, 76/76 safety checks, 8/8 rubric, policy fingerprint `86981843dfb0b0b4`.

| What | After commit 1 (Part A) | After commits 2 and 3 (Part B) |
|---|---|---|
| Unit tests | about 505 (+20) | about 555 (+50 more) |
| AI safety checks | 79/79 (+3: the `prune()` check moved here, Q7) | 87/87 (+8 more) |
| Rubric | 8/8 | 8/8 |
| Settings | unchanged | +1 (`service_scan.full_scan_every_hours`) |
| Policy fingerprint | `86981843dfb0b0b4` | `86981843dfb0b0b4`, unchanged: it covers `ai_policy.yml` and the `sensitivity` block only; the new setting is in `service_scan` |
| Fixture counts (default options) | unchanged: 3 workspaces, 5 semantic models (8 tables, 27 columns, 8 measures, 4 roles), 5 reports, 1 dashboard, 1 dataflow, 4 data sources, 6 people | unchanged |

Test counts are estimates; I'll report the real ones.

**One generated line moves in commit 2: the scan's content fingerprint** in `governance/ai_exposure_report.md`
(`7f66ec73a276` today). It is a fingerprint of what the scan found, not the policy fingerprint, and it includes
`scan_format`, which goes from 1 to 2 (section 11). It moves once, then stays put between runs as before.

Part B doesn't change `scan_result.json`: the fixture fakes "changed since" in a separate file (section 14), so the
counts and the tenant stay the same. The fixture correction after your paste (section 4) may change counts; if it
does, that commit's plan lists each count before and after.

---

# Part A: check the fixture against reality

## 2. The structure check

```powershell
.\.venv\Scripts\python.exe scripts\scan_service.py --compare-fixture
```

With no run ID it reads the newest real-tenant scan (like `--identities`); `--compare-fixture RUN_ID` names one. It
reads the scan's `result` and the fixture's `scan_result.json` and prints one line per field path. Made-up output:

```text
Structure check: run 20261208T012506Z-powerbi_admin_api-bca840 (real tenant) against fixtures/powerbi_service/contoso/scan_result.json
Field paths and types only. No value, name or ID is printed.

path                                                   where          type          real   fixture
workspaces/datasets/tables/columns/summarizeBy         both           text            69        27
workspaces/datasets/upstreamDatasets                   real only      list             2         -
workspaces/datasets/upstreamDatasets/(item)            real only      object           1         -
workspaces/reports/sensitivityLabel                    fixture only   object           -         3
workspaces/datasets/isEffectiveIdentityRequired        both           true/false       2         5
workspaces/datasets/(unlisted key)                     real only      text             2         -   (2 distinct keys)
workspaces/datasets/tables/columns/dataType            both           text, null      69        27   type differs

Paths: 141 in both, 12 real only, 9 fixture only, 1 unlisted. Types differ on 3 paths.
No value was printed.
```

How it works, and why nothing from the tenant can get out:

- **Paths are made from keys only.** List positions are never part of a path: every item of a list collapses into the
  list's path, and a list's items are counted together (`.../columns/summarizeBy` counts every column). When a list
  holds plain values rather than objects, its items show as `(item)`.
- **Every word printed comes from the repo, never from the scan.** A key is printed only if it is in a closed
  vocabulary: `fixtures/powerbi_service/field_names.json`, a list of Microsoft's field names taken from the
  GetScanResult page's definitions plus every key in the fixture. Any other key, whatever it looks like, prints as
  `(unlisted key)`, and all unlisted keys under the same parent collapse into one line with a count of how many
  distinct keys there were. So a dictionary keyed by IDs or by people's names becomes one line,
  `.../(unlisted key)  (37 distinct keys)`: no key, no ID, no name. This is stricter than `shown_path()`, which
  lets any plain word through; a plain word can be a first name.
- **Types are one of seven words**: text, number, true/false, list, object, null, and "type differs" when a path has
  more than one. No lengths, no "empty or not", no samples.
- **Counts** are how many times the path occurs. A count is not a value, but it does tell you how many of something
  there are, which you already see in the scan summary.
- **The run header** prints the run ID and adapter (already printed by `--list`) and the fixture's repo path.
- If you find an unlisted key in your own file and want it checked, tell me its name in words; I add it to the
  vocabulary (it is Microsoft's field name, not tenant data) and the next run prints it.

I believe this is airtight: no string from the scan reaches the output, only repo words, seven type words and
integers. The safety check in section 17 plants distinctive made-up values everywhere (values, dictionary keys, keys
that look like plain words, list items) and proves none appears.

## 3. The recorded responses

**What the Dec 8 scan already lets us compare** (from its own record, not tenant values): which calls were made and
how many (`sign-in 1, modified 1, getInfo 1, scanStatus 1, scanResult 1`), so the first status poll already said
`Succeeded`; that `modified` answered a list of objects with GUID `id`s, `getInfo` answered with a GUID scan ID and
`scanResult` with an object (the client checks all three and would have stopped otherwise); and no 401, 403, 429 or
5xx happened. `--compare-fixture` prints these as "seen on the real tenant" against `responses.json`.

**What needs a new live run:** status codes on success (does `getInfo` answer 202, as `responses.json` assumes?),
which header carries the request ID (`RequestId` or `x-ms-request-id`), and any extra body fields (for example
`createdDateTime` on `scanStatus`). The Dec 8 run didn't keep those.

So from commit 1, **every live run records the shape of each answer** in the saved scan, under `responses_seen`:

```json
"responses_seen": {
  "getInfo":    {"statuses": [202], "headers": ["Content-Type", "RequestId", "(unlisted header)"],
                 "body": {"id": "text", "createdDateTime": "text", "status": "text"}},
  "scanStatus": {"statuses": [200], "headers": ["Content-Type", "RequestId"],
                 "body": {"id": "text", "createdDateTime": "text", "status": "text"}},
  "modified":   {"statuses": [200], "headers": ["Content-Type", "RequestId"], "body": {"(item)/id": "text"}},
  "scanResult": {"statuses": [200], "headers": ["Content-Type", "RequestId"]},
  "token":      {"statuses": [200], "headers": ["Content-Type", "Date"]}
}
```

Header names and body keys go through the same closed vocabulary (a header-name list from the HTTP standard and
Microsoft's docs: `Content-Type`, `Date`, `Retry-After`, `RequestId`, `x-ms-request-id`, `request-id`, ...); never a
header value, never a body value. The token answer's body isn't recorded at all (it holds the token). `scanResult`'s
body is the result, which section 2 already covers. `responses_seen` is left out of the content fingerprint.
`--compare-fixture` then prints, per call, statuses and header names "both / real only / fixture only".

**Error shapes (401, 403, 429, 5xx, expired result) can only be compared if one happens.** I won't provoke any: we
can't make a 429 or 5xx on purpose without hammering the API, and sending a bad request would break the rule that
only allowed calls go out. If one happens during your tests, its shape is recorded; otherwise they stay as
Microsoft documents them, and the README says so.

## 4. What happens with the differences

Your plan is the one I'd pick, with one timing tweak:

1. **Commit 1 (now):** the check command and response-shape recording.
2. **You run `--compare-fixture` twice:** once right away on the Dec 8 scan (structure), and once after the Part B live
   tests (section 16), whose runs carry `responses_seen`. You paste both outputs into a later session.
3. **The fixture correction commit (after the paste):** I add real-only fields to existing fixture items with made-up
   values, drop or rename fixture-only fields that the real tenant never returns *and* Microsoft's docs don't list,
   fix types, and adjust `responses.json` statuses and header names. A fixture-only field that Microsoft documents
   (for example `sensitivityLabel`, which a two-workspace trial may simply not have) stays, with a note.
4. **Then one more `--compare-fixture`** before the trial ends, to confirm the gap is closed. That's why I'd like the
   paste back before about Jan 3.

Every existing rule-test case stays: an individual as an RLS member, the role with no members or filter, the
hard-coded address in an RLS filter, the ID column summed, the model whose schema couldn't be read, the contractor with
Member access, the personal and the deleted workspace, and the CSV-in-OneDrive case. A test already pins each of them;
the correction commit runs those tests unchanged.

## 5. The fixture README line

Before:

> The first live scan (Connectors step C2) checks it against reality.

After commit 1:

> Connectors step C2 checks it against the trial tenant's real scan with `scan_service.py --compare-fixture`, which
> prints field paths, types and counts only (`docs/plans/service_scan_changed.md`).

After the correction commit:

> Checked against the trial tenant's real scan on <date> (`scan_service.py --compare-fixture`: field paths, types and
> counts only) and corrected to its shape with made-up values. Fields the real tenant didn't return but Microsoft
> documents are kept and marked in `field_names.json`. Error answers (401, 403, 429, 5xx) are still Microsoft's
> documented shapes, not recordings.

---

# Part B: scan only the workspaces that changed

## 6. How a changed-only run works, with a made-up timeline

Monday, made-up tenant of 3 workspaces (A, B, C).

| Time (UTC) | What happens |
|---|---|
| 09:00 | **Full scan** (`--live`). Calls: sign-in 1, modified 1 (no `modifiedSince`), getInfo 1, scanStatus 2, scanResult 1. Saved as run F, `kind: full`, started 09:00:00 (Microsoft's clock, section 7) |
| 09:20 | Someone renames a report in workspace B |
| 10:00 | **Changed-only run** (`--changed --live`). Base: run F. `modifiedSince` = 09:00 − 30 minutes = 08:30 |
| 10:00 | Calls: sign-in 1; modified without `modifiedSince` 1 → A, B, C (today's list, for removals and new workspaces, section 8); modified with `modifiedSince=2026-12-14T08:30:00.0000000Z` 1 → B |
| 10:00 | getInfo 1 (B only), scanStatus 1 to 2, scanResult 1 |
| 10:01 | Copy F's result; replace B's whole entry with the new one; keep A and C as they were; rebuild data sources, counts and parts from the merged result; save run G, `kind: changed`, built from F, rescanned 1, dropped 0, stale 0, complete |

Calls used at 10:00: sign-in 1, modified 2, getInfo 1, scanStatus 1 to 2, scanResult 1. Over an hour of hourly runs
that is about 2 of the 27 `modified` calls our budget allows (Microsoft's 30, less 10%), 1 of 450 getInfo per 100
changed workspaces, and a handful of the rest. A changed-only run with nothing changed makes **3 calls** (sign-in,
two modified) and no getInfo at all. At N-013's scale (2,000 workspaces, a full scan of 20 batches), the full scan
uses 20 getInfo and 20 scanResult, well inside the hour.

## 7. Where `modifiedSince` comes from

**`modifiedSince` = the start time of the base snapshot − 30 minutes.** The base is the newest saved snapshot of the
same adapter and the same tenant (section 11, `tenant_key`) that has a result, full or changed.

Why 30 minutes: Microsoft says a change can take up to 30 minutes to take effect. A change made just before the base
scan started may not have been in the base's result, and may only now show as modified, with a time before the base
started. Going back 30 minutes catches it. Rescanning a few workspaces twice costs one more getInfo at most; missing
one costs a whole day until the next full scan. It's a constant in code, not a setting (question 1).

**Time comes from Microsoft, not my machine's clock.** The sign-in answer carries an HTTP `Date` header. A live run
records that as `server_started_at`, works out `modifiedSince` from the base's `server_started_at`, and checks the
30-minute-to-30-day window against Microsoft's "now". If my machine's clock differs from Microsoft's by more than 5
minutes, the summary says so in one line ("Your clock is 7 minutes ahead of Microsoft's; Microsoft's time was used").
A base saved without `server_started_at` (the Dec 8 scan) can't be a base anyway (no `tenant_key`, below). The
fixture uses the stubbed clock as both.

The edges:

| Situation | What happens |
|---|---|
| No usable base for this tenant (none saved, or only the Dec 8 scan, or only fixture runs) | The run becomes a full scan and says why: "No earlier scan of this tenant to build on, so this is a full scan." |
| The base started more than 30 days minus 1 hour ago | Full scan: "The last scan of this tenant is 31 days old; Microsoft only answers for the last 30 days." The hour keeps us off the boundary |
| A full scan is due (`full_scan_every_hours`, section 9) | Full scan, with that reason |
| The organization's options or filters differ from the base's (for example `artifact_users` turned off since), or a `--no-...` flag is given with `--changed` | Full scan for an options change; a `--no-...` flag with `--changed` is refused before any call ("a changed-only run uses the base's options") |
| The base started less than 30 minutes ago | **Nothing to do yet**, no call made: "The last scan started 12 minutes ago. Changes take up to 30 minutes to show; run again after 10:30 UTC." Exit 0. (With the overlap, Microsoft wouldn't refuse, but nothing new could show up yet, so we save the calls) |
| The base is incomplete (failed batches, or stale workspaces) | Still a base. Its missing and stale workspaces are added to this run's list and rescanned whatever `modified` says, so the next run picks them up (section 12) |
| My clock is wrong | Microsoft's `Date` is used (above). If the `Date` header is missing or unreadable, the run becomes a full scan with that reason: we never guess a `modifiedSince` from a clock we can't check |

## 8. Deleted and removed workspaces

Your guess is right and I'd keep it: **each changed-only run calls `modified` once without `modifiedSince`** (IDs
only, with the same personal and inactive filters) and treats that list as today's tenant:

- **Rescan** = (IDs from the `modifiedSince` call) + (IDs in today's list that the base doesn't have: new or restored
  workspaces, even if `modified` missed them) + (the base's stale and missing workspaces), all limited to today's list.
- **Drop** = workspaces in the base that aren't in today's list (deleted, turned personal, turned inactive). A
  modified ID that isn't in today's list is dropped, not scanned.
- **Keep** = everything else, unchanged.

Budget: 2 `modified` calls per hourly run, so 2 of 27 per hour. Retries: a 429 is retried up to 5 times, so the worst
hour is 2 runs × 2 calls × 5 tries = 20 < 27, and the budget waits rather than going over. The cross-run budget
already counts calls from saved scans in the last hour. A better way? Not that I know of: Microsoft offers no
"deleted since" call, and relying on deleted workspaces showing up as modified is undocumented. The full list is
also what catches a workspace that `modified` missed.

## 9. What "modified" misses: a full scan every N hours

```yaml
  full_scan_every_hours: 24                # a changed-only run (scan_service.py --changed) becomes a full scan when the
                                           # last full scan of this tenant started this many hours ago or more. Some
                                           # changes, such as access, may not mark a workspace as modified. 1 to 720
```

Same line and comment in the demo `organization.yml` and in `governance/templates/organization.yml`, after
`scans_in_flight`. The settings rule allows whole numbers from **1** (hourly full scans: always correct, most calls)
to **720** (30 days: Microsoft's own `modifiedSince` limit, past which a changed-only run can't work anyway).
**Default 24**: access data used by C3 and C4 is at most a day old, and a daily full scan of 2,000 workspaces is
20 getInfo and 20 scanResult calls. Test 3 in section 16 checks whether an access change marks a workspace as
modified on the trial tenant; if it does, 24 is still a sensible safety net.

"Due" is measured from the last *full* scan in the chain (`full_scan_run` and its `server_started_at`), not from
the base. **The policy fingerprint doesn't move**: the `service_scan` block isn't part of the policy.

## 10. The merge

A changed workspace's **whole entry is replaced** by the new one: its own fields, `datasets`, `reports`,
`dashboards`, `dataflows`, `datamarts`, `users`, everything. Never field by field. Workspaces are matched by `id`
only.

Top-level parts, a closed list:

| Part | Rule |
|---|---|
| `workspaces` | Replace changed, drop removed, keep the rest, in today's list order |
| `datasourceInstances` | Keyed by `datasourceId`. The new result's copy wins over the base's. Then keep only the instances some item in the merged result still uses (`datasourceUsages`). Lineage is always on in both, because options must match the base (section 7) |
| `misconfiguredDatasourceInstances` | The same, keyed by `datasourceId` |
| Any other top-level key | Not merged. The snapshot is saved incomplete ("the scan result has a part Countersign can't merge yet; the next run is a full scan") and the next run is a full scan. Part A tells us whether the real tenant returns one |

**A semantic model that moved** from workspace A to workspace B: if both show as modified, both are replaced and
all is well. If only B does, the merged result would hold the model twice (old copy in A, new in B). After merging,
any item ID (model, report, dashboard, dataflow) that appears in two workspaces sends the workspace holding the older
copy into one more batch in the same run. If that batch fails, the workspace is stale (section 12). At most one extra
round, so a run can't loop.

Before and after, made-up IDs:

```text
Base (run F, full, 09:00)                       After (run G, changed, 10:00)
workspaces:                                     workspaces:
  ws-a  datasets [ds-1]  reports [rp-1]           ws-a  datasets [ds-1]  reports [rp-1]     kept, as in F
  ws-b  datasets [ds-2]  reports [rp-2]           ws-b  datasets [ds-2]  reports [rp-2b]    replaced whole (rescanned)
  ws-c  datasets [ds-3]                           (ws-c gone)                               dropped: not in today's list
                                                  ws-d  datasets [ds-4]                     new in today's list: scanned
datasourceInstances:                            datasourceInstances:
  src-1 (used by ds-1)                            src-1                                     still used
  src-3 (used by ds-3)                            (src-3 gone)                              no longer used
                                                  src-4 (used by ds-4)                      from the new result
```

Counts, parts and people are then worked out again from the merged result by the same code as a full scan
(`count()`, `work_out_parts()`), never carried over or added up.

## 11. What a saved changed-only scan looks like

Every saved scan stays a **complete, self-contained snapshot**: `latest()`, `--show`, the Status screen and later
rules read it exactly as today. New fields, made-up values:

```json
{
 "scan_format": 2,
 "run_id": "20261214T100002Z-powerbi_admin_api-4d5e6f",
 "kind": "changed",
 "kind_reason": null,
 "tenant_key": "9b1c2d3e4f5a",
 "server_started_at": "2026-12-14T10:00:01Z",
 "built_from": "20261214T090003Z-powerbi_admin_api-1a2b3c",
 "full_scan_run": "20261214T090003Z-powerbi_admin_api-1a2b3c",
 "modified_since": "2026-12-14T08:30:03Z",
 "changes": {"listed": 3, "modified": 1, "new": 1, "rescanned": 2, "dropped": 1, "kept": 1, "stale": 0,
             "rescanned_ids": ["...", "..."], "dropped_ids": ["..."]},
 "freshness": {
   "<workspace id>": {"scanned_in": "20261214T090003Z-powerbi_admin_api-1a2b3c", "scanned_at": "2026-12-14T09:00:03Z", "stale": false},
   "<workspace id>": {"scanned_in": "20261214T100002Z-powerbi_admin_api-4d5e6f", "scanned_at": "2026-12-14T10:00:01Z", "stale": false}
 },
 "complete": true,
 "...": "everything a format 1 scan has, unchanged"
}
```

- `kind` is `full` or `changed`. A `--changed` run that became a full scan is `kind: full` with `kind_reason` saying
  why ("a full scan was due: the last one started 25 hours ago").
- `tenant_key`: the first 12 hex characters of a SHA-256 of the tenant ID, so a changed-only run never builds on a
  different tenant's scan. It's in a git-ignored file and is never printed. The fixture's is a hash of
  `contoso.example`.
- `freshness` is per workspace: which run last scanned it and whether it is stale (section 12). It sits beside
  `result`, so `result` keeps Microsoft's shape.
- IDs are saved (the result already holds them); summaries print counts only.

**`scan_format` goes to 2**, because a snapshot can now hold workspaces scanned at different times and readers must
know that `freshness` exists. Format 1 scans, including your Dec 8 one, are read as `kind: full`, every workspace
scanned at `started_at`, not stale, and with no `tenant_key`, so they can't be a base. Nothing rewrites them.
The new fields aren't in the content fingerprint, except `scan_format` (already in it), so the fixture's fingerprint
moves once (section 1).

**`prune()`**: because each snapshot is complete, a run only needs its base while it runs; it reads the base into
memory at the start, so deleting the base file afterwards can't hurt it. Two changes:

1. The rules become per adapter and tenant: keep the newest `keep_runs`, plus, for each adapter and tenant, the
   newest complete snapshot and the newest snapshot a changed-only run would build on. Today one global "newest
   complete" is kept, so 30 pipeline runs on `fixture` could prune your real scans; this stops that.
2. A simple lock (`scans/service/.lock`, created exclusively, removed at the end, ignored after 2 hours) stops two
   real runs of the same tenant overlapping, so prune and save never race. Fixture runs don't take it.

## 12. Partial failures

If 1 of 3 changed workspaces fails to scan (throttled, timed out, `Failed` status):

- The merged snapshot **keeps the old copy** of that workspace, with
  `"freshness": {"<id>": {"scanned_in": "<run F>", "stale": true, "reason": "batch 1 failed: getInfo was throttled (429) 5 times"}}`.
- `complete` is **false** and `changes.stale` is 1. The next run adds it to its rescan list whatever `modified` says.
- `parts.workspaces` is `partial` with "1 workspace is stale (an older copy is kept)".
- `service_access()` already gives **no** Service access for an incomplete scan, so every Service rule shows "not
  checked". Nothing old can pass as fresh.

The summary:

```text
Run 20261214T100002Z-powerbi_admin_api-4d5e6f: changed-only, built from 20261214T090003Z-powerbi_admin_api-1a2b3c, INCOMPLETE
Changes since 2026-12-14T08:30:03Z: 3 workspaces listed, 3 changed or new, 2 rescanned, 0 dropped, 0 kept as they were
Stale: 1 workspace couldn't be rescanned (batch 1 failed: getInfo was throttled (429) 5 times). Its copy from
  2026-12-14 09:00 UTC is kept and marked stale, so every Service rule on this scan shows "not checked" until a run
  rescans it. The next run will.
Scanned 3 workspaces: ...
```

The Status screen headline, same rule:

> Adapter powerbi_admin_api: latest scan 20261214T100002Z-..., 14 Dec 10:00, incomplete (1 workspace stale: an older
> copy is kept; later rules get no Service access from it), changed-only, real tenant (read only)

**What rules (C3 on) will read:** `complete` (as today: false means no Service access), and `freshness[workspace].stale`
with its reason. Whether C3 narrows "not checked" to the stale workspace only, instead of the whole tenant, is C3's
decision (question 3); C2 keeps today's whole-tenant rule.

## 13. Classification and counts

Confirmed: classification (people by where they sit, identities inside text by pattern) happens when a scan is read
(`pieces()`, `text_identities()`), so a merged snapshot is classified with today's patterns like any other, and
nothing special is stored. Counts on the Status screen, in `--show` and in `governance/ai_exposure_report.md` come
from the saved snapshot's `counts`, which `count()` computes from the merged result at save time; nothing is typed
in or added up from runs. A safety check proves the merged counts equal `count()` of the merged result.

## 14. The command line

```text
python scripts/scan_service.py --changed                 fixture: a changed-only run of the made-up tenant
python scripts/scan_service.py --changed --live          real tenant: changed-only (--live still needed on every real run)
python scripts/scan_service.py --changed --dry-run       the base, modifiedSince and every call, making none
python scripts/scan_service.py --compare-fixture [RUN_ID]  Part A
```

Without `--changed` a run is full, as today. `--changed` with any `--no-...` flag is refused. Dry run, made-up:

```text
Dry run, adapter powerbi_admin_api (real tenant, read only), changed-only: nothing will be called.
.env: POWERBI_TENANT_ID set, POWERBI_CLIENT_ID set, POWERBI_CLIENT_SECRET set
Base: 20261214T090003Z-powerbi_admin_api-1a2b3c (full, started 2026-12-14T09:00:03Z by Microsoft's clock, 61 minutes ago)
Next full scan due: in 22 hours (full_scan_every_hours 24)
modifiedSince would be 2026-12-14T08:30:03.0000000Z (the base's start less 30 minutes; checked against Microsoft's
  time at sign-in, and refused unless 30 minutes to 30 days ago)
Would call, in order:
  POST login.microsoftonline.com/<tenant>/oauth2/v2.0/token          sign in; its Date header gives Microsoft's time
  GET  api.powerbi.com/v1.0/myorg/admin/workspaces/modified           excludePersonalWorkspaces=true, excludeInActiveWorkspaces=true (today's list)
  GET  api.powerbi.com/v1.0/myorg/admin/workspaces/modified           the same, plus modifiedSince (what changed)
  POST api.powerbi.com/v1.0/myorg/admin/workspaces/getInfo            only if something changed: once per 100, up to 16 at a time
  GET  api.powerbi.com/v1.0/myorg/admin/workspaces/scanStatus/<id>    every 30 seconds until Succeeded, at most 30 minutes
  GET  api.powerbi.com/v1.0/myorg/admin/workspaces/scanResult/<id>    once per batch, right after Succeeded
Budget left this hour: modified 25 of 27, getInfo 449 of 450, scanStatus 8,999 of 9,000, scanResult 449 of 450.
No other call can be made (ALLOWED_CALLS in scripts/powerbi_admin_api.py). Run again with --live to scan.
```

**The allow-list.** `Call.query` today is a list of keys whose values must be `true` or `false`. It becomes a map from
key to the value shape allowed: the five getInfo options and the two filters stay "true or false"; `modified` gets
one more key, `modifiedSince`, whose value must match exactly `YYYY-MM-DDTHH:MM:SS.0000000Z` (Microsoft's sample
format) **and** fall between 30 minutes and 30 days before Microsoft's "now", which `check_request` is given. Any other
key on any call is still refused, `modifiedSince` on any other call is refused (it isn't in that call's map), and a
repeated key is refused, all before anything is sent. `self_check()` gains: only `modified` has a key that isn't true
or false. The five calls, their methods and hosts don't change.

**The fixture.** A new file, `fixtures/powerbi_service/contoso/changes.json`, says when each workspace last changed,
relative to now so the demo never ages out:

```json
{"_about": "Made up. When each workspace of the Contoso fixture last changed, in minutes before now. The fixture's modified call with modifiedSince returns the workspaces changed after that time.",
 "changed_minutes_ago": {"00000000-0000-4000-8000-000000000101": 10080, "00000000-0000-4000-8000-000000000102": 45,
                         "00000000-0000-4000-8000-000000000103": 4320}}
```

So a demo `--changed` run right after the pipeline's full fixture scan says "nothing to do yet"; tests move the
stubbed clock and edit a temporary copy of `changes.json` and `scan_result.json` to show changes, removals and new
workspaces. `scan_result.json` isn't touched, so the fixture's counts don't change. `Scanner.modified_workspaces` gains
one optional argument, `since`; the fixture and the real client both take it.

## 15. Scheduling

I agree: **not in this step.** C2 builds the changed-only run and proves it by hand. A scheduled task needs its own
decisions (where it runs, what it does on failure, how it reports) that are easier once C3 rules exist to consume the
scans.

How a future scheduled run would confirm `--live` without anyone typing it: the owner creates the task by hand, and
its command line carries `--changed --live`; creating the task is the confirmation, like typing the command. The pipeline
(`--if-configured`) still never reaches a tenant. For the hosted platform, the schedule would be an admin setting,
and turning it on would be a signed decision; that may need a ledger section (`service_governance` is reserved), so it
would come to you as a ledger change for approval first. Not built now.

## 16. Testing against the real tenant (steps you run)

I never open, read, copy or print anything in `scans/service/` or `.env`. These steps went into
`docs/setup/powerbi-trial-tenant.md` as section 9d, "Changed-only scans" (9c became the structure check). Do them after commits 2 and 3,
before about Jan 3.

1. In `governance/organization.yml` change `adapters.service_scanner: fixture` to `powerbi_admin_api`. Save without
   formatting.
2. `Remove-Item Env:COUNTERSIGN_OFFLINE -ErrorAction SilentlyContinue`
3. **A new full scan** (the Dec 8 one has no `tenant_key`, so it can't be a base):
   `.\.venv\Scripts\python.exe scripts\scan_service.py --live`. Expect: complete, 2 workspaces, `kind: full`.
4. **Test 1, no change.** Wait at least 30 minutes, change nothing, then
   `.\.venv\Scripts\python.exe scripts\scan_service.py --changed --dry-run` (check the base and `modifiedSince`), then
   `.\.venv\Scripts\python.exe scripts\scan_service.py --changed --live`. Expect: "2 workspaces listed, 0 changed or
   new, 0 rescanned, 0 dropped", complete, calls sign-in 1, modified 2, nothing else.
5. **Test 2, one change.** In one shared workspace, **rename a report** (or re-import the sample `.pbix`; see below).
   Wait at least 30 minutes, then `--changed --live`. Expect: "1 changed or new, 1 rescanned", complete, getInfo 1.
6. **Test 3, an access change** (answers section 9): in the trial tenant create an **empty test security group**
   (never the scanner's own group, and never a person) and give it Viewer access to one shared workspace. Wait 30
   minutes, `--changed --live`. Note whether it says 0 or 1 changed. Then remove the group's access and delete the
   group.
7. `.\.venv\Scripts\python.exe scripts\scan_service.py --compare-fixture` and paste the output to me (structure and
   responses; no values).
8. Change the adapter back to `fixture`, save without formatting, and check `git status` shows `organization.yml`
   unmodified. Never commit the switch.

Is a report description edit a good enough change? Probably, but it isn't documented, and a description may live in
a part the scanner treats differently. **A rename or a re-import is more reliable**: both change the item itself, and a
re-import counts as publishing. If test 2 says 0 changed after a description edit, repeat it with a rename before
deciding anything; that result is worth knowing too.

## 17. Safety checks

| # | Check | Commit |
|---|---|---|
| 1 | `--compare-fixture` prints no value: a fixture full of distinctive planted values (in values, in dictionary keys, in keys that look like plain words, GUID keys, list items) gives output containing none of them, and every word in the output comes from the vocabulary, the seven type words or the fixed labels | 1 |
| 2 | `responses_seen` holds no value: planted header values and body values in a fake-transport run never reach the saved scan; the token body is never recorded | 1 |
| 3 | `modifiedSince` is sent only on `modified`, only in Microsoft's format, only 30 minutes to 30 days before Microsoft's time; on any other call, out of the window, malformed or repeated, `check_request` refuses before sending; `self_check()` refuses an allow-list where any other key isn't true or false | 2 |
| 4 | A changed-only snapshot never loses a workspace that was neither changed nor removed (many random change sets over the fixture) | 3 |
| 5 | A stale workspace is never shown as fresh: summary, Status screen headline and `service_access()` all say not complete and give no Service access | 3 |
| 6 | People's identities in a merged snapshot (named people and identities inside text) are restricted for every audience through the real gateway, as for a full scan | 3 |
| 7 | A changed-only run never builds on the wrong base: a different `tenant_key`, a format 1 scan, a base too old, different options or a due full scan each make it a full scan, with the reason saved | 3 |
| 8 | Removals: a workspace missing from today's list is dropped; one in today's list but not the base is scanned even if `modified` doesn't name it | 3 |
| 9 | `prune()` never deletes, per adapter and tenant, the newest complete snapshot or the newest base; fixture runs can't push out real ones | 3 |
| 10 | Merged counts always equal `count()` of the merged result, and the content fingerprint of an unchanged tenant stays the same across a full and a changed-only run | 3 |
| 11 | Time comes from Microsoft's `Date`: with my clock an hour off, `modifiedSince` and the window are still right; with no `Date`, the run is full | 3 |

Expected afterwards: **87/87** (76 + 11).

## 18. Tests (all offline: fixture, fake transport, stubbed clock)

- The section 6 timeline end to end on the fixture, and on the fake transport (calls and budget checked).
- Section 7 edges: no base, only a format 1 base, base 31 days old, base 29 days 23 hours old (works), base 12 minutes
  old (nothing to do, no call), options changed, `--no-users` with `--changed` refused, incomplete base (missing and
  stale workspaces rescanned), clock ahead and behind, no `Date` header.
- Section 8: deleted, turned-personal and turned-inactive workspaces dropped; a new workspace that `modified` misses
  still scanned; a modified ID not in today's list dropped.
- Section 9: due at exactly 24 hours, not due at 23:59; settings rule floor 1 and ceiling 720 (0, 721, "24", true and
  missing refused).
- Section 10: whole-entry replacement (a field removed in the new copy is gone after the merge); data sources kept,
  replaced and dropped; a model that moved; an unknown top-level key makes it incomplete and the next run full.
- Section 12: 1 of 3 failed (stale, incomplete, rescanned next run and then complete); all failed; stale and then
  removed (dropped wins).
- A workspace that changes twice (two runs, each replaces it, the newest copy wins); two changed-only runs in the same
  hour (budget counts both; second says nothing to do if under 30 minutes); a merge where nothing changed (no getInfo,
  same content fingerprint, new snapshot saved); a 429 on each `modified` call (retried, honoured, then a stop with
  nothing saved).
- Part A: path collapsing, unlisted keys, type words, both/real only/fixture only, responses comparison, the newest
  real scan picked by default, a run ID that doesn't exist.
- `prune()` per adapter and tenant; the lock (second run refused, stale lock ignored).

## 19. Docs and statuses

**`docs/plans/connectors.md`**, C2 row, before:

> The first live run is done (2026-12-08, below). Still to do: check the fixture against what the real tenant returned, then hourly scans of changed workspaces (`modifiedSince`) merged into the latest full scan

After:

> Plan: `docs/plans/service_scan_changed.md`. Built: `scan_service.py --compare-fixture` (field paths, types and counts only), and changed-only runs (`--changed`) merged into the last snapshot, with removals, stale workspaces and a full scan every `full_scan_every_hours`. Proven on the trial tenant by hand on <date>; the fixture correction follows the owner's comparison. Scheduled hourly runs come later

**`docs/plans/service_scan.md`, line 3 only**, before:

> Status: **approved 2026-12-03, split into C1a and C1b** (answers at the end). **C1a and C1b built**; the first live scan ran complete on 2026-12-08, and C1c (identities inside text, `docs/plans/service_scan_identities.md`) is built (`docs/plans/connectors.md`). Phase outline:

After:

> Status: **approved 2026-12-03, split into C1a and C1b** (answers at the end). **C1a and C1b built**; the first live scan ran complete on 2026-12-08, C1c (identities inside text, `docs/plans/service_scan_identities.md`) is built, and changed-only scans are C2 (`docs/plans/service_scan_changed.md`). Phase outline:

Your note stays out, as last time: `git diff -U0 docs/plans/service_scan.md` into a patch file in my scratch folder,
keep only the hunk at line 3, `git apply --cached --unidiff-zero` it, and show you `git diff --cached` (my line only)
and `git diff` (your note only) for that file before committing. Your note stays in the working tree, unstaged.

**`CLAUDE.md`**, "Current work" paragraph, before:

> `scan_service.py --identities` checks a saved scan without printing a value. Next: C2. No rules run on the scan
> yet (C3).

After:

> `scan_service.py --identities` checks a saved scan without printing a value. C2 is built
> (`docs/plans/service_scan_changed.md`): `--compare-fixture` checks the fixture's shape against a real scan
> (paths, types and counts only), and `--changed` scans only changed workspaces and merges them into a complete
> snapshot (stale workspaces marked; a full scan every `service_scan.full_scan_every_hours`). Next: the owner's live
> tests and the fixture correction, then C3. No rules run on the scan yet (C3).

Also the heading "Current work: Connectors phase, step C1" becomes "step C2", the key files row for
`scan_service.py` gains "changed-only runs and the merge (C2)", and the `scan_store.py` description gains "prune per
adapter and tenant".

**Starter template comments** (`governance/templates/organization.yml`): the `full_scan_every_hours` line of section
9; `service_scanner`'s comment gains "changed-only runs: scan_service.py --changed --live".

**Fixture README**: section 5, plus a row for `changes.json` ("when each workspace last changed, in minutes before
now, for changed-only runs") and one for `../field_names.json` ("the words `--compare-fixture` may print").

**Status screen** (`countersign_core/status.py`, generated at run time): the headline gains the kind, before:

> Adapter fixture: latest scan 20261214T...-fixture-..., 14 Dec 09:00, complete, stand-in: the made-up fixture tenant

After (changed-only):

> Adapter fixture: latest scan 20261214T...-fixture-..., 14 Dec 10:00, complete, changed-only (2 rescanned, 1 dropped, built from 20261214T...-fixture-...), stand-in: the made-up fixture tenant

and a stale line when there is one (section 12). A full scan's headline says "full scan".

**`governance/ai_exposure_report.md`** (generated), before:

> Latest saved scan: content fingerprint 7f66ec73a276 (complete, a stand-in (the made-up fixture tenant)): 3 workspaces, ...

After:

> Latest saved scan: content fingerprint <new> (complete, full scan, a stand-in (the made-up fixture tenant)): 3 workspaces, ...

The kind word is stable between pipeline runs (the pipeline always runs full), so the report still doesn't churn.

**`docs/setup/powerbi-trial-tenant.md`**: new section 9c (section 16's steps), and the "Microsoft's API pages" list
gains [Run metadata scanning](https://learn.microsoft.com/en-us/fabric/governance/metadata-scanning-run).

**N-013**: I agree it stays **partly built**. Suggested note: "Changed-only scans (`modifiedSince`), merged into a
complete snapshot with removals and a daily full scan, are built and tested offline and on the trial tenant. Still to
do: a scheduled hourly run, a 2,000-workspace timing, and the Inbox speed target." I won't edit the requirements docs.

## 20. Checking the pipeline

With `organization.yml` on `fixture` (as it is now):

```powershell
$env:PYTHONUTF8 = "1"; $env:COUNTERSIGN_OFFLINE = "1"; powershell -ExecutionPolicy Bypass -File .\run_pipeline.ps1 -SkipLoad
```

Then a second run to prove it leaves git clean, and `git status`. Expected at the end: about 555 tests passing, 87/87
safety checks, 8/8 rubric, policy fingerprint `86981843dfb0b0b4`, and only this step's files changed (plus your note).
Commit 1 is checked the same way with its own numbers (about 505, 79/79).

Staging is by name only, never `git add -A`, and I show you `git status` and `git diff --cached --stat` before each
commit. No attribution lines, no push until you ask.

**No Claude Desktop restart**: `scripts/mcp_server.py` doesn't change.

## 21. Risks, and what I'd do differently

- **"Modified" is undocumented.** The daily full scan bounds the damage; test 3 measures one case on the tenant.
- **A two-workspace trial says little about scale.** The 2,000-workspace timing in N-013 can't be measured on the trial.
  Tests check the batching and the budget arithmetic at 2,000 with the fake transport; real timing stays open.
- **The vocabulary may be incomplete,** so real fields show as `(unlisted key)` at first. That fails safe (nothing
  printed); you tell me the field names in words, and I add them.
- **Snapshots grow on disk:** each changed-only run saves a full copy. With `keep_runs: 30` and hourly runs, that's
  a day and a bit of history; fine for now. A delta format would save space but break "every snapshot is
  self-contained", which I'd rather keep.
- **The trial clock.** Commits 2 and 3 must land with time for your tests and a second `--compare-fixture` before about
  Jan 3.

**Split and commits.** I agree with your split, with Part B in two commits:

1. **Day 1, commit 1:** Part A (`--compare-fixture`, the vocabulary, `responses_seen`), this plan file, fixture
   README line, CLAUDE.md. You can run the structure comparison on the Dec 8 scan the same day.
2. **Day 2, commit 2:** the setting and the allow-list (`full_scan_every_hours`, `modifiedSince` with its shape and
   window, `self_check`, Microsoft's time from `Date`, `tenant_key`, `scan_format` 2, `changes.json`). Small and
   reviewable on its own.
3. **Day 2 or 3, commit 3:** the changed-only run, the merge, removals, stale workspaces, prune per adapter and tenant,
   the lock, the summary, Status screen, exposure report, docs and setup section 9c.
4. **Later, commit 4:** the fixture and `responses.json` correction, after your paste, with its own short plan.

Each commit only after the whole pipeline passes.

## Questions for me

1. **The 30-minute overlap as a constant or a setting?** Recommendation: **constant.** It comes from Microsoft's own
   30-minute note; a setting invites someone to lower it.
2. **When a changed-only run can't run (no base, too old, options changed, full scan due), stop or do a full scan?**
   Recommendation: **do a full scan and say why.** A full scan is always correct, and a future scheduled run must not
   stall waiting for a person.
3. **A stale workspace blocks every Service rule for the whole tenant** (today's rule for incomplete scans) until a
   run rescans it. Recommendation: **keep that in C2**; C3 decides whether to narrow "not checked" to the stale
   workspace, using `freshness`.
4. **`tenant_key` in saved scans, so the Dec 8 scan can't be a base** and your first C2 live run is a full one.
   Recommendation: **yes**; it costs 5 calls and stops a merge across tenants.
5. **Microsoft's `Date` header as the clock.** Recommendation: **yes**; it's a time, not tenant data, and it removes
   the "my clock is wrong" edge.
6. **Compare known enumeration values** (for example `summarizeBy`, `type`, `state`) against a closed list of
   Microsoft's values, printing anything else as `(other)`? Recommendation: **not now**; it would print values, even
   if only ones from a list. Add it with the fixture correction if the paste shows we need it.
7. **Fix `prune()` per adapter and tenant here** (today pipeline fixture runs can push out real scans). Recommendation:
   **yes, in commit 3**; changed-only runs depend on keeping a base.
8. **Test 3 (an access change) on the trial tenant.** Recommendation: **yes**, if you have a test user or group of your
   own to add and remove; it tells us how much `full_scan_every_hours` matters.
9. **This plan file** is `docs/plans/service_scan_changed.md`, the only file I've written. Commit it with commit 1?
   Recommendation: **yes**, like the other plans.

## The owner's comparison of the Dec 8 scan (2026-12-08)

The owner ran `--compare-fixture` on run `20261208T012506Z-powerbi_admin_api-bca840`: 60 paths in both, 19 real only,
45 fixture only, 3 unlisted, no type differences. The real scan's top-level parts are `workspaces` and
`datasourceInstances` only, so commit 3's merge needs no other top-level rule. The fixture correction (commit 4, its
own short plan) adds `configuredById`, `createdById`, `modifiedById`, `graphId`, `identifier`, `userType`, dataset
`users` and calculated-column `expression` with made-up values, proves every person-ID field is restricted, and says
whether the scanner returns `summarizeBy` at all and what that means for R-074.

### Field names added in commit 2

The 3 unlisted dataset keys, 1 table key and 1 column key are real fields the vocabulary didn't know. Only names a
Microsoft page documents are added (checked 2026-12-08):

| Name | Where Microsoft documents it |
|---|---|
| `isEffectiveIdentityRequired` | the `Dataset` definition in [Datasets - Get Dataset](https://learn.microsoft.com/en-us/rest/api/power-bi/datasets/get-dataset) and `AdminDataset` in [Datasets - Get Datasets As Admin](https://learn.microsoft.com/en-us/rest/api/power-bi/admin/datasets-get-datasets-as-admin); not in Get Scan Result's definitions |
| `isEffectiveIdentityRolesRequired` | the same two pages |

Not added, because no Microsoft page I read documents them: `storageMode` (the scanner documents
`targetStorageMode`, already listed), `columnType` (Get Scan Result's `Column` lists `dataCategory`, `dataType`,
`formatString`, `isHidden`, `name`, `sortByColumn`, `summarizeBy`), and a lowercase `contentProviderType` (Microsoft
writes `ContentProviderType`, already listed). If the owner reads the unlisted names in their own scan file and says
them, they are added as the scanner's own field names. `summarizeBy` is documented on `Column` as "Optional", with no
word on when it is returned.

## The owner's live tests (2026-12-09)

On the trial tenant, by hand: a full scan (`--live`, complete); a changed-only run with nothing changed (0 changed,
nothing rescanned, complete); and a changed-only run after a report rename (1 changed workspace rescanned, complete).
Then `--compare-fixture` on run `20261209T030309Z-powerbi_admin_api-94bb15`: 60 paths in both, 21 real only, 45
fixture only, 3 unlisted, no type differences, and the answers' statuses and header names. Commit 4 corrects the fixture
from it (`docs/plans/service_scan_fixture.md`). Test 3 (an access change) is the owner's to record.

## The owner's answers (2026-12-07)

Approved, with these changes:

| # | Question | Answer |
|---|---|---|
| 1 | Overlap | A constant, 30 minutes |
| 2 | When a changed-only run can't run | A full scan, saying why |
| 3 | Stale workspaces | Block every Service rule for the tenant in C2; C3 decides whether to narrow it |
| 4 | `tenant_key` | Yes; the Dec 8 scan can't be a base, so the first C2 live run is full |
| 5 | Microsoft's `Date` as the clock | Yes |
| 6 | Enumeration values in the comparison | Not now |
| 7 | `prune()` per adapter and tenant | **Moved into commit 1**, so the Dec 8 scan is protected before any more pipeline runs: the newest complete scan of each adapter (and tenant, once `tenant_key` exists in commit 2) is never deleted. The lock stays in commit 3 |
| 8 | Test 3 (an access change) | Yes, with an **empty test security group the owner creates in the trial tenant, never the scanner's own group** |
| 9 | This plan file | Committed with commit 1 |

Order: commit 1 (Part A and the `prune()` fix); then the owner runs `--compare-fixture` on the Dec 8 scan and pastes
the output; then commit 2; commit 3 is built only after that paste, so the merge knows which top-level parts the real
tenant returns. In commit 1 scans don't carry `tenant_key` yet, so `prune()` groups them by adapter; a saved scan
without a `tenant_key` counts as its adapter's "unknown tenant" group from commit 2 on.
