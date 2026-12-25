# Set up a Power BI trial tenant for the Service scan

A checklist for connecting Countersign's read-only Power BI Service scan (`adapters.service_scanner:
powerbi_admin_api`) to a trial tenant. Follow it on the day the trial starts. Names here are examples; use your own.
Microsoft's pages were checked on 2026-12-04; if a screen looks different, the linked page is the authority.

Countersign only reads metadata through Microsoft's admin scanner APIs. It never reads data rows, never writes to
Power BI, needs no capacity and no workspace role, and sends nothing from a scan to AI.

## 1. Before you start

- A trial tenant that isn't tied to any employer, and a Fabric administrator role in it (the trial's first user
  has it).
- Metadata scanning "requires no special license". Creating shared workspaces and publishing test models needs
  Power BI Pro (or a Pro trial).
- Pro workspaces (shared capacity) are enough: no Fabric capacity is needed for the scan or the test content.
- Give the admin user a generic username and display name from the start. Renaming it later doesn't change
  OneDrive paths already built from the old name, or "configured by" on existing models.

## 2. Register an app

Entra ID → App registrations → New registration: single tenant, no redirect URI, for example `countersign-scanner`.
Note the **Directory (tenant) ID** and the **Application (client) ID**.
[Register an application](https://learn.microsoft.com/en-us/entra/identity-platform/quickstart-register-app)

## 3. Add a client secret with a short expiry

The app → Certificates & secrets → New client secret. **Expiry: 30 days**, created the day the trial starts. Copy the
**Value** column, not **Secret ID**, once, straight into `.env` (step 6). The value is shown only right after you
create the secret. Never paste it anywhere else.

## 4. Confirm the app has no Power BI permissions

Entra ID → Enterprise applications → the app → Permissions must list **no admin-consent-required permissions**, and
API permissions must not include `Tenant.Read.All` or `Tenant.ReadWrite.All`. With a service principal those make the
scanner calls fail. Don't add any Power BI permission.

## 5. Create a security group and add the app

Entra ID → Groups → New group: type **Security**, for example `countersign-scanners`. Add the app as its only member.

## 6. Put the three values in `.env`

On the machine that runs the scan, in the project's `.env` (git-ignored, never committed):

```
POWERBI_TENANT_ID=<Directory (tenant) ID>
POWERBI_CLIENT_ID=<Application (client) ID>
POWERBI_CLIENT_SECRET=<the secret value>
```

Countersign reads these three keys from `.env` only, never from environment variables, and never prints them. If
one is missing or empty, the scan stops before any call and names the key.

## 7. Turn on the tenant settings

Fabric admin portal → Govern → Configurations → Tenant settings → **Admin API settings** (needs a Fabric
administrator):

- **Service principals can access read-only admin APIs**: Enabled → Specific security groups → `countersign-scanners`
  → Apply.
- **Enhance admin APIs responses with detailed metadata**: Enabled (tables, columns, measures).
- **Enhance admin APIs responses with DAX and mashup expressions**: Enabled (needs the previous one).
- Leave **Service principals can access admin APIs used for updates** off. Countersign never writes.

For the tenant capture (9g, Connectors C4b) there is one more, under **Developer settings**: **Service principals can
call Fabric public APIs**. Microsoft turns it on by default for new tenants. If it is already on for the whole
organization or for `countersign-scanners`, change nothing; if it is off, turn it on for `countersign-scanners` only.

Settings can take a while to apply. Microsoft doesn't give a time; on the first trial tenant they worked after
about 20 minutes (one data point, not a promise).

- [Enable service principal authentication for admin APIs](https://learn.microsoft.com/en-us/fabric/admin/enable-service-principal-admin-apis)
- [Set up metadata scanning](https://learn.microsoft.com/en-us/fabric/admin/metadata-scanning-setup)

## 8. Give the models something to return

Refresh or republish each test semantic model once, and open a report on any DirectQuery model. Otherwise they come
back without tables. Real-time datasets, models with object-level security, Analysis Services live connections and
Excel full-fidelity datasets aren't supported and come back with a `schemaRetrievalError`; Countersign records
Microsoft's reason. [Run metadata scanning](https://learn.microsoft.com/en-us/fabric/governance/metadata-scanning-run)

- Put test content in the shared workspace, never My workspace: the scan skips personal workspaces. Microsoft's
  built-in samples from the Learn center can leave the semantic model in My workspace, so download the sample
  `.pbix` and upload it instead: the shared workspace → Import → Report, Paginated Report or Workbook.
- An uploaded sample's refresh fails (it can't reach the original source). That's expected: uploading counts as
  publishing, so the scan still returns its tables.
- To make a model from a CSV: the shared workspace → New item → Semantic model → CSV → Upload file. The file is
  stored in the uploader's OneDrive, so the uploader's username appears in the data source path and the table's
  query (see the R-037 follow-up in `docs/plans/connectors.md`).

## 9. Turn it on and run it

1. In `governance/organization.yml` set `adapters.service_scanner: powerbi_admin_api`.
2. Make sure offline mode is off in your shell (`COUNTERSIGN_OFFLINE` unset). CI always stays offline.
3. Dry run: shows every call it would make, and which keys are set, without calling anything:

   ```powershell
   .\.venv\Scripts\python.exe scripts\scan_service.py --dry-run
   ```

4. First real run. `--live` is needed on every real run:

   ```powershell
   .\.venv\Scripts\python.exe scripts\scan_service.py --live
   ```

What you might see:

- **"sign-in failed"** with an `AADSTS` code: the tenant ID, client ID or secret in `.env` is wrong, or the secret
  expired (steps 2, 3 and 6). **`AADSTS7000215`** (invalid client secret) almost always means the secret's ID was
  copied instead of its value (step 3). Nothing was called or saved; fix `.env` and run again.
- **403** with "Likely causes": the tenant setting is off or not applied yet, the app isn't in the group, or the app
  has admin-consent permissions (steps 4, 5 and 7). Wait for the settings to apply and run again. If it persists
  after all three are checked, the embedding setting "Allow service principals to use Power BI APIs" is the last
  thing to try; the scanner pages don't ask for it.
- **INCOMPLETE**: some batches didn't finish (throttling, Power BI errors, a scan that never succeeded). The missing
  workspaces are listed, and every Service rule on that scan shows "not checked". Run again later.

The pipeline (`run_pipeline.ps1`) never scans a real tenant: with this adapter it says scans run only by hand.

## 9b. Check a scan for people inside text

A file uploaded in the browser lives in the uploader's OneDrive, so their username sits inside the data source's
URL and the table's query (`/personal/<user>/`). Countersign restricts any value like that as a whole (Connectors
C1c). To see what it finds in a saved scan without printing anything from it:

```powershell
.\.venv\Scripts\python.exe scripts\scan_service.py --identities
```

It checks the newest real-tenant scan (or name one: `--identities RUN_ID`) with today's patterns and prints counts,
field paths, pattern names and data source types only, never a value:

```text
Values with a person inside text: 2, all classified restricted
  datasourceInstances/connectionDetails/url     1  (onedrive_personal)
  workspaces/datasets/tables/source/expression  1  (onedrive_personal)
