# Plan: the real Power BI scanner client (Connectors step C1b)

Status: **approved 2026-12-04, built in two commits** (quieter reports first, then the client). Answers at the end.
**Built**, and proven against the trial tenant on 2026-12-08 (run `20261208T012506Z-powerbi_admin_api-bca840`, complete; `docs/plans/connectors.md`). The committed demo stays on `fixture`.
Parent plan: `docs/plans/service_scan.md` (C1, split into C1a and C1b; C1a is built). Phase outline: `docs/plans/connectors.md`.

Requirements: R-073 (read-only Service scan through the admin scanning APIs), R-072 (a rule that can't run shows
"not checked"), R-037 (identities classified, never sent to AI), N-005 (secrets in a secrets store, least-privilege
service identity; locally `.env`), N-013 (2,000 workspaces in an hour). Principle 8 (secrets never live in code).

## In one paragraph

Today `adapters.service_scanner: powerbi_admin_api` is a known name that the settings refuse as "not built", and
`scripts/powerbi_admin_api.py` doesn't exist yet. C1b writes that module: it signs in as a service principal, makes
only the four scanner calls (plus sign-in), stays inside Microsoft's hourly limits, keeps up to 16 scans running,
retries what is worth retrying, stops on 401 and 403, and saves a scan that says plainly which workspaces are missing
and why. It is built and tested only against a fake transport with recorded responses and the network blocked. The
demo stays on `fixture`; nothing calls Microsoft until the owner starts the trial tenant and runs the command by hand
with `--live`. C1b also adds the tenant setup checklist and stops three generated reports from changing on every run.

## What Microsoft's docs say today (checked 2026-12-04), and where they differ from the brief

All four endpoint limits in the brief match the API reference pages:

| Call | Limit on the page | Matches the brief |
|---|---|---|
| `workspaces/modified` | "Maximum 30 requests per hour"; `modifiedSince` "in the range of 30 minutes … to 30 days prior" | yes |
| `workspaces/getInfo` | 1 to 100 workspace IDs; "Maximum 500 requests per hour"; "Maximum 16 simultaneous requests" | yes |
| `workspaces/scanStatus/{scanId}` | "Maximum 10,000 requests per hour" | yes |
| `workspaces/scanResult/{scanId}` | "Maximum 500 requests per hour"; "remain available for 24 hours" | yes |

Polling: "a polling interval of 30-60 seconds" (Run metadata scanning). The service principal rule (no
admin-consent-required Power BI permissions; `Tenant.Read.All` / `Tenant.ReadWrite.All` "must not be present" with a
service principal) is on all four API reference pages. The models-without-tables list matches the brief.

Things that differ or are worth knowing:

1. **"16 at once" means 16 scans, not 16 requests.** Run metadata scanning adds: "The caller should wait for a scan
   succeed/failed response from the scanStatus API before invoking another call." So the cap is on scans in flight
   (started and not yet finished), which is what this plan counts.
2. **No settings delay is documented any more.** The C1a plan said "up to 15 minutes"; none of the current pages
   gives a number. The checklist says "can take a while" and tells you to wait and retry on a 403.
3. **Microsoft now recommends federated credentials over a client secret** for the service principal (Enable
   service principal authentication for admin APIs). We still use a client secret for the trial (owner's answer Q2
   in C1); the checklist names federated credentials and certificates as the stronger later option.
4. **Where the tenant settings live has moved:** Fabric admin portal → Govern → Configurations → Tenant settings →
   Admin API settings.
