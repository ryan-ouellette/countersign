# Plan: Service rules with new calls (Connectors step C4b)

Status: **approved 2026-12-11**, with all 12 recommendations under "Questions for me" and the CLAUDE.md lines exactly
as quoted in sections 4 and 15. **Commit 1 is built** (the capture, the client changes, the `tenant/` fixture, setup 9g,
the Dec 11 to 12 record in `connectors.md`, the CLAUDE.md lines). **Commit 2 is built** (the baseline, R-070, and the
tenant settings rulebook, R-083: `countersign_core/tenant_rules.py`). **Commit 3 is built** (connection names, gateways,
capacities, pipelines, apps, the reserved security groups line: `countersign_core/capture_rules.py`; app copies; the
Status screen's "Tenant capture" line).

Build notes, commit 1:

- A missing part has no count at all, not 0 (a 0 reads as "none found"); the summary says "not captured".
- The core never imports the network client: a refusal from it (a 403, a refused sign-in) is a
  `service_scan.Refused`, which the capture turns into a missing part with its reason.
- `api/responses.json` gained the Fabric entries in its hand-written layout; a tenant answer names its file in
  `tenant/` (`body_from`) instead of repeating it, and the fake transport serves each page from that file.
- The capture signs in for Power BI first, so a wrong secret stops everything at once; a refused Fabric sign-in marks
  only the three Fabric parts missing and is not asked again in that run.

Build notes, commit 2:

- The rules live in their own module, `countersign_core/tenant_rules.py`; `service_rules.py` turns its rows into
  findings under "(tenant)", so `--rules`, the Status screen and `expected_rules.json` carry them with the rest. A scan
  that can't be judged doesn't stop them, and doesn't hide a tenant settings failure in the roll-up.
- Setting names from the owner's `--setting-names` (2026-12-12, 188 settings): the demo rulebook uses `PublishToWeb`,
  `ExportToExcelSetting` and `CertifyDatasets`, and the fixture's print setting is renamed to Microsoft's `Printing`
  ("Print dashboards and reports").
- The fixture's shapes, corrected from the owner's `--tenant --compare-fixture` of the test d capture (`...c72ebb`,
  2026-12-13, `Requirements/c4b-tenant-compare-fixture-c72ebb.txt`), like C2's commit 4, with made-up values:
  `connectionRecency` carries all five of Microsoft's times (the scanner's own `my...` ones null, `lastBoundDateTime`
  null on a connection never bound); each Power BI answer (capacities, pipelines, apps, app users) has
  `@odata.context`, which Microsoft documents and the capture never saves (only `value`'s items are kept); capacities
  and apps carry a `users` list and app users a `userType`, none of which Microsoft documents (the trial tenant's lists
  were empty, so the capture restricts each list whole; `userType` is restricted with the rest of the user); a pipeline
  with no description has no `description` key. `field_names.json` gains `@odata.context` and `userType`, with where
  each was seen, and `scan_shape.WORD` accepts the `@odata.` prefix only (never an address). The tenantSettings answer's
  second top-level list (same items as `value`) is not documented by Microsoft, so its name isn't added: it stays
  `(unlisted key)`, and the capture reads `value` only. Fixture-only paths stay (Microsoft's documented shapes the trial
  tenant didn't return: excluded groups, gateways, capacity admins' items). Error answers stay Microsoft's documented
  shapes. The capture fingerprint moves once for the rename and this correction together.
- The fixture's `tenant/baseline.json` has one of each change kind, so `service.tenant.baseline` shows 5 failed, 4
  passed (one with a "new since" note) and one tenant row for the removed setting: 13 new rows in
  `expected_rules.json` (89 in all), not the "about 10" of section 13.
- A setting in the baseline but no longer returned is counted on one tenant row (passed with a note, or failed with
  `removed_settings: fail`); with a partial part that row is not checked, since a missing page can't be told from a
  removed setting.
- `service.tenant.settings` has no `enabled` switch, as section 8's YAML: `expected: []` is "nothing to check". Only
  code can switch it off (the safety check that switches every rule off still covers it).
- "Judged as of its own time" applies to the capture named with `--tenant-run`; `--rules RUN_ID` on a scan works as
  in C3.
- `--rules --tenant-run RUN_ID` shows **only** the tenant settings rules, under their own heading and roll-up line
  ("Tenant settings: ..."), and reads no scan. The owner's first replay printed the fixture scan's Service rules and
  the real capture's tenant rules under one "Tenant: failed", which reads as one tenant; separate headings would still
  invite that. `--tenant-run` with a scan RUN_ID or `--expect-fixture` is refused. `--rules` alone is unchanged (the
  scan and capture of the configured adapter).
- A capture's run ID may be given as its last six characters (`--tenant --show`, `--set-baseline`, `--setting-names`,
  `--compare-fixture`, `--rules --tenant-run`); two matches are refused.
- The Status screen already lists the two new lines (a "Tenant settings" group, from `RULE_GROUPS`); its "Tenant
  capture" line stays in commit 3.

Build notes, commit 3:

- The eight new lines live in `countersign_core/capture_rules.py`; `service_rules.py` turns its rows into findings under
  "(connections)", "(gateways)", "(capacities)", "(pipelines)" and "(apps)" (the reserved line under "(tenant)"). 25
  rule lines in seven Status groups; `expected_rules.json` gains 17 rows (106 in all).
- Reserved lines (`service.report.visuals`, `service.security_groups`) show "not built", are listed apart and are left
  out of the roll-up, which says so ("Tenant: failed (2 reserved checks not built: not counted)"). Every other not
  checked still counts; a safety check proves both.