Values that match a pattern but are not restricted: 0
No value was printed.
```

Saved scans are classified when they are read, so an older scan is covered without scanning again.

To check a fresh live run:

1. In `governance/organization.yml`, change `adapters.service_scanner: fixture` to `powerbi_admin_api`. Save without
   formatting (the repo's VS Code settings turn format-on-save off for YAML).
2. Turn offline mode off in that shell: `Remove-Item Env:COUNTERSIGN_OFFLINE -ErrorAction SilentlyContinue`.
3. `.\.venv\Scripts\python.exe scripts\scan_service.py --live`
4. `.\.venv\Scripts\python.exe scripts\scan_service.py --identities`
5. Change the adapter back to `fixture` and save. `git status` should show `organization.yml` unmodified. Never commit
   the switch.

## 9c. Check the fixture against your scan

The made-up fixture tenant was built from Microsoft's docs. To compare its shape with your real scan without printing
anything from it (Connectors C2):

```powershell
.\.venv\Scripts\python.exe scripts\scan_service.py --compare-fixture
```

It reads the newest real-tenant scan (or name one: `--compare-fixture RUN_ID`) and prints one line per field path:
whether it is in both, only the real scan or only the fixture, its type and how often it occurs. Only words from
`fixtures/powerbi_service/field_names.json` are printed; any other key shows as `(unlisted key)` with a count of
distinct keys. Then it compares Microsoft's answers with the recorded responses: a scan from before C2 kept call counts
only; live runs from C2 on also record status codes, header names and body field types (never a value).

Paste the output into a Countersign session; the fixture is then corrected with made-up values in the real shape. If a
line shows `(unlisted key)`, you can look the field up in your own scan file and say its name: it is Microsoft's field
name, not tenant data. Don't paste anything from the scan file itself.

## 9d. Changed-only scans

In plain words, with an example day: `docs/changed_only_scans.md`.

`--changed` scans only the workspaces that changed since the newest saved scan of this tenant, and merges them into
it, so every saved scan is still a complete picture (Connectors C2). It uses Microsoft's time (the sign-in answer's
`Date`), asks from that scan's start less 30 minutes, and lists every workspace each time so removed ones leave. When a
changed-only run can't be done safely (no earlier scan of this tenant, other options, a full scan due after
`service_scan.full_scan_every_hours`, an earlier scan close to 30 days old, no `Date` from Microsoft) it runs a full
scan and says why. Within 30 minutes of the last scan it says "Nothing to do yet" and calls nothing. `--no-*` flags
can't be combined with it. Only one real scan runs at a time (`scans/service/.lock`).

Do these before about Jan 3 (the trial ends about Jan 5, the secret about Jan 7):

1. In `governance/organization.yml` change `adapters.service_scanner: fixture` to `powerbi_admin_api`. Save without
   formatting.
2. Turn offline mode off for this window:

   ```powershell
   Remove-Item Env:COUNTERSIGN_OFFLINE -ErrorAction SilentlyContinue
   ```

3. **A new full scan.** A scan from before C2 records no tenant, so it can't be built on:

   ```powershell
   .\.venv\Scripts\python.exe scripts\scan_service.py --live
   ```

   Expect: complete, 2 workspaces, `Kind: Full scan`.
4. **Test 1, no change.** Wait at least 30 minutes and change nothing. First check what it would do, then run it:

   ```powershell
   .\.venv\Scripts\python.exe scripts\scan_service.py --changed --dry-run
   ```

   ```powershell
   .\.venv\Scripts\python.exe scripts\scan_service.py --changed --live
   ```

   Expect: `Kind: Changed-only`, "2 workspaces listed, 0 changed, 0 new, 0 rescanned, 0 dropped", complete, calls
   sign-in 1 and modified 2, nothing else.
5. **Test 2, one change.** In one shared workspace rename a report (or re-import the sample `.pbix`). Wait at least 30
   minutes, then run `--changed --live` again. Expect: "1 changed", "1 rescanned", complete, getInfo 1. A description
   edit may not count as a change; if it says 0 changed after one, repeat with a rename.
6. **Test 3, an access change.** Create an **empty test security group** in the trial tenant (never the scanner's own
   group, never a person) and give it Viewer access to one shared workspace. Wait 30 minutes, run `--changed --live`,
   and note whether it says 0 or 1 changed. Then remove the group's access and delete the group.
7. Run the structure check (section 9c) and paste its output into a Countersign session:

   ```powershell
   .\.venv\Scripts\python.exe scripts\scan_service.py --compare-fixture
   ```

8. Change the adapter back to `fixture`, save without formatting, and check `git status` shows `organization.yml`
   unmodified. Never commit the switch.

Paste only the summary lines (kind, changes, counts, calls). They hold no names, IDs or values from the tenant.

## 9e. Service rules (RLS)

The four row-level security rules (`docs/service_rules.md`) run on the newest saved scan. Every command below prints
counts, statuses, rule IDs and workspace and model names only. Run them yourself; Countersign never runs them on a
real tenant, and the pipeline skips them when the adapter is `powerbi_admin_api`.

**a) As the tenant is (2 models, no roles, no labels).**

1. Set `adapters.service_scanner` to `powerbi_admin_api` in `governance/organization.yml` (save without formatting).
2. Run a fresh full scan (older scans are too old for the access rules, and the Dec 8 one predates scan format 2):

   ```powershell
   .\.venv\Scripts\python.exe scripts\scan_service.py --live
   ```

3. Run the rules:

   ```powershell
   .\.venv\Scripts\python.exe scripts\scan_service.py --rules
   ```

4. Expect, when both models' RLS flag is false (the output counts "Models whose RLS flag says roles exist but the scan
   listed none"):
   - R-075: **2 failed** ("no RLS role (level confidential)": a model with no label counts as confidential);
   - R-076 and R-077: **nothing to check** (no roles);
   - R-078: **nothing to check** (no workspace holds an RLS model, so the owning team doesn't matter yet).

   If a model's flag is true or missing, its R-075 is **not checked** instead: Microsoft said it has roles but listed
   none. Report the counts.

**b) A small RLS test (about 30 minutes, before the trial ends).** The fixture proves the rules; only a real scan
proves real roles, members and filters come back in the shape the fixture assumes.

1. In the Entra admin center: Groups, New group, type **Security**, named for example "RLS Test Group", with your test
   user as a member. (Microsoft 365 groups can't be RLS members.)
2. In Power BI Desktop, open the Retail Analysis sample you uploaded before. Modeling, Manage roles, New: role
   **Static Test**, table `Store`, filter `[Territory] = "PA"` (in the DAX editor). New: role **UPN Test**, table
   `Store`, filter `[DM] = USERPRINCIPALNAME()`. It shows no rows for anyone, which is fine here. Save. Don't add
   object-level security: the scanner can't read models with it.
3. Publish to **Sales Demo**, replacing the model.
4. In the Service: Sales Demo, the semantic model, More options (…), **Security**. Add **RLS Test Group** to Static
   Test. Add your **test user directly to UPN Test**: type their email address on the Security page. Adding them
   to the group isn't the same thing, because R-076 sees only a role's direct members. Save.
5. Locally (never committed), add an owning team for Sales Demo under `service_rules.owning_teams` (before C4a it
   sat under `service_rules.rls.bypass.owning_teams`):
   `- {workspaces: ["Sales Demo"], groups: ["RLS Test Group"]}`.
6. Run a **full** scan with `--live`, then `--rules`, then `--compare-fixture`, and check that `roles` now shows in
   both. A full scan sees role and member changes right away (within a minute or two on the trial tenant). The
   30-minute delay applies only to `--changed`, which depends on Microsoft's list of modified workspaces (and a
   member change may not mark a workspace modified).
7. Expect: R-075 **1 passed** (Retail Analysis) and **1 failed** (the other model); R-076 roles **1 passed** (Static
   Test: a group) and **1 failed** (UPN Test: 1 individual member); R-077 roles **2 passed**, one with the note
   "static filter on table Store (no identity function)"; R-078 Sales Demo **failed** (you, as an individual Admin,
   and the model's owner with write permission), or **not checked** with `individuals: not_checked`. Without step 5,
   R-078 is **not checked** (no owning team). If roles show 0 and R-075 is not checked with "Power BI says this
   model has RLS roles", that is Microsoft's empty-roles issue: report it.
8. Remove it afterwards: in Desktop delete both roles and publish again, delete RLS Test Group in Entra, remove the
   local owning-team lines, and run a full scan again so the latest scan matches the tenant.

**c) Switch back:** set the adapter back to `fixture` (save without formatting). Never commit the switch or the
owning-team lines; `git status` should show `organization.yml` unchanged.

## 9f. Service rules (data sources, workspaces, reports)

The data source, workspace and report rules (`docs/service_rules.md`) run on the same saved scan as the RLS rules,
with no new Microsoft call. Every command below prints counts, statuses, rule IDs and workspace, model, report and data
source names (servers and hosts only, never a path). Run them yourself; Countersign never runs them on a real tenant.

**a) As the tenant is.**

1. Set `adapters.service_scanner` to `powerbi_admin_api` (save without formatting). Keep the demo's other settings, so
   the environment map names only made-up contoso.example servers.
2. Run a fresh full scan, then the rules:

   ```powershell
   .\.venv\Scripts\python.exe scripts\scan_service.py --live
   ```

   ```powershell
   .\.venv\Scripts\python.exe scripts\scan_service.py --rules
   ```

3. Expect (if the 9e roles were removed):
   - R-079: **2 failed** (1 matches no environment; 1 in personal storage: the uploaded CSV);
   - R-080: **nothing to check** on both models (none certified);
   - admins: **2 failed** (1 admin each, an individual; neither workspace holds an RLS model, so "admins must be
     groups" is checked too);
   - roles: **nothing to check** on both, unless you've given anyone Member, Contributor or Viewer;
   - naming: **2 failed** ("Sales Demo" and "Finance Sandbox" don't match `?* - ?*`);
   - separation: Sales Demo **passed with a note** (report and model together), Finance Sandbox **passed** (no reports);
   - owner: **1 passed** (Sales Demo matches the demo's `Sales*` owning team);
   - endorsement: **nothing to check** (the demo requires it only in `Finance*` workspaces);
   - label: **1 failed** (no label; the model is unlabelled, so it counts as confidential);
   - source model: **1 failed** (the demo asks for a promoted or certified model, and Retail Analysis is neither);
   - visuals: **not checked** (not built);
   - "Endorsed items seen in this scan": **0**.

**b) Small changes before the trial ends** (each should work on Business Basic with the Power BI Pro and Fabric
trials, as far as Microsoft's pages say; if the Service doesn't offer one, skip it and report that):

1. **Promote the Retail Analysis model.** Sales Demo, the semantic model, Settings, Endorsement and discovery,
   **Promoted**, Apply. Full scan, `--rules`, `--compare-fixture`. Expect: `datasets/endorsementDetails` now in
   both; "Endorsed items seen in this scan: 1"; R-080 still nothing to check (Promoted isn't checked); source model
   **1 passed**. Undo: set it back to None.
2. **Certify the FEC model.** Entra: a security group "Certifiers Test" with you in it. Admin portal, Tenant settings,
   Endorsement and discovery, **Certification**: Enabled, Specific security groups, Certifiers Test, Apply; wait up to
   15 minutes. Finance Sandbox, the FEC model, Settings, Endorsement, **Certified**. Full scan, `--rules`. Expect:
   endorsed items 2 (with step 1); R-080 **1 failed**: "reads 1 data source in personal storage"; R-079 unchanged. If
   Certified is greyed out, the trial doesn't allow it: report that. Undo: set the endorsement to None, turn
   Certification off, delete the group.
3. **A thin report** (it proves `datasetWorkspaceId` on a real tenant). Create a workspace named **"Finance -
   Reports"**. Open the Retail Analysis report, File, **Save a copy**, pick Finance - Reports. Full scan, `--rules`,
   `--compare-fixture`. Expect: 3 workspaces, 2 reports; `reports/datasetWorkspaceId` in both; naming **1 passed**
   (Finance - Reports) and 2 failed; separation Finance - Reports **passed**, Sales Demo passed with a note; admins
   **3 failed**; label **2 failed**; source model **2 passed** with step 1 (else 2 failed); endorsement **1 failed**
   (the copy sits in a `Finance*` workspace and isn't endorsed); owner **2 passed** (`Sales*` and `Finance*`). Undo:
   delete the workspace, then run a full scan again. (Skipped on 2026-12-12; it is now 9g e.)

**c) Switch back:** set the adapter back to `fixture` (save without formatting) and remove any local owning-team or
environment lines. Never commit them; `git status` should show `organization.yml` unchanged.

## 9g. The tenant capture (Connectors C4b)

The tenant capture reads tenant settings, the connections and gateways shared with the scanner, capacities, deployment
pipelines, apps and app users, and saves them in `scans/tenant/` (git-ignored). It is read only: every call is a GET,
and nothing is written to Power BI or Fabric. It never saves credential details or gateway public keys; security group
names and IDs, capacity admins, pipeline and app users and app publishers are restricted. It prints counts, statuses and
setting names, never a person, group, path or credential. The tenant settings rules (from C4b's commit 2) judge the
captures you save now with no Microsoft call (`--rules --tenant-run RUN_ID`), so these tests need only commit 1. Write
down each run ID it prints.

Set `adapters.service_scanner: powerbi_admin_api` locally first (as in 9), and back to `fixture` afterwards.

**Evening 1: a, b, e**

a) **The Fabric setting and the first capture.** Check the Developer setting in section 7 (**Service principals can
   call Fabric public APIs**). If you turned it on, wait 15 minutes. Then:

   ```powershell
   python scripts/scan_service.py --tenant --dry-run
   python scripts/scan_service.py --tenant --live
   python scripts/scan_service.py --tenant --compare-fixture
   python scripts/scan_service.py --tenant --setting-names
   ```

   Save the last two outputs in `Requirements/`. Expect: tenant settings **about 150** (Microsoft's number;
   `--setting-names` lists the same number of lines), connections 0, gateways 0, capacities **0 or 1** (1 if the admin
   call lists the Fabric trial capacity; Microsoft doesn't say), pipelines 0, apps 0; missing parts none. If tenant
   settings is missing with 403, add the scanner's group nowhere new: report the error code (the likely causes are
   printed). If the Fabric sign-in is refused, report the AADSTS code: the scope is wrong and only that changes.

b) **One shared connection.** Settings, Manage connections and gateways, New, Cloud: a **Web** connection to a public
   URL (for example `https://www.fec.gov/`), **Anonymous** authentication, named **"PROD - Public Data"**. Manage users:
   add the scanner app (or `countersign-scanners`) as **User**. If neither can be added, note that and skip: connections
   stay fixture-only. Then `--tenant --live`. Expect: connections **1**, credential details removed from 1 connection,
   people found unchanged.

