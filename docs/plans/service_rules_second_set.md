# Plan: Service rules, second set (Connectors step C4)

Status: **approved (2026-12-11), with all 15 recommendations under "Questions for me"**, and two changes:
(1) Q8: when one admin group meets `min_admins`, the pass carries the note "1 admin group (group membership isn't in
the scan)" (commit 2); (2) moving `owning_teams` up to `service_rules` also updates setup section 9e, which pointed at
`rls.bypass.owning_teams`. The six Dec 9 doc files were committed on their own first (Q15, b3fcddf). **Commit 1 is
built** (ff6b81e). **Commit 2 is built.**

**Build notes (commit 1):**
- The template's `owning_teams` move and its `connections` block land in commit 1, not commit 2: every settings key is
  required, so the template must have them as soon as the shape does. The template's `workspaces` and `reports` blocks
  still come with commit 2.
- All the fixture changes of section 10 land in commit 1 (labels and the "Finance - Reports" workspace included), so
  the scan content fingerprint moves once: `4f52a0b4cb40` to `39e8a220b1d9`. `expected_rules.json` has 31 rows after
  commit 1 (C3's 20 unchanged, plus R-078 on "Finance - Reports": nothing to check, plus 5 for R-079 and 5 for R-080),
  and every row gains `item` (`null` except for data sources).
- `--rules --where` adds "Where each data source points" (shown name, environment, JSON path); `--rules` adds
  "Endorsed items seen in this scan" (6 on the fixture).
- The C3 safety check "a Service rule never passes when its access is missing…" now covers the four RLS rules
  (`service_rules.RLS_RULES`); R-079 and R-080 have their own check, since they need neither the schema nor users.
- Safety checks 95 to 98 in commit 1 (section 14's checks 1 for R-079 and R-080, 3 and 4); checks 2 and 5 come with
  commit 2.

**Build notes (commit 2):**
- R-081 and R-082 give exactly section 2's tenant lines; `expected_rules.json` has 76 rows. Marketing Sandbox's
  individual Admin isn't repeated by the admins rule: Marketing Model's roles are unknown (schema error), so R-078
  covers that workspace, as section 5 says.
- 9f a: the owner rule on Sales Demo **passes**, not "not checked" as section 2's real-tenant table said: the demo's
  `Sales*` owning team matches "Sales Demo". In 9f b3 the copied report in "Finance - Reports" also fails endorsement
  (the demo requires it in `Finance*`). Setup 9f states both.
- Because `service.report.visuals` is always not checked, a tenant with nothing failed shows "not checked", never
  "passed", until visual checks are built. `docs/service_rules.md` says so.
- `docs/service_rules.md` gained the data source sections too (commit 1 only renamed `owning_teams` there).
- Safety checks 98 to 100: check 2 (a planted group name, graph ID and report creator never show) and check 5 (visuals
  stay reserved); check 1 now covers R-081 and R-082 (26 cases in all), and check 3 also refuses `min_admins: 0`, a
  naming pattern of only wildcards and `levels_needing_label` without confidential.
- Claude can no longer read `scans/` or `.env`: `.claude/settings.json` denies `Read(./scans/**)` and `Read(./.env)`
  (Read rules also cover Grep and Glob; a `Grep(path)` rule never matches), and CLAUDE.md says shell searches leave
  out `scans/`.

Parent plan: `docs/plans/connectors.md` (C4 row). Builds on C3 (`docs/plans/service_rules_rls.md`: the runner, access per
workspace and model, stale and old data as "not checked"), C1a/C1b (`service_scan.md`, `service_scan_client.md`), C1c
(`service_scan_identities.md`), C2 (`service_scan_changed.md`, `service_scan_fixture.md`).
Requirements: R-079, R-080, R-081, R-082 (C4a); R-079 names, R-083, R-070 (C4b). Still applying: R-072 (can't run means
"not checked"), R-071 (automatic rules), R-037 (people stay restricted, including inside text), principle 4 (AI sees
metadata only), decision N11 (rule results never go in the ledger; scans live in their own git-ignored store).

## In one paragraph

C4 is split in two. **C4a** adds eleven automatic rules that run on the scan Countersign already saves, with no new
Microsoft call: what each data source really points at and which environment that is (R-079, properties half),
certified models read only production sources (R-080), four workspace rules (R-081: admins, role assignments, naming,
model and report separation) and five report rules (R-082: owner, endorsement, label, source model, and a reserved
visual-checks switch that always shows "not checked"). It reuses C3's runner unchanged in spirit: every rule goes
through `rules.run`, stale workspaces and old access data are "not checked", results are worked out on read and never
stored, sent to AI or written to the ledger. A new `source_key.py` turns a data source into a normalized key that the
lineage steps (R-051, R-064) will reuse. **C4b** needs new Microsoft calls (Fabric connections and tenant settings,
Power BI capacities, pipelines and apps, gateways); it is outlined here with the Microsoft facts checked and the live
tests listed, and gets its own detailed plan after C4a is pushed. C4a moves the scan content fingerprint (the fixture
gains cases); the policy fingerprint stays `86981843dfb0b0b4`.

## 0. Where things stand

- `git log`: HEAD is `4d8ccef` (C3, commit 2). **Nothing landed after it.**
- `git status`: on `main`, seven modified files, nothing staged, no new files except this plan:
  - ` M docs/plans/service_scan.md`: your note (6 added lines at the end, about rewriting reports only on content
    change). **I won't touch this file**, and every commit stages named files only, so the note stays out.
  - ` M CLAUDE.md`, `docs/changed_only_scans.md`, `docs/plans/connectors.md`, `docs/plans/service_rules_rls.md`,
    `docs/service_rules.md`, `docs/setup/powerbi-trial-tenant.md`: uncommitted write-ups of the Dec 9 real-tenant RLS
    test (the "Real-tenant test of the RLS rules" section in `connectors.md`, "passed 2026-12-09", the direct-members
    note, the full-scan timing note). **The 9e fix you asked for is already in this uncommitted text**: step 6 now says
    a full scan sees role and member changes within a minute or two and the 30-minute delay applies only to
    `--changed`. See question 15 for how to commit these.
- `governance/organization.yml` is unchanged and on `adapters.service_scanner: fixture`.
- Numbers checked today, offline: **677 tests OK** (`python -m unittest discover -s tests -t .`), the committed
  `ai_safety_report.json` says **95/95** with policy fingerprint **`86981843dfb0b0b4`**, and the fixture scan run in
  memory (nothing saved) gives content fingerprint **`4f52a0b4cb40`** with 3 workspaces, 5 models, 8 tables,
  28 columns, 8 measures, 4 roles, 5 reports, 1 dashboard, 1 dataflow, 4 data sources, 6 people. I didn't run the
  pipeline (it rewrites reports), and I haven't opened `scans/service/` or `.env`.
- What the real tenant returns, by field path only, comes from your Dec 9 `--compare-fixture` copy in `Requirements/`.

## 1. What Microsoft says (checked 2026-12-10, with links)

### a. The scan we already save (C4a)

From [Get Scan Result](https://learn.microsoft.com/en-us/rest/api/power-bi/admin/workspace-info-get-scan-result) and
[Post Workspace Info](https://learn.microsoft.com/en-us/rest/api/power-bi/admin/workspace-info-post-workspace-info),
against your Dec 9 comparison:

| Field | Microsoft says | Real tenant, Dec 9 | Which getInfo option |
|---|---|---|---|
| `datasourceInstances[]`: `datasourceType`, `connectionDetails`, `datasourceId`, `gatewayId` | `connectionDetails` has exactly `server`, `database`, `url`, `path`, `kind`, `account`, `domain`, `emailAddress`, `loginServer`, `classInfo`. `gatewayId` "empty when not bound to a gateway" | 2 data sources: 1 with server+database, 1 with url; `gatewayId` on both | `datasourceDetails` (documented only as "return data source details") |
| `datasets[].datasourceUsages`, `misconfiguredDatasourceUsages`, `upstreamDataflows`, `upstreamDatasets`, `upstreamDatamarts` | lineage: "upstream dataflows, tiles, data source IDs" | `datasourceUsages` on both models | `lineage` |
| `reports[].datasetId` | "The dataset ID of the report" | on the 1 report | **not documented** which option. Treated as needing `lineage` (more "not checked", never less) |
| `reports[].datasetWorkspaceId` | "returned only if the related dataset belongs to a different workspace" | absent: report and model are together in Sales Demo, so that fits | same as `datasetId` |
| `datasets[].endorsementDetails` / `reports[].endorsementDetails` | `endorsement` is a string, "The endorsement status"; **no enum on this page** (the sample shows `Certified`); `certifiedBy` is a person | **absent on both models** (nothing endorsed) | not documented; no option |
| `sensitivityLabel` on models and reports | an object with only `labelId` | absent (no labels) | not documented; no option |
| `reports[].users` | deprecated in the item itself; comes with `getArtifactUsers` | 1 report with a users list | `getArtifactUsers` |
| `reports[].createdBy/createdById` | the report's owner; "Available only for reports created after June 2019" | present | none (always) |
| `reports[].appId`, `originalReportId` | returned only when the report belongs to an app | absent (no apps) | none |
| `workspaces[].state`, `type`, `capacityId` | no values listed for `state` or `type`; `capacityId` "the workspace capacity ID" | `state` and `type` on both; no `capacityId` | none |

Two corrections to what we assumed:

1. **A missing `endorsementDetails` means "not endorsed", not "unknown".** The real scan leaves it out of both
   unendorsed models; no option brings it. If Countersign treated "missing" as "not checked", every unendorsed model in
   every tenant would be "not checked" forever. So C4a reads a missing `endorsementDetails` as `None`, exactly as C3
   reads a missing `sensitivityLabel` as "no label". The risk (Microsoft leaving it out of an endorsed model, so a
   certified model looks uncertified and R-080 shows "nothing to check") is covered three ways: your live test 12b
   certifies a model and checks the field comes back; `--rules` prints "Endorsed items seen in this scan: N" so a
   tenant with known endorsements and N = 0 stands out; and an `endorsementDetails` present but with a value outside
   `None`, `Promoted`, `Certified` (any case) is **not checked**, never guessed. (The `None`/`Promoted`/`Certified`
   values come from the Dataset definition on the datasets pages, not the scanner page.)
2. **Personal and deleted workspaces are left out** by `exclude_personal_workspaces` and `exclude_inactive_workspaces`,
   both `true` in the demo and the template: confirmed in `FixtureScanner.modified_workspaces` and the real client
   (same flags on `GET admin/workspaces/modified`). A personal workspace, if someone turns the option off, is shown as
   `(personal workspace)`, never by name (C3).

### b. Endorsement and labels on the trial tenant

- **Promote:** "Any user with write permissions on an item can promote it." **Certify:** only members of the security
  groups named in the **Certification** tenant setting ("This field accepts security groups only")
  ([Endorsement overview](https://learn.microsoft.com/en-us/fabric/governance/endorsement-overview),
  [Enable certification](https://learn.microsoft.com/en-us/fabric/admin/endorsement-certification-enable)). Every item
  but dashboards can be endorsed. Microsoft's pages don't name a license; nothing says certification needs a capacity,
  so I expect it to work in a Pro workspace. Test 12b proves it either way.
- **Sensitivity labels** need "an Azure Information Protection Premium P1 or Premium P2 license" (Microsoft Purview
  Information Protection), labels published in Purview, and the "Allow users to apply sensitivity labels for content"
  tenant setting ([Enable sensitivity labels](https://learn.microsoft.com/en-us/power-bi/enterprise/service-security-enable-data-sensitivity-labels),
  [Information protection](https://learn.microsoft.com/en-us/fabric/governance/information-protection)). The pages don't
  name Business Basic. As far as I know Business Basic doesn't include AIP P1 (Business Premium does), so **labels are
  fixture-only** on this tenant. I don't recommend adding a Purview trial for this.
- **Downstream inheritance is on by default**: a label on a semantic model "propagates downstream to all dependent
  items" (same page). That supports "a report's label is at least its model's level" as the default (section 5).

### c. New calls for C4b (checked, not built)

| What | Call | Service principal | Limit | What it returns |
|---|---|---|---|---|
| Named connections | `GET https://api.fabric.microsoft.com/v1/connections` ([List Connections](https://learn.microsoft.com/en-us/rest/api/fabric/core/connections/list-connections)) | yes | 50 a minute | "connections the user has permission for": `displayName`, `connectivityType` (ShareableCloud, PersonalCloud, OnPremisesGateway, …), `connectionDetails` (`type`, `path`), `privacyLevel`, `credentialDetails`, `gatewayId`, `myRole`; paged by `continuationToken` |
| Tenant settings | `GET https://api.fabric.microsoft.com/v1/admin/tenantsettings` ([List Tenant Settings](https://learn.microsoft.com/en-us/rest/api/fabric/admin/tenants/list-tenant-settings)) | yes ("Fabric administrator or … service principal") | 25 a minute | `settingName`, `title`, `enabled`, `canSpecifySecurityGroups`, `enabledSecurityGroups` / `excludedSecurityGroups` (`graphId`, `name`), `delegateToCapacity/Domain/Workspace`, `tenantSettingGroup`, `properties` (`name`, `type`, `value`) |
| Capacities | `GET https://api.powerbi.com/v1.0/myorg/admin/capacities` ([Get Capacities As Admin](https://learn.microsoft.com/en-us/rest/api/power-bi/admin/get-capacities-as-admin)) | yes | 200 an hour | `id`, `displayName`, `admins` (people), `sku`, `state`, `region`, `capacityUserAccessRight`, `tenantKeyId` |
| Deployment pipelines | `GET …/admin/pipelines?$expand=users,stages&$top=` ([Get Pipelines As Admin](https://learn.microsoft.com/en-us/rest/api/power-bi/admin/pipelines-get-pipelines-as-admin)) | yes | 200 an hour | `id`, `displayName`, `description`, `stages` (`order`, `workspaceId`, `workspaceName`), `users` (`identifier`, `accessRight` Admin, `principalType`) |
| Apps | `GET …/admin/apps?$top=` (`$top` required) ([Get Apps As Admin](https://learn.microsoft.com/en-us/rest/api/power-bi/admin/apps-get-apps-as-admin)); users from Get App Users As Admin | yes | 200 an hour | `id`, `name`, `description`, `publishedBy` (a person), `lastUpdate`, `workspaceId` |
| Gateways | `GET https://api.fabric.microsoft.com/v1/gateways` ([List Gateways](https://learn.microsoft.com/en-us/rest/api/fabric/core/gateways/list-gateways)) | yes | 50 a minute | "all gateways the user has permission for"; **no tenant-wide admin list found** |

- Capacities, pipelines and apps are on the **read-only admin API list** for service principals
  ([Enable service principal authentication for admin APIs](https://learn.microsoft.com/en-us/fabric/admin/enable-service-principal-admin-apis)),
  same host and token as today's scanner calls. That page repeats the C1b rule: the app "**must not** have any
  admin-consent required permissions for Power BI".
- The Fabric calls are on a **new host with a different token**. Fabric APIs with a service principal need the
  **"Service principals can use Fabric APIs"** tenant setting
  ([Identity support](https://learn.microsoft.com/en-us/rest/api/fabric/articles/identity-support)). The pages I read
  don't state the token scope (I expect `https://api.fabric.microsoft.com/.default`) or whether the tenant-settings
  call also needs "Service principals can access read-only admin APIs". C4b's detailed plan confirms both, and the first
  live test proves them.
- **Connections and gateways are "only what the caller has permission for".** You were right. That shapes the rules
  (section 11).
- **Security group members** need Microsoft Graph with an application permission that requires admin consent
  (`GroupMember.Read.All`). That breaks the C1b rule, so **I recommend leaving it out** (section 11).

## 2. Expected numbers after C4a

| What | Today | After C4a | Why |
|---|---|---|---|
| Unit tests | 677 | about **770** (exact number given before each commit) | commit 1 about +45, commit 2 about +50 (section 16) |
| AI safety checks | 95/95 | **100/100** | five new checks; two existing ones extended (section 14) |
| Rubric | 8/8 | **8/8** | untouched |
| Policy fingerprint | `86981843dfb0b0b4` | **`86981843dfb0b0b4`** | the new settings sit in `service_rules:`, which the policy doesn't read; `ai_policy.yml` and `sensitivity:` don't change |
| Scan content fingerprint | `4f52a0b4cb40` | **moves** to a new value, stated in commit 1 | the fixture's `scan_result.json`, `modified.json` and `changes.json` change (section 10). It moves once, in commit 1; commit 2 leaves it alone |
| Scan counts | 3 workspaces, 5 models, 8 tables, 28 columns, 8 measures, 4 roles, 5 reports, 1 dashboard, 1 dataflow, 4 data sources, 6 people | **4 workspaces**, 5 models, 8 tables, 28 columns, 8 measures, 4 roles, **7 reports**, 1 dashboard, 1 dataflow, **5 data sources**, 6 people | one new workspace with two reports (groups only, no new person), one new data source |

### Expected rule results on the fixture tenant

Default options, the demo settings in section 7, a full scan under 24 hours old. "Nothing to check" is shown and never
counted as passed. Every C3 row stays exactly as it is; the only C3 change is **one new row**: R-078 on the new
workspace "Finance - Reports", **nothing to check** (it holds no models).

**Data sources (R-079 `service.connections.environment`)**

| Data source (as shown) | Used by | Environment | Result |
|---|---|---|---|
| Sql sql01.contoso.example / FinanceDW | Finance Model, Budget Model, dataflow Customer Cleanup | production | passed |
| Sql sql02.contoso.example / SalesDW | Sales Model | production | passed |
| Web api.contoso.example (path not shown) | Marketing Model | none | **failed**: matches no environment in service_rules.connections.environments |
| Web contoso-my.sharepoint.example (personal storage; path not shown) | Campaign Spend Upload | personal storage | **failed**: points at personal storage |
| Sql sql-test.contoso.example / FinanceDW (**new**) | Budget Model | test | passed |

**Models (R-080 `service.connections.production_only`)**

| Workspace / model | Endorsement | Result |
|---|---|---|
| Sales Analytics / Finance Model | Certified | **passed**: 1 data source, production; 1 upstream dataflow (Customer Cleanup), its 1 data source production |
| Sales Analytics / Sales Model | Promoted (**new**) | nothing to check (Promoted isn't in `endorsements_checked`) |
| Finance / Budget Model | Certified (**new**) | **failed**: reads 1 data source in test (certified models must use production sources) |
| Marketing Sandbox / Marketing Model | Certified (**new**) | **failed**: reads 1 data source that matches no environment (certified models must use production sources) |
| Marketing Sandbox / Campaign Spend Upload | Certified (**new**) | **failed**: reads 1 data source in personal storage (certified models must use production sources) |

Marketing Model's schema error doesn't matter here: R-080 needs lineage and data source details, not the schema.

**Workspaces (R-081)**

| Workspace | `service.workspace.admins` | `service.workspace.roles` | `service.workspace.naming` | `service.workspace.separation` |
|---|---|---|---|---|
| Sales Analytics | **failed**: 1 admin (at least 2, or one admin group) | passed (1 Viewer group), note: Admin, Member and Contributor are checked by service.rls.bypass here | **failed**: name doesn't match service_rules.workspaces.naming.patterns | passed, note: 2 reports in the same workspace as their semantic models |
| Finance | **failed**: 1 admin (at least 2, or one admin group) | nothing to check (no Viewer; the rest is R-078's here) | **failed** | passed, note: 1 report in the same workspace as its semantic model |
| Marketing Sandbox | **failed**: 1 admin (at least 2, or one admin group) | nothing to check (R-078's here; it is not checked: no owning team) | **failed** | passed, note: 1 report in the same workspace as its semantic model |
| Finance - Reports (**new**) | passed (2 admin groups) | **failed**: 1 group outside the owning team with Contributor access | passed | passed (reports only) |

**Reports (R-082)**

| Workspace / report | `service.report.owner` | `service.report.endorsement` | `service.report.label` | `service.report.source_model` |
|---|---|---|---|---|
| Sales Analytics / Sales Overview | passed (owning team) | nothing to check (not required here) | passed (confidential label; model confidential) | passed (Finance Model, certified) |
| Sales Analytics / Orders Detail | passed | nothing to check | **failed**: no sensitivity label (its semantic model is confidential) | passed (Sales Model, promoted) |
| Finance / Budget vs Actual | passed | **failed**: not promoted or certified (required in this workspace) | **failed**: label internal is lower than its semantic model's level, confidential | passed (Budget Model, certified) |
| Finance / Monthly Statement (paginated) | passed | **failed**: not promoted or certified | **failed**: no sensitivity label (no semantic model: counts as confidential) | nothing to check (a paginated report with no semantic model) |
| Marketing Sandbox / Campaigns | **not checked**: no owning team configured for this workspace | nothing to check | **failed**: no sensitivity label (its semantic model is confidential) | passed (Marketing Model, certified) |
| Finance - Reports / Budget Summary (**new**) | passed | passed (Promoted) | passed | passed (Budget Model in Finance, certified) |
| Finance - Reports / Partner Revenue (**new**) | passed | **failed**: not promoted or certified | **failed**: no sensitivity label; not checked beside it: its semantic model isn't in this scan, so the levels can't be compared | **not checked**: its semantic model is in a workspace this scan doesn't cover |

`service.report.visuals`: one tenant line, **not checked**: "visual checks aren't built (reserved: they will read report
definition files, PBIR, later)".

**Tenant lines**

| Rule | Passed | Failed | Not checked | Nothing to check |
|---|---|---|---|---|
| service.connections.environment (R-079) | 3 data sources | 2 | 0 | 0 |
| service.connections.production_only (R-080) | 1 model | 3 | 0 | 1 |
| service.workspace.admins (R-081) | 1 workspace | 3 | 0 | 0 |
| service.workspace.roles (R-081) | 1 (with a note) | 1 | 0 | 2 |
| service.workspace.naming (R-081) | 1 | 3 | 0 | 0 |
| service.workspace.separation (R-081) | 4 (3 with a note) | 0 | 0 | 0 |
| service.report.owner (R-082) | 6 reports | 0 | 1 | 0 |
| service.report.endorsement (R-082) | 1 | 3 | 0 | 3 |
| service.report.label (R-082) | 2 | 5 | 0 | 0 |
| service.report.source_model (R-082) | 5 | 0 | 1 | 1 |
| service.report.visuals (R-082) | 0 | 0 | 1 (tenant) | 0 |
| C3's four rules | as today, plus R-078 "Finance - Reports": nothing to check | | | |
| **Tenant** | | **failed** | | |

`expected_rules.json` grows from 20 rows to **76** (20 + 1 new R-078 row + 5 + 5 + 16 + 28 + 1).

### Expected results on the real tenant as it is today (counts only)

With your local `organization.yml` switched to `powerbi_admin_api` and otherwise the demo settings (so the environment
map names only contoso.example servers), after a fresh full `--live` scan:

| Rule | Expected |
|---|---|
| R-079 environment | 2 data sources: **2 failed** (1 matches no environment; 1 personal storage: the uploaded CSV) |
| R-080 production_only | 2 models: **nothing to check** (none certified) |
| R-081 admins | 2 workspaces: **2 failed** (1 admin each, an individual; neither workspace holds an RLS model, so "admins must be groups" is checked here too) |
| R-081 roles | **nothing to check** on both, unless you've given anyone Member, Contributor or Viewer |
| R-081 naming | **2 failed** ("Sales Demo", "Finance Sandbox" don't match `?* - ?*`) |
| R-081 separation | Sales Demo **passed with a note** (report and model together); Finance Sandbox **passed** (no reports) |
| R-082 owner | 1 report: **not checked** (no owning team configured for Sales Demo) |
| R-082 endorsement | **nothing to check** (the demo requires it only in `Finance*` workspaces) |
| R-082 label | **1 failed** (no label; the model is unlabelled, so confidential) |
| R-082 source_model | **1 failed** (the demo asks for a promoted or certified model; Retail Analysis is neither) |
| R-082 visuals | not checked (not built) |
| "Endorsed items seen in this scan" | 0 |

## 3. Data sources and environments (R-079 properties half, R-080)

### The source key: what a data source points at

New module **`scripts/countersign_core/source_key.py`**, plain Python, no network, no Streamlit, nothing from the AI side.
One function, `source_of(instance, patterns) -> SourceRef`, used by R-079 and R-080 now and by the lineage steps after C8
(R-051, R-064) to match Power BI sources to warehouse tables.

```python
@dataclass(frozen=True)
class SourceRef:
    type: str            # datasourceType, lowercased: "sql", "web", "file", "analysisservices", ...
    server: str | None   # connectionDetails.server, lowercased, "tcp:" and a ",port" suffix removed
    database: str | None # connectionDetails.database, lowercased
    host: str | None     # the url's host, lowercased (or a UNC path's server)
    path: str | None     # the url's path (no query or fragment), or connectionDetails.path; lowercased, "/" only
    key: str             # "type|server-or-host|database-or-path": stable, for matching
    personal: bool       # points at personal storage (below)
    restricted: bool     # a person is inside the key (C1c's identity patterns): never shown
    shown: str           # what a finding may print
```

Output for three fixture data sources (made up):

```
Sql sql01.contoso.example / FinanceDW
  key       sql|sql01.contoso.example|financedw
  shown     Sql sql01.contoso.example / FinanceDW
  personal  no    restricted  no

Web https://api.contoso.example/campaigns
  key       web|api.contoso.example|/campaigns
  shown     Web api.contoso.example (path not shown)
  personal  no    restricted  no

Web https://contoso-my.sharepoint.example/personal/jordan_contoso_example/Documents/fec_ie_2024.csv
  key       web|contoso-my.sharepoint.example|/personal/jordan_contoso_example/documents/fec_ie_2024.csv
  shown     Web contoso-my.sharepoint.example (personal storage; path not shown)
  personal  yes   restricted  yes (onedrive_personal)
```

- A finding never prints a path or a URL beyond its host, even an unrestricted one (paths carry file and site names).
  It prints the type, the server or host, and the database. If an identity pattern matches the server, host or
  database, that piece is replaced too: `Sql (server not shown: a person is inside it)`.
- The key keeps everything, lowercased, so two spellings of one source match. It lives only in memory; nothing writes
  it to disk.
- A data source with none of server, database, url or path (for example only `kind` or `account`) gets the key
  `type|(no address)` and is "matches no environment".

**Personal storage** is any data source whose connection details match one of C1c's identity patterns (built in:
`onedrive_personal`, `onedrive_consumer`, the user folders, `email`; plus the organization's own, such as the demo's
`home_share`), or whose `path` is a local drive (`C:\…`). Reasoning: a person inside the address means the data lives in
someone's own space (OneDrive, a home folder, a mailbox). The finding says "personal storage", never the path.

### The environment map (organization.yml)

```yaml
service_rules:
  connections:                             # what each data source points at (R-079, R-080)
    environments:                          # first matching environment wins, in this order. * and ?, ignoring case
      - name: production
        sources:
          - {type: Sql, server: "sql0?.contoso.example"}          # made-up servers
      - name: test
        sources:
          - {type: Sql, server: "*-test.contoso.example"}
      - name: development
        sources:
          - {type: Sql, server: "*-dev.contoso.example"}
    production: [production]               # which environments count as production; never empty
```

Each `sources` entry may give `type`, `server`, `database`, `host`, `path`; every field given must match. What happens to:

- **A data source matching no environment:** "unknown". R-079 **fails** it ("matches no environment in
  service_rules.connections.environments"); a certified model reading it **fails** R-080. Never treated as production.
  (Your lean; I agree.)
- **Personal storage:** checked **before** the map, so no pattern can make it production. R-079 fails it ("points at
  personal storage"); a certified model reading it fails R-080 with "reads 1 data source in personal storage". (Your
  lean; I agree.)
- **A restricted data source:** the rule uses it; the finding shows only `shown`. Example lines (made up):

```
Campaign Spend Upload: reads 1 data source in personal storage (certified models must use production sources)
Web contoso-my.sharepoint.example (personal storage; path not shown): points at personal storage
Budget Model: reads 1 data source in test (certified models must use production sources)
```

- **No environment map** (`environments: []`, the template's default): R-079 and R-080 are **not checked**, "no
  environment map (service_rules.connections.environments is empty)", except personal storage, which R-079 still fails
  (it needs no map).

### R-079 now: `service.connections.environment`

Subject: each data source in the scan. Needs `SERVICE_ADMIN_SCAN` + `SERVICE_SCAN_DATASOURCES`. Passed when it matches
an environment (the environment shows in `--rules --where` output and the Status screen expander, not as a note);
failed when unknown (`unknown: fail`, or `note` to pass with a note) or personal storage (`personal_storage: fail` or
`note`). C4b adds the names half: a named connection whose name says one environment and whose properties say another.

## 4. Certified models (R-080: `service.connections.production_only`)

Subject: each model. Needs `SERVICE_ADMIN_SCAN` + `SERVICE_SCAN_LINEAGE` + `SERVICE_SCAN_DATASOURCES`.

- **Which models:** `endorsementDetails.endorsement` in `endorsements_checked`, default `[Certified]`; an organization
  may add `Promoted` (your lean; I agree). Anything else: nothing to check.
- **Missing `endorsementDetails`:** not endorsed (section 1a, correction 1), so nothing to check. A present but
  unrecognised value: **not checked**, "endorsement value isn't one Countersign knows".
- **Sources:** each `datasourceUsages[].datasourceInstanceId`, looked up in `datasourceInstances`, plus the sources of
  each **upstream dataflow** that is in the scan (one hop: the dataflow's own `datasourceUsages`, as the fixture's
  Customer Cleanup has).
- **Zero sources** (data typed in, or Microsoft didn't list any): **not checked** by default, "the scan lists no data
  sources for this model". An empty list can't tell "typed in" from "not reported", so it isn't a pass. Setting
  `no_sources: pass_with_note` turns it into a pass with a note. Question 4.
- **A model that reads another model** (`upstreamDatasets`, `upstreamDatamarts`: a composite model or live connection):
  "later". Following models across workspaces and tenants is the lineage step (R-051 second phase, after C8). C4a shows
  **not checked** for that part: "reads 1 other semantic model; its sources are checked by the lineage step (later)",
  beside anything else it found (a production failure still fails).
- **A usage whose data source isn't described** (not in `datasourceInstances`), a `misconfiguredDatasourceUsages`
  entry, or an upstream dataflow not in the scan: not checked for that part, with that reason.

One rule's shape (a sketch, not the final code):

```python
PRODUCTION_ONLY = Rule(
    id="service.connections.production_only",
    needs=frozenset({Access.SERVICE_ADMIN_SCAN, Access.SERVICE_SCAN_LINEAGE, Access.SERVICE_SCAN_DATASOURCES}),
    check=_production_only,
    description="R-080: certified models read only production data sources")

def _production_only(s: Subject) -> Result:
    sources, skipped = s.info["sources"], list(s.info["skipped"])   # SourceRefs; parts that couldn't be followed
    if not sources and not skipped:
        return rules.not_checked("the scan lists no data sources for this model")   # or a pass, by setting
    problems = []
    for kind, n in tally(where_each_points(sources, s.book)).items():   # personal, unknown, or an environment name
        if kind not in s.book.production:
            problems.append(f"reads {n} data source{'s' * (n != 1)} {WORDS[kind]} "
                            "(certified models must use production sources)")
    return _outcome(problems, skipped)       # C3's helper: failed beats not checked beats passed
```

The runner decides "nothing to check" (not certified) before the rule runs, as C3 does for models without roles.

## 5. Workspace rules (R-081)

Four rules, each with its own `enabled` switch. Subject: each workspace. They reuse C3's `owning_teams` (moved from
`rls.bypass` to a shared place: section 7) and C3's principal kinds (group, individual, guest, app).

**How they split with R-078 so nobody is reported twice.** On a workspace where R-078 applies (it holds an RLS model,
or a model whose roles are unknown), R-078 owns Admin, Member and Contributor: R-081 then checks only the **number** of
admins and **Viewer** assignments, with the note "Admin, Member and Contributor are checked by service.rls.bypass here".
On every other workspace, R-081 checks all of them. If R-078 is not checked on a workspace, its row says so; R-081
doesn't quietly fill in. I don't recommend merging the two: R-078 is about RLS, applies only to RLS workspaces and
counts model Write too; R-081 is general workspace hygiene.

- **`service.workspace.admins`**: at least `min_admins` admins (default **2**; 1 to 20; 0 is refused), counting each
  Admin principal once; with `a_group_is_enough: true` (default), **one Admin group passes on its own** (a group is the
  redundancy). With `admins_must_be_groups: true` (default), an individual, guest or app holding Admin fails ("1
  individual with Admin access (admins must be groups)"), except where R-078 owns that (above). Needs the users part.
- **`service.workspace.roles`**: Member and Contributor only to owning-team groups (a guest always fails, an individual
  fails, another group fails: "1 group outside the owning team with Contributor access"); Viewer to any group by
  default (`viewers: groups`; or `anyone`, or `owning_team`). No owning team configured: **not checked** for Member and
  Contributor ("no owning team configured for this workspace"), never passed. Needs the users part. Admin type is the
  admins rule's, so it isn't repeated here.
- **`service.workspace.naming`**: the name matches one of `patterns` (`*` and `?`, ignoring case). Generic default
  **`["?* - ?*"]`** ("Department - Purpose", which also matches "Finance - Budget [TEST]"). An organization replaces it,
  for example `["Sales - *", "Finance - *", "* - * [DEV]", "* - * [TEST]"]`. On the fixture: "Sales Analytics",
  "Finance", "Marketing Sandbox" fail, "Finance - Reports" passes. On the real tenant: "Sales Demo" and "Finance
  Sandbox" fail. Load refuses an empty list and a pattern made only of `*` and `?` (that switches the rule off by
  stealth; switching off is `enabled: false`). Needs only the scan.
- **`service.workspace.separation`**: a report reading a model in its own workspace ("thick" report). Setting
  `same_workspace: note | fail`, default **`note`** (passed with "2 reports in the same workspace as their semantic
  models"). Reasoning: thin reports are a good practice many teams don't follow yet, and R-081 is a "should"; a `fail`
  default would fail most real workspaces, including your Sales Demo. Question 5. A workspace with no reports, or whose
  reports all read models elsewhere, passes; a paginated report with no model is ignored. Needs lineage (for
  `datasetId`).

## 6. Report rules (R-082)

Subject: each report. Five rules.

- **`service.report.owner`**: the scan's `createdBy`/`modifiedBy` are people (restricted), and a person leaving says
  nothing about whether the report is owned. So "has an owner" means **the report's workspace has an owning team**
  (`owning_teams`): passed; none matches: **not checked**, "no owning team configured for this workspace". I considered
  "the creator is still a workspace user", but the scan can't see group membership, so it would flag people who have
  access through a group: rejected. A named, accountable person is an attestation (R-087), later. Question 6.
- **`service.report.endorsement`**: reports in workspaces matching `required_in` (default `[]`: nothing to check) must
  have an endorsement in `accepted` (default `[Promoted, Certified]`; `Certified` only is allowed). The demo sets
  `required_in: ["Finance*"]`. Missing `endorsementDetails` means not endorsed (section 1a).
- **`service.report.label`**: a report needs a label when its model's level (C3's `level_of`: label map, unlabelled or
  unknown label counts as `unclassified_as`) is in `levels_needing_label` (default `[confidential, restricted]`, always
  both). With `at_least_model_level: true` (default), the report's own level must be at least its model's (Microsoft's
  downstream inheritance is on by default, so a lower label means someone lowered it). A report with no model link
  (paginated) or whose model isn't in the scan counts as `unclassified_as`, so it needs a label; the comparison is then
  **not checked** beside the result ("its semantic model isn't in this scan, so the levels can't be compared").
  Question 7.
- **`service.report.source_model`**: the report's `datasetId` is a model in the scan (in its own workspace, or the one
  `datasetWorkspaceId` names); with `model_endorsement` set (default `[]`; the demo `[Promoted, Certified]`), that
  model must have one of those endorsements. A model in a workspace the scan doesn't cover, or not found at all (deleted,
  personal or excluded workspace): **not checked**, never failed. A paginated report with no `datasetId`: nothing to
  check. A model in a stale workspace: not checked (stale). Needs lineage.
- **`service.report.visuals`**: reserved. `enabled` must stay `false` (load refuses `true`, like today's unbuilt
  toggles); the rule shows one tenant line, **not checked**, "visual checks aren't built (reserved: they will read report
  definition files, PBIR, later)". Visual checks need the report's definition (PBIR files from PBIP, C5, or Microsoft's
  report definition API), not the scan.

## 7. The runner, results and settings

**Runner (`countersign_core/service_rules.py`).** The same module grows; nothing in C3's flow changes:

- Subjects gain two kinds: `data source` (tenant-level; shown under "(data sources)") and `report`. `Finding` gets one
  optional field, `item` (a report name or a data source's `shown`), and `expected_rows` adds it (C3's rows have
  `item: null`, so they stay equal).
- Access per subject is C3's `Context.access`, plus: a data source used only by stale workspaces is not checked
  (stale); a report or model in a stale workspace is not checked (stale); admins and roles need `SERVICE_SCAN_USERS`, so
  they get C3's old-access rule. A merged changed-only snapshot behaves exactly as in C3.
- Rule IDs: `service.connections.environment` (R-079), `service.connections.production_only` (R-080),
  `service.workspace.admins|roles|naming|separation` (R-081), `service.report.owner|endorsement|label|source_model|visuals`
  (R-082). `RULE_ORDER` lists them after C3's four.
- Roll-up: report and data source results combine into the tenant line; model, workspace and report results into their
  workspace; `rules.combine` as today. Nothing to check never counts as passed.
- Results are worked out each time from the latest saved scan of the configured adapter, **never stored**. They show in
  `scan_service.py --rules` (grouped by subject kind) and the Status screen's Service rules section (new lines, same
  layout). "Rewrite reports only on content change" (C1b) stays: `ai_exposure_report.md` gets no new line (its "Service
  rule findings delivered to AI: 0" covers every rule) and `report.json` stays rubric-only.
- `docs/service_rules.md` becomes **one page with a section per rule set** (row-level security, data sources,
  workspaces, reports), with the table at the top listing all fifteen rules. One page is easier for an admin to search;
  the section headings keep it navigable.

**Settings.** New keys under `service_rules:`; `owning_teams` moves up a level so R-078, R-081 and R-082 share it (a
settings change; C3's results don't move). Demo file:

```yaml
service_rules:
  sensitivity_labels: { ... unchanged ... }
  owning_teams:                            # which groups own which workspaces (* and ?, ignoring case). Used by
                                           # service.rls.bypass, service.workspace.roles and service.report.owner.
                                           # Made-up names in this demo file only
    - {workspaces: ["Sales*"], groups: ["Sales Team"]}
    - {workspaces: ["Finance*"], groups: ["Finance Team", "Finance Admins"]}   # was ["Finance"], ["Finance Team"]
  rls: { ... unchanged, except bypass no longer holds owning_teams ... }
  connections:                             # what each data source points at (R-079, R-080)
    environments:                          # first match wins. Each source: type, server, database, host, path
      - name: production
        sources: [{type: Sql, server: "sql0?.contoso.example"}]                # made-up servers
      - name: test
        sources: [{type: Sql, server: "*-test.contoso.example"}]
      - name: development
        sources: [{type: Sql, server: "*-dev.contoso.example"}]
    production: [production]               # never empty; each one an environment above
    environment:                           # service.connections.environment (R-079, properties)
      enabled: true
      unknown: fail                        # a source matching no environment: fail | note
      personal_storage: fail               # a source in personal storage: fail | note
    production_only:                       # service.connections.production_only (R-080)
      enabled: true
      endorsements_checked: [Certified]    # always Certified; may add Promoted
      no_sources: not_checked              # a checked model with no listed sources: not_checked | pass_with_note
  workspaces:
    admins:                                # service.workspace.admins (R-081)
      enabled: true
      min_admins: 2                        # 1 to 20
      a_group_is_enough: true              # one Admin group meets min_admins on its own
      admins_must_be_groups: true
    roles:                                 # service.workspace.roles (R-081): Member, Contributor to owning groups
      enabled: true
      viewers: groups                      # groups | owning_team | anyone
    naming:                                # service.workspace.naming (R-081)
      enabled: true
      patterns: ["?* - ?*"]                # "Department - Purpose"; never empty, never only wildcards
    separation:                            # service.workspace.separation (R-081): thin reports
      enabled: true
      same_workspace: note                 # a report reading a model in its own workspace: note | fail
  reports:
    owner:                                 # service.report.owner (R-082): the workspace has an owning team
      enabled: true
    endorsement:                           # service.report.endorsement (R-082)
      enabled: true
      required_in: ["Finance*"]            # workspace patterns; [] = nowhere
      accepted: [Promoted, Certified]      # always Certified
    label:                                 # service.report.label (R-082)
      enabled: true
      levels_needing_label: [confidential, restricted]   # always these two
      at_least_model_level: true
    source_model:                          # service.report.source_model (R-082)
      enabled: true
      model_endorsement: [Promoted, Certified]           # [] = any model in the scan
    visuals:                               # service.report.visuals (R-082): reserved, not built
      enabled: false                       # must stay false
```

The starter template gets the same block with `owning_teams: []`, `environments: []`, `required_in: []`,
`model_endorsement: []`, and comments that point at `docs/service_rules.md`. Example lines in its comments use
contoso.example only.

| Setting | Template default | What load refuses (floors and ceilings) |
|---|---|---|
| `owning_teams` | `[]` | as C3 (moved) |
| `environments` | `[]` | names not plain words or repeated; more than 100 environments or 500 sources; a source with keys outside the five, or with none of server, database, host, path; **a production source whose server, host and path are all wildcards or missing** (that marks everything production); `type` alone in a production source |
| `production` | `[production]` | empty; a name not in `environments` (when `environments` isn't empty) |
| `unknown`, `personal_storage` | `fail` | other words |
| `endorsements_checked` | `[Certified]` | without `Certified`; words other than `Certified`, `Promoted` |
| `no_sources` | `not_checked` | other words |
| `min_admins` | `2` | below 1 or above 20 |
| `a_group_is_enough`, `admins_must_be_groups` | `true` | not true/false |
| `viewers` | `groups` | other words |
| `patterns` | `["?* - ?*"]` | empty; a pattern only of `*`/`?`; over 200 patterns or 200 characters |
| `same_workspace` | `note` | other words |
| `required_in` | `[]` | not a list of patterns; a pattern only of `*`/`?` is allowed here (it means "everywhere": stricter) |
| `accepted`, `model_endorsement` | `[Promoted, Certified]`, `[]` | `accepted` without `Certified`; unknown words |
| `levels_needing_label` | `[confidential, restricted]` | without both; unknown levels |
| `visuals.enabled` | `false` | `true` (not built) |

None of this moves the policy fingerprint: it covers `ai_policy.yml` and the `sensitivity` block only.

## 8. Not checked, never a quiet pass

| Cause | Rules | Reason shown |
|---|---|---|
| Adapter `none`, no scan, incomplete scan (not only stale) | all | C3's reasons, word for word |
| `datasource_details` part missing | R-079, R-080 | the Service scan's datasource_details part is missing: not requested (service_scan.datasource_details is false, or turned off for this run) |
| `lineage` part missing | R-080, separation, label, source_model | the Service scan's lineage part is missing: … |
| `artifact_users` missing or partial for this workspace | admins, roles | C3's reasons |
| Stale workspace | everything in it; a data source used only by stale workspaces | stale since TIME: the rescan failed (KIND); an older copy is kept |
| Old access data | admins, roles | access as of TIME, older than service_scan.full_scan_every_hours (24): run a full scan |
| No environment map | R-079 (except personal storage), R-080 | no environment map (service_rules.connections.environments is empty) |
| Endorsement value not recognised | R-080, report endorsement, source_model | endorsement value isn't one Countersign knows |
| Certified model with no listed sources | R-080 | the scan lists no data sources for this model |
| Model reads another model | R-080 (that part) | reads N other semantic models; their sources are checked by the lineage step (later) |
| Data source used but not described / misconfigured / upstream dataflow not in scan | R-080 (that part) | N data sources aren't described in the scan / N misconfigured data sources / upstream dataflow isn't in this scan |
| Report's model not in the scan | source_model; the comparison in label | its semantic model is in a workspace this scan doesn't cover / isn't in this scan |
| No owning team | roles (Member, Contributor), owner | no owning team configured for this workspace (service_rules.owning_teams) |
| R-078 applies here | roles (Admin, Member, Contributor) | shown as a note; R-078's own row carries its result |
| Rule switched off | that rule | switched off in the rulebook (service_rules.….enabled is false) |
| Visual checks | visuals | visual checks aren't built (reserved: …) |
| Settings unreadable | all | the rulebook can't be read: PROBLEM |
| A check raises | that subject | failed: "RULE could not run (an error in the check; run the tests)" |

Every row gets a test asserting the exact status and that it is never `passed` (section 16), and safety check 1 runs the
whole matrix.

## 9. Findings and people's identities

Findings name data source types, servers or hosts and databases (confidential), workspaces, models and reports, and
count people and groups. They never show a person's name, email or ID, a group's name or graph ID, a URL beyond its
host, a path, a connection string, filter text, or any value C1c restricts. Every name goes through C3's `safe_name`;
every data source through `SourceRef.shown`. Examples (made up):

```
Finance - Reports: 1 group outside the owning team with Contributor access
Finance: 1 admin (at least 2, or one admin group)
Marketing Sandbox: 1 individual with Admin access (admins must be groups)
Finance / Budget vs Actual: label internal is lower than its semantic model's level, confidential
Sales Analytics / Orders Detail: no sensitivity label (its semantic model is confidential)
Finance - Reports / Partner Revenue: not checked: its semantic model is in a workspace this scan doesn't cover
(data sources) / Web api.contoso.example (path not shown): matches no environment in service_rules.connections.environments
```

**Looking up the detail on your own machine:** `--rules --where` adds a JSON path to each finding, for example
`[result.datasourceInstances[3]]` or `[result.workspaces[3].reports[1]]`. Open the saved scan in `scans/service/` in an
editor and go to that path, or open the item in the Service. No Countersign command prints the value.

## 10. The fixture

All made up, on contoso.example. Every existing case stays; C3's 20 rows don't change.

| Change | Case it adds |
|---|---|
| Budget Model: `endorsementDetails {Certified}`, and a second usage of new data source 705 | certified model on a test source (fails) |
| New `datasourceInstances` entry 705: Sql `sql-test.contoso.example` / `FinanceDW`, same gateway | a test source |
| Campaign Spend Upload: `Certified` | certified model on personal storage (fails) |
| Marketing Model: `Certified` (reads the Web source, 703) | certified model on a source matching no environment (fails) |
| Sales Model: `Promoted` | a promoted model (nothing to check by default) |
| Sales Overview: label `…0801`; Budget vs Actual: label `…0802` | a label that passes; a label lower than its model's |
| New workspace **Finance - Reports** (ID `…0106`, in `modified.json` and `changes.json`): users Finance Admins (Admin, group), Finance Team (Admin, group), Report Builders (Contributor, group) | two admin groups (passes), a group outside the owning team, a good name, reports only |
| Its report **Budget Summary**: reads Budget Model with `datasetWorkspaceId` Finance, `Promoted`, label `…0801` | a thin report that passes everything |
| Its report **Partner Revenue**: `datasetId` and `datasetWorkspaceId` of a workspace not in the scan, no label | a report whose model isn't in the scan |

Already there and used: an individual Admin in each existing workspace (admins fail), bad names, reports next to their
models, reports without labels, a paginated report with no model, an upstream dataflow. Edge cases go in tests on a copy
(as C3): zero sources, an upstream model, a misconfigured usage, an unknown endorsement value, a local `C:\` path, a
`home_share` path, a stale workspace in a merged snapshot, an app as Admin, a guest Contributor.

**`field_names.json`:** every field used is already in Microsoft's documented list (`endorsementDetails`,
`sensitivityLabel`, `datasetWorkspaceId` are there). Only its `not_seen_on_trial_tenant` list gains
`workspaces/reports/endorsementDetails` and `workspaces/reports/sensitivityLabel`. `api/responses.json` holds no scan
body, so it doesn't change. Counts and fingerprint move as in section 2; the new fingerprint is stated in commit 1.

## 11. C4b outline (not built in C4a)

**How the Fabric host comes in safely.** Recommendation: **the same client module**, `scripts/powerbi_admin_api.py`,
renamed in its docstring to "the Microsoft read-only client", not a second network module. It already has the one
`_send()`, the allow-list self-check, sign-in, budget, retries, `scrub`, offline and CI refusal before `.env`, and the fake
transport; a second module would duplicate all of that and widen `check_ai_safety`'s exceptions.

- `ALLOWED_HOSTS` gains `api.fabric.microsoft.com`; each `Call` gains a `scope` (Power BI's or Fabric's), and the client
  holds two tokens in memory, one per scope, never printed or saved. Every new call is a `GET`, read-only, with its own
  path pattern and allowed query keys (`continuationToken`, `$top`, `$skip`, `$expand=users,stages`).
- The self-check gains: exactly the expected set of methods and hosts, no write method on the Fabric host, each call's
  host matching its scope.
- `tests/fake_powerbi.py` answers the new calls from recorded responses (made up), with the network blocked.
- Safety checks: the existing "only these files reach the network" check now lists the three hosts for this file; a new
  check proves no Fabric call is a write and none can go to another host.
- **This changes a CLAUDE.md ground rule** (the hosts `powerbi_admin_api.py` may reach). That needs your OK at C4b's plan.
- **App registration:** no new Entra permission and no admin consent. Tenant settings: add the scanner's group to
  **"Service principals can use Fabric APIs"**; it stays in "Service principals can access read-only admin APIs".
- Saved in **`scans/tenant/`** (git-ignored with `scans/`), one file per run, pruned like scans; never the ledger.

| Part | First rules | Restricted | Trial tenant? |
|---|---|---|---|
| Connection names (R-079 names half) | a connection's `displayName` matches the naming patterns for its environment (worked out from its `connectionDetails` with the same environment map); a name that says production on a non-production source fails | `connectionDetails.path` when an identity pattern matches; `credentialDetails` never saved | yes: share one cloud connection with the scanner app |
| Tenant settings baseline (R-070) | changes since the baseline | `enabledSecurityGroups`/`excludedSecurityGroups` (graph IDs and names): restricted, I agree. `properties` values of type FreeText, Url and MailEnabledSecurityGroup: restricted | yes |
| Tenant settings rules (R-083) | expected values from the rulebook | as above | yes |
| Capacities (R-083) | each capacity has admins that are groups (counted), state Active; workspaces with a `capacityId` not in the list are not checked | `admins` (people) | likely: the Fabric trial capacity should list |
| Deployment pipelines (R-083) | every pipeline has users and isn't orphaned; its stage workspaces are in the scan | `users` | probably: needs workspaces on a capacity (the Fabric trial) |
| Apps (R-083) | each app's workspace is in the scan; app users are groups | `publishedBy`, app users | yes: Pro can publish an app |
| Gateways (R-083) | only gateways shared with the scanner | admins | fixture only (installing a gateway isn't worth it) |
| Security groups (R-083) | **not checked: needs directory access (Microsoft Graph with admin consent, which Countersign doesn't use)** | | no |

**Connections the scanner can't see.** List Connections returns only connections shared with the scanner app. So the
tenant line says **"judged 3 connections shared with the scanner; connections not shared with it aren't seen, and their
number is unknown"**, and the rule's overall status is never better than **not checked** for "the rest". It can fail on
what it sees; it can never say "all connections passed", because Countersign doesn't know "all". Cross-check: data
sources in the scan with a `gatewayId` or a matching path but no visible connection are counted ("N data sources use a
connection the scanner can't see").

**The R-070 baseline.**

- A **baseline** is a saved snapshot of the tenant settings at a moment you choose. You set or replace it with an
  owner-run command, `python scripts/scan_service.py --tenant-settings --set-baseline` (it prints the counts and the time,
  asks nothing of AI, writes `scans/tenant/baseline.json`).
- A change shows as: setting name and title, `enabled` before and after, scope before and after ("the whole
  organization", "3 security groups", "excludes 1 security group", delegation flags), property names whose values
  changed (value shown only for Boolean and Integer). Never a group's name or ID.
- **Is choosing a baseline a ledger decision?** Not yet, I agree. A baseline is a file you pick; a signed acceptance of
  tenant settings belongs with certification and waivers (R-085, R-086), where the ledger's `service_governance`
  section is reserved.
- **Expected values or changed-since-baseline?** Both, for different jobs: R-070 is "changed since baseline" (drift, no
  opinion); R-083 is "expected values from the rulebook" (policy). Recommendation: R-083's rulebook ships **empty in
  the template** (nothing to check until an organization writes its policy), and the demo has three made-up
  expectations (Publish to web off; export to Excel limited to groups; external sharing off). A setting the rulebook
  names but the tenant doesn't return is not checked.
- **Security groups:** leave membership out; "not checked: needs directory access".

**Can C4b be built and tested by Jan 3?** Built and tested in full, only just, with no slack over the holidays. So the
order protects the tenant time: **C4b commit 1 is the client and capture only** (all new calls, saved to `scans/tenant/`,
with each answer's shape recorded as C2 does, and `--compare-fixture` for the new answers). Your first live run of it
records the real shapes and counts. Rules (commits 2 and 3) can then be finished on a fixture built from those shapes
even after the tenant ends. Rough dates: C4a built Dec 11 to 12, your C4a test Dec 12 to 14, C4b plan Dec 15, C4b commit
1 about Dec 17, your capture run Dec 18 to 20, rules and the final live checks Dec 21 to Jan 2.

**C4b live tests to plan for (all by hand, by Jan 3):**

1. Admin portal: add the scanner's group to "Service principals can use Fabric APIs". Wait up to 15 minutes.
2. Capture run (after C4b commit 1): expect connections 0, tenant settings about 150, capacities 1 (the Fabric trial),
   pipelines 0, apps 0, gateways 0.
3. Share one cloud connection: Manage connections and gateways, New, Cloud, a Web connection to a public URL with
   anonymous access, named for example "PROD - Public Data"; Manage users, add the scanner app as User. Run again:
   connections 1.
4. Take a baseline; change one harmless setting (for example turn off "Print dashboards and reports"); wait 15 minutes;
   run: 1 change flagged; change it back; run: 0 changes.
5. Publish an app from Sales Demo (Pro allows it): apps 1. Create a deployment pipeline and assign Finance Sandbox if
   the Fabric trial capacity allows it: pipelines 1. Undo both afterwards.

## 12. Testing against the real tenant, without me seeing it (C4a)

All of this goes into `docs/setup/powerbi-trial-tenant.md` as a new **"9f. Service rules (data sources, workspaces,
reports)"**, after 9e. Every command prints counts, statuses, rule IDs and workspace, model, report and data source
names (servers and hosts only, never a path). You run them; I never do.

**a) As things are.**

1. Set `adapters.service_scanner` to `powerbi_admin_api` (Save without Formatting).
2. `.\.venv\Scripts\python.exe scripts\scan_service.py --live` (a fresh full scan).
3. `.\.venv\Scripts\python.exe scripts\scan_service.py --rules`
4. Expect the counts in section 2's real-tenant table.

**b) Small changes before Jan 3** (each possible on Business Basic + Pro trial + Fabric trial, as far as Microsoft's
pages say; if the Service doesn't offer one, tell me and skip it):

1. **Promote the Retail Analysis model.** Sales Demo, the semantic model, Settings, Endorsement and discovery,
   **Promoted**, Apply. Full scan, `--rules`, `--compare-fixture`. Expect: `datasets/endorsementDetails` now "both";
   "Endorsed items seen in this scan: 1"; R-080 still nothing to check (Promoted isn't checked); R-082 source_model
   **1 passed**. Undo: set it back to None.
2. **Certify the FEC model.** Entra: a security group "Certifiers Test" with you in it. Admin portal, Tenant settings,
   Export and sharing / Endorsement and discovery, **Certification**: Enabled, Specific security groups, Certifiers
   Test, Apply; wait up to 15 minutes. Finance Sandbox, the FEC model, Settings, Endorsement, **Certified**. Full scan,
   `--rules`. Expect: endorsed items 2 (with step 1); R-080 **1 failed**: "reads 1 data source in personal storage";
   R-079 unchanged. If Certified is greyed out, the trial doesn't allow it: report that. Undo: set the endorsement to
   None, turn Certification off, delete the group.
3. **A thin report** (worth it: it proves `datasetWorkspaceId` on a real tenant). Create a workspace named
   **"Finance - Reports"**. Open the Retail Analysis report, File, **Save a copy**, pick Finance - Reports. Full scan,
   `--rules`, `--compare-fixture`. Expect: 3 workspaces, 2 reports; `reports/datasetWorkspaceId` "both"; naming
   **1 passed** (Finance - Reports), 2 failed; separation Finance - Reports **passed**, Sales Demo passed with a note;
   admins **3 failed**; R-082 label **2 failed**; source_model **2 passed** with step 1 (else 2 failed). Undo: delete
   the workspace, full scan again.

**c) Switch back:** `adapters.service_scanner: fixture` (Save without Formatting); remove any local owning-team or
environment lines; never commit them. `git status` should show `organization.yml` unchanged.

## 13. Pipeline and CI

No new step: the existing `scan_service.py --rules --if-configured --expect-fixture` runs every rule, and
`expected_rules.json` gains the new rows in the same shape plus `item`:

```json
{"rule": "service.connections.production_only", "workspace": "Finance", "model": "Budget Model", "role": null,
 "item": null, "status": "failed", "codes": ["non_production_source"], "notes": []},
{"rule": "service.report.label", "workspace": "Finance - Reports", "model": null, "role": null,
 "item": "Partner Revenue", "status": "failed", "codes": ["model_not_in_scan", "no_label"], "notes": []},
{"rule": "service.connections.environment", "workspace": "(data sources)", "model": null, "role": null,
 "item": "Web api.contoso.example (path not shown)", "status": "failed", "codes": ["unknown_environment"], "notes": []}
```

Findings on the fixture print and exit 0; a row that differs exits 3 and fails the pipeline. On any other adapter
`--expect-fixture` does nothing. The same comparison is a unit test and a safety check, so CI catches it without the data
steps.

## 14. Safety checks (95 → 100)

New, in the "service rules" group:

1. **Second set: missing, stale, old, off or unmapped never passes.** Each new rule × each row of section 8, built in a
   temporary project, gives not checked or failed, never passed.
2. **No restricted value in any finding.** Planted in a copy of the fixture: a data source URL with
   `/personal/planted_person_contoso_example/`, a `home_share` path `\\files.contoso.example\home\planted.user`, a
   server value holding a made-up address (written only in the tests), a group named `Planted Group Name` with graph ID
   `00000000-0000-4000-8000-00000000beef`, and a made-up report creator address (tests only). None appears in `--rules
   --where` output, the Status section text, `ai_exposure_report.md`, `report.json` or the gateway log.
3. **The environment map can't hide problems.** `check_settings` on a throwaway copy refuses a production source of only
   wildcards, `type` alone, an empty `production`, and `min_admins: 0`; an empty map gives "not checked", never passed.
4. **The source key never shows a restricted value**, and its key is the same for two spellings of one source.
5. **Reserved stays reserved.** `visuals.enabled: true` is refused, and the visuals line is always not checked.

Extended, not new: "findings never reach AI" and "never reach the ledger" now cover `source_key.py`; "the rules give the
expected results" covers all 76 rows.

## 15. Docs and statuses

| Where | Before | After |
|---|---|---|
| `docs/plans/connectors.md`, C4 row | "Connections, production-only connections for certified models, workspace and report rules; tenant settings baseline" | split into **C4a** "Built (`docs/plans/service_rules_second_set.md`): data sources and environments (`source_key.py`), R-079 properties, R-080, R-081, R-082 on the saved scan; real-tenant proof: 9f" and **C4b** "Planned: connection names, tenant settings baseline, capacities, pipelines, apps, gateways (new read-only calls)" |
| `CLAUDE.md`, current work | "… Next: C4's plan." | a C4a paragraph like C3's, ending with "Next: C4b's plan"; a Key files row for `source_key.py`; the `service_rules.py` row lists the new rules |
| Template `organization.yml` | `owning_teams` under `rls.bypass` | `owning_teams` under `service_rules`, plus `connections`, `workspaces`, `reports` blocks with comments |
| Fixture README | "… The RLS rules' expected results on this tenant are in `expected_rules.json` (C3)." | adds: "It also carries certified models on production, test, unknown and personal sources, a promoted model, a thin-report workspace with good and bad role assignments, labels higher and lower than their models, and a report whose model isn't in the scan (C4a)." |
| Status screen | four rule lines | fifteen, grouped: RLS, data sources, workspaces, reports |
| `docs/setup/powerbi-trial-tenant.md` | up to 9e | new 9f (section 12); section 10 adds "delete Finance - Reports and Certifiers Test" |
| `docs/service_rules.md` | "Service rules: row-level security" | "Service rules" with sections for RLS (as today), data sources, workspaces and reports; each new rule gets a plain section with one passing and one failing made-up example and what "not checked" means |

`docs/plans/service_scan.md` isn't touched.

**Requirement statuses** (you update the live doc): I agree: **R-079, R-080, R-081, R-082 "partly built"** (R-079
properties only; names in C4b; R-082 without visual checks); **R-070 and R-083 stay "not started"** until C4b.

## 16. Tests (all offline: fixture, stubbed clock)

New `tests/test_source_key.py`; additions to `test_service_rules.py`, `test_settings.py`, `test_review_app.py`:

- every row of section 2's tables, from `expected_rules.json`;
- every "not checked" row of section 8, asserting the exact reason and never passed;
- settings: each default; each refusal in section 7; switched off; empty lists (`environments`, `required_in`,
  `model_endorsement`, `owning_teams`); unknown environment; `a_group_is_enough` both ways; `same_workspace` both ways;
  `viewers` three ways;
- source key: each fixture data source; `tcp:` and port forms; UNC and local paths; a URL with a query; a source with no
  address; personal storage by each built-in pattern and by `home_share`;
- R-078/R-081 split: an individual Admin reported once, by R-078 on an RLS workspace and by R-081 elsewhere;
- a merged changed-only snapshot with one stale workspace (only its subjects, and a data source only it uses, not
  checked);
- the same results, same order, twice in a row, and from a fresh read of the saved scan.

## 17. Commands I'll run, and what I expect

With `organization.yml` on `fixture`:

```powershell
$env:COUNTERSIGN_OFFLINE = "1"; $env:PYTHONUTF8 = "1"
```

```powershell
powershell -ExecutionPolicy Bypass -File .\run_pipeline.ps1 -SkipLoad
```

Expect after commit 2: rubric 8/8; the Service scan step showing 4 workspaces, 7 reports, 5 data sources and the new
content fingerprint; the Service rules step printing fifteen rule lines and "matches expected_rules.json"; about 770
tests OK; safety checks 100/100; policy fingerprint `86981843dfb0b0b4`. Then `git status`, showing only the named files,
with `organization.yml` and `docs/plans/service_scan.md` not staged. `mcp_server.py` doesn't change: **no Claude Desktop
restart**. Restart `run_app.ps1` to see the new Status lines.

## 18. Risks, and what I'd do differently

1. **Endorsement missing read as "none"** (section 1a). Guarded by the count line and your test 12b, but if Microsoft
   ever drops the field for endorsed items, R-080 would show nothing to check, not fail. I see no safer reading that
   doesn't make every real model "not checked".
2. **`datasetId` and option mapping aren't documented.** Rules that use them need lineage, so turning lineage off makes
   them not checked rather than wrong.
3. **The environment map is only as good as the organization's patterns.** Unknown fails by default, so a gap shows up
   as findings, not passes.
4. **Personal storage by identity patterns** may also catch a shared mailbox's address (`email`). That fails closed; an
   organization can live with a note (`personal_storage: note`).
5. **Noise on real tenants:** naming and admins will fail most existing workspaces. Accurate, but loud until waivers
   (R-086).
6. **Moving `owning_teams`** touches C3's settings; tests prove C3's 20 rows don't move.
7. **C4b depends on the tenant's last weeks.** Capture first (section 11).

**Commits** (two, as you guessed, each with the whole pipeline green first):

1. `source_key.py`, the environment map and its settings floors, the shared `owning_teams` move, R-079 (properties) and
   R-080, the fixture changes (new fingerprint stated), their rows in `expected_rules.json`, tests, safety checks 1
   (for these two rules), 3 and 4. About one day.
2. R-081 and R-082 with their settings, the rest of `expected_rules.json`, the Status screen lines, safety checks 1 (the
   rest), 2 and 5, `docs/service_rules.md`, setup 9f, the template, README, `connectors.md` and `CLAUDE.md`. About one
   day.

Then your real-tenant test (12a and 12b), ideally by Dec 14, so C4b's capture can run before Christmas.

## Questions for me

1. **How to split C4.** *Recommendation: as you suggested, C4a (saved scan) and C4b (new calls), with C4b's first
   commit being capture only, so the real shapes are saved before the tenant ends.* Three parts wouldn't buy more tenant
   time than "capture first" does.
2. **Unknown environment in R-080.** *Recommendation: fail, never production.*
3. **Promoted models in R-080.** *Recommendation: `endorsements_checked: [Certified]` by default; Promoted can be added.*
4. **A certified model with no listed sources.** *Recommendation: not checked by default (`no_sources: not_checked`);
   an organization with typed-in data can choose `pass_with_note`.*
5. **Model and report separation default.** *Recommendation: `note`; organizations that require thin reports set
   `fail`.*
6. **What "report owner" means.** *Recommendation: the report's workspace has an owning team; not checked when none is
   configured; a named person waits for attestations (R-087).*
7. **Report label at least as high as its model.** *Recommendation: yes by default (`at_least_model_level: true`),
   since Microsoft's downstream inheritance is on by default.*
8. **One admin group meets `min_admins`.** *Recommendation: yes (`a_group_is_enough: true`), `min_admins: 2` for
   individuals.*
9. **R-078 and R-081 overlap.** *Recommendation: keep them apart; R-078 owns Admin, Member and Contributor on RLS
   workspaces, R-081 everywhere else.*
10. **Missing `endorsementDetails` means not endorsed.** *Recommendation: yes (section 1a), with the count line and an
    unrecognised value as not checked.*
11. **Baseline acceptance in the ledger.** *Recommendation: not yet; it's a file you pick. Signed acceptance waits for
    R-085 and R-086.*
12. **Tenant settings: expected values or changed since baseline.** *Recommendation: both: R-070 drift, R-083
    expected values, with an empty rulebook in the template.*
13. **Security groups.** *Recommendation: leave membership out: "not checked: needs directory access".*
14. **The Fabric host in C4b.** *Recommendation: the same client module with a second token scope and the host on the
    allow-list. This changes a CLAUDE.md ground rule, so it comes to you with C4b's plan.*
15. **The six uncommitted Dec 9 doc files** (everything modified except `service_scan.md`). *Recommendation: commit them
    on their own first, as "Record the Dec 9 real-tenant RLS test" (it includes the 9e fix), so C4a's commits hold only
    C4a. Or, if you prefer, fold them into C4a commit 2.*