- **App copies** (owner's test d, Dec 13): publishing an app put an "[App] ..." copy of each report in the scan, so the
  report rules counted it twice. Microsoft's `WorkspaceInfoReport` documents `appId` ("returned only if the report
  belongs to an app") and `originalReportId` ("the actual report ID when the workspace is published as an app"), and
  says app reports start with "[App]". A report with `appId` or `originalReportId` whose `originalReportId` names another
  report in the same workspace is an app copy: R-081 (separation) and R-082 skip it, and one count line says "App copies
  of reports not judged separately: N". The name prefix alone never counts, and a copy whose original isn't in the scan
  is judged. The fixture gains "[App] Sales Overview" in Sales Analytics (the scan fingerprint moves from 39e8a220b1d9
  to 89f04229460e); no existing row changes.
- **People found** (test d counted 3 for one person): the capture's count now joins a person's forms that can be matched
  safely in memory (graph ID, identifier, email address, ignoring case; a display name never), recomputed from the saved
  capture, so older captures count again correctly. Chosen over renaming the count to "person mentions", which would be
  accurate but useless for the question "how many people". A publisher given only by display name can't be joined, so
  the d capture may still show 2. The fixture stays 7 people, 7 groups; the capture fingerprint doesn't move.
- `--rules --tenant-run` stays tenant-only (no rule on a scan is run, shown or counted; heading "Tenant capture rules
  only", roll-up "Tenant capture rules: ..."), but pipeline stages, an app's workspace and the two count lines look
  workspaces up in the saved scan of the **same adapter and tenant** nearest the capture, within
  `service_scan.full_scan_every_hours` either side, and the output names it. Commit 2's "reads no scan" no longer holds
  for these lookups; a scan of another tenant is never used, so fixture and real results still never mix. Plain
  `--rules` uses the scan being judged only if it is of the capture's tenant.
- Connection names: a connection's target becomes the same key as a scan's data source (`source_key.source_of_connection`)
  and is matched against `connections.environments`. A cross-check that every `names.patterns` environment appears in
  the map was tried in `check_settings.py` and dropped: it refused settings the C4a tests rely on; an environment with
  no source simply never matches.
- `service.capacity.admins`: an empty admins list is **not checked** ("Microsoft listed no admins for this capacity
  (trial capacities may not report them)"), not failed: every capacity has at least one admin, so an empty list means
  Microsoft didn't report them (the owner's trial capacity on `c72ebb`). A non-empty list below `min_admins` still
  fails. Section 10's "expect 1 failed (1 admin: you)" assumed Microsoft would list the admin.

Parent plan: `docs/plans/connectors.md` (C4b row). Outline approved in principle: section 11 of
`docs/plans/service_rules_second_set.md`. Builds on C1b (`service_scan_client.md`: the real client, allow-list, sign-in,
budget, fake transport), C1c (`service_scan_identities.md`: identity patterns), C2 (`service_scan_changed.md`,
`service_scan_fixture.md`: answer shapes, `--compare-fixture`, `tenant_key`), C3 and C4a (the rule runner, "not checked").
Requirements: R-079 (names half), R-070, R-083. Still applying: R-072, R-037, principle 4, decision N11.

## In one paragraph

C4b adds seven read-only Microsoft calls: tenant settings, named connections and gateways on the Fabric host
(`api.fabric.microsoft.com`), and capacities, deployment pipelines, apps and app users on the Power BI host. They go
through the same client module (`scripts/powerbi_admin_api.py`), which gains the Fabric host (GET only), a second token
scope and per-minute budgets. **Commit 1 is capture only**: `scan_service.py --tenant` saves what those calls return to
the git-ignored `scans/tenant/`, records each answer's shape, and compares it with a small made-up fixture. Your live
tests all need only commit 1: every capture you take before Jan 5 is kept, and the rules in commits 2 and 3 can then be
run **on those saved captures** after the tenant is gone, with no Microsoft call. Commit 2 adds the tenant settings
baseline (R-070) and the tenant settings rulebook (R-083). Commit 3 adds connection names (R-079), capacities, pipelines,
apps and gateways (R-083), the reserved security groups line, the Status screen and the docs. The policy fingerprint
stays `86981843dfb0b0b4` and the scan content fingerprint stays `39e8a220b1d9` in all three commits.

## 0. Where things stand (checked 2026-12-11)

- `git log`: HEAD is `749187f` (C4a, commit 2), then `ff6b81e` (C4a, commit 1) and `b3fcddf` (Dec 9 record), as you
  said. `git status -sb`: `main...origin/main`, so everything is pushed.
- `git status`: one modified file, ` M docs/plans/service_scan.md` (your note: 6 added lines). **I won't touch it**; every
  commit stages named files only. `governance/organization.yml` is unchanged (on `fixture`).
- The committed `ai_safety_report.json` says **100/100**. I took 744 tests, 8/8 rubric, policy fingerprint
  `86981843dfb0b0b4` and scan content fingerprint `39e8a220b1d9` from your message and the C4a build notes; I didn't run
  the pipeline for this plan (it rewrites reports) and will run it first thing when building.
- **A name already taken:** `fixtures/powerbi_service/contoso/tenant_settings.json` exists since C1a, and means something
  else (which admin API settings the fixture tenant has on, so the fixture scanner leaves parts out). The new fixture
  answers go in their own folder, `fixtures/powerbi_service/contoso/tenant/`, so nothing is renamed.
- I haven't opened `scans/` or `.env`. Every search I ran named its folders.

## 1. What Microsoft says (checked 2026-12-11, with links), and where you were wrong

| What | Call | Service principal | Limit | Paging |
|---|---|---|---|---|
| Tenant settings | `GET https://api.fabric.microsoft.com/v1/admin/tenantsettings` ([List Tenant Settings](https://learn.microsoft.com/en-us/rest/api/fabric/admin/tenants/list-tenant-settings)) | yes: "Fabric administrator or authenticate using a service principal" | "Maximum 25 requests per minute" | `continuationToken` |
| Named connections | `GET https://api.fabric.microsoft.com/v1/connections` ([List Connections](https://learn.microsoft.com/en-us/rest/api/fabric/core/connections/list-connections)) | yes | 50 a minute (plus Fabric's 500 a minute for all platform calls) | `continuationToken` |
| Gateways | `GET https://api.fabric.microsoft.com/v1/gateways` ([List Gateways](https://learn.microsoft.com/en-us/rest/api/fabric/core/gateways/list-gateways)) | yes | 50 a minute | `continuationToken` |
| Capacities | `GET https://api.powerbi.com/v1.0/myorg/admin/capacities` ([Get Capacities As Admin](https://learn.microsoft.com/en-us/rest/api/power-bi/admin/get-capacities-as-admin)) | yes | 200 an hour | none documented |
| Deployment pipelines | `GET …/admin/pipelines?$expand=users,stages&$top=&$skip=` ([Get Pipelines As Admin](https://learn.microsoft.com/en-us/rest/api/power-bi/admin/pipelines-get-pipelines-as-admin)) | yes | 200 an hour | `$top` 1 to 5000, `$skip` "to fetch results beyond the first 5000" |
| Apps | `GET …/admin/apps?$top=&$skip=` ([Get Apps As Admin](https://learn.microsoft.com/en-us/rest/api/power-bi/admin/apps-get-apps-as-admin)) | yes | 200 an hour | `$top` required (no maximum stated), `$skip` |
| App users | `GET …/admin/apps/{appId}/users` ([Get App Users As Admin](https://learn.microsoft.com/en-us/rest/api/power-bi/admin/apps-get-app-users-as-admin)) | yes | 200 an hour | none documented |

What the answers hold (documented fields only):

- **Tenant settings:** `settingName`, `title`, `enabled`, `canSpecifySecurityGroups`, `enabledSecurityGroups` and
  `excludedSecurityGroups` (each `graphId`, `name`), `delegateToCapacity`, `delegateToDomain`, `delegateToWorkspace`,
  `tenantSettingGroup`, `properties` (`name`, `type`, `value`; types `FreeText`, `Url`, `Boolean`,
  `MailEnabledSecurityGroup`, `Integer`, and "additional … types may be added over time"). The sample answer names
  `AdminApisIncludeDetailedMetadata`, `DatamartTenant` and **`CertifyDatasets` (title "Certification")**.
- **Connections:** `id`, `displayName`, `gatewayId`, `connectivityType` (ShareableCloud, PersonalCloud,
  OnPremisesGateway, OnPremisesGatewayPersonal, VirtualNetworkGateway, StreamingVirtualNetworkGateway, Automatic, None;
  "more may be added"), `connectionDetails` (`type`, `path`), `credentialDetails` (`credentialType`,
  `connectionEncryption`, `singleSignOnType`, `skipTestConnection`), `connectionRecency` (five dates), `privacyLevel`,
  `myRole`, and on cloud connections `allowConnectionUsageInGateway`, `allowUsageInUserControlledCode`.
- **Gateways:** `id`, `type` (OnPremises, OnPremisesPersonal, VirtualNetwork, StreamingVirtualNetwork), `displayName`
  (not on personal gateways), `version`, `numberOfMemberGateways`, `loadBalancingSetting`, `allowCloudConnectionRefresh`,
  `allowCustomConnectors`, `publicKey`; virtual network ones `capacityId`, `virtualNetworkAzureResource`
  (subscription, resource group, network, subnet), member counts.
- **Capacities:** `id`, `displayName`, `admins` (**a plain list of strings**), `sku`, `state` (Active, Provisioning,
  ProvisionFailed, Suspended, Deleting, Deleted, Invalid, UpdatingSku, and two marked unsupported), `region`,
  `capacityUserAccessRight`, `tenantKeyId`.
- **Pipelines:** `id`, `displayName`, `description`, `stages` (`order`, `workspaceId` and `workspaceName` only when a
  workspace is assigned), `users` (`identifier`: a UPN for a user, else an object ID; `accessRight`: Admin only;
  `principalType`: None, User, Group, App).
- **Apps:** `id`, `name`, `description`, `publishedBy` (a person), `lastUpdate`, `workspaceId`; no users. **App users:**
  `displayName`, `emailAddress`, `identifier`, `graphId`, `principalType`, `appUserAccessRight`.

Corrections to what we had:

1. **The Fabric setting has a new name: "Service principals can call Fabric public APIs"**
   ([Developer settings](https://learn.microsoft.com/en-us/fabric/admin/service-admin-portal-developer);
   [Identity support](https://learn.microsoft.com/en-us/rest/api/fabric/articles/identity-support) still says "can use
   Fabric APIs"). Microsoft says it "is enabled by default for new customers", and the service principal "must be
   included in an allowed security group". So on the trial tenant it may already be on for the whole organization. Test
   a checks that first and changes nothing if it is.
2. **The Fabric token scope isn't stated** on any page read. The quickstart writes delegated scopes as
   `https://api.fabric.microsoft.com/Workspace.ReadWrite.All`; for client credentials the matching form is
   **`https://api.fabric.microsoft.com/.default`**. That is my reading, not Microsoft's words. If it's wrong, the
   Fabric sign-in is refused, the three Fabric parts show as missing with Microsoft's AADSTS code, and the Power BI
   parts are still captured (section 4). Test a proves it.
3. **Whether tenant settings also needs "Service principals can access read-only admin APIs" isn't stated.** The
   read-only page ([Enable service principal authentication for admin APIs](https://learn.microsoft.com/en-us/fabric/admin/enable-service-principal-admin-apis))
   lists Power BI admin APIs only and doesn't mention tenant settings. The scanner's group is already in that setting, so
   either way test a needs no new setting beyond the Fabric one. If it answers 403, that part is missing with the
   likely causes listed.
4. **Capacity admins are plain text**, not principals with a type. So "capacity admins are groups" can't be checked:
   a group can't be told from a person in a string. The capacity rule counts admins only (section 9).
5. **Settings take effect** with no stated delay on these pages (only one unrelated setting says "10 to 20 minutes"). The
   setup doc keeps "wait 15 minutes" as our practice, not Microsoft's promise.
6. **`settingName` values aren't listed** in the tenant settings index; only `CertifyDatasets` is confirmed (from the
   API page's sample). Names like `PublishToWeb` are guesses until your capture confirms them (section 7, question 3).
7. **Capacities, pipelines and apps carry the C1b rule word for word:** the app "must not have any admin-consent
   required permissions for Power BI". Nothing in C4b adds a permission.
8. **Fabric throttling** ([Throttling](https://learn.microsoft.com/en-us/rest/api/fabric/articles/throttling)): a
   60-second window, "Always honor the Retry-After response header". Two kinds of 429: `RequestBlocked` (with
   Retry-After) and `CapacityLimitExceeded` (none; back off). Paging
   ([Pagination](https://learn.microsoft.com/en-us/rest/api/fabric/articles/pagination)): pass `continuationToken` as a
   query parameter; on the last page it is "removed … or appear[s] as null".

Unchanged: connections and gateways are "only what the caller has permission for"; security group members need
Microsoft Graph with an admin-consent permission, so they stay out ("not checked: needs directory access").

## 2. Expected numbers, per commit

| What | Today | After commit 1 | After commit 2 | After commit 3 |
|---|---|---|---|---|
| Unit tests | 744 | about **805** (+60) | about **845** (+40) | about **905** (+60) |
| AI safety checks | 100/100 | **105/105** | **107/107** | **109/109** |
| Rubric | 8/8 | 8/8 | 8/8 | 8/8 |
| Policy fingerprint | `86981843dfb0b0b4` | same | same | same |
| Scan content fingerprint | `39e8a220b1d9` | same | same | same |
| Capture content fingerprint (new) | none | **new value, stated in commit 1** | **moves once**: the fixture is corrected to your capture's shapes | same as commit 2 |
| Service rule lines | 15 | 15 | 17 | 25 (two of them reserved) |
| `expected_rules.json` rows | 76 | 76 | about 86 | about 105 |

Exact test numbers are given before each commit, as in C4a.

- **Policy fingerprint:** stays. It covers `ai_policy.yml` and the `sensitivity:` block only; the new settings sit in
  `service_scan`-like and `service_rules:` blocks the policy doesn't read.
- **Scan content fingerprint:** stays. No fixture scan file changes: pipelines and apps point at workspaces the fixture
  scan already has, and connections point at its existing servers.
- **Capture content fingerprint:** the same idea as the scan's: a hash of the fixture capture's content, printed by the
  pipeline step, so a change to the fixture answers is visible.

## 3. The commits and their order

Your order, with one change: **the live tests need only commit 1**, because commits 2 and 3 can judge any saved capture
(`--rules RUN_ID`). That takes the rules off the tenant's clock entirely.

| Commit | What | Days | Can wait past Jan 5? |
|---|---|---|---|
| 1. Capture only | Client: the Fabric host, the second scope, seven calls, per-minute budgets, paging. `scan_service.py --tenant` (capture, `--dry-run`, `--list`, `--show`, `--compare-fixture`, `--setting-names`). `countersign_core/tenant_capture.py` (parts, classification, store, pruning). The fixture's `tenant/` folder and recorded answers; `field_names.json` gains the new fields. `tenant_capture:` settings block (demo and template). The pipeline step. CLAUDE.md ground rules (third host; git grep). Setup section 9g. The Dec 11 to 12 record in `connectors.md`. Tests, safety checks 101 to 105. **No rules.** | 2 (Dec 14 to 16) | **No.** It must be in your hands by about Dec 17 |
| 2. Tenant settings | Fixture corrected to your capture's shapes and setting names. Baseline command and file. `service.tenant.baseline` (R-070) and `service.tenant.settings` (R-083), with the rulebook. Tests, safety checks 106, 107 | 1 | **Yes**, nothing lost: it runs on saved captures |
| 3. Everything else | `service.connections.names` (R-079), `service.capacity.state`, `service.capacity.admins`, `service.pipeline.users`, `service.pipeline.stages`, `service.app.users`, `service.gateway.setup` (R-083), the reserved `service.security_groups` line, the roll-up change for reserved lines, the Status screen, `docs/service_rules.md`, template, README, CLAUDE.md current-work paragraph. Tests, safety checks 108, 109 | 1.5 to 2 | **Yes**, the same way |

What you'd lose by finishing 2 and 3 after Jan 5: only a run of the rules **against the live tenant**. The replay on your
saved captures gives the same answers from the same data. What you can't do after Jan 5 is take a new capture, so test
c's three captures (section 13) are the ones that matter.

## 4. The client and the network

**Same module**, `scripts/powerbi_admin_api.py`, as recommended in C4a: one `_send()`, one allow-list, one place the
transport is called, one fake transport. Its docstring becomes "the Microsoft read-only client".

### The allow-list after commit 1

```python
POWERBI_SCOPE = "https://analysis.windows.net/powerbi/api/.default"
FABRIC_SCOPE = "https://api.fabric.microsoft.com/.default"
ALLOWED_HOSTS = ("login.microsoftonline.com", "api.powerbi.com", "api.fabric.microsoft.com")
FABRIC = "api.fabric.microsoft.com"
PBI_ADMIN = "/v1.0/myorg/admin"

ALLOWED_CALLS = {
    # today's five, unchanged except that each now names its scope
    "token":          Call("POST", "login.microsoftonline.com", "/{id}/oauth2/v2.0/token", body="form", scope=None),
    "modified":       Call("GET", "api.powerbi.com", ADMIN + "/modified", {...as today...}, scope="powerbi"),
    "getInfo":        Call("POST", "api.powerbi.com", ADMIN + "/getInfo", {...}, body="workspaces", scope="powerbi"),
    "scanStatus":     Call("GET", "api.powerbi.com", ADMIN + "/scanStatus/{id}", scope="powerbi"),
    "scanResult":     Call("GET", "api.powerbi.com", ADMIN + "/scanResult/{id}", scope="powerbi"),
    # new in C4b: every one GET, no body
    "tenantSettings": Call("GET", FABRIC, "/v1/admin/tenantsettings", {"continuationToken": "continuation"}, scope="fabric"),
    "connections":    Call("GET", FABRIC, "/v1/connections",          {"continuationToken": "continuation"}, scope="fabric"),
    "gateways":       Call("GET", FABRIC, "/v1/gateways",             {"continuationToken": "continuation"}, scope="fabric"),
    "capacities":     Call("GET", "api.powerbi.com", PBI_ADMIN + "/capacities", {}, scope="powerbi"),
    "pipelines":      Call("GET", "api.powerbi.com", PBI_ADMIN + "/pipelines",
                           {"$expand": "exactly:users,stages", "$top": "int:1-5000", "$skip": "int:0-1000000"}, scope="powerbi"),
    "apps":           Call("GET", "api.powerbi.com", PBI_ADMIN + "/apps",
                           {"$top": "int:1-5000", "$skip": "int:0-1000000"}, required=("$top",), scope="powerbi"),
    "appUsers":       Call("GET", "api.powerbi.com", PBI_ADMIN + "/apps/{id}/users", {}, scope="powerbi"),
}
```

- `Call.query` becomes a map from each allowed key to **what its value may be**: `bool` (today's `true`/`false`),
  `since` (today's modifiedSince check), `int:A-B`, `exactly:TEXT`, or `continuation`. Anything else is refused, as now.
- **`continuation`**: allowed only when the value is **exactly the `continuationToken` the previous page of the same call
  in this run returned** (the client remembers it in memory), at most 4,096 characters of URL-safe text. A made-up or
  replayed token is refused before sending. `continuationUri` is never followed (it is a full URL; we build our own).
  Neither is ever saved or printed.
- **The sign-in form** may carry `POWERBI_SCOPE` or `FABRIC_SCOPE`, nothing else.
- **`self_check()`** (run before `.env` is read) now asserts: methods are exactly 10 GET and 2 POST; the POSTs are
  `token` and `getInfo`; every Fabric call is GET; each call's host matches its scope (`powerbi` on `api.powerbi.com`,
  `fabric` on `api.fabric.microsoft.com`, `token` only on the sign-in host); only `modified` takes a time; only the three
  Fabric calls take a continuation.

Refused examples (each a test, several a safety check):

```
POST api.fabric.microsoft.com/v1/admin/tenantsettings/PublishToWeb/update   -> not in ALLOWED_CALLS. Nothing was sent.
GET  api.fabric.microsoft.com/v1/workspaces                                  -> not in ALLOWED_CALLS. Nothing was sent.
GET  api.fabric.microsoft.com/v1/connections?continuationToken=<not the last one>  -> continuationToken isn't the one the previous page returned. Nothing was sent.
GET  api.powerbi.com/v1.0/myorg/admin/apps                                   -> $top is required for apps. Nothing was sent.
GET  api.powerbi.com/v1.0/myorg/admin/pipelines?$expand=users,stages,artifacts -> $expand must be users,stages. Nothing was sent.
GET  graph.microsoft.com/v1.0/groups/…/members                               -> host not allowed. Nothing was sent.
```

### Two tokens

- `self._tokens: dict[str, _Token]`, keyed `powerbi` and `fabric`, in memory only; `_Token.__repr__` stays
  `"_Token(hidden)"`; `secrets()` returns the secret and **both** tokens, so `scrub()` and `scan_store.save`'s secret
  check cover both.
- `_send(name, …)` asks `_bearer(call.scope)`, so a call can only ever carry its own host's token. Each token is
  renewed 5 minutes before it expires, separately. Microsoft's time comes from whichever sign-in answered last.
- **Sign-in failures:** the first sign-in (Power BI) refused means the secret or tenant is wrong: the whole capture
  stops, as today. The Fabric sign-in refused after the Power BI one worked means the Fabric scope or setting is the
  problem: the three Fabric parts are missing, with the AADSTS code and the likely causes; the Power BI parts carry on.

### Retries, per host

Unchanged in shape: 429 waits for `Retry-After` (seconds or an HTTP date, capped at 600 s), else backs off 30, 60, 120,
240 s (capped at 300); 5 tries then that part fails; 5xx and timeouts retry after 10, 30, 60 s. New: on the Fabric host a
429 whose body says `CapacityLimitExceeded` has no Retry-After and always backs off. Messages say which host: "Fabric
asked us to slow down (429 on connections) …".

### The call budget per run

`CallBudget` gets a window per call instead of one rolling hour:

| Call | Microsoft | Our budget (10% under) | Window |
|---|---|---|---|
| tenantSettings | 25 a minute | 22 | 60 s |
| connections, gateways | 50 a minute each | 45 each | 60 s |
| (all Fabric platform calls) | 500 a minute | 450 together | 60 s |
| capacities, pipelines, apps, appUsers | 200 an hour each | 180 each | 3600 s |
| today's scanner calls | as today | as today | 3600 s |

Calls recorded in the last hour by saved scans **and** saved captures count together (`prior_calls_from` reads both
stores), so a capture right after a scan can't double up. Page limits (section 5) keep a real run far under every budget:
on the trial tenant a capture is about 9 calls.

### Offline and CI

Unchanged and reused: `connect()` refuses in offline mode and CI (`CI`, `TF_BUILD`, `COUNTERSIGN_OFFLINE`) **before
`.env` is read**; the transport refuses again; no proxy, no redirects. The tenant capture builds its client with the same
`connect()`, so it inherits all of it. No new `.env` key: the same three `POWERBI_` values sign in to both scopes.

### Safety checks that prove it (commit 1)

Extended:
- "only `ai_gateway.py` can reach a model": `NON_AI_NETWORK["powerbi_admin_api.py"]` becomes the three hosts; the check
  that `ALLOWED_HOSTS` equals that set stays. New in it: **no script names `graph.microsoft.com`** (or
  `graph.windows.net`) anywhere.
- "the real client sends only calls in ALLOWED_CALLS": the refused examples above, plus a full fake capture uses only
  allow-listed calls and hosts.
- "the real client has no write call": exactly 10 GET and 2 POST; every Fabric call GET; still no PUT, PATCH or DELETE
  in the source; one sending function.

New (101 to 105):
1. **Each call carries only its own host's token**: through the fake transport, every Fabric request has the Fabric
   token, every Power BI request the Power BI one, the sign-in host none; neither token appears in any saved capture,
   printed line or note.
2. **Paging can't run away or be steered**: a fake that always returns another `continuationToken` stops at the page
   limit with the part marked partial; a token not returned by the previous page is refused before the transport.
3. **A tenant capture never saves `credentialDetails`, `publicKey`, a continuation token or a token**, and saves only in
   the git-ignored `scans/tenant/` (it refuses a folder git doesn't ignore).
4. **A failed call is a missing part, never an empty list**: 403, 401 twice, 429 five times, 5xx, a Fabric sign-in
   refusal, and a non-JSON answer each give `missing` with a reason, and the capture is incomplete.
5. **The tenant capture step runs only `--if-configured` in the pipeline and in CI, never `--live`.**

### The CLAUDE.md ground rule (for your approval with the plan)

Before:

> **Every exchange with AI goes through `scripts/ai_gateway.py`.** No other script may name a model endpoint or import a
> network library. `scripts/check_ai_safety.py` enforces this; the only exceptions are `scripts/load_fec.py`, which may
> reach www.fec.gov, and `scripts/powerbi_admin_api.py` (the Power BI scan), which may reach `api.powerbi.com` and
> `login.microsoftonline.com` only.

After:

> **Every exchange with AI goes through `scripts/ai_gateway.py`.** No other script may name a model endpoint or import a
> network library. `scripts/check_ai_safety.py` enforces this; the only exceptions are `scripts/load_fec.py`, which may
> reach www.fec.gov, and `scripts/powerbi_admin_api.py` (the Power BI scan and the tenant capture), which may reach
> `api.powerbi.com`, `api.fabric.microsoft.com` (GET only) and `login.microsoftonline.com` only. Nothing calls Microsoft
> Graph.

And in "The Power BI Service scan only reads", before: "makes only the calls in its `ALLOWED_CALLS` (sign-in plus the four
scanner calls; no write call)". After: "makes only the calls in its `ALLOWED_CALLS` (sign-in, the four scanner calls and,
from C4b, seven read-only tenant calls: tenant settings, connections, gateways, capacities, pipelines, apps, app users;
no write call)". Plus one sentence: "The tenant capture (`scan_service.py --tenant --live`) saves to the git-ignored
`scans/tenant/`; it never saves credential details, and security group names and IDs, capacity admins, pipeline and app
users and app publishers are restricted."

## 5. The capture command

**Recommendation: `scan_service.py --tenant`**, not a new script. It already owns the adapter choice, `--live`,
`--dry-run`, the run lock, offline handling, `--list`, `--show`, `--compare-fixture` and `--rules`. The logic goes in a
new plain module, `countersign_core/tenant_capture.py` (no network, no Streamlit, nothing from the AI side), so
`scan_service.py` only parses options. **It runs on its own**, never inside a Service scan: a failed capture can't touch
a scan, and a scan isn't slowed. The adapter is `adapters.service_scanner` (fixture or `powerbi_admin_api`); no new
adapter key.

```
python scripts/scan_service.py --tenant --dry-run        the calls a real capture would make; none made, .env keys named set/MISSING only
python scripts/scan_service.py --tenant --live           capture the real tenant (you only)
python scripts/scan_service.py --tenant                  with the fixture adapter: capture the made-up tenant
python scripts/scan_service.py --tenant --list           saved captures, newest first
python scripts/scan_service.py --tenant --show RUN_ID    one capture's summary
python scripts/scan_service.py --tenant --compare-fixture [RUN_ID]   shapes against the fixture: paths, types, counts
python scripts/scan_service.py --tenant --setting-names [RUN_ID]     Microsoft's setting catalogue (question 3)
python scripts/scan_service.py --tenant --if-configured  for the pipeline: fixture captures, the real adapter says "by hand only"
```

What `--tenant --live` prints (counts only; example with made-up numbers):

```
Tenant capture, adapter powerbi_admin_api (real tenant, read only)
Run 20261218T200102Z-powerbi_admin_api-1a2b3c: complete (2026-12-18T20:01:02Z to 20:01:09Z)
Captured: tenant settings 152, connections 0 (shared with the scanner only), gateways 0 (shared with the scanner only),
          capacities 1, pipelines 0, apps 0, app users 0 (of 0 apps)
Missing parts: none. Partial parts: none
People found: 1 (classified restricted). Groups found: 0. Values with a person inside text: 0
Never saved: credential details removed from 0 connections; public keys removed from 0 gateways
Calls: sign-in 2 (Power BI 1, Fabric 1), tenantSettings 1, connections 1, gateways 1, capacities 1, pipelines 1, apps 1
Nothing was sent to AI. Saved in scans/tenant/ (git-ignored).
```

A missing part:

```
Missing parts: tenant settings (403 on tenantSettings, error code Forbidden, request ID 3f2…). Likely causes:
  1. "Service principals can call Fabric public APIs" is off, or not applied to the scanner's security group.
  2. The call may also need "Service principals can access read-only admin APIs" for this group.
  Settings can take a while to apply: wait and run again. See docs/setup/powerbi-trial-tenant.md, 9g.
Run ...: INCOMPLETE. Every rule that needs tenant settings shows "not checked" on this capture.
```

**Parts.** Seven parts, each switched in settings (all on): `tenant_settings`, `connections`, `gateways`, `capacities`,
`pipelines`, `apps`, `app_users`. Each ends `present`, `partial` (with why: page limit reached, some app-user calls
failed or over the limit) or `missing` (with why: not requested, sign-in refused for its host, 401 twice, 403, throttled
five times, server errors, not JSON). `complete` means every requested part is present. **A failed part never stops the
others** (only the first sign-in failing does, since nothing could work), and a missing part is never saved as an empty
list.

**Paging.**
- Fabric calls: follow `continuationToken` until it is absent or null; at most `tenant_capture.max_pages` pages per call
  (default 50; 1 to 500). Reaching it: the part is `partial`, "stopped after 50 pages".
- Pipelines and apps: `$top=1000` and `$skip` in steps of 1000 until a page returns fewer than 1000, at most `max_pages`.
  (Pipelines allow up to 5000; 1000 keeps answers small and is the same for both.)
- App users: one call per app, at most `tenant_capture.max_app_user_calls` (default 100; 0 to 1000); apps past that are
  counted, and the part is `partial`, "users read for 100 of 140 apps".
- Capacities: one call; no paging is documented.

**What it saves** (`scans/tenant/RUN_ID.json`, written whole, then renamed, as scans are):

```json
{"capture_format": 1, "run_id": "…", "adapter": "powerbi_admin_api", "tenant_key": "a1b2c3d4e5f6",
 "started_at": "…", "finished_at": "…", "server_started_at": "…", "complete": true,
 "parts": {"tenant_settings": {"state": "present", "pages": 1}, "connections": {"state": "present", "pages": 1}, "…": {}},
 "counts": {"tenant_settings": 152, "connections": 0, "…": 0, "people": 1, "groups": 0, "people_in_text": 0},
 "removed": {"credentialDetails": 0, "publicKey": 0},
 "calls": {"counts": {"…": 1}, "at": {"…": ["…"]}},
 "responses_seen": {"tenantSettings": {"statuses": [200], "headers": ["…"], "fields": {"value/settingName": "text"}}},
 "data": {"tenant_settings": [], "connections": [], "gateways": [], "capacities": [], "pipelines": [], "apps": [], "app_users": {}}}
```

**Store and pruning.** `scans/tenant/` (git-ignored with `scans/`). `tenant_capture.keep_runs` (default 30; 1 to 1000),
counted **per adapter and tenant**, so fixture pipeline runs can never push out your real captures, and the newest
complete capture of each is never deleted. A capture the baseline was set from is never deleted (section 6). Files whose
names aren't run IDs (the baseline, the lock) are never touched. One real scan or capture at a time: the capture takes
the same `scans/service/.lock`.

**`--dry-run`** lists, without calling:

```
Dry run, tenant capture, adapter powerbi_admin_api (real tenant, read only): nothing will be called.
.env: POWERBI_TENANT_ID set, POWERBI_CLIENT_ID set, POWERBI_CLIENT_SECRET set
Would call, in order:
  POST login.microsoftonline.com/<tenant>/oauth2/v2.0/token   sign in for Power BI (scope analysis.windows.net/powerbi/api)
  POST login.microsoftonline.com/<tenant>/oauth2/v2.0/token   sign in for Fabric (scope api.fabric.microsoft.com)
  GET  api.fabric.microsoft.com/v1/admin/tenantsettings       then each continuationToken, at most 50 pages
  GET  api.fabric.microsoft.com/v1/connections                the same (connections shared with the scanner only)
  GET  api.fabric.microsoft.com/v1/gateways                   the same (gateways shared with the scanner only)
  GET  api.powerbi.com/v1.0/myorg/admin/capacities            once
  GET  api.powerbi.com/v1.0/myorg/admin/pipelines             $expand=users,stages, $top=1000, $skip in steps of 1000, at most 50 pages
  GET  api.powerbi.com/v1.0/myorg/admin/apps                  $top=1000, $skip the same
  GET  api.powerbi.com/v1.0/myorg/admin/apps/<id>/users       once per app, at most 100
Budget: tenantSettings 22 a minute, connections 45, gateways 45 (Fabric 450 together); capacities, pipelines, apps,
appUsers 180 an hour each (Microsoft's limits less 10%).
No other call can be made (ALLOWED_CALLS in scripts/powerbi_admin_api.py). Run again with --live to capture.
```

**Settings (commit 1; demo and template identical):**

```yaml
tenant_capture:                            # the tenant capture (scan_service.py --tenant, Connectors C4b), read only.
                                           # Saved in scans/tenant/ (git-ignored). Same adapter as service_scanner
  tenant_settings: true                    # Fabric admin: tenant settings (group names and IDs: restricted)
  connections: true                        # Fabric: named connections shared with the scanner (credentials never saved)
  gateways: true                           # Fabric: gateways shared with the scanner
  capacities: true                         # Power BI admin: capacities (admins: restricted)
  pipelines: true                          # Power BI admin: deployment pipelines (users: restricted)
  apps: true                               # Power BI admin: apps (publisher: restricted)
  app_users: true                          # Power BI admin: each app's users (restricted); needs apps
  max_pages: 50                            # per call: 1 to 500
  max_app_user_calls: 100                  # 0 to 1000
  keep_runs: 30                            # per adapter and tenant: 1 to 1000
  max_age_hours: 168                       # rules on a capture older than this show "not checked": 1 to 720
```

**`--compare-fixture` for captures** reuses `scan_shape`: per part, field paths, types and counts, real against fixture,
only words from `field_names.json` (which gains a `tenant_fields` list: the property names on the seven pages in section 1,
and the new headers). Anything else shows as `(unlisted key)`. A safety check already plants values and proves none are
printed; it gains the capture.

## 6. What is restricted, and what is never saved

I agree with your list, with three additions (marked **new**).

| Where | Treatment |
|---|---|
| `connections[].credentialDetails` | **never saved**: removed from the answer in memory before anything else; only the shape (field names, types) is recorded, and the count of connections it was removed from |
| `gateways[].publicKey` (**new**) | **never saved**: no use to any rule, and keys don't belong in a store |
| `continuationToken`, `continuationUri`, `@odata.context` (**new**) | never saved (paging plumbing) |
| `tenant_settings[].enabledSecurityGroups`, `excludedSecurityGroups` (`name`, `graphId`) | restricted; only their **count** is ever shown |
| `tenant_settings[].properties[].value` of type `FreeText`, `Url`, `MailEnabledSecurityGroup`, **or any type Countersign doesn't know** (**new**: Microsoft says more types may come) | restricted |
| `properties[].value` of type `Boolean`, `Integer` | confidential (shown in a baseline change) |
| `capacities[].admins` | restricted: people (or apps), counted |
| `pipelines[].users` | restricted: people and groups, counted by `principalType` |
| `apps[].publishedBy`; every app user field except `principalType` and `appUserAccessRight` | restricted |
| `connections[].displayName`, `connectionDetails.path`; `gateways[].displayName`, `virtualNetworkAzureResource` | confidential; **restricted as a whole when an identity pattern matches** (C1c) |
| everything else | confidential (`sensitivity.unclassified_as`), never below |

**How C1c's classifier runs:** `tenant_capture.classify(capture, patterns)` walks every text value of every part, exactly
like `service_scan.pieces`: first the table above (by where a value sits), then the identity patterns (built in plus
`service_scan.identity_patterns`) on every remaining text value; a match restricts the whole value. Counts:
- **People found**: distinct capacity admins, pipeline and app users whose `principalType` is `User`, and app publishers.
- **Groups found**: distinct security groups in tenant settings, and pipeline and app users of type `Group`.
- **Values with a person inside text**: as C1c, over the capture.

They are the capture's own counts; the scan's counts don't change. Nothing from a capture reaches AI, the ledger, the
gateway log, `report.json` or `ai_exposure_report.md` (whose "Service rule findings delivered to AI: 0" covers it).

## 7. The R-070 baseline (commit 2)

- **Command** (you run it): `python scripts/scan_service.py --tenant --set-baseline [RUN_ID]`. Without `RUN_ID`, the
  newest capture of the configured adapter whose `tenant_settings` part is present. It refuses a capture whose part is
  missing or partial. It prints the run, its time, the number of settings and "baseline set"; it asks nothing of AI and
  writes no ledger entry.
- **File:** `scans/tenant/baseline.json`, git-ignored: `{"baseline_format": 1, "tenant_key", "adapter", "run_id",
  "captured_at", "set_at", "settings": [...]}`, a copy of the settings as captured (restricted fields kept, as in the
  capture; it never leaves the folder). Replacing it keeps the previous one as `baseline.previous.json`, once.
- **The fixture adapter** reads its baseline from `fixtures/powerbi_service/contoso/tenant/baseline.json` (made up,
  committed), never from `scans/`, so the pipeline's expected results don't depend on what's on your disk.
- **Same tenant:** the baseline's `tenant_key` (C2) must equal the capture's. Otherwise every baseline line is **not
  checked**: "the baseline is of another tenant: set one with scan_service.py --tenant --set-baseline".

**Rule `service.tenant.baseline` (R-070).** Subject: each setting in the capture or the baseline. Passed when unchanged;
**failed** when changed (drift is what R-070 exists to flag); notes for appeared and disappeared settings. A change line
(made up):

```
PrintDashboardsAndReports ("Print dashboards and reports"): changed since the baseline (run 20261218T…, 2026-12-18)
  enabled: true -> false
ExportToExcelSetting ("Export to Excel"): changed since the baseline
  scope: 2 security groups -> 3 security groups
  delegation: workspace admins may override: no -> yes
SomeIntegerSetting ("…"): changed since the baseline
  properties changed: MaxRowCount 150000 -> 300000; RedirectUrl (value not shown)
```

- Compared, in order: `enabled`; scope ("the whole organization", "N security groups", "excludes N security groups", or
  "off"); `canSpecifySecurityGroups`; each `delegateTo*` flag; `tenantSettingGroup`; each property by name. A group
  swapped for another (same count) shows "security groups changed (2 -> 2)": compared by `graphId` in memory, shown as
  counts only. Values shown only for `Boolean` and `Integer` properties.
- `title` changes alone are ignored (Microsoft rewords titles).

**Settings Microsoft adds or removes** (they add them often): a setting in the capture but not the baseline is **passed
with a note**, "new since the baseline (Microsoft added it, or the baseline is older than it): enabled", and the tenant
line counts them once ("4 settings are new since the baseline"), not as failures. A setting in the baseline but gone is a
note on the tenant line ("2 settings in the baseline aren't returned any more"). Both can be made failures
(`new_settings: fail`, `removed_settings: fail`). Taking a fresh baseline clears both.

**No baseline:** every line **not checked**, "no tenant settings baseline: set one with python scripts/scan_service.py
--tenant --set-baseline".

## 8. R-083 tenant settings rules (commit 2)

**Rule `service.tenant.settings`.** Subject: each setting the rulebook names. The template ships `expected: []`: the
rule shows one line, **nothing to check**, "the rulebook names no tenant settings
(service_rules.tenant_settings.expected is empty)".

```yaml
service_rules:
  tenant_settings:
    baseline:                              # service.tenant.baseline (R-070)
      enabled: true
      new_settings: note                   # a setting not in the baseline: note | fail
      removed_settings: note               # a baseline setting no longer returned: note | fail
    expected:                              # service.tenant.settings (R-083): your policy, by Microsoft's settingName.
                                           # [] = nothing to check. Made-up demo values below
      - setting: PublishToWeb              # confirmed against the capture before commit 2 (question 3)
        enabled: false
      - setting: ExportToExcelSetting
        enabled: true
        scope: specific_groups             # whole_organization | specific_groups | any (when enabled is true)
        excluded_groups: allowed           # allowed | not_allowed
      - setting: CertifyDatasets           # "Certification": confirmed by Microsoft's API page
        enabled: true
        scope: specific_groups
        delegation: {capacity: false, domain: false, workspace: false}   # optional: these may not be turned on
```

Your three demo expectations were Publish to web off, Export to Excel limited to groups, and external sharing off. I
recommend swapping "external sharing off" for **Certification on, for specific groups**: it is the one `settingName`
Microsoft's page confirms, and "external sharing" is several settings (guest access, guest invites, external data
sharing), so picking one would be a guess. If your capture's catalogue (question 3) shows the guest-invite setting's
name, I'll add it as a fourth. The demo's names are checked against your `--setting-names` output before commit 2; any not
returned is replaced, never guessed.

Outcomes, with findings (made up):

```
PublishToWeb ("Publish to web"): failed: enabled for the whole organization (the rulebook expects it off)
ExportToExcelSetting ("Export to Excel"): passed: enabled for 2 security groups
CertifyDatasets ("Certification"): failed: workspace admins may override it (delegation not allowed by the rulebook)
TenantSettingThatDoesNotExist: not checked: the tenant doesn't return this setting
```

Load refuses: a `setting` not a plain word, repeated, or more than 500; `enabled` not true/false; `scope` or
`excluded_groups` set while `enabled: false`; unknown words. A rulebook setting the tenant doesn't return: **not
checked**, never passed. Expected property values are left out for now (Boolean and Integer could be added later).

## 9. Connection names (R-079 names half, commit 3)

**Rule `service.connections.names`.** Subject: each connection in the capture. Its environment comes from its
`connectionDetails` through C4a's environment map: `source_key.py` gains `source_of_connection(type, path)`, which reads
Microsoft's path forms (SQL: `server;database`; Web: a URL; File and Folder: a path; others: the path as an address) into
the same `SourceRef`, so personal storage and restricted values work as in C4a.

```yaml
service_rules:
  connections:
    # environments, production, environment, production_only: as in C4a
    names:                                 # service.connections.names (R-079, names)
      enabled: true
      patterns:                            # environment -> name patterns (* and ?, ignoring case); {} = nothing to check
        production: ["PROD - *"]
        test: ["TEST - *"]
        development: ["DEV - *"]
      no_pattern: fail                     # a name matching no pattern: fail | note
```

Template: `patterns: {}`. Three made-up examples:

| Connection | Points at | Result |
|---|---|---|
| PROD - Finance DW | Sql sql01.contoso.example / FinanceDW (production) | passed |
| PROD - Finance DW Copy | Sql sql-test.contoso.example / FinanceDW (test) | **failed**: the name says production, but it points at test |
| Sales warehouse | Sql sql02.contoso.example / SalesDW (production) | **failed**: the name matches no naming pattern (expected one of PROD - *) |

Also: personal storage fails ("points at personal storage"); a connection whose environment can't be worked out
(unmapped, or a type Countersign can't read) is **not checked**, "can't tell which environment it points at". Findings
show `SourceRef.shown`, never a path.

**What the line says.** The tenant line for this rule is always worded:

```
service.connections.names: judged 3 connections shared with the scanner (1 passed, 2 failed); connections not shared
with it aren't seen, and their number is unknown
```

With none shared: **not checked**, "no connections are shared with the scanner, so none could be judged". Never
"all connections passed".

**Cross-check (counted only, not a rule):** "2 data sources in the latest scan use a gateway or connection the scanner
can't see": data sources with a `gatewayId` whose `datasourceId` matches no visible connection's `id` and whose
`gatewayId` matches no visible gateway. It needs the latest scan of the same tenant (`tenant_key`); otherwise "not worked
out: the latest scan is of another tenant". On the trial tenant expect 2 in test a (both data sources had a `gatewayId`
in the Dec 9 scan).

## 10. Capacities, pipelines, apps, gateways (R-083, commit 3)

Kept short; each rule has an `enabled` switch.

| Rule | Subject | Passes when | Settings (default) | Trial tenant |
|---|---|---|---|---|
| `service.capacity.state` | each capacity | `state` is `Active`; `Suspended`, `Deleted`, `ProvisionFailed`, `Invalid` fail; `Provisioning`, `Deleting`, `UpdatingSku`, an unknown state: not checked | none | expect 1 passed (the Fabric trial) |
| `service.capacity.admins` | each capacity | at least `min_admins` admins (counted; the list is plain text, so groups can't be told from people) | `min_admins: 2` (1 to 20) | expect 1 failed (1 admin: you) |
| `service.pipeline.users` | each pipeline | has users (an orphaned pipeline fails), and with `users_must_be_groups: true` every user is a Group | `users_must_be_groups: true` | 0 pipelines: nothing to check; in test d 1 failed (you, an individual) |
| `service.pipeline.stages` | each pipeline | every assigned stage's workspace is in the latest scan of the same tenant; an unassigned stage is a note | none | test d: 1 passed |
| `service.app.users` | each app | its users (read with app users) are groups; an individual or guest fails | `users_must_be_groups: true` | 0 apps; in test d 1 failed if published to you |
| `service.gateway.setup` | each gateway shared with the scanner | not a personal gateway (`allow_personal: false`), and on-premises clusters have at least `min_members` members | `allow_personal: false`, `min_members: 2` (1 to 11) | 0 gateways: not checked ("no gateways are shared with the scanner") |
| `service.security_groups` | tenant | **reserved**: always **not checked**, "needs directory access (Microsoft Graph with admin consent, which Countersign doesn't use)" | `enabled: false`, must stay false | not checked |

Left out on purpose: "workspaces on a capacity not in the list" becomes a count line ("N workspaces in the latest scan sit
on a capacity the capacity list doesn't show"), not a rule; "an app's workspace is in the scan" folds into
`service.app.users` as a not-checked reason; pipeline stage naming and capacity region checks aren't worth it yet.

## 11. Not checked, never a quiet pass

| Cause | Rules | Reason shown |
|---|---|---|
| Adapter `none` | all new | no Service scanner configured (adapters.service_scanner is none) |
| No capture saved | all new | no tenant capture yet: run python scripts/scan_service.py --tenant --live |
| The needed part is missing | its rules | the tenant capture's PART part is missing: WHY |
| The needed part is partial | its rules (only the subjects it lacks) | the tenant capture's PART part is partial: WHY |
| Part not requested | its rules | not requested (tenant_capture.PART is false) |
| Capture older than `max_age_hours` | all new | the newest tenant capture is from TIME, older than tenant_capture.max_age_hours (168): capture again |
| No baseline | baseline | no tenant settings baseline: set one with … |
| Baseline of another tenant | baseline | the baseline is of another tenant: … |
| Rulebook names a setting the tenant doesn't return | settings | the tenant doesn't return this setting |
| Rulebook empty | settings, names | nothing to check (shown as such, never passed) |
| Nothing shared with the scanner | names, gateway setup | no connections / gateways are shared with the scanner, so none could be judged |
| Connection environment unknown | names | can't tell which environment it points at |
| Capacity state not decisive | capacity state | state STATE isn't one Countersign judges |
| Stage or app workspace not in the latest scan, or the scan is another tenant's or stale | pipeline stages, app users | its workspace isn't in the latest scan of this tenant / is stale since TIME |
| App users not read for this app | app users | users weren't read for this app (tenant_capture.max_app_user_calls) |
| Rule switched off | that rule | switched off in the rulebook (service_rules.….enabled is false) |
| Reserved | security groups, visuals | needs directory access … / visual checks aren't built … |
| Settings unreadable | all | the rulebook can't be read: PROBLEM |
| A check raises | that subject | failed: "RULE could not run (an error in the check; run the tests)" |

**Judging an older capture.** `--rules RUN_ID` (with `--tenant-run RUN_ID` for the capture) judges a named run **as of
that run**: the age limit is measured from the run's own time, and the header says "judged as of 2026-12-19, not today".
This is what lets you replay test c after Jan 5. The Status screen and plain `--rules` always use the newest capture
and today's time.

Every row gets a test asserting the exact status and that it is never `passed`; safety checks 106 and 108 run the whole
matrix for commits 2 and 3.

## 12. Findings and identities

Findings name settings (Microsoft's `settingName` and `title`), connections and gateways by display name (unless an
identity pattern restricts them), capacities, pipelines, apps and workspaces by name, and **count** people and groups.
Examples (made up):

```
(tenant) / PublishToWeb ("Publish to web"): enabled for the whole organization (the rulebook expects it off)
(tenant) / ExportToExcelSetting ("Export to Excel"): changed since the baseline: scope 2 security groups -> 3 security groups
(connections) / PROD - Finance DW Copy: the name says production, but it points at test (Sql sql-test.contoso.example / FinanceDW)
(connections) / (name not shown: a person is inside it): points at personal storage (Web contoso-my.sharepoint.example; path not shown)
(capacities) / Contoso Trial: state Suspended
(capacities) / Contoso Trial: 1 admin (at least 2)
(pipelines) / Finance Release: 1 individual user (pipeline users must be groups)
(apps) / Marketing App: 1 individual and 1 guest among its users (app users must be groups)
(gateways) / (personal gateway): personal gateways aren't allowed
```

Never shown anywhere (output, reports, the Status screen, the gateway log): a person's name, email, UPN or ID; a group's
name or `graphId`; a capacity admin; an app publisher; a connection path or anything past a URL's host; a credential
detail; a `FreeText`, `Url` or `MailEnabledSecurityGroup` value. Planted values prove it (safety checks 107 and 109):
a tenant setting group named `Planted Group Name` with graph ID `00000000-0000-4000-8000-00000000beef`, a `FreeText`
property `planted free text value`, a `Url` property `https://planted.contoso.example/x`, a capacity admin and an app
publisher with made-up addresses written only in the tests, a connection path with
`/personal/planted_person_contoso_example/`, and `credentialDetails` with `credentialType: PlantedCredentialType`
(which must not even be in the saved file).

## 13. The fixture

Made up, `contoso.example` only, in `fixtures/powerbi_service/contoso/tenant/` (commit 1), shaped like section 1's
documented answers:

| File | Contents | Cases |
|---|---|---|
| `tenantsettings.json` | 9 settings: Publish to web on for the whole org; Export to Excel on for 2 groups; Certification on for 1 group with workspace delegation on; a guest-invite setting off; one with an `Integer` property; one with `FreeText`, `Url` and `MailEnabledSecurityGroup` properties; one excluding 1 group; two plain ones | fails and passes for R-083; restricted property types |
| `baseline.json` | the same tenant earlier: Print dashboards on (now off), Export to Excel for 2 groups (now 3)… exact list set in commit 2; one setting missing (new since), one extra (removed since) | each change kind, appeared, disappeared |
| `connections.json` | 2 pages (a `continuationToken` on the first): PROD - Finance DW; PROD - Finance DW Copy (test server); Sales warehouse; a PersonalCloud Web connection into OneDrive (`/personal/jordan_contoso_example/`). Every one has `credentialDetails` | the three name outcomes; personal storage; credential removal; paging |
| `gateways.json` | an on-premises cluster of 2 members; a personal gateway | pass; personal fails |
| `capacities.json` | Contoso P1, Active, 2 admins; Contoso Trial, Suspended, 1 admin | state and admins both ways |
| `pipelines.json` | Finance Release (1 group user; stages Finance, Finance - Reports, and one unassigned); Old Pipeline (no users; a stage on a workspace not in the scan) | pass with a note; orphaned fails; stage not checked |
| `apps.json`, `app_users.json` | Sales App (Sales Analytics; 1 group); Marketing App (Marketing Sandbox; 1 individual, 1 guest, 1 group) | pass; fail |
| `api/responses.json` (extended) | a Fabric sign-in, each call's 200, a second connections page, a Fabric 429 `RequestBlocked` with Retry-After, a 429 `CapacityLimitExceeded` without, a 403 on tenant settings, a Fabric sign-in refusal (AADSTS) | the client's tests, through `tests/fake_powerbi.py` |

Planned fixture counts (exact in commit 1): tenant settings 9, connections 4, gateways 2, capacities 2, pipelines 2, apps
2, app users 4; people found 6, groups found about 6.

`field_names.json` gains `tenant_fields` (every property name in section 1's definitions, plus `value`,
`continuationToken`, `continuationUri`, `@odata.context`) and the Fabric response headers Microsoft documents
(`Retry-After`, `x-ms-public-api-error-code` if documented, `RequestId`). Each word is checked to be a Microsoft field
name, as now.

**Corrected from your capture (commit 2), like C2's commit 4:** you run `--tenant --compare-fixture` and (if question 3
is yes) `--tenant --setting-names`, save both outputs in `Requirements/` (git-ignored), and I change the fixture's
shapes and setting names to match, with made-up values. The capture fingerprint moves then, once.

**Expected results on the fixture** (rows in `expected_rules.json`; exact in each commit):

| Rule | Passed | Failed | Not checked | Nothing to check |
|---|---|---|---|---|
| service.tenant.baseline (commit 2) | 4 (1 with a note: new since) | about 3 | 0 | 0 (tenant line notes 1 removed) |
| service.tenant.settings (commit 2) | 1 (Export to Excel) | 2 (Publish to web on; Certification delegation) | 0 | 0 |
| service.connections.names (commit 3) | 1 | 3 (wrong environment, no pattern, personal storage) | 0 | 0 |
| service.capacity.state | 1 | 1 | 0 | 0 |
| service.capacity.admins | 1 | 1 | 0 | 0 |
| service.pipeline.users | 1 | 1 (orphaned) | 0 | 0 |
| service.pipeline.stages | 1 (note: 1 unassigned stage) | 0 | 1 (workspace not in the scan) | 0 |
| service.app.users | 1 | 1 | 0 | 0 |
| service.gateway.setup | 1 | 1 | 0 | 0 |
| service.security_groups | | | 1 (reserved) | |

## 14. Live tests, all by you, by about Jan 3

New section **9g** in `docs/setup/powerbi-trial-tenant.md`. Every command prints counts, statuses, rule IDs and item names
(never a person, group, path or credential). **All of them need only commit 1.** Rules come later by replay
(section 11). Write down each run ID it prints.

**Evening 1 (after commit 1, about Dec 17 to 18): a, b, e**

a) **Fabric setting and first capture.** Admin portal, Tenant settings, Developer settings, **"Service principals can call
   Fabric public APIs"**. If it is already on for the whole organization or for the scanner's group, change nothing. If
   off, turn it on for **the scanner's security group only**, Apply, wait 15 minutes. Then:
   `scan_service.py --tenant --dry-run`, `--tenant --live`, `--tenant --compare-fixture`, `--tenant --setting-names`
   (if question 3 is yes); save the last two outputs in `Requirements/`. Expect: tenant settings **about 150** (the
   number is Microsoft's; the capture prints it, and `--setting-names` lists the same number of lines), connections 0,
   gateways 0, capacities **0 or 1** (1 if the Fabric trial capacity is listed by the admin call; Microsoft doesn't say),
   pipelines 0, apps 0; missing parts none. If tenant settings is missing with 403, add the scanner's group nowhere new:
   tell me the error code (the plan's likely causes are printed). If the Fabric sign-in is refused, tell me the AADSTS
   code: the scope is wrong and only that changes. Clean-up: none (leave the setting as you found it, or turn it back off
   if you turned it on, after evening 2).

b) **One shared connection.** Settings, Manage connections and gateways, New, Cloud: a **Web** connection to a public
   URL (for example `https://www.fec.gov/`), **Anonymous** authentication, named **"PROD - Public Data"**. Manage users:
   add the scanner app (or its security group) as **User**. If neither can be added, note that and skip: connections stay
   fixture-only. `--tenant --live`. Expect: connections **1**, credential details removed from 1 connection, people found
   unchanged. Later, by replay with the demo rulebook: names **not checked** (fec.gov matches no environment in the demo
   map) unless you add a local environment line for `www.fec.gov` as production, then **passed**. Clean-up: after
   evening 2, delete the connection.

e) **C4a's skipped 9f b3 (thin report).** As written in 9f b3: create workspace **"Finance - Reports"**; Retail Analysis
   report, File, Save a copy, into it. Full `scan_service.py --live`, then `--rules`, `--compare-fixture`. Expect (b1's
   promotion is undone, so Retail Analysis isn't endorsed): 3 workspaces, 2 reports; `reports/datasetWorkspaceId`
   "both"; naming **1 passed, 2 failed**; separation **3 passed** (Sales Demo with a note); admins **3 failed**; roles
   **3 nothing to check**; report owner **2 passed** (`Sales*` and `Finance*` owning teams); report endorsement **1
   failed** (Finance - Reports requires it), 1 nothing to check; label **2 failed**; source_model **2 failed**; R-079 2
   failed, R-080 2 nothing to check. Clean-up: delete the workspace, full scan again.

**Evening 2 (about Dec 19 to 20): c, d**

c) **Baseline material.** Capture (run **C1**). Admin portal: turn **off "Print dashboards and reports"** (Export and
   sharing). Wait 15 minutes. Capture (run **C2**). Turn it back **on**, wait 15 minutes, capture (run **C3**). Expect each
   capture: tenant settings the same number as in a. Later (commit 2), on your machine, no Microsoft call:
   `--tenant --set-baseline C1`, then `--rules --tenant-run C2`: **1 changed** (enabled true -> false), then
   `--rules --tenant-run C3`: **0 changed**. Clean-up: the setting is already back on.

d) **App and pipeline.** Publish an app from **Sales Demo** to yourself only (Pro allows it). If Finance Sandbox can be
   switched to the Fabric trial (Workspace settings, License info, Trial), do it, then create a deployment pipeline
   "Test Pipeline" and assign Finance Sandbox to its first stage; if the trial doesn't allow it, skip the pipeline.
   Capture, then a full `--live` scan. Expect: apps **1**, app users **1** (1 person, restricted); pipelines **1**
   (users 1 individual) or 0 if skipped; capacities as in a; the scan may show the app's report and a `capacityId` on
   Finance Sandbox: tell me the scan's counts. Later by replay: `service.app.users` **1 failed** (an individual);
   `service.pipeline.users` **1 failed**; `service.pipeline.stages` **1 passed** (a note for 2 unassigned stages);
   `service.capacity.admins` **1 failed** (1 admin); `service.capacity.state` **1 passed**. Clean-up: unpublish the app,
   delete the pipeline, set Finance Sandbox back to Pro, full scan again; turn off the Fabric setting if you turned it on
   in a; delete "PROD - Public Data".

**Spare evening (by Jan 3):** repeat anything that failed. If commits 2 and 3 land before Jan 5, run `--rules` live once;
otherwise the replays above cover it.

Section 10 ("When the trial ends") gains: delete the shared connection; the saved captures and the baseline stay in your
`scans/tenant/` and keep working for replays.

## 15. Leftovers from C4a

1. **Reserved rules and the tenant roll-up.** *Recommendation: yes.* Keep `service.report.visuals` and the new
   `service.security_groups` on screen as **"not built"**, and leave reserved rules out of the tenant roll-up, with the
   roll-up line saying so: "Tenant: failed (2 reserved checks not built: not counted)". Reason: a tenant line that can
   never be anything but "not checked" teaches people to ignore "not checked", which defeats R-072. A reserved rule is
   not "can't run for lack of access"; it is "doesn't exist yet", and saying exactly that is more honest. Guarded:
   load refuses `enabled: true` for a reserved rule, and a safety check proves a reserved line is never "passed" and
   that every non-reserved "not checked" still counts in the roll-up. **Commit 3** (with the Status screen).
2. **git grep as the default for repo-wide searches.** CLAUDE.md, the bullet on `scans/` and `.env`, before: "…so every
   repo-wide shell search must leave out `scans/` (`grep -r --exclude-dir=scans --exclude=.env ...`), or name the
   folders it searches (`scripts tests docs fixtures governance`). Never search from the repo root without that." After:
   "…so repo-wide shell searches use **`git grep`** (it searches tracked files only, so `scans/`, `.env` and every other
   git-ignored file are left out). Otherwise, name the folders (`scripts tests docs fixtures governance`) or exclude
   `scans/` and `.env` (`grep -r --exclude-dir=scans --exclude=.env ...`). Never run plain `grep -r` from the repo
   root." **Commit 1.**

## 16. Docs and statuses

| Where | Commit | Before | After |
|---|---|---|---|
| `docs/plans/connectors.md` | 1 | C4b row "Planned: connection names, …" | "Commit 1 built: the tenant capture (`docs/plans/service_tenant_calls.md`): seven read-only calls, `scans/tenant/`; rules next" |
| `docs/plans/connectors.md` | 1 | (no section) | new "Real-tenant test of the second set (2026-12-11 to 12)", counts only, from your message: 9f a (run 27ed70), b1 (4b068f), b2 (8d6ea1), the admin-group change between b1 and b2, b3 skipped (moved to C4b's 9g e), clean-up |
| `docs/plans/connectors.md` | 2, 3 | | C4b row "Built … (R-070, R-083 tenant settings)" then "… all of it; real-tenant proof: 9g" |
| `CLAUDE.md` | 1 | ground rules as quoted in sections 4 and 15 | as quoted; Key files: `tenant_capture.py` row; `powerbi_admin_api.py` row "the three hosts, two scopes, seven new calls"; current work "C4b commit 1 built" |
| `CLAUDE.md` | 2, 3 | | current work paragraph; `service_rules.py` row lists the new rules |
| Template `organization.yml` | 1 | no `tenant_capture` | the block in section 5 |
| Template `organization.yml` | 2, 3 | | `tenant_settings: {baseline: …, expected: []}`, `connections.names: {patterns: {}}`, `capacities`, `pipelines`, `apps`, `gateways`, `security_groups` blocks with comments |
| Fixture README | 1 | table ends at `api/responses.json` | adds `tenant/` and its cases; responses row adds the Fabric answers |
| `docs/service_rules.md` | 2, 3 | sections RLS, data sources, workspaces, reports | adds "Tenant settings" (baseline, rulebook) and "Connections, capacities, pipelines, apps and gateways", each rule with a passing and failing made-up example and its "not checked" reasons; explains "shared with the scanner only" and "reserved: not built" |
| Setup doc | 1 | up to 9f | new 9g (section 14); section 7 mentions the Fabric setting; section 10 adds the connection clean-up |
| Status screen | 3 | Service rules: fifteen lines in four groups | a "Tenant capture" line (newest capture: when, complete or not, counts); Service rules: 25 lines in seven groups (adds tenant settings, connections and gateways, capacities, pipelines and apps), reserved lines marked "not built" |

`docs/plans/service_scan.md` isn't touched. **Requirement statuses** (you update the live doc): after commit 1, nothing
changes. After commit 2: **R-070 "partly built"** (baseline and drift; signed acceptance waits for R-085 and R-086) and
**R-083 "partly built"** (tenant settings). After commit 3: R-083 still "partly built" (adds capacities, pipelines, apps,
gateways; security groups not checked) and **R-079 "partly built"** with names added (only connections shared with the
scanner).

## 17. Tests (all offline: fake transport, network blocked, stubbed clock)

New `tests/test_tenant_capture.py`, `tests/test_tenant_rules.py`; additions to `test_powerbi_admin_api.py`,
`test_scan_shape.py`, `test_scan_store.py`, `test_source_key.py`, `test_settings.py`, `test_service_rules.py`,
`test_review_app.py`:

- every new call allowed in its exact form, and each refusal: wrong method, host, path, a write path on the Fabric host,
  an unknown or repeated query key, `$top` 0 or 5001, `$expand` other, `$top` missing on apps, a continuation not from the
  previous page, a too-long or non-URL-safe continuation, Graph;
- `self_check` fails on any change to methods, hosts, scopes, time keys or continuation keys;
- two tokens: each call gets its own; separate renewal; the Fabric sign-in refused gives three missing parts and the
  Power BI parts present; the first sign-in refused stops everything;
- paging: two pages joined; the page limit gives `partial`; `$skip` steps; a page returning exactly 1000 then 0; app-user
  call limit;
- 429 with Retry-After on each host (seconds and HTTP date), `CapacityLimitExceeded` without, Retry-After over the cap,
  five 429s; 5xx and timeouts; the per-minute and per-hour budgets, and prior calls from both stores;
- each failure as a missing part with its reason; the capture incomplete; nothing saved as an empty list;
- classification: every row of section 6; identity patterns on names and paths; `credentialDetails`, `publicKey` and
  continuation fields absent from the saved file; counts of people, groups and people in text;
- store: git-ignore check; pruning per adapter and tenant; the baseline's run kept; non-run files untouched; the lock;
- baseline: each change kind, swapped groups with the same count, title-only change ignored, appeared and disappeared
  (note and fail settings), no baseline, another tenant's baseline, `--set-baseline` refusing a partial part;
- settings rulebook: each outcome, the missing setting, every load refusal, an empty rulebook;
- connection names: each Microsoft path form, the three outcomes, personal storage, unknown environment, none shared,
  the cross-check count and its other-tenant case;
- capacities, pipelines, apps, gateways: each outcome and reason in section 10;
- every row of section 11, exact reason, never `passed`; judging a named old run as of its own time;
- reserved lines out of the roll-up, and every other "not checked" still in it;
- the same results, same order, twice in a row, and from a fresh read of the saved capture.

## 18. Commands I'll run, and what I expect

With `organization.yml` on `fixture`:

```powershell
$env:COUNTERSIGN_OFFLINE = "1"; $env:PYTHONUTF8 = "1"
```

```powershell
powershell -ExecutionPolicy Bypass -File .\run_pipeline.ps1 -SkipLoad
```

`run_pipeline.ps1` gains one step after the Service scan: "Tenant capture (read only; the adapter in organization.yml)",
`scan_service.py --tenant --if-configured`; the CI workflow gains the same line. Expect:

- **After commit 1:** rubric 8/8; Service scan step as today (content fingerprint `39e8a220b1d9`); the new step showing
  the fixture counts (section 13) and the new capture fingerprint; Service rules 15 lines, "matches expected_rules.json";
  about 805 tests OK; safety checks 105/105; policy fingerprint `86981843dfb0b0b4`.
- **After commit 2:** 17 rule lines; about 845 tests; 107/107; the capture fingerprint moved once (stated).
- **After commit 3:** 25 rule lines (2 reserved); about 905 tests; 109/109.

Then `git status` before each commit, showing only the named files, with `organization.yml` and
`docs/plans/service_scan.md` unstaged. `mcp_server.py` doesn't change: **no Claude Desktop restart**. Restart
`run_app.ps1` after commit 3 to see the Status lines.

## 19. Risks

1. **The Fabric scope is my reading** (section 1, correction 2). Wrong means the three Fabric parts are missing in test a,
   with the AADSTS code; the fix is one constant and a re-run in evening 2.
2. **The tenant settings call might need more than the Fabric setting** (correction 3). A 403 is a missing part with
   likely causes; nothing else is affected. If it needs a Fabric administrator role for the service principal, I'd
   **not** recommend granting it (that's a write-capable admin role); R-070 and R-083 would then stay fixture-only.
3. **Setting names are unconfirmed** until your capture: the demo rulebook waits for them (question 3).
4. **Connections and gateways are only what's shared with the scanner.** The wording says so everywhere, and the
   cross-check counts what's unseen.
5. **The trial's last weeks.** Everything live needs only commit 1; captures are kept per adapter and tenant, and rules
   replay on them later. If commit 1 slips past about Dec 18, evening 2 still has room before Jan 3.
6. **Baseline in a git-ignored folder** can be lost with `scans/`. Then the rule says "no baseline", never a pass.
7. **Microsoft adds settings often.** New settings are notes by default, counted once on the tenant line.
8. **Microsoft's path forms for connections** (`server;database`) come from experience, not a documented format. An
   unreadable one is "can't tell which environment", not a guess.
9. **Capacity admins as plain text:** no group check is possible; only the count.

## Questions for me

1. **The third host in the same module.** *Recommendation: yes: `powerbi_admin_api.py` gains `api.fabric.microsoft.com`
   (GET only) and a second token scope; the CLAUDE.md line changes as quoted in section 4.* A second module would
   duplicate the sending function, the allow-list and the offline guard, and widen the network exception.
2. **The capture command.** *Recommendation: `scan_service.py --tenant` (with `--live`, `--dry-run`, `--list`, `--show`,
   `--compare-fixture`), logic in `countersign_core/tenant_capture.py`, run on its own, never inside a scan.*
3. **Microsoft's setting names.** *Recommendation: allow `--tenant --setting-names`, which prints for each setting only
   Microsoft's own catalogue: `settingName`, `title`, `tenantSettingGroup` and property names and types. Never `enabled`,
   scope, groups, delegation or a property value.* These are Microsoft's words, the same in every tenant, like the
   field names in `field_names.json`. Each is printed only if it is a plain word (titles: printable text, at most 200
   characters). You save the output in `Requirements/`, and the demo rulebook and fixture use only names that appear
   there. If you'd rather not, the demo uses `CertifyDatasets` only, plus any names a `--tenant --check-names` (found /
   not found for the rulebook's names) confirms.
4. **The demo rulebook.** *Recommendation: Publish to web off; Export to Excel for specific groups; Certification on for
   specific groups with no delegation (instead of "external sharing off", which is several settings).* Add guest
   invites as a fourth if its name shows in your capture.
5. **The harmless setting for test c.** *Recommendation: "Print dashboards and reports".* Turning it off for 30 minutes
   affects only printing from the Service, nothing in Countersign's tests, and it's on by default so the undo is obvious.
6. **Reserved rules in the roll-up.** *Recommendation: show them as "not built", leave them out of the tenant roll-up,
   and say so on the roll-up line* (section 15). Commit 3.
7. **Baseline changes as failures.** *Recommendation: a changed setting fails `service.tenant.baseline`; new and removed
   settings are notes by default.* R-070 is about flagging change; a note would be too easy to miss.
8. **Capture age limit.** *Recommendation: `max_age_hours: 168` (a week), since captures run by hand; judging a named
   run measures age from that run.*
9. **App users.** *Recommendation: read them (one call per app, at most 100 per run).* Without them `service.app.users`
   can't run. Say if you'd rather leave apps at "workspace in the scan" only.
10. **New permissions.** *Recommendation: none.* No Entra permission, no admin consent, no Graph, no Fabric admin role.
    The only tenant change is the Fabric setting for the scanner's group, if it isn't already on.
11. **Gateway rule.** *Recommendation: keep `service.gateway.setup` (no personal gateways; clusters of 2), fixture-only on
    the trial tenant.* Cheap, and the first thing an admin asks about gateways.
12. **Where the git grep change goes.** *Recommendation: commit 1*, with the other CLAUDE.md ground-rule change, so both
    land together and you approve them once.