e) **The thin report (9f b3).** Create a workspace named **"Finance - Reports"**; open the Retail Analysis report, File,
   **Save a copy**, into it. A full `scan_service.py --live`, then `--rules` and `--compare-fixture`. Expect (Retail
   Analysis isn't endorsed any more): 3 workspaces, 2 reports; `reports/datasetWorkspaceId` in both; naming **1 passed,
   2 failed**; separation **3 passed** (Sales Demo with a note); admins **3 failed**; roles **3 nothing to check**;
   report owner **2 passed** (with local `Sales*` and `Finance*` owning teams); report endorsement **1 failed**, 1
   nothing to check; label **2 failed**; source model **2 failed**; R-079 2 failed; R-080 2 nothing to check. Undo:
   delete the workspace, then run a full scan again.

**Evening 2: c, d**

c) **Material for the baseline.** Capture (run **C1**). Admin portal, Tenant settings, Export and sharing: turn **off
   "Print dashboards and reports"**, wait 15 minutes, capture (run **C2**). Turn it back **on**, wait 15 minutes,
   capture (run **C3**). Expect: the same number of tenant settings each time as in a. Later (commit 2), with no
   Microsoft call (the adapter can stay `fixture`: a named capture brings its own adapter and baseline):

   ```powershell
   python scripts/scan_service.py --tenant --set-baseline C1
   python scripts/scan_service.py --rules --tenant-run C2
   python scripts/scan_service.py --rules --tenant-run C3
   ```

   Each run ID may be its last six characters. Each output starts "Tenant capture rules only (--tenant-run)" and shows
   only the rules on the capture (from commit 3 also connections, gateways, capacities, pipelines and apps, and the
   reserved security groups line), ending "Tenant capture rules: ... (1 reserved check not built: not counted)"; no
   rule on a scan is run. Expect
   `service.tenant.baseline (R-070): settings: N-1 passed, 1 failed`
   for C2 (`Printing ("Print dashboards and reports"): changed since the baseline: enabled true -> false`) and
   `settings: N passed` for C3, where N is the number of tenant settings.

