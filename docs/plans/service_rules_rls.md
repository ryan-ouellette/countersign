# Plan: the Service rule runner and the first Service rules, row-level security (Connectors step C3)

Status: **approved, with all ten recommendations under "Questions for me"**, and one change: `person_columns` matches
the whole column name (section 7). **Built and proven on the trial tenant (Dec 9, 2026):** commit 1 (ac245b5) and
commit 2 (4d8ccef); the real-tenant runs are recorded in `docs/plans/connectors.md`.

**Build notes (commit 1):**
- The switch is `enabled:`, not `on:` as first drafted: YAML 1.1, which PyYAML reads, takes a bare `on` key as the
  boolean `true`, so `on: true` would never reach the settings check by name.
- "Access as of <time>" is shown once, in the report's header line (command and Status screen), rather than as a note
  on every R-076 and R-078 result; each finding past `full_scan_every_hours` still says it in its own reason.
- Commit 1 has 58 new tests (639 in all) and 3 new safety checks (92 in all). The `person_columns` tests come with
  R-077 in commit 2.

**Build notes (commit 2):**
- R-077 reads filter text with a small tokenizer (strings, quoted tables, columns, comments, operators), not a DAX
  parser: a quote, bracket or comment that doesn't close, or a character it doesn't expect, is "not checked".
- A role's result keeps what couldn't be checked beside what failed (`rules.combine`), so a failed role can also list
  "filter text for table T wasn't returned".
- R-078 counts a principal of unknown type as an individual (fails closed), and counts each person once per right,
  however many times they're listed. A model whose schema access is missing counts as one whose roles are unknown.