5. **The token scope is only in a code sample**, not in prose: `https://analysis.windows.net/powerbi/api/.default`
   on [Embed with a service principal and a certificate](https://learn.microsoft.com/en-us/power-bi/developer/embedded/embed-service-principal-certificate).
   The endpoint and form fields come from Microsoft identity platform's
   [client credentials flow](https://learn.microsoft.com/en-us/entra/identity-platform/v2-oauth2-client-creds-grant-flow):
   `POST https://login.microsoftonline.com/{tenant}/oauth2/v2.0/token`, form fields `client_id`, `scope`,
   `client_secret`, `grant_type=client_credentials`; the answer has `access_token`, `token_type`, `expires_in`; no
   refresh token is ever issued, so the client simply asks again.
6. **429 and Retry-After** are documented once, on the [Power BI REST API overview](https://learn.microsoft.com/en-us/rest/api/power-bi/):
   Power BI "returns an HTTP status code 429 … with a Retry-After HTTP header". No scanner page mentions it.
7. **Scan status values aren't listed anywhere.** Samples show `NotStarted` and `Succeeded`; the run page mentions
   "succeed/failed". The `ScanRequest` answer can carry an `error` object (`code`, `message`, `target`).
8. **Unsupported models, named:** real-time datasets, models with object-level security, Analysis Services live
   connections (Azure and on-premises) and Excel full-fidelity datasets. These carry `schemaRetrievalError`.
9. **What an expired result returns isn't documented.** The plan treats any 404 or 410 from `scanResult` as "result
   no longer available" (section 6); the first live scan confirms it.
10. The page in the brief `fabric/admin/metadata-scanning-enable-read-only-apis` now serves the "Enable service
    principal authentication for admin APIs" article; the checklist links its current address.
11. The scan result sample still uses `appUserAccessRight` while the definitions use `groupUserAccessRight` (and
    `DataflowUserAccessRight` with a capital D). C1a's parser already reads both; nothing changes.
12. The embedding page names a different setting, "Allow service principals to use Power BI APIs". The scanner pages
    don't need it, so the checklist leaves it off, and mentions it only as the last thing to check if a 403 persists.

## 1. Expected numbers after C1b

| | Now (after C1a) | After C1b |
|---|---|---|
| Unit tests | 361 | about 421 (361 + about 60, listed in section 14) |
| AI safety checks | 62 / 62 | 74 / 74 (12 new, 2 existing ones widened; section 13) |
| Rubric | 8 / 8 | 8 / 8 (`rubric.yml` untouched) |
| Organization settings | 44 | 47 (three new `service_scan` keys, section 5) |
| Policy fingerprint | `86981843dfb0b0b4` | `86981843dfb0b0b4`, unchanged: `ai_policy.yml` and the `sensitivity` block aren't touched |
| Ledger | 55 entries | 55 entries; nothing signed, nothing appended |
| `git status` after a second pipeline run | 3 reports modified | clean |

Exact numbers will be reported from the run, not from this table.

## 2. Sign-in

- **Flow:** OAuth client credentials, one form POST to
  `https://login.microsoftonline.com/{POWERBI_TENANT_ID}/oauth2/v2.0/token` with `client_id`, `client_secret`,
  `grant_type=client_credentials` and `scope=https://analysis.windows.net/powerbi/api/.default` (links above).
  The secret goes only in the POST body, never in a URL.
- **The token lives in memory only**, in a small `_Token` object inside the client: its `repr` is
  `_Token(hidden, expires in 3412 s)`. It is never printed, logged, saved, or put in a scan file or an exception.
  The `Authorization` header is built inside the one sending function and nowhere else.
- **Refreshed before it expires:** before every call, if fewer than 5 minutes are left, the client signs in again.
  A 401 from Power BI gets one fresh sign-in and one retry of that call; a second 401 stops the scan (section 5).
- **Standard library or MSAL:** standard library (`urllib.request`, `ssl`, `json`). The client secret flow is one
  POST, and MSAL would add `msal`, `requests`, `PyJWT` and `cryptography` to the pins. MSAL earns its place when
  we move to certificates or federated credentials, which need signed assertions. See Q1.

## 3. Secrets

- **`.env` keys** (names only in `.env.example`, which the repo has):

  ```
  # Power BI Service scan (adapters.service_scanner: powerbi_admin_api). A service principal, read only.
  # See docs/setup/powerbi-trial-tenant.md. Never commit real values.
  POWERBI_TENANT_ID=
  POWERBI_CLIENT_ID=
  POWERBI_CLIENT_SECRET=
  ```

- **Read from `.env` only, never from the process environment**, by a small reader inside `powerbi_admin_api.py`
  that returns exactly these three keys and ignores the rest of the file (the scanner never imports the AI gateway).
  So a CI runner's environment can't supply a secret, and a key typed into a shell doesn't silently get used.
  Tests pass a dictionary of fake values to the client instead; no test reads a real `.env`.
- **The order is fixed:** offline mode check → allow-list self-check → read `.env` → any call. In CI or with
  `COUNTERSIGN_OFFLINE=1` the client refuses at step one and never opens `.env`.
- **Missing or empty key: stop before any network call**, naming every missing key and never a value. A tenant ID
  that isn't a GUID is refused the same way (the message names the key, not what's in it):

  ```
  Power BI Service scan stopped before any call: POWERBI_CLIENT_SECRET is missing or empty in .env.
  Add it (docs/setup/powerbi-trial-tenant.md, step 6). Nothing was scanned and no scan file was written.
  ```

- **How Microsoft's errors are cleaned.** No error text is ever built from a request: no headers, no URL with a
  query, no form body. From a response the client keeps only: the HTTP status, which call it was (`token`,
  `getInfo`…), Microsoft's error code (Power BI's `error.code`; for sign-in, `error` and the `AADSTS…` number), and
  the request ID header (`RequestId` / `x-ms-request-id`) for support. `error_description` and the response body are
  never shown, because sign-in descriptions can repeat the tenant and client IDs. Known codes get a plain hint, for
  example `AADSTS7000215` → "the client secret is wrong or has expired". As a last guard every message passes
  through `scan_store.secret_problems` (already in C1a): any text that contains the secret or a token-shaped string
  is replaced with "[hidden]" before it is printed.

## 4. The calls, exactly

All in `ALLOWED_CALLS` in `scripts/powerbi_admin_api.py`, the only place a URL is put together:

| Name | Method and URL | Query options (always sent explicitly as `true`/`false`) | Set by |
|---|---|---|---|
| `token` | `POST https://login.microsoftonline.com/{tenant GUID}/oauth2/v2.0/token` | none (form body as in section 2) | `.env` |
| `modified` | `GET https://api.powerbi.com/v1.0/myorg/admin/workspaces/modified` | `excludePersonalWorkspaces`, `excludeInActiveWorkspaces` | `service_scan.exclude_personal_workspaces`, `service_scan.exclude_inactive_workspaces` |
| `getInfo` | `POST https://api.powerbi.com/v1.0/myorg/admin/workspaces/getInfo`, body `{"workspaces": [1 to 100 GUIDs]}` | `lineage`, `datasourceDetails`, `datasetSchema`, `datasetExpressions`, `getArtifactUsers` | `service_scan.lineage`, `.datasource_details`, `.dataset_schema`, `.dataset_expressions`, `.artifact_users` (a run can turn each off with `--no-…`, never on) |
| `scanStatus` | `GET https://api.powerbi.com/v1.0/myorg/admin/workspaces/scanStatus/{scan GUID}` | none | n/a |
| `scanResult` | `GET https://api.powerbi.com/v1.0/myorg/admin/workspaces/scanResult/{scan GUID}` | none | n/a |

- **`modifiedSince` is not allowed in C1b.** It belongs to C2 (changed-only scans) and is added to the list then.
- **Host allow-list:** `ALLOWED_HOSTS = ("login.microsoftonline.com", "api.powerbi.com")` in the same module. The
  safety check's network rule (`NON_AI_NETWORK` in `check_ai_safety.py`) holds the same two hosts and compares them.
- **How a call outside the lists is refused:** the one sending function `_send(name, path_values, query, body)` looks
  the name up, checks the method, host, `https` scheme, path pattern (GUIDs only, so a scan ID can't smuggle a path),
  every query key and the body shape, and raises `NotAllowedCall` before the transport sees anything:

  ```
  NotAllowedCall: DELETE api.powerbi.com/v1.0/myorg/admin/groups/... is not in ALLOWED_CALLS. Nothing was sent.
  ```

- **HTTPS only, certificates verified** (the default `ssl` context), **no redirects** (the opener's redirect handler
  refuses every redirect, so a 3xx becomes a failed call, never a request to another host), **no proxies from the
  environment** (an empty `ProxyHandler`; see risks), **a 60-second timeout on every call**, and a size cap on a
  response body (256 MB) so a runaway answer can't fill memory. The `Location` header `getInfo` returns is ignored;
  the client builds the status and result URLs itself from the scan ID.

## 5. Limits and slow-downs

**The settings** (three new keys in `service_scan`, same in the demo file and the starter template):

```yaml
  poll_seconds: 30                         # seconds between scan status checks: 30 to 60 (Microsoft's advice)
  batch_minutes: 30                        # a batch not Succeeded after this long is marked failed: 5 to 120
  scans_in_flight: 16                      # batches scanning at the same time: 1 to 16 (Microsoft's cap)
```

Retry counts and back-off are code constants, not settings: they protect Microsoft's limits, not an organization's
choice.

**The call budget.** One `CallBudget` per run counts every call by name in a rolling hour, with 10% headroom under
Microsoft's caps: `modified` 27, `getInfo` 450, `scanStatus` 9,000, `scanResult` 450 (sign-in isn't capped by Power
BI; it gets 60 as a sanity limit). Before every call it either allows it or says how long until the window frees; the
scheduler waits rather than calls. Two runs in the same hour count together: the budget starts from the `calls`
block that every saved scan now records (`{"modified": 1, "getInfo": 21, "scanStatus": 214, "scanResult": 21,
"token": 2}` with timestamps per minute), for scans finished in the last hour. If a batch can't start before the
batch time limit because the budget is used up, it is recorded as failed with that reason, never skipped silently.

**The scheduler** (in `countersign_core/service_scan.py`, replacing C1a's one-batch-at-a-time loop) is one thread:
it starts up to `scans_in_flight` batches, polls each one every `poll_seconds`, downloads a result **the moment its
status is `Succeeded`**, and starts the next batch in the freed slot. One thread is enough because every call is
quick and most time is spent waiting; it also makes tests exact (no threads, a simulated clock). For N-013: 2,000
workspaces are 20 batches, so 1 `modified` + 20 `getInfo` + 20 `scanResult` + about 16 × 2 status calls a minute;
far inside every cap. The fixture scanner uses the same scheduler.

**Retries:**

| What happened | What the client does |
|---|---|
| 429 with `Retry-After` | waits exactly that many seconds (capped at 10 minutes), up to 5 tries; if Microsoft asks for longer than the cap or than the batch has left, the batch fails with that reason |
| 429 without `Retry-After` | waits 30, 60, 120, 240 seconds (capped at 300), then the batch fails |
| 5xx or a timeout | waits 10, 30, 60 seconds (3 retries), then that batch fails; other batches go on |
| 401 | one fresh sign-in and one retry; a second 401 stops the whole scan |
| 403 | stops the whole scan at once; nothing is saved |
| 400 or 401 from sign-in | stops at once, before any Power BI call |
| any other 4xx | that batch fails, with the status and Microsoft's error code |

A failure on `modified` (the workspace list) after its retries stops the scan: with no list there is nothing to save.

**A 429 that clears**, on screen:

```
Power BI Service scan, adapter powerbi_admin_api (real tenant, read only)
Listed 2,013 workspaces (personal and inactive left out). 21 batches, up to 16 at a time.
Batch 17 of 21: Power BI asked us to slow down (429 on getInfo). Waiting 47 seconds, as its Retry-After says (try 2 of 5).
Batch 17 of 21: started.
...
Run 20261215T090412Z-powerbi_admin_api-a41c0e: 21 batches, complete (2026-12-15T09:04:12Z to 2026-12-15T09:31:55Z)
Calls this run: token 1, modified 1, getInfo 22, scanStatus 214, scanResult 21 (all inside Microsoft's hourly limits)
```

**A 403**, on screen (exit code 1, nothing saved):

```
Power BI Service scan stopped: Power BI refused the service principal (403 on getInfo, error code
PowerBINotAuthorizedException, request ID 7c1e…). Nothing was saved.
Likely causes:
  1. The tenant setting "Service principals can access read-only admin APIs" is off, or isn't applied to your
     security group. Settings can take a while to apply: wait and run again.
  2. The app isn't a member of that security group.
  3. The app has admin-consent-required Power BI permissions. Entra ID > Enterprise applications > the app >
     Permissions must list none.
See docs/setup/powerbi-trial-tenant.md, steps 2 to 5.
```

## 6. Incomplete scans

C1a already saves a failed batch with `complete: false` and its workspace IDs, and gives an incomplete scan no Service
access at all, so every later Service rule shows "not checked". C1b adds the reason kinds the real client can hit
(throttled out, server errors, timeout, result expired, status never `Succeeded`, budget used up), the number of tries,
and a top-level `missing_workspaces` count:

```json
"complete": false,
"missing_workspaces": 100,
"batches": [
  {"batch": 1, "workspaces": 100, "status": "Succeeded"},
  {"batch": 2, "workspaces": 100, "status": "failed", "kind": "server_error", "tries": 4,
   "reason": "getInfo answered 503 four times (error code ServiceUnavailable); gave up after 3 retries",
   "workspace_ids": ["2b7c1d40-0000-4a0b-9c11-000000000101", "..."]},
  {"batch": 3, "workspaces": 13, "status": "Succeeded"}
],
"calls": {"token": 1, "modified": 1, "getInfo": 7, "scanStatus": 41, "scanResult": 2}
```

The command exits 1 and prints `Run …: 3 batches, INCOMPLETE. Missing: 100 workspaces (batch 2: server error)`.

## 7. Missing parts, more precise

Where Microsoft says why a model has no tables, its own words are recorded per model; where it says nothing, C1a's
"unknown (possibly a tenant setting)" stays, now with Microsoft's documented possible causes as a hint:

```json
"dataset_schema": {
  "status": "partial",
  "reason": "2 of 9 semantic models came back without tables",
  "models": [
    {"id": "5b3e9d10-3333-4a0b-9c11-000000000009", "name": "Live Sales",
     "cause": "Microsoft says: schemaRetrievalError \"Unsupported model type: live connection\""},
    {"id": "5b3e9d10-3333-4a0b-9c11-000000000010", "name": "Old Forecast",
     "cause": "cause unknown (possibly a tenant setting). Microsoft lists: never refreshed or republished, DirectQuery not used yet, over 1 GB in a shared workspace"}
  ]
}
```

The list is capped at 50 models (with "and N more"). Model names are confidential like the rest of the scan; the
Status screen shows counts only.

## 8. Personal and inactive workspaces

Both are already organization settings since C1a (`exclude_personal_workspaces`, `exclude_inactive_workspaces`);
C1b only sends them to Microsoft as `excludePersonalWorkspaces` and `excludeInActiveWorkspaces`. Microsoft takes only
true or false here: `workspaces/modified` returns IDs, not names, so a name pattern couldn't save any calls (see Q4).
The lines stay as they are, in the demo file and the starter template:

```yaml
  exclude_personal_workspaces: true        # leave out people's own "My workspace"
  exclude_inactive_workspaces: true        # leave out deleted and orphaned workspaces
```

Only the template comment gains a line: "Microsoft's options excludePersonalWorkspaces and excludeInActiveWorkspaces;
set false to include them." Recommended defaults in Q3.

## 9. Turning it on

A real call can happen only when **all** of these are true:

1. `adapters.service_scanner: powerbi_admin_api` in `governance/organization.yml` (now a built value).
2. Offline mode is off: not in CI (`CI`, `TF_BUILD`), and `COUNTERSIGN_OFFLINE` unset.
3. All three `.env` keys are present and the tenant ID is a GUID.
4. The owner runs `python scripts/scan_service.py --live` by hand.

`run_pipeline.ps1` and CI call `scan_service.py --if-configured`, which with `powerbi_admin_api` prints "Real tenant
scans run only by hand: python scripts/scan_service.py --live" and exits 0. **Recommendation: `--live` on every real
run, not only the first** (Q2). Without `--live` the real adapter does a dry run and says so.

The dry run calls nothing. It reports whether each key is set (never its value; in offline mode it doesn't open
`.env` at all) and every call it would make:

```
Dry run, adapter powerbi_admin_api (real tenant, read only): nothing will be called.
.env: POWERBI_TENANT_ID set, POWERBI_CLIENT_ID set, POWERBI_CLIENT_SECRET set
Would call, in order:
  POST login.microsoftonline.com/<tenant>/oauth2/v2.0/token     sign in (client credentials); again before the token expires
  GET  api.powerbi.com/v1.0/myorg/admin/workspaces/modified       excludePersonalWorkspaces=true, excludeInActiveWorkspaces=true
  POST api.powerbi.com/v1.0/myorg/admin/workspaces/getInfo        once per 100 workspaces, up to 16 at a time; lineage=true,
                                                                  datasourceDetails=true, datasetSchema=true, datasetExpressions=true, getArtifactUsers=true
  GET  api.powerbi.com/v1.0/myorg/admin/workspaces/scanStatus/<id> every 30 seconds until Succeeded, at most 30 minutes per batch
  GET  api.powerbi.com/v1.0/myorg/admin/workspaces/scanResult/<id> once per batch, right after Succeeded
Budget per hour: modified 27, getInfo 450, scanStatus 9,000, scanResult 450 (Microsoft's limits less 10%).
No other call can be made (ALLOWED_CALLS in scripts/powerbi_admin_api.py). Run again with --live to scan.
```

## 10. Testing without the network

- **A fake transport** (`tests/fake_powerbi.py`, so production code can't pick it) answers each allowed call from a
  script of recorded responses: status, headers and body. The responses are in Microsoft's documented shapes, made-up
  `contoso.example` data only, in `fixtures/powerbi_service/contoso/api/`: `token.json` (a fake token that is
  deliberately not a JWT, plus one JWT-shaped fake used only to prove the token guard), `modified.json`,
  `getInfo_202.json`, `scanStatus_notstarted.json`, `scanStatus_succeeded.json`, `scanStatus_mystery.json`,
  `error_401.json`, `error_403.json`, `error_429.json` (with and without `Retry-After`), `error_503.json`,
  `error_404_result.json`, `token_error_400.json` (an `AADSTS7000215`-shaped answer whose description plants the fake
  secret, to prove it is never shown). `scanResult` answers are cut from C1a's `scan_result.json`.
- **Scenarios covered:** a full scan; 429 with Retry-After; 429 without; a timeout; 5xx then success; 401 (one new
  sign-in, then stop); 403; an unknown scan status; a result fetched too late (404); one batch failing while others
  succeed; and 250 generated workspaces so batching (100, 100, 50) and the in-flight cap (set to 2 for that test) are
  exercised; plus 2,500 workspaces for the budget.
- **The network is blocked in every test of the client:** `socket.socket`, `socket.create_connection` and
  `ssl.SSLContext.wrap_socket` are replaced with functions that raise, so any real connection attempt fails loudly. One
  test drives the real `urllib` transport under the block to prove it reaches the socket only through the guarded path.
- **A simulated clock** (C1a's `SimulatedClock`) makes every wait instant and recorded, so a test can check it waited
  47 seconds without sleeping.
- **CI never reaches Microsoft**, and this is enforced, not assumed: the workflow sets `COUNTERSIGN_OFFLINE=1` and
  GitHub sets `CI=true`, so the real client refuses before `.env`; the demo adapter is `fixture`; `--if-configured`
  never runs a real scan; the workflow names no `POWERBI_` variable and no secret; and the client reads `.env` only,
  never the environment. Safety check 10 proves each of these.

## 11. Tenant setup checklist

New `docs/setup/powerbi-trial-tenant.md` (it replaces the `docs/powerbi_setup.md` the C1 plan named). Generic names
only. Outline:

1. **Before you start:** a trial tenant not tied to any employer; a Fabric administrator role in it; scanning needs
   no special license ("Metadata scanning requires no special license").
2. **Register an app** in Entra ID (single tenant), for example `countersign-scanner`. Note the tenant ID and client
   ID. [Register an app](https://learn.microsoft.com/en-us/entra/identity-platform/quickstart-register-app)
3. **Add a client secret with a short expiry** (30 days for the trial). Copy it once into `.env`; never anywhere else.
4. **Confirm no Power BI permissions:** Entra ID → Enterprise applications → the app → Permissions lists no
   admin-consent-required permissions; no `Tenant.Read.All` or `Tenant.ReadWrite.All`.
5. **Create a security group** (type Security, for example `countersign-scanners`) and add the app as its only member.
6. **`.env`:** `POWERBI_TENANT_ID`, `POWERBI_CLIENT_ID`, `POWERBI_CLIENT_SECRET`.
7. **Tenant settings** (Fabric admin portal → Govern → Configurations → Tenant settings → Admin API settings):
   - "Service principals can access read-only admin APIs": Enabled, Specific security groups → the group.
   - "Enhance admin APIs responses with detailed metadata": Enabled.
   - "Enhance admin APIs responses with DAX and mashup expressions": Enabled (needs the previous one).
   - Leave "Service principals can access admin APIs used for updates" off: Countersign never writes.
   [Enable service principal authentication for admin APIs](https://learn.microsoft.com/en-us/fabric/admin/enable-service-principal-admin-apis),
   [Set up metadata scanning](https://learn.microsoft.com/en-us/fabric/admin/metadata-scanning-setup)
8. **Give the models something to return:** refresh or republish each test model once, and open a report on any
   DirectQuery model, or they come back without tables. [Run metadata scanning](https://learn.microsoft.com/en-us/fabric/governance/metadata-scanning-run)
9. **Turn it on:** set `adapters.service_scanner: powerbi_admin_api`, then `python scripts/scan_service.py --dry-run`,
   then `python scripts/scan_service.py --live`. If it answers 403, wait for the settings to apply and run again.
10. **When the trial ends:** delete the client secret and the app registration; delete the saved scans in
    `scans/service/`.
11. **Later, stronger:** a federated credential (Microsoft's recommended option) or a certificate instead of a
    secret; Key Vault in the enterprise edition (N-005).

Plus the API reference links (the four scanner pages) and the client credentials page.

## 12. Quieter reports

The cause for each file, found from `git diff` between the last commits and the code:

| File | Written by | What changes on every run | Fix |
|---|---|---|---|
| `governance/report.json` | `check_governance.py` via `governance.evaluate` | only `checked_at` | write only when anything other than `checked_at` changed, keeping the old time otherwise |
| `governance/ai_safety_report.json` | `check_ai_safety.py`, `main()` | `checked_at`; and the append-only check's detail "2 change(s) in **33** commit(s)", which grows with every commit | same rule for `checked_at`; the detail saved to the report drops the commit count ("2 changes, all appends, every committed version checked"); the console line keeps it |
| `governance/ai_exposure_report.md` | `ai_exposure_report.py` | the `Generated …` line; the leak-test line's time (copied from the safety report); the latest scan's run ID (a new random ID every fixture run) | the `Generated` line is ignored when comparing and kept as it was; the leak-test time becomes stable once the safety report is; the scan line describes the scan (adapter, complete, stand-in, counts) without its run ID and points to `scan_service.py --list` |

How: one small shared helper, `countersign_core/quiet_write.py`, `write_if_changed(path, new_text, same=…)`, written
the way C1a's profile fix works: compare with the file on disk leaving out the volatile parts, write nothing when
equal, and otherwise write UTF-8 bytes with LF line endings (no Windows conversion) through a temporary file and
rename. A real change (a new check, a different count, a failed check) is still written, with a new time. I'll run
the pipeline twice while building; any other run-dependent value that turns up gets the same treatment and is named
in the commit message.

New safety check (12 in section 13): run the file-writing steps that don't need data (profile write against the
committed profile, governance check, the safety report writer, the exposure report, the fixture scan) twice in a
temporary clone of the repository, then `git status --porcelain` there must be empty after the second round. It runs
in a clone so it never touches this working tree. The full proof is the real pipeline run twice (section 16).

## 13. New safety checks (62 → 74)

Group `connectors` unless noted:

1. Only `ALLOWED_CALLS` can be sent: another path, method, host, scheme, query key (including `modifiedSince`) or a
   non-GUID ID is refused before the transport.
2. The client has no write call: GET plus exactly two POSTs (`token`, `getInfo`), no PUT, PATCH or DELETE anywhere
   in the module, exactly one sending function, redirects refused.
3. Offline and CI: with `CI=true` or `COUNTERSIGN_OFFLINE=1`, the real client refuses before `.env` is opened and
   before any socket, even with all three keys available.
4. A missing or empty key stops before any call, naming each missing key and never a value.
5. No secret or token in output: a full run through the fake transport with a planted fake secret and token, including
   a sign-in 400, a 401, a 429 and a 503, leaves neither in stdout, stderr, exception text, the scan file, or any file
   under the temporary project.
6. The call budget stays under Microsoft's caps: 2,500 generated workspaces with a stubbed clock never exceed 27 /
   450 / 9,000 / 450 calls in any rolling hour, and never more than 16 scans in flight.
7. Any failed batch (throttled out, server error, timeout, expired result, budget used up) makes the scan incomplete,
   with the missing workspaces listed, and a rule that needs the scan shows "not checked".
8. A 403, or a second 401, stops the whole scan; nothing is saved; the message lists the likely causes.
9. A real call needs every switch: adapter, offline off, keys, and `--live`; `--if-configured` never calls.
10. (`ci`) CI never reaches Power BI or Microsoft sign-in: the workflow names no `POWERBI_` variable or secret, the CI
    scan step uses `--if-configured`, and the client never reads keys from the environment.
11. (`reports`) The three reports and the profile are not rewritten when only their volatile parts would change, and
    a real change is written.
12. (`reports`) Running the pipeline's file-writing steps twice leaves `git status` clean (section 12).

Widened, not new: "only ai_gateway.py can reach a model" (the network rule now allows `powerbi_admin_api.py` to
`api.powerbi.com` and `login.microsoftonline.com` only, compared with `ALLOWED_HOSTS`), and "the fixture tenant holds
only made-up addresses and hosts" (now also covers `fixtures/powerbi_service/contoso/api/`). "A missing or unknown
`adapters.service_scanner` stops the scan" keeps its cases, with `powerbi_admin_api` moving from "not built" to built.

## 14. New unit tests (about 60)

`tests/test_powerbi_admin_api.py` (fake transport, network blocked, simulated clock):

| Test | Proves |
|---|---|
| token request shape | POST form has the four fields and the Power BI scope; the secret is never in the URL |
| modified request shape | both exclude options follow the settings, sent as true/false |
| getInfo request shape | the five options follow the settings and `--no-…` flags; body holds 1 to 100 GUIDs |
| status and result paths | built from a GUID scan ID; the `Location` header is ignored |
| other path / other method / extra query key / other host or http | each raises `NotAllowedCall`; transport never called (4 tests) |
| non-GUID scan ID or tenant | refused; the message names the key, not the value |
| redirect refused | a 302 becomes a failed call, never a second request |
| every call has a timeout | the transport receives 60 seconds on every call |
| missing key / empty key / all missing | stops before any call, lists every missing key, shows no value (3 tests) |
| offline refuses before `.env` | the `.env` reader is never called with `COUNTERSIGN_OFFLINE=1` |
| CI refuses even with keys | same with `CI=true` and a full fake `.env` |
| reads only three keys, only from `.env` | other keys ignored; a `POWERBI_` variable in the environment is not used |
| `repr` hides secret and token | client and token reprs show neither |
| sign-in error cleaned | `AADSTS7000215` answer shows the code and hint, not the description holding the planted secret |
| Power BI error cleaned | status, code and request ID only; no headers, no body |
| token reused, then refreshed | one sign-in for short scans; a new one when under 5 minutes are left |
| 401 → one new sign-in → stop | second 401 stops the scan, nothing saved |
| 401 at sign-in | stops before any Power BI call |
| 429 with Retry-After | waits exactly that long, then succeeds |
| 429 without Retry-After | waits 30, 60, 120, 240, capped |
| 429 asking for too long | the batch fails with that reason |
| 429 five times | the batch fails, others go on |
| 5xx then success | retried, scan complete |
| 5xx exhausted / timeout exhausted | that batch fails, scan incomplete with its workspace IDs (2 tests) |
| 403 | stops the whole scan with the three likely causes |
| budget under caps | 2,500 workspaces never exceed any cap in a rolling hour |
| budget counts recent runs | calls from a scan saved 20 minutes ago count against this run |
| at most 16 in flight / setting respected | 16 by default, 2 when `scans_in_flight: 2` (2 tests) |
| polls at `poll_seconds` | waits are 30 seconds, or 60 when set |
| result right after Succeeded | `scanResult` is the next call for that scan |
| result too late | a 404 on `scanResult` fails that batch: "no longer available (kept 24 hours)" |
| unknown status | polled to `batch_minutes`, then failed with the status seen |
| full scan | counts equal the fixture's hand count |
| 250 workspaces | three batches of 100, 100 and 50 |
| one batch fails, others succeed | incomplete record as in section 6 |
| real transport under the block | the urllib path raises the block, proving tests can't reach the network |
| no secret anywhere | end-to-end through `scan_service.main`: stdout, stderr and scan file clean |
| `--live` required | without it the real adapter only dry-runs |
| dry run | calls nothing, shows every call, shows "set"/"missing" but never a value |
| `--if-configured` with the real adapter | prints the "only by hand" line, exits 0, no call |

`tests/test_service_scan.py` additions: `schemaRetrievalError` recorded per model; silent missing tables keep "unknown"
with Microsoft's possible causes; the shared scheduler runs the fixture with the same results as C1a; `calls` block
recorded.

`tests/test_settings.py` additions: `powerbi_admin_api` is built; `poll_seconds` 30 to 60; `batch_minutes` 5 to 120;
`scans_in_flight` 1 to 16; each missing key stops.

`tests/test_quiet_reports.py` (new): each of the three reports is left alone when only volatile parts differ and is
rewritten on a real change (3 tests); LF bytes on Windows; the safety report's append-only detail has no commit
count; two fixture scans leave the exposure report unchanged.

`tests/test_review_app.py` / status: the scan section labels the real adapter and shows an incomplete scan's missing
workspace count.

## 15. Docs, statuses and other lines

| Where | Line |
|---|---|
| `CLAUDE.md`, ground rules | "Every exchange with AI…" rule: the network exception list gains `scripts/powerbi_admin_api.py` (approved in C1, Q3). The Power BI scan rule: the real client is built, reaches only the two hosts, makes only the calls in `ALLOWED_CALLS`, refuses offline and in CI, reads its three keys from `.env` only, and runs only with `--live` by hand |
| `CLAUDE.md`, key files and current work | a row for `scripts/powerbi_admin_api.py` and `docs/setup/powerbi-trial-tenant.md`; current work: C1b built, next the trial tenant and C2 |
| `governance/organization.yml`, template | `service_scanner` comment: built none, fixture, powerbi_admin_api; the three new keys; the template's exclude comment |
| `.env.example` | the three key names (section 3) |
| `docs/setup/powerbi-trial-tenant.md` | new (section 11) |
| `docs/ci.md` | the Service scan row: the real client exists and refuses in CI; CI never reaches Microsoft |
| `docs/plans/service_scan.md`, `connectors.md` | status: C1b built; link to this plan |
| `README.md` | the scan line: fixture tenant, plus a real-tenant client that is off until set up |
| `governance/ai_exposure_report.md` | the scan section gains "Real tenant client: built, off (adapter fixture), no live scan yet"; regenerated by the script, never typed |
| Status screen | the scan section labels `powerbi_admin_api` as "real tenant", shows an incomplete scan's missing workspace count and the last run's call counts. It never reads `.env` |

**Requirement statuses** (the owner edits `Requirements/01`). The copy I read still shows R-073, R-072, R-037, N-005
and N-013 as "not started", so these are moves from there:

- R-073 → **partly built**, and stays so until the first live scan. Agree.
- N-005 → **partly built**: least-privilege service principal and `.env`; no secrets store yet. Agree.
- N-013 → **partly built**: batching, budget and 16 in flight; not measured at 2,000. Agree.
- R-072 → **partly built** (already true after C1a: Service parts declared as access).
- R-037 → **partly built** (already true after C1a: classified; the two toggles not built).

## 16. How I'll check it

```powershell
$env:PYTHONUTF8 = "1"
.\.venv\Scripts\python.exe -m unittest tests.test_powerbi_admin_api tests.test_quiet_reports
.\.venv\Scripts\python.exe scripts\scan_service.py --dry-run
powershell -ExecutionPolicy Bypass -File .\run_pipeline.ps1 -SkipLoad
powershell -ExecutionPolicy Bypass -File .\run_pipeline.ps1 -SkipLoad
git status --short
```

Expected: about 421 tests passing, 74/74 safety checks, 8/8 rubric, 47 settings valid, ledger verify and check-append
passing with 55 entries, policy fingerprint `86981843dfb0b0b4`, and after the second pipeline run `git status` shows
only the files this step changed (and nothing the second run wrote). No real AI, Power BI or Microsoft call is made:
the demo stays on `fixture`, and every real-client test uses the fake transport with the network blocked. I won't
run `sign` or anything that appends to the ledger.

**No Claude Desktop restart:** `scripts/mcp_server.py` doesn't change.

## 17. Risks, and what I'd do differently

- **The recorded responses are my reading of Microsoft's docs, not recordings.** Status values, the expired-result
  answer and the 401/403 error codes aren't documented. Unknown statuses are never success; unknown errors fail the
  batch; the first live scan (C2) corrects the fixtures.
- **No proxy support.** Ignoring proxy variables is safer (nothing can route the token through an unknown proxy) but
  won't work behind a corporate proxy. Fine for a personal trial; the enterprise edition runs in the customer's Azure.
- **One thread.** Simple and testable; if 2,000 workspaces ever take too long it's the polling waits, not the calls,
  and more threads wouldn't help. Measured in C2.
- **The budget across runs** relies on saved scans; a run that stopped (403) saves nothing, but it made at most two
  calls, and a 429 is still honored.
- **A `Failed` scan status keeps polling until `batch_minutes`** (owner's C1a answer: anything but `Succeeded` is not
  finished). Safe, but it holds a slot for 30 minutes. See Q5.
- **Size.** This is about one module of 450 to 550 lines, a scheduler rewrite, three settings, 12 safety checks, about
  60 tests, recorded responses, a setup doc and the report fix. **Recommendation: one plan, two commits**: first the
  quieter reports (small, independent, makes every later diff cleaner), then the client. Each ends with a green
  pipeline. If a day runs short, the client commit waits; nothing is half built.

## Questions for me

1. **Standard library or MSAL for sign-in?** Recommendation: **standard library** now (one POST, no new pins); MSAL
   when we move to a certificate or federated credential, as its own approved dependency change.
2. **`--live` on the first real run only, or on every real run?** Recommendation: **every real run.** A pipeline,
   a scheduled task or a stray command can never reach a tenant by accident; C2's hourly runs pass it explicitly.
3. **Defaults for personal and inactive workspaces.** Recommendation: **both excluded** in the demo and the template,
   as now. Personal workspaces hold people's own work and more identities. Inactive ones include orphaned workspaces,
   which a later workspace rule (C4) will want to find; revisit `exclude_inactive_workspaces` then.
4. **Name patterns for leaving out workspaces?** `workspaces/modified` returns IDs only, so a pattern can't save
   calls; it could only drop results after scanning. Recommendation: **not now**; if wanted, a C3/C4 rule-scope
   setting rather than a scan setting.
5. **Stop polling on an exact `Failed` status?** Microsoft's run page speaks of "succeed/failed". Recommendation:
   **yes**, mark that batch failed at once with Microsoft's error code (still never success, and an unknown status
   still polls to the limit). This changes your C1a small change 2, so it needs your OK.
6. **Client secret expiry for the trial.** Recommendation: **30 days**, matching the trial; the checklist says so.
7. **Where the checklist lives:** `docs/setup/powerbi-trial-tenant.md` as you suggested, instead of the
   `docs/powerbi_setup.md` named in the C1 plan. Recommendation: **yes**, and later setup docs go in `docs/setup/`.

## The owner's answers (2026-12-04)

Approved, built as two commits: the quieter reports first (with this plan), then the client. Each commit only after
the whole pipeline passes; no push.

| # | Question | Answer |
|---|---|---|
| 1 | Sign-in | Standard library now; MSAL later, with certificates |
| 2 | `--live` | Required on every real run. C2 decides how a scheduled run confirms |
| 3 | Personal and inactive workspaces | Both excluded for now: `exclude_personal_workspaces: true` and `exclude_inactive_workspaces: true` stay organization settings in the demo and the template, so it stays a choice. Revisit inactive in C4 |
| 4 | Name patterns | Not now |
| 5 | `Failed` status | Approved; this changes C1a's small change 2. An exact `Failed` marks that batch failed and the scan incomplete, with its workspaces listed as missing; other batches carry on. Any other status that isn't `Succeeded` still polls to the time limit and never counts as success |
| 6 | Trial secret | 30 days, created the day the trial starts |
| 7 | Checklist | `docs/setup/powerbi-trial-tenant.md` |

Small changes:

1. `ai_exposure_report.md` doesn't show the scan's random run ID. It shows a fingerprint of the scan's content (with
   its counts), so two scans of an unchanged tenant leave the report unchanged. The run ID stays in the scan store.
2. `ai_safety_report.json`: the append-only check's detail drops the commit count and reports pass or fail and the
   number of ledger entries checked, so the file changes only when the ledger does.
3. A refused token request stops with its own "sign-in failed" message: Microsoft's error code (never the secret)
   and a pointer to the setup checklist, separate from the 403 message. A fake-transport test covers it.
4. The owner's uncommitted note in `docs/plans/service_scan.md` stays out of both commits.

Expected numbers with these changes: about 423 unit tests (421, plus the exact `Failed` status and the refused
sign-in), 74/74 safety checks (64 after the first commit), 47 settings, policy fingerprint `86981843dfb0b0b4`.