d) **An app and a pipeline.** Publish an app from **Sales Demo** to yourself only. If Finance Sandbox can be switched to
   the Fabric trial (Workspace settings, License info, Trial), do it, create a deployment pipeline "Test Pipeline" and
   assign Finance Sandbox to its first stage; if the trial doesn't allow it, skip the pipeline. Capture, then a full
   `--live` scan. Expect: apps **1**, app users **1** (1 person, restricted); pipelines **1** or 0 if skipped;
   capacities as in a. Report the scan's counts too. Undo: unpublish the app, delete the pipeline, set Finance Sandbox
   back to Pro, run a full scan again; turn the Fabric setting off if you turned it on in a; delete "PROD - Public Data".

   Later (commit 3), replay with no Microsoft call:

   ```powershell
   python scripts/scan_service.py --rules --tenant-run c72ebb
   python scripts/scan_service.py --rules --tenant-run a6a1a0
   ```

   On the d capture (Dec 13: capacity admins list empty, 1 app with 1 individual user, 1 pipeline with 1 individual
   user), with the committed rulebook expect: `service.capacity.state` 1 passed (an Active capacity),
   `service.capacity.admins` 1 not checked ("Microsoft listed no admins for this capacity (trial capacities may not
   report them)"), `service.pipeline.users` 1 failed,
   `service.pipeline.stages` 1 passed with a note for its unassigned stages (if the saved scan of the same tenant
   taken with it is within 24 hours; else not checked, with the reason), `service.app.users` 1 failed,
   `service.gateway.setup` 1 tenant line not checked (no gateway shared with the scanner) and
   `service.connections.names` 1 not checked ("PROD - Public Data" points at `Web www.fec.gov`, which matches no
   environment; add `{type: Web, host: www.fec.gov}` to production's `sources` in your local copy to see it pass). The
   a6a1a0 capture shows the same connection line. The scan taken with d should now show one "[App]" report as an app
   copy ("App copies of reports not judged separately: 1"), one `service.report.label` failure instead of two, and
   "1 report" under separation.

**Switch back:** set the adapter back to `fixture` (save without formatting). `git status` should show
`organization.yml` unchanged.

## 9h. The activity capture (lineage step L1)

The activity capture reads Microsoft's activity log and keeps **counts only**: how often each report, dashboard, model and
app was used, by day and by kind of activity. It is saved in `scans/activity/` (git-ignored). Every event in the log names a
person, so each page is counted in memory and dropped: user names, addresses, browsers and names of items are never read
from it, so they can't be saved. The call and the plan are in `docs/plans/lineage.md`, sections 2 and 9.

**Microsoft keeps 28 days,** so this is the one capture that can't be repeated after the trial ends.

1. Use the tenant on purpose first (`docs/plans/lineage.md`, section 9, steps 1 to 4), and wait about two hours. Most events
   appear within 30 minutes to an hour.
2. Set `adapters.service_scanner: powerbi_admin_api` locally (as in 9) and look at the calls. None is made:

   ```powershell
   python scripts\scan_service.py --activity --dry-run --days 28
   ```

   Check that the address matches section 2.1 of the plan. `.env` should show all three keys set.
3. Capture. Expect about 28 calls, or a few more:

   ```powershell
   python scripts\scan_service.py --activity --live --days 28
   ```

   Expect "Days read: 28 of 28 (27 settled, 1 not settled...". A day is settled `activity_capture.settle_hours` after it
   ends (UTC; 2 by default), so in the first 2 hours of a UTC day expect 26 and 2.
4. See what came back. Both print names of activities or fields, and counts, never a value:

   ```powershell
   python scripts\scan_service.py --activity --activity-names
   ```

   ```powershell
   python scripts\scan_service.py --activity --compare-fixture
   ```

5. Capture again once the UTC day you used the tenant on has settled: late events are picked up and the last days settle. Overlaps never count twice.
6. Set the adapter back to `fixture`. `git status` should show `organization.yml` unchanged.

| If it says | It means |
|---|---|
| 403 on activityEvents | the read-only admin API setting is off for the scanner's group, or the app has Power BI permissions that need admin consent (sections 4, 5 and 7) |
| A day is missing or partial | that day couldn't be read whole, and the reason is shown. It is never shown as zero use. Run again |
| 400 on every day | Microsoft refused the form of the call. Stop and report the error code: nothing was saved wrongly |
| The hourly budget is used up | at most 180 calls an hour, counted across runs. Wait and run again |

## 10. When the trial ends

**Keep the whole `scans\` folder until lineage step L1 is finished** (commit 5 of `docs/plans/lineage.md`): its later commits
run on the saved scans, tenant captures and activity captures, which can't be taken again.

Delete the client secret and the app registration in Entra ID, remove the three values from `.env`, set the adapter
back to `fixture` or `none`. Once L1 is finished, delete the saved scans in `scans/service/`. If you ran the RLS test (9e b), remove its
roles and the test group, and any owning-team lines in your local `organization.yml`. If you ran 9f b, delete the "Finance - Reports" workspace and the "Certifiers Test" group, and turn Certification off.
If you ran 9g, delete the "PROD - Public Data" connection; the saved captures in `scans/tenant/` keep working for the
later rules (once L1 is finished, delete them when you no longer need them).

## Later: stronger than a secret

Microsoft recommends a **federated credential** for the service principal; a **certificate** is the other option.
Neither puts a reusable secret in a file. They need a signed sign-in request, which comes with MSAL as its own
approved change. The enterprise edition keeps credentials in Key Vault (N-005).

## Microsoft's API pages

- [GetModifiedWorkspaces](https://learn.microsoft.com/en-us/rest/api/power-bi/admin/workspace-info-get-modified-workspaces)
- [PostWorkspaceInfo](https://learn.microsoft.com/en-us/rest/api/power-bi/admin/workspace-info-post-workspace-info)
- [GetScanStatus](https://learn.microsoft.com/en-us/rest/api/power-bi/admin/workspace-info-get-scan-status)
- [GetScanResult](https://learn.microsoft.com/en-us/rest/api/power-bi/admin/workspace-info-get-scan-result)
- [Client credentials flow](https://learn.microsoft.com/en-us/entra/identity-platform/v2-oauth2-client-creds-grant-flow)
- [Power BI REST API overview](https://learn.microsoft.com/en-us/rest/api/power-bi/) (throttling: 429 with Retry-After)

For the activity capture (9h):

- [Get Activity Events](https://learn.microsoft.com/en-us/rest/api/power-bi/admin/get-activity-events)
- [Operation list](https://learn.microsoft.com/en-us/fabric/admin/operation-list) (the activity names)

For the tenant capture (9g):

- [List Tenant Settings](https://learn.microsoft.com/en-us/rest/api/fabric/admin/tenants/list-tenant-settings)
- [List Connections](https://learn.microsoft.com/en-us/rest/api/fabric/core/connections/list-connections)
- [List Gateways](https://learn.microsoft.com/en-us/rest/api/fabric/core/gateways/list-gateways)
- [Get Capacities As Admin](https://learn.microsoft.com/en-us/rest/api/power-bi/admin/get-capacities-as-admin)
- [Get Pipelines As Admin](https://learn.microsoft.com/en-us/rest/api/power-bi/admin/pipelines-get-pipelines-as-admin)
- [Get Apps As Admin](https://learn.microsoft.com/en-us/rest/api/power-bi/admin/apps-get-apps-as-admin)
- [Get App Users As Admin](https://learn.microsoft.com/en-us/rest/api/power-bi/admin/apps-get-app-users-as-admin)
- Fabric: [pagination](https://learn.microsoft.com/en-us/rest/api/fabric/articles/pagination),
  [throttling](https://learn.microsoft.com/en-us/rest/api/fabric/articles/throttling),
  [service principal support](https://learn.microsoft.com/en-us/rest/api/fabric/articles/identity-support),
  [Developer settings](https://learn.microsoft.com/en-us/fabric/admin/service-admin-portal-developer)