- 38 new tests (96 in `test_service_rules.py`) and 3 new safety checks (95 in all).
Parent plan: `docs/plans/connectors.md` (C3 row). Builds on `docs/plans/service_scan.md` (C1a/C1b),
`service_scan_identities.md` (C1c), `service_scan_changed.md` (C2) and `service_scan_fixture.md` (C2, commit 4).
Requirements: R-072 (every rule declares its access; can't run means "not checked"), R-075 to R-078 (RLS), R-037
(people stay restricted), R-071 (automatic rules only here), principle 4 (AI sees metadata only), decision N11 (rule
results never go in the ledger).

## In one paragraph

C3 adds a Service rule runner, `countersign_core/service_rules.py`, that reads the newest saved scan of the configured
adapter and runs four automatic rules on it: confidential models have a role (R-075), roles have members and every
member is a group (R-076), every role filters something with an approved identity function and no hard-coded person
(R-077), and nobody outside a workspace's owning team holds rights that skip RLS (R-078). Each rule runs through
`rules.run`, so missing access is "not checked", never "passed". Two things change how "missing" works compared with
today: access is worked out **per workspace and per model** (one unreadable model no longer blocks the whole tenant),
and **access data ages** (members and workspace users are only as fresh as the last full scan). Settings go in a new
`service_rules:` block in `organization.yml`, keyed by rule ID so it moves cleanly into the Rulebook later (R-066).
Results are worked out on read, never stored, never sent to AI, never written to the ledger. They show on the Status
screen and from `python scripts/scan_service.py --rules`. The fixture doesn't change, so the scan content fingerprint
stays `4f52a0b4cb40`, and the policy fingerprint stays `86981843dfb0b0b4`.

## 0. Where things stand

- `git status`: on `main`, up to date with `origin/main`, HEAD `31794b1`. One change: ` M docs/plans/service_scan.md`
  (the owner's note, 6 added lines). This plan file is the only new file. I won't touch `service_scan.md`, and every
  commit stages named files only, so the note stays out.
- `governance/organization.yml` is unchanged and on `adapters.service_scanner: fixture`.
- I haven't opened `scans/service/` or `.env`, and won't. The fixture numbers below come from running the fixture
  scanner in memory (`FixtureScanner` + `run_scan`, nothing saved): parts, counts and content fingerprint
  `4f52a0b4cb40` match the last commit.
- What the real tenant returned, by field path only, comes from the owner's Dec 9 `--compare-fixture` copy in
  `Requirements/`: `datasets/roles` and everything under it is **fixture only** (the real models have no roles, and the
  real scan has **no `roles` key at all**, not an empty list), while `isEffectiveIdentityRolesRequired` came back on
  both real models (values not printed). That matters for section 1b.

## 1. What Microsoft says (checked, with links)

**a. Who RLS doesn't restrict.** RLS "only restricts data access for users with Viewer permissions"; it doesn't apply
to workspace Admin, Member or Contributor ([Row-level security with Power BI](https://learn.microsoft.com/power-bi/enterprise/service-admin-rls)).
Build permission doesn't skip it (same page). **Write on the semantic model does:** "Users with write permission on the
semantic model can read data from the semantic model" whatever their roles
([Semantic model permissions, RLS section](https://learn.microsoft.com/en-us/power-bi/connect-data/service-datasets-permissions)).
So **R-078 should cover model-level users with any Write right**. In the scan these are `datasets[].users[]` with
`datasetUserAccessRight` of `ReadWrite`, `ReadWriteReshare`, `ReadWriteExplore` or `ReadWriteReshareExplore`
(the DatasetUserAccessRight values on [Get Scan Result](https://learn.microsoft.com/en-us/rest/api/power-bi/admin/workspace-info-get-scan-result)).
`ReadReshareExplore` and the other values without Write don't skip RLS.

**b. Who can be a role member.** Users (including B2B guests), distribution groups, mail-enabled groups and Entra
security groups. Microsoft 365 groups and groups created in Power BI can't be added, and "Service principals can't be
added to an RLS role" (first page above). Get Scan Result documents `memberType` only as "(user or group)", with
`User` and `Group` in its sample, and `principalType` (on users) as `None`, `User`, `Group`, `App`.

**c. Which scan option brings which part.** Microsoft's [PostWorkspaceInfo](https://learn.microsoft.com/en-us/rest/api/power-bi/admin/workspace-info-post-workspace-info)
page doesn't map roles to any option: `datasetSchema` is "tables, columns and measures", `datasetExpressions` is "DAX
and Mashup queries", `getArtifactUsers` is "user details". The community reply below saw roles and filters with
`datasetSchema` and `datasetExpressions` on. So Countersign assumes, as the fixture already does: **roles need
`dataset_schema`; filter text needs `dataset_expressions`; members need `artifact_users`.** The assumption only ever
makes a rule *more* likely to show "not checked" (each rule needs every part it might depend on), never passed. What
each rule reports when an option is off is in section 8.

**d. "No roles" versus "the scanner didn't tell us".** I read both threads (the fetch tool was refused, so I read them
in the built-in browser):

- [Empty "Roles" column in GetScanResult](https://community.fabric.microsoft.com/t5/Developer/Empty-quot-Roles-quot-column-ib-GetScanResult-API-Call-when/m-p/4013003)
  (June 2024, no answer): every option on, the model has roles, but the answer has no `roles` key and `tables: []`,
  while the same answer says `isEffectiveIdentityRolesRequired: true`.
- [Power BI Scanner API: RLS Information](https://community.fabric.microsoft.com/t5/Developer/Power-BI-Scanner-API-RLS-Information/td-p/3662642)
  (January 2024, marked solved): the poster saw roles only when they had a member; the accepted reply sees roles with no
  members, which then come back **without a `members` key**, and a role with no filter **without `tablePermissions`**.

Microsoft defines `isEffectiveIdentityRolesRequired` as "Whether row-level security is defined inside the Power BI
.pbix file" ([Get Dataset](https://learn.microsoft.com/en-us/rest/api/power-bi/datasets/get-dataset)). The real tenant
returns it, and the fixture already sets it `true` on its three models with roles. So R-075 trusts an absent or empty
roles list **only when that flag agrees**:

| Roles in the scan | `isEffectiveIdentityRolesRequired` | R-075 |
|---|---|---|
| a non-empty list | anything | runs (has a role) |
| missing or `[]` | `false` | runs: **failed**, "no RLS role" (the list and Power BI's flag agree) |
| missing or `[]` | `true` | **not checked**: "Power BI says this model has RLS roles, but the scan listed none" |
| missing or `[]` | missing | **not checked**: "the scan listed no roles and didn't say whether RLS is defined" |

The same rows decide whether R-076 and R-077 have roles to check, and whether R-078 knows a workspace holds an RLS
model. A model whose schema couldn't be read (`schemaRetrievalError`, or no `tables` key) is not checked by all four.
Following the second thread, a role without a `members` key counts as having no members (R-076 fails it) only while
the users part is present, and a role without `tablePermissions` counts as filtering nothing (R-077 fails it) only while
the expressions part is present.

## 2. Expected numbers after C3

| What | Today | After C3 | Why |
|---|---|---|---|
| Unit tests | 581 | about **670** (exact number given before each commit) | commit 1 about +45, commit 2 about +45 (section 16) |
| AI safety checks | 89/89 | **95/95** | six new checks (section 14) |
| Rubric | 8/8 | **8/8** | untouched |
| Policy fingerprint | `86981843dfb0b0b4` | **`86981843dfb0b0b4`** | nothing changes the `sensitivity` block or `ai_policy.yml`; the new settings are in a new block the policy doesn't read (section 11) |
| Scan content fingerprint | `4f52a0b4cb40` | **`4f52a0b4cb40`** | the fixture's scan files don't change; edge cases are built in tests from a copy (section 12). The new `expected_rules.json` sits beside the fixture and isn't part of a scan |
| Scan counts | 3 workspaces, 5 models, 8 tables, 28 columns, 8 measures, 4 roles, 5 reports, 1 dashboard, 1 dataflow, 4 data sources, 6 people | **the same** | |

### Expected rule results on the fixture tenant (default options, settings as in section 11, a full scan under 24 hours old)

The personal workspace (Personal Scratch) and the deleted one (Old Projects) are left out by the default options, so
nothing runs on them. "Nothing to check" means the rule had no subject there (no roles): it is shown, never counted
as passed.

**Per model**

| Workspace / model | Level | R-075 has a role | R-076 members are groups | R-077 filters | Roll-up |
|---|---|---|---|---|---|
| Sales Analytics / Finance Model | confidential (label `…0801` mapped) | **passed** (2 roles) | **failed**: role "Region Managers" has 1 individual member; role "Empty Role" has no members | **failed**: role "Empty Role" filters nothing. (Role "Region Managers" passes with a note: static filter on table Revenue) | failed |
| Sales Analytics / Sales Model | confidential (unlabelled) | **passed** | **passed** (role "All Sales": 1 group) | **passed** (USERPRINCIPALNAME on table Orders) | passed |
| Finance / Budget Model | confidential (unlabelled) | **passed** | **passed** (role "Cost Centre": 1 group) | **failed**: role "Cost Centre": filter on table CostCentre holds a hard-coded address | failed |
| Marketing Sandbox / Marketing Model | confidential (unlabelled) | **not checked**: Microsoft couldn't read this model's schema (schemaRetrievalError) | **not checked**: same | **not checked**: same | not checked |
| Marketing Sandbox / Campaign Spend Upload | confidential (unlabelled) | **failed**: no RLS role (level confidential; the scan and Power BI's RLS flag agree) | nothing to check (no roles) | nothing to check (no roles) | failed |

**Per role** (R-076 and R-077 run on roles; the model rows above combine them)

| Model / role | R-076 | R-077 |
|---|---|---|
| Finance Model / "Region Managers" | failed: 1 individual member | passed, note: static filter (no identity function) on table Revenue |
| Finance Model / "Empty Role" | failed: no members | failed: filters nothing (no table permissions) |
| Sales Model / "All Sales" | passed | passed |
| Budget Model / "Cost Centre" | passed | failed: hard-coded address in the filter on table CostCentre |

**Per workspace** (R-078 runs on workspaces that hold an RLS model)

| Workspace | Holds RLS models? | Owning team (demo setting) | R-078 RLS bypass | Roll-up of everything in it |
|---|---|---|---|---|
| Sales Analytics | yes (Finance Model, Sales Model) | Sales Team | **failed**: 1 guest user with Member access; 1 individual with Admin access; 1 individual with write permission on 2 semantic models (Finance Model, Sales Model) | failed |
| Finance | yes (Budget Model) | Finance Team | **failed**: 1 individual with Admin access; 1 individual with write permission on 1 semantic model (Budget Model). (The Finance Team group with Member access is the owning group: fine) | failed |
| Marketing Sandbox | unknown (1 model's roles are unknown) | none configured | **not checked**: 1 semantic model's roles are unknown (Marketing Model); no owning team configured for this workspace | failed (R-075 on Campaign Spend Upload) |

**Tenant line**

| Rule | Passed | Failed | Not checked | Nothing to check |
|---|---|---|---|---|
| service.rls.has_role (R-075) | 3 models | 1 | 1 | 0 |
| service.rls.members_are_groups (R-076) | 2 roles | 2 | 1 model (roles unknown) | 1 model |
| service.rls.filters (R-077) | 2 roles (1 with a note) | 2 | 1 model (roles unknown) | 1 model |
| service.rls.bypass (R-078) | 0 workspaces | 2 | 1 | 0 |
| **Tenant** | | **failed** | | |

This table is written once as `fixtures/powerbi_service/contoso/expected_rules.json` (rule ID, subject, status, and a
reason code such as `individual_member`, never free text) and is what the test, the pipeline step and the safety check
compare against (section 13).

## 3. The Service rule runner

**Where:** `scripts/countersign_core/service_rules.py`, plain Python: no Streamlit, nothing from the AI side, no ledger
write, no network. It uses `rules.Rule`, `rules.run`, `rules.combine` and `rules.counts` as they are; `rules.py` itself
changes only in its docstring (Service rules now exist).

**What it reads:** the newest saved scan **of the adapter in `adapters.service_scanner`**, through a new
`scan_store.latest_for(project, adapter)` that picks by run ID (the adapter is in the run ID), so with the adapter on
`fixture` it never opens a real tenant's scan. `--rules RUN_ID` reads one named run.

**Subjects:** one semantic model (R-075), one role (R-076, R-077), one workspace (R-078). Each gets a small read-only
view (`ModelView`, `RoleView`, `WorkspaceView`) holding the facts the rules need, including the restricted ones
(member types, member IDs to count distinct people, filter text) that never leave the module in a finding.

**Access, per subject.** `service_scan.service_access()` stays as it is (the Status screen's scan section uses it). The
runner builds an `AccessReport` per subject:

1. Tenant gate, unchanged: adapter `none`, no scan, or an incomplete scan for any reason **other than stale
   workspaces** (a failed batch in a full scan, an unknown top-level part) gives no Service access anywhere, with
   today's reasons. A scan that is incomplete only because workspaces are stale passes the gate (section 4).
2. Parts: a part that is **missing** is missing for every subject (today's reason). A part that is **partial** is
   available, and the subject check decides: this model's schema error, this model without tables, this model's
   "schema may not be up to date", this workspace without a users list, this model without DAX text.
3. Stale workspace: every access missing for every subject in it (section 4).
4. Age of access data: `SERVICE_SCAN_USERS` missing when the last full scan is too old (section 4).

**Needs:** R-075 `SERVICE_ADMIN_SCAN` + `SERVICE_SCAN_SCHEMA`; R-076 those + `SERVICE_SCAN_USERS`; R-077 those +
`SERVICE_SCAN_EXPRESSIONS`; R-078 `SERVICE_ADMIN_SCAN` + `SERVICE_SCAN_SCHEMA` (to know which models have roles) +
`SERVICE_SCAN_USERS`.

**Rule IDs:** `service.rls.has_role` (R-075), `service.rls.members_are_groups` (R-076), `service.rls.filters`
(R-077), `service.rls.bypass` (R-078).

**Roll-ups:** role results combine into their model; model results and R-078 combine into their workspace; each rule
gets one tenant line of counts, and the tenant gets one overall result (`rules.combine`: failed beats not checked
beats passed). A rule with no subjects anywhere shows "nothing to check" in its line and isn't fed to `combine` (which
would turn nothing into "not checked"); it never counts as passed.

**One rule's shape** (a sketch, not the final code):

```python
HAS_ROLE = Rule(
    id="service.rls.has_role",
    needs=frozenset({Access.SERVICE_ADMIN_SCAN, Access.SERVICE_SCAN_SCHEMA}),
    check=lambda model: _has_role(model),
    description="R-075: models at a level that needs RLS have at least one role")

def _has_role(m: ModelView) -> Result:
    if m.level not in m.rulebook.levels_needing_role:
        return passed()                    # shown with the note "no role needed at level internal"
    if m.roles:                            # a non-empty list
        return passed()
    if m.rls_defined is True:
        return not_checked("Power BI says this model has RLS roles, but the scan listed none")
    if m.rls_defined is None:
        return not_checked("the scan listed no roles and didn't say whether RLS is defined")
    return failed(f"no RLS role (level {m.level})")

# the runner: switched off first, then access, then the rule
result = off_result(HAS_ROLE) or rules.run(HAS_ROLE, access_for(model), model)
```

Notes (the "static filter" note, "no role needed at level internal", "access as of …") travel beside the `Result` in a
`Finding`, not inside it, so `rules.Result` and its "a passed result carries nothing" check stay as they are.

```python
@dataclass(frozen=True)
class Finding:
    rule_id: str; requirement: str           # "service.rls.filters", "R-077"
    workspace: str; model: str | None; role: str | None   # names, already made safe to show (section 9)
    result: Result; notes: tuple[str, ...] = ()
    where: str = ""                          # a JSON path into the saved scan, for the owner to look up (section 9)
```

## 4. Fresh, stale and old data

**Stale workspaces: narrow "not checked" to the workspace.** C2 left this to C3 (its question 3). A workspace marked
stale (`freshness[id].stale`) has every rule on it, and on its models and roles, **not checked**: "stale since
2026-12-14 09:00 UTC: the rescan failed (throttled); an older copy is kept". Rules run normally on the other
workspaces, which were scanned fresh or carried over unchanged. The tenant line is then at best "not checked". A scan
incomplete for another reason (a failed batch in a full scan: those workspaces aren't in the scan at all, so they can't
even be named) keeps today's whole-tenant "not checked". Recommendation: **narrow it, as above.**

**Old access data.** Microsoft's modified call doesn't reliably flag permission changes, so workspace users, model
users and role members are only as fresh as the last **full** scan (`full_scan_started_at`, by Microsoft's time; for a
format 1 scan, its own start time). Two options:

- (A) **not checked** when the last full scan is older than `service_scan.full_scan_every_hours`: "access as of
  2026-12-08 01:25 UTC, older than 24 hours: run a full scan";
- (B) checked, with an "access as of …" note.

Recommendation: **(A), plus the "access as of" note on every R-076 and R-078 result when it is fresh enough.** (B) is a
pass on data we've said we can't trust, which is the quiet pass R-072 forbids. It touches R-076 and R-078 only (they
need `SERVICE_SCAN_USERS`); R-075 and R-077 read schema and DAX, which modified-workspace detection does cover. A
changed-only run turns full when one is due, so on a schedule this only shows when scans stop running. On the real
tenant it means: **run a full `--live` scan before running the rules**; the Dec 8 scan is too old for R-076 and R-078.

## 5. "Confidential" for R-075

The scan gives a model's label only as `sensitivityLabel.labelId`, and most models have none. New settings (shown in
full in section 11):

```yaml
service_rules:
  sensitivity_labels:                      # Power BI sensitivity label ID -> Countersign level. Made-up IDs
    00000000-0000-4000-8000-000000000801: confidential
    00000000-0000-4000-8000-000000000802: internal
    00000000-0000-4000-8000-000000000803: public
  rls:
    has_role:                              # service.rls.has_role (R-075)
      enabled: true
      levels_needing_role: [confidential, restricted]
```

- A model with no label counts as `sensitivity.unclassified_as` (confidential, never lower: an existing floor), so it
  needs a role.
- A label ID not in the map counts as `unclassified_as` too, with a note "label not in service_rules.sensitivity_labels"
  (an unknown label could be the organization's highest one; it never counts lower).
- Settings load refuses: a key that isn't a GUID, a level that isn't one of the four, a label listed twice (the reader
  already refuses duplicate keys), more than 1000 labels, `levels_needing_role` empty, with unknown words, or **missing
  confidential or restricted** (the floor: R-075 is about confidential models). An organization may add internal or
  public.
- The starter template gets `sensitivity_labels: {}` and the same `has_role` block.

**What this means for the real tenant:** both models are unlabelled, so both count as confidential. If their RLS flag
is `false`, both **fail R-075**, and that's correct until waivers exist (R-086).

**"RLS not needed" before waivers:** I agree with your lean: **no.** A model built only on public data has a proper route
already: give it a sensitivity label the organization maps to `public` or `internal`, and R-075 doesn't require a
role. Anything else is an exception with a reason, an approver and an expiry, which is exactly a waiver.

## 6. R-076 in detail: no empty roles, members are groups

- A role with no members (an empty list, or no `members` key while the users part is present) **fails**: "no members".
- Each member's `memberType` is compared, ignoring case, with `allowed_member_types` (default `[Group]`). A `User`
  **fails**: "1 individual member (members must be groups)".
- A **service principal or app**: Microsoft says one can't be a member, so if one ever shows up, it is "not a group"
  and **fails**.
- An **external (guest) user** comes back as `memberType: User` (the members list carries no `userType`), so it fails
  as an individual. There's no separate guest rule here.
- An **unknown `memberType`** (missing, blank, or a word not in the list): **fails** ("1 member of an unrecognised
  type"). It fails closed rather than "not checked" because the rule did run and the member isn't a group it
  recognises; both block the same way, and "failed" tells the admin to look.
- Setting: `allowed_member_types`, default `[Group]`. Load refuses `User` (that would switch R-076 off by stealth;
  switching off is `enabled: false`, which shows "not checked") and refuses an empty list.

## 7. R-077 in detail: every role filters something, safely

**Filters nothing (fails):** no table permissions (an empty list, or no `tablePermissions` key while the expressions
part is present), or every filter blank or always true. "Always true" is a short, exact list after removing spaces and
case: `TRUE()`, `TRUE`, `1=1`, `1`, `NOT(FALSE())`, `NOTFALSE()`. Anything else counts as filtering something:
Countersign doesn't evaluate DAX (section 19 risk 2).

**Identity functions:** Countersign knows four: `USERPRINCIPALNAME`, `USEROBJECTID`, `USERNAME`, `CUSTOMDATA`.
Setting `identity_functions`, default **`[USERPRINCIPALNAME, USEROBJECTID, CUSTOMDATA]`**. `USERNAME` is off by
default: Microsoft says in the Service it returns the same UPN as `USERPRINCIPALNAME`, but in Desktop it returns
`DOMAIN\User`, so a USERNAME filter tested in Desktop behaves differently once published, and Microsoft notes most
implementations use `USERPRINCIPALNAME`. An organization that relies on it adds it. An empty list is allowed (every
dynamic filter then fails, and static ones follow `static_filters`).

- A filter with an identity function **not on the list**: setting `other_identity_functions`, default **`fail`**
  ("uses USERNAME(), not on the approved list"; the function name comes from the closed list of four, so it is safe to
  show). Also `note`. Question 2.
- A **static** filter (no identity function, for example `[Region] = "West"` given to a group): setting
  `static_filters`, default **`pass_with_note`** ("static filter: no identity function"). Also `fail`. Question 1.

**Hard-coded people (fails):** each quoted string in a filter is checked for:

- C1c's identity patterns (`service_scan.identity_patterns_for(project)`: the built-in ones, email among them, plus the
  organization's own, such as the demo's `home_share`);
- a GUID (a hard-coded object ID);
- `DOMAIN\name` (a Windows sign-in name);
- a bare word compared with a column whose **whole name** is a person column (setting `person_columns`, a regular
  expression matched against the whole column name, ignoring case; default
  `(?i)(e-?mail|e-?mail address|user ?e-?mail|upn|user ?principal ?name|user ?name|user ?id|login|login ?name|owner)`),
  for example `[Owner] = "jsmith"` or `[User Email] = "x"`. A column that only contains one of those words isn't one:
  `[Account Type] = "Premium"`, `[User Region] = "West"` and `[Manager Level] = "Senior"` are not flagged (owner's
  change at approval; commit 2 has tests for all five).

The finding says which kind ("a hard-coded address", "a hard-coded object ID", "a hard-coded sign-in name", "a
hard-coded user name"), never the value.

**Reading DAX without a parser:** a small scanner, about 60 lines: drop `//`, `--` and `/* */` comments, take out
string literals (`"..."` with `""` as an escaped quote) and check them as above, then find function names with
`\b([A-Z][A-Z0-9_.]*)\s*\(` ignoring case. It **refuses to guess**, and shows **not checked** "couldn't read the filter
on table Revenue", when quotes or brackets don't balance, or when the filter is over 20,000 characters. A table
permission with no `filterExpression` while the expressions part is present (for example object-level security only)
is not checked for that table: "filter text for table X wasn't returned".

## 7b. R-078 in detail: RLS bypass

Setting names are shown in full in section 11.

- **Which workspaces:** those holding at least one model with roles (by section 1d's table). A workspace with a model
  whose roles are unknown is **not checked** ("1 semantic model's roles are unknown"). A workspace whose models all
  surely have no roles has nothing to check.
- **Owning team:** the union of groups from every `owning_teams` entry whose `workspaces` pattern matches the workspace
  name. None matches: **not checked**, "no owning team configured for this workspace". Never passed.
- **Who is looked at:** workspace users with a right in `access_rights`, and model users (on the workspace's RLS models)
  with a right in `model_write_rights`.
  - A **group** whose display name or object ID is in the owning groups: fine. **Any other group: fails** ("1 group
    outside the owning team with Member access"). The scan doesn't list group members, but a group that isn't an owning
    group is outside the team by definition.
  - A **guest** (`userType: Guest`): **always fails**, even if the owning team is configured ("guests are always
    flagged"). Guests inside an owning group can't be seen (the scan doesn't expand groups): that's a limit, said in
    `docs/service_rules.md`.
  - **Any other individual:** `individuals: fail` (default): "1 individual with Admin access (access should come
    through an owning group)". The scan can't say whether a person belongs to an owning group, so the alternative,
    `not_checked`, would leave nearly every real workspace not checked for good. Question 6.
  - An **app or service principal** (`principalType: App`): counted as an individual ("1 app with Admin access").
- **Real group names in `organization.yml`:** the repo's file is the demo organization's, and it's going public, so it
  holds made-up names only. A real organization keeps its own `organization.yml` in its own private repo, where its
  group names are normal organization detail (confidential, not people). For the owner's trial-tenant test, add an
  owning team locally and never commit it, like the adapter switch.

## 8. Not checked, never a quiet pass

Every way a rule can't run, and what it shows (reasons from today's code are reused word for word):

| Cause | Scope | Reason shown |
|---|---|---|
| Adapter `none` | everything | no Power BI Service scan is configured (adapters.service_scanner is none) |
| No saved scan | everything | no saved Power BI Service scan yet: run python scripts/scan_service.py |
| Scan incomplete (failed batch, unknown part) | everything | the latest Service scan (RUN) is incomplete: some workspaces weren't scanned |
| Part missing (option off, or none came back) | rules needing it | the Service scan's artifact_users part is missing: not requested (service_scan.artifact_users is false, or turned off for this run) |
| Model with `schemaRetrievalError` | that model, its roles, R-078 on its workspace | Microsoft couldn't read this model's schema (schemaRetrievalError) |
| Model without tables, no error | same | this model came back without tables; cause unknown (possibly a tenant setting) |
| `schemaMayNotBeUpToDate` | same | Microsoft says this model's schema may not be up to date |
| Workspace without a users list (users partial) | R-076 on its roles, R-078 | this workspace came back without a users list |
| Model without DAX text (expressions partial) | R-077 on its roles | this model came back without DAX text |
| Stale workspace | everything in it | stale since TIME: the rescan failed (KIND); an older copy is kept |
| Old access data | R-076, R-078 | access as of TIME, older than service_scan.full_scan_every_hours (24): run a full scan |
| Roles listed none, RLS flag true | R-075, R-076, R-077 on it; R-078 on its workspace | Power BI says this model has RLS roles, but the scan listed none |
| Roles listed none, no RLS flag | same | the scan listed no roles and didn't say whether RLS is defined |
| Filter unreadable or not returned | R-077 on that role | couldn't read the filter on table T / filter text for table T wasn't returned |
| No owning team | R-078 | no owning team configured for this workspace (service_rules.rls.bypass.owning_teams) |
| Rule switched off | that rule | switched off in the rulebook (service_rules.rls.has_role.enabled is false) |
| Settings can't be read | every Service rule | the rulebook can't be read: PROBLEM (check_settings.py fails the pipeline too) |
| A check raises | that subject | failed: "service.rls.filters could not run: …" (today's `rules.run`: a broken check never passes) |

Tests prove each row gives exactly that status and never "passed" (section 16), and a safety check runs the whole
matrix (section 14).

## 9. Findings and people's identities

Findings name workspaces, models, roles and tables (confidential), plus counts and words from closed lists (member types,
access rights, the four function names, levels, reason kinds). They never contain a person's name, email, member ID,
graph ID, a group's name, or filter text (all restricted). Examples (made up):

```
Finance Model / role "Region Managers": 1 individual member (members must be groups)
Finance Model / role "Empty Role": no members
Finance Model / role "Empty Role": filters nothing (no table permissions)
Budget Model / role "Cost Centre": filter on table CostCentre holds a hard-coded address
Campaign Spend Upload: no RLS role (level confidential)
Sales Analytics: 1 guest user with Member access (guests are always flagged)
Sales Analytics: 1 individual with write permission on 2 semantic models (Finance Model, Sales Model)
Marketing Sandbox: not checked: no owning team configured for this workspace
```

- **Names that could hold a person.** Every name used in a finding goes through the identity patterns first. A role
  named after a person's email address (a made-up one in the tests) shows as `role (name not shown: a person is inside it)`. A personal workspace
  (only scanned when someone turns `exclude_personal_workspaces` off) shows as `(personal workspace)`, never its name,
  which is the person's.
- **Useful without naming anyone:** distinct counts per kind (people counted by `graphId`, members by `memberId`,
  inside the module only), the access right, and the workspace and model.
- **How the owner looks someone up, on their own machine:** each finding carries `where`, a JSON path into the saved
  scan, for example `result.workspaces[0].datasets[0].roles[0].members[0]`, shown by `--rules --where`. The owner opens
  the saved scan in `scans/service/` in an editor and goes to that path, or opens the model's Security page in the
  Service. No Countersign command prints a person. (A path is made of keys and list positions only, run through
  `shown_path`, so it can't carry a name.)
- Findings never go to AI (nothing on the AI side imports `service_rules`, and the MCP server gets no tool for them),
  and never into the ledger (N11: `service_rules` imports nothing that writes it). Section 14 proves both.

## 10. Where results show

**Command line:** `python scripts/scan_service.py --rules [RUN_ID]` (recommended over a new script: everything about a
saved Service scan already lives there, beside `--identities` and `--compare-fixture`, and it shares the run lookup).
It reads only and saves nothing. `--where` adds the look-up paths. Exit code 0 when the rules ran (findings aren't
errors), 1 when the rulebook or the scan can't be read, 3 when `--expect` doesn't match (section 13). Made-up output:

```
Service rules on run 20261210T090000Z-fixture-1a2b3c (fixture, full scan, complete; access as of 2026-12-10 09:00 UTC)
service.rls.has_role         R-075  models:     3 passed, 1 failed, 1 not checked
service.rls.members_are_groups R-076 roles:     2 passed, 2 failed; models: 1 not checked, 1 nothing to check
service.rls.filters          R-077  roles:      2 passed (1 with a note), 2 failed; models: 1 not checked, 1 nothing to check
service.rls.bypass           R-078  workspaces: 0 passed, 2 failed, 1 not checked
Tenant: failed

Failed (7):
  Sales Analytics / Finance Model / role "Region Managers": 1 individual member (members must be groups)
  ...
Not checked (4):
  Marketing Sandbox / Marketing Model: Microsoft couldn't read this model's schema (schemaRetrievalError)
  ...
Notes (1):
  Sales Analytics / Finance Model / role "Region Managers": static filter on table Revenue (no identity function)
Nothing was sent to AI. Nothing was written to the ledger.
```

**Status screen:** a new "Service rules" section under "Power BI Service scan": one line per rule with its counts and
the tenant result, then failed findings (`st.error`), then not checked (`st.warning`, "never counts as passed"), then
notes, and an expander with every result. The core work goes in `countersign_core/status.py`
(`ServiceRulesSection`), the screen code in `scripts/review_app/status.py`, as today.

**Reports:** `governance/report.json` stays rubric-only. `governance/ai_exposure_report.md` gets one line in its Service
section, counted from the audit log: "Service rule findings delivered to AI: **0**. Nothing in Countersign sends
findings to AI." It is the same every run, so "rewrite only on content change" (C1b) keeps git clean.

**Nothing is stored.** Results are worked out each time they're read, from the saved scan and today's settings, like
C1c's classification. A settings change shows at once, there's no second copy of restricted facts to protect or
prune, and the work is milliseconds. I see no reason to store them.

## 11. The rulebook: where the settings live

Recommendation: a new **`service_rules:` block in `organization.yml`**, not a separate `rulebook.yml`. The existing
settings machinery already gives every key required, unknown keys refused, floors, `check_settings.py`, the Status
screen and the "change one setting in a throwaway copy" test helper. A second file would need all of that again.
For R-066 later, each rule's block is keyed by its rule ID's last part and holds `enabled` plus that rule's settings, so the
move to the Rulebook screen (versioned, who and when) is a cut and paste plus one loader switch, with the same shape.

Every new setting, demo file (the template gets the same with `sensitivity_labels: {}` and `owning_teams: []`):

```yaml
service_rules:                             # Service governance rules (C3). Moves to the Rulebook (R-066) when it's built,
                                           # keyed the same way. A switched-off rule shows "not checked", never passed
  sensitivity_labels:                      # Power BI sensitivity label ID -> level (public, internal, confidential,
                                           # restricted). No label, or one not listed: sensitivity.unclassified_as
    00000000-0000-4000-8000-000000000801: confidential   # made-up IDs
    00000000-0000-4000-8000-000000000802: internal
    00000000-0000-4000-8000-000000000803: public
  rls:
    has_role:                              # service.rls.has_role (R-075)
      enabled: true
      levels_needing_role: [confidential, restricted]    # always includes these two; may add internal, public
    members_are_groups:                    # service.rls.members_are_groups (R-076)
      enabled: true
      allowed_member_types: [Group]        # never User; never empty
    filters:                               # service.rls.filters (R-077)
      enabled: true
      identity_functions: [USERPRINCIPALNAME, USEROBJECTID, CUSTOMDATA]   # from these and USERNAME; may be []
      other_identity_functions: fail       # fail | note
      static_filters: pass_with_note       # pass_with_note | fail
      person_columns: '(?i)(e-?mail|e-?mail address|user ?e-?mail|upn|user ?principal ?name|user ?name|user ?id|login|login ?name|owner)'
                                           # matched against the WHOLE column name: a quoted word compared with one is a person
    bypass:                                # service.rls.bypass (R-078)
      enabled: true
      access_rights: [Admin, Member, Contributor]        # always includes these three (Microsoft: they skip RLS)
      model_write_rights: [ReadWrite, ReadWriteReshare, ReadWriteExplore, ReadWriteReshareExplore]   # always all four
      individuals: fail                    # fail | not_checked: a person (not a group) holding one of those rights
      owning_teams:                        # which groups own which workspaces. Made-up names only in this demo file
        - {workspaces: ["Sales*"], groups: ["Sales Team"]}
        - {workspaces: ["Finance"], groups: ["Finance Team"]}
```

| Setting | Default (template) | Floor / ceiling, what load refuses |
|---|---|---|
| `sensitivity_labels` | `{}` | keys GUIDs, values one of four levels, at most 1000 |
| `*.enabled` | `true` | true or false |
| `levels_needing_role` | `[confidential, restricted]` | must include both; known levels only; no repeats |
| `allowed_member_types` | `[Group]` | non-empty; plain words; never `User` |
| `identity_functions` | the three above | subset of the four; may be empty |
| `other_identity_functions` | `fail` | `fail` or `note` |
| `static_filters` | `pass_with_note` | `pass_with_note` or `fail` |
| `person_columns` | the pattern above | compiles; at most 300 characters (C1c's limit); always matched against the whole column name |
| `access_rights` | the three | must include all three; may add `Viewer`; known words only |
| `model_write_rights` | the four | must include all four; known words only |
| `individuals` | `fail` | `fail` or `not_checked` |
| `owning_teams` | `[]` | list of `{workspaces: [patterns], groups: [names or object IDs]}`, both non-empty; patterns are `*`/`?` wildcards, matched ignoring case; at most 500 entries |

None of this moves the policy fingerprint: it covers `ai_policy.yml` plus the `sensitivity` block only, and none of
these settings changes what may reach AI. The label map deliberately sits here and not in `sensitivity:`, for that
reason.

## 12. The fixture

**No change to the fixture's scan files.** It already carries every case the four rules need for the expected table: an
individual member, an empty role, a static filter, a UPN filter, a hard-coded address, an unreadable model, a model with
no roles and `isEffectiveIdentityRolesRequired: false`, a guest with Member access, individuals with Admin access, model
users with `ReadWriteReshareExplore`, and a group that is the owning group.

The edge cases are built in tests from a deep copy of `scan_result.json`, changed in memory (the way tests already
build stale and changed-only snapshots): a `TRUE()` filter, a `USERNAME()` filter, `1=1`, a GUID and a `CONTOSO\name`
literal, an unbalanced filter, a role with no `members` key, a role with no `tablePermissions`, a service principal
and an unknown member type, a model with no roles and the flag `true`, and one with no flag, a group outside the
owning team, an app user, a `schemaMayNotBeUpToDate` model, a workspace with no users list, and a stale workspace in a
merged changed-only snapshot. Leak tests plant distinctive made-up values the same way (a made-up address on contoso.example, written only in the tests,
member ID `00000000-0000-4000-8000-00000000dead`, filter text `"PLANTED-FILTER-TEXT"`, a group named
`Planted Group Name`).

So the scan counts, `field_names.json` and the content fingerprint `4f52a0b4cb40` don't move. Two fixture-folder
files change: the new `expected_rules.json` and one line in the README (section 17).

If you'd rather see `TRUE()` and `USERNAME()` roles in the demo itself, that's a fixture change: roles 4 → 6, and a new
content fingerprint, which I'd state in the commit. I don't recommend it.

## 13. Pipeline and CI

Yes, the pipeline runs the rules on the fixture: a new step after the Service scan,

```
> Service rules on the latest scan (findings on the made-up tenant are expected)
python scripts/scan_service.py --rules --if-configured --expect-fixture
```

- **"The fixture has findings"** is normal: failed and not checked results print and exit 0.
- **"The rules are broken"** fails the pipeline: with `--expect-fixture` and the latest scan from the `fixture`
  adapter, the results are compared with `fixtures/powerbi_service/contoso/expected_rules.json` (rule, subject, status,
  reason code). Any difference prints the rows that differ and exits 3. On any other adapter `--expect-fixture` does
  nothing, so the owner's real scans are never compared.
- The same comparison is a unit test (with a stubbed clock) and a safety check, so CI, which runs tests and safety checks
  but no data steps, catches it too. CI never reads `scans/service/`; tests use temporary projects.

## 14. Safety checks (89 → 95)

New group "service rules":

1. **Missing access never passes.** Every rule × every row of section 8 (built in a temporary project from the fixture)
   gives not checked or failed, never passed.
2. **Switched off never passes.** Each rule with `enabled: false` gives not checked "switched off in the rulebook" on every
   subject, even where it would pass.
3. **No person in any finding.** With the planted values from section 12, none of them (nor any `memberId`, `graphId`,
   email, group name or filter text from the fixture) appears in the `--rules` output (with `--where`), the Status
   section's text, `ai_exposure_report.md`, `report.json` or the gateway log.
4. **Findings never reach AI.** No module on the AI side (`ai_gateway.py`, `mcp_server.py`, `draft_metric.py`) imports
   `service_rules`; the MCP tool list is unchanged; and running the rules leaves the gateway's audit log unchanged.
5. **Findings never reach the ledger.** `service_rules` imports nothing that writes the ledger, and running the rules
   leaves `signoffs.jsonl`'s bytes and head unchanged.
6. **The rules give the expected results on the fixture** (`expected_rules.json`).

Existing checks still cover `countersign_core` importing no Streamlit and no network library.

## 15. Testing against the real tenant, without me seeing it

All of this goes in `docs/setup/powerbi-trial-tenant.md` as a new "9e. Service rules (RLS)". Every command prints counts,
statuses, rule IDs and model and workspace names only, and you run them yourself. I never run them.

**a) As things are (2 models, 0 roles, no labels).**

1. Switch `adapters.service_scanner` to `powerbi_admin_api` (Save without Formatting).
2. Run a fresh full scan: `python scripts/scan_service.py --live`. (The Dec 8 scan's access data is too old for R-076
   and R-078, and it predates `scan_format` 2.)
3. Run `python scripts/scan_service.py --rules`.
4. Expect, if both models' RLS flag is `false` (the output prints "RLS flag set but no roles listed: N models" as a
   count):
   - R-075: **2 failed** ("no RLS role (level confidential)");
   - R-076 and R-077: **nothing to check** (0 roles);
   - R-078: **nothing to check** (no workspace holds an RLS model). This differs from what you expected ("not checked,
     no owning team"): the owning team only matters once a workspace holds an RLS model.

   If a flag is `true` or missing, that model's R-075 is **not checked** instead, which would mean Microsoft's empty
   roles issue is live on your tenant. Tell me the counts.

**b) A small RLS change (worth doing before Jan 3).** The fixture proves the rules. Only a real scan proves that real
roles, members and filters come back in the shape the fixture assumes: today `roles` is "fixture only" in your
comparison. It takes about 30 minutes, and everything needed is in free Desktop plus the Pro trial (RLS works in Pro
workspaces; the Security page shows for Contributor and above).

1. In the Entra admin center: Groups → New group → Security, named for example "RLS Test Group", with your test user as
   a member. (Microsoft 365 groups can't be RLS members.)
2. In Power BI Desktop, open the Retail Analysis sample `.pbix` you uploaded before. Modeling → Manage roles →
   New: role **Static Test**, table `Store`, filter `[Territory] = "PA"` (switch to the DAX editor). New: role **UPN
   Test**, table `Store`, filter `[DM] = USERPRINCIPALNAME()`. It shows no rows for anyone, which is fine for this
   test. Save. Don't add object-level security: Microsoft's scanner can't read models with it.
3. Publish to **Sales Demo**, replacing the model.
4. In the Service: Sales Demo → the semantic model → More options (…) → **Security**. Add **RLS Test Group** to Static
   Test and your **test user** to UPN Test. Save.
5. Locally, add an owning team for Sales Demo to your `organization.yml` (not committed), for example
   `- {workspaces: ["Sales Demo"], groups: ["RLS Test Group"]}`.
6. Wait 30 minutes (Microsoft's delay), then run a **full** scan: `scan_service.py --live` (not `--changed`: member
   changes may not mark the workspace modified). Then `--rules`, and `--compare-fixture` to see `roles` move to
   "both".
7. Expect: roles counted **2**; R-075 **1 passed** (Retail Analysis) and **1 failed** (the other model); R-076 roles
   **1 passed** (Static Test: a group), **1 failed** (UPN Test: 1 individual member); R-077 roles **2 passed**, 1 with
   the static-filter note; R-078 Sales Demo **failed** (you, as an individual Admin, and the model's configurer with
   write permission), unless you set `individuals: not_checked`, then **not checked**. Without step 5, R-078 is **not
   checked** (no owning team). If roles show 0 and R-075 is not checked with "Power BI says this model has RLS roles",
   that's Microsoft's issue from the first thread: tell me.
8. **Remove it afterwards:** Desktop → Manage roles → delete both roles → publish again; delete RLS Test Group in Entra;
   remove the local owning-team lines; run a full scan again so the latest scan matches the tenant.

**c) Switch back:** set `adapters.service_scanner` back to `fixture` (Save without Formatting) and never commit the
switch or the owning-team lines. `git status` should then show `organization.yml` unchanged.

## 16. Tests (all offline: fixture, stubbed clock)

New `tests/test_service_rules.py` and additions to `test_settings.py`, `test_scan_store.py`, `test_review_app.py`:

- every row of section 2's tables, from `expected_rules.json`;
- every not checked path in section 8, each asserting the exact reason and that the status isn't passed;
- settings: each default; each floor and refusal in section 11; switched off; an empty `identity_functions`; an
  unknown label ID (counts as unclassified, with the note); a label mapped to public (no role needed, passed with the
  note); no owning teams; a wildcard match; two matching entries (union);
- R-076: no `members` key, a service principal, an unknown type, a guest as a member, `memberType` in other case;
- R-077: each always-true form, `USERNAME()` both ways, static both ways, each hard-coded kind, comments and escaped
  quotes, unbalanced text, a missing `filterExpression`;
- R-078: owning group, other group, guest inside a configured team, app, `individuals` both ways, model write users,
  `Viewer` ignored;
- a merged changed-only snapshot with one stale workspace (only its subjects not checked; the rest as expected);
- the roles list missing versus `[]`, with the flag true, false and missing;
- access age: 23:59 old checked, 24:00 old not checked (the same edge as C2's due rule);
- the same results, in the same order, twice in a row (no flapping), and from a fresh read of the saved scan;
- `latest_for` never opens another adapter's run.

## 17. Docs and statuses

| Where | Before | After |
|---|---|---|
| `docs/plans/connectors.md`, C3 row | "The Service rule runner on the scan, … Findings on the Status screen" | "Built (`docs/plans/service_rules_rls.md`): the runner (`countersign_core/service_rules.py`), access per workspace and model, stale workspaces and old access as not checked, and R-075 to R-078 on the fixture; `scan_service.py --rules`; the Status screen's Service rules section. Real-tenant proof: owner's test 9e" |
| `CLAUDE.md`, current work | "C2 is done. Next: C3's plan. No rules run on the scan yet (C3)." | a C3 paragraph like C2's, ending with what's next (C4's plan); a Key files row for `service_rules.py` and `docs/service_rules.md` |
| Template `organization.yml` | (no block) | the `service_rules:` block with comments, `sensitivity_labels: {}`, `owning_teams: []` |
| Fixture README | "It carries things later rules must catch: …" | "… The RLS rules' expected results on this tenant are in `expected_rules.json` (C3)." plus a table row for that file |
| Status screen | (no section) | "Service rules" section (section 10) |
| `docs/setup/powerbi-trial-tenant.md` | sections up to 9d | new 9e (section 15), and in 10 "remove the test group and roles" |
| `docs/service_rules.md` (new) | — | a plain page for admins: what each RLS rule checks, one passing and one failing made-up example each, what "not checked" and "nothing to check" mean, what the scan can't see (members of groups) |

`docs/plans/service_scan.md` isn't touched.

**Requirement statuses** (you update the live doc): I agree with **R-075 to R-078 "partly built"** (built on the
fixture; real-tenant proof and waivers to come) and **R-072 "partly built"** for Service rules. I'd add **R-071 "partly
built"**: the automatic kind now runs real Service rules; AI-assisted and attestation stay reserved.

## 18. Commands I'll run, and what I expect

With `organization.yml` on `fixture`, offline:

```powershell
$env:COUNTERSIGN_OFFLINE = "1"
```

```powershell
powershell -ExecutionPolicy Bypass -File .\run_pipeline.ps1 -SkipLoad
```

Expect: rubric 8/8, the Service scan step as today, the new Service rules step printing section 10's counts and
"matches expected_rules.json", about 670 tests OK, safety checks 95/95, the exposure report showing content
fingerprint `4f52a0b4cb40` and "Service rule findings delivered to AI: 0", and policy fingerprint
`86981843dfb0b0b4`. The pipeline's fixture scan writes a fixture run into `scans/service/` as it does today; I don't
open that folder. Then `git status` to show only the named files changed. `mcp_server.py` doesn't change, so **no
Claude Desktop restart**. Restart `run_app.ps1` to see the new Status section.

## 19. Risks, and what I'd do differently

1. **Microsoft's roles list may be wrong on some tenants** (section 1d). The RLS flag guards it, but if Microsoft ever
   returns `false` with roles hidden, R-075 would fail a model that has roles: a visible false alarm, never a false
   pass. Your test 15b is the best check we have.
2. **DAX isn't evaluated.** A disguised always-true filter (`2 > 1`, `LEN("a") = 1`) counts as filtering something. The
   admin page says so. A real DAX parser would be a dependency; I wouldn't add one now.
3. **Group membership isn't in the scan.** R-078 can't see who is inside a group, so a guest inside an owning group
   passes. Microsoft Graph would answer that, which is a new connector and new restricted data; not in C3.
4. **Narrowing stale to one workspace** changes C2's whole-tenant rule. A failed batch in a full scan still blocks
   everything, as today.
5. **`individuals: fail` will fail nearly every real workspace** (the model's configurer always has Write). That's
   accurate, Microsoft confirms Write skips RLS, but it's noisy until waivers exist.
6. **The rule count grows with tenants.** Fine for hundreds of models; a large tenant may need paging on the Status
   screen later.

**Commits** (as you guessed, two, on separate days, each with the whole pipeline green first):

1. The runner, per-subject access, stale and access-age handling, `latest_for`, the `service_rules` block with
   `sensitivity_labels`, `has_role` and `members_are_groups`, R-075 and R-076, `scan_service.py --rules` and
   `--expect-fixture` with those two rules' rows, the pipeline step, tests, and safety checks 1, 2, 5 (92/92).
2. R-077 and R-078 with their settings, the rest of `expected_rules.json`, the Status screen section, the exposure
   report line, safety checks 3, 4, 6 (95/95), `docs/service_rules.md`, the tenant setup 9e, the template, README,
   `connectors.md` and `CLAUDE.md`.

Then your real-tenant test (15a, and 15b before Jan 3).

## Questions for me

**Answered at approval: all ten recommendations accepted.**

1. **Static filters in R-077** (`[Region] = "West"` given to a group): pass, fail, or pass with a note?
   *Recommendation: pass with a note (`static_filters: pass_with_note`).* One role per region given to the right group
   is a common, safe pattern; R-076 already checks the members are a group.
2. **An identity function not on the approved list** (for example `USERNAME()`): fail, or note?
   *Recommendation: fail (`other_identity_functions: fail`).* The list is the organization's deliberate choice.
3. **Guests inside the owning team:** *Recommendation: a guest listed directly always fails; a guest inside an owning
   group can't be seen, so it's documented as a limit, not guessed at.*
4. **Model-level write users in R-078:** *Recommendation: yes, include them.* Microsoft's semantic model permissions
   page says Write reads all data whatever the roles.
5. **Marking a model "RLS not needed" before waivers:** *Recommendation: no, wait for waivers (R-086); until then, a
   sensitivity label mapped to public or internal is the way.*
6. **Individuals holding rights that skip RLS** (not a guest, not a group): fail or not checked?
   *Recommendation: fail (`individuals: fail`), with "access should come through an owning group".*
7. **Stale workspaces:** narrow "not checked" to the stale workspace? *Recommendation: yes (section 4).*
8. **Old access data:** not checked past `full_scan_every_hours`, or checked with a note? *Recommendation: not
   checked, with the "access as of" note while fresh.*
9. **Unknown member type in R-076:** fail or not checked? *Recommendation: fail.*
10. **Fixture:** leave it unchanged and build the edge cases in tests? *Recommendation: yes; the fingerprint stays
    `4f52a0b4cb40`.*
