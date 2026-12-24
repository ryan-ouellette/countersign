# Service rules

This page is for a Power BI admin. It explains what Countersign checks in your Power BI Service: row-level security
(RLS) on semantic models, where data sources point, how workspaces are set up, how reports are labelled and
endorsed, and from step C4b your tenant settings, connections, gateways, capacities, deployment pipelines and apps. It covers what each result means and what the checks can't see.

The rules run on the newest saved scan (`python scripts/scan_service.py --rules`, and the Status screen's
"Service rules" section). They only read the saved scan: nothing is sent to Microsoft, to AI or to the sign-off
ledger, and results are worked out each time you look, never stored. A finding names workspaces, models, roles,
reports, tables and data sources (by type, server or host and database only), and counts people and groups. It never
names a person, an email address, an ID, a group, a path, a URL past its host or a filter's text.

The tenant settings, connection, gateway, capacity, pipeline and app rules run on the newest saved **tenant capture**
instead (`python scripts/scan_service.py --tenant`, step C4b), in the same output and the same section.

## The twenty-five rules

| Rule | Checks | Looks at |
|---|---|---|
| **Row-level security** | | |
| `service.rls.has_role` (R-075) | Every confidential or restricted model has at least one RLS role | each model |
| `service.rls.members_are_groups` (R-076) | Every role has members, and every member is a group, not a person | each role |
| `service.rls.filters` (R-077) | Every role filters something, uses approved identity functions, and has no person typed into it | each role |
| `service.rls.bypass` (R-078) | Nobody outside the workspace's owning team holds rights that skip RLS | each workspace with an RLS model |
| **Data sources** | | |
| `service.connections.environment` (R-079) | Every data source is in a known environment, and none is in personal storage | each data source |
| `service.connections.production_only` (R-080) | Certified models read only production data sources | each certified model |
| **Workspaces** | | |
| `service.workspace.admins` (R-081) | Enough admins, and admins are groups | each workspace |
| `service.workspace.roles` (R-081) | Member and Contributor only to owning-team groups; Viewer to groups | each workspace |
| `service.workspace.naming` (R-081) | The workspace name follows your naming patterns | each workspace |
| `service.workspace.separation` (R-081) | Reports read semantic models in another workspace (thin reports) | each workspace |
| **Reports** | | |
| `service.report.owner` (R-082) | The report's workspace has an owning team | each report |
| `service.report.endorsement` (R-082) | Reports are promoted or certified where you require it | each report |
| `service.report.label` (R-082) | Reports on confidential models carry a sensitivity label at least as high as the model's | each report |
| `service.report.source_model` (R-082) | The report reads a semantic model in the scan, endorsed where you require it | each report |
| `service.report.visuals` (R-082) | Reserved: visual checks aren't built yet | the tenant |
| **Tenant settings** (on the tenant capture) | | |
| `service.tenant.baseline` (R-070) | No tenant setting has changed since the baseline you set | each tenant setting |
| `service.tenant.settings` (R-083) | The tenant settings your rulebook names are set as it expects | each setting the rulebook names |
| `service.security_groups` (R-083) | Reserved: security group reviews aren't built (they need Microsoft Graph) | the tenant |
| **Connections and gateways** (on the tenant capture) | | |
| `service.connections.names` (R-079) | A connection's name says the environment it points at | each connection shared with the scanner |
| `service.gateway.setup` (R-083) | No personal gateways; on-premises clusters have enough member gateways | each gateway shared with the scanner |
| **Capacities, pipelines and apps** (on the tenant capture) | | |
| `service.capacity.state` (R-083) | Each capacity is Active | each capacity |
| `service.capacity.admins` (R-083) | Each capacity lists enough admins | each capacity |
| `service.pipeline.users` (R-083) | Each deployment pipeline has users, and they are groups | each pipeline |
| `service.pipeline.stages` (R-083) | Each assigned stage's workspace is in the scan of the same tenant | each pipeline |
| `service.app.users` (R-083) | Each app's users are groups, and none is a guest | each app |

Each rule can be switched off in `governance/organization.yml` (its `enabled` setting under `service_rules`). A rule
that is switched off shows **not checked**, never passed. All the examples below are made up.

Several rules use the same **owning teams** (`service_rules.owning_teams`): workspace name patterns with `*` and `?`
(ignoring case), and the groups that own those workspaces. For example `{workspaces: ["Finance*"], groups: ["Finance
Team", "Finance Admins"]}`. A workspace no entry matches shows **not checked** wherever an owning team is needed.

## Row-level security

### R-075: models that need RLS have a role

A model's level comes from its sensitivity label, through the label map (`service_rules.sensitivity_labels`). A model
with no label, or a label not in the map, counts as `sensitivity.unclassified_as` (at least confidential).

- Passes: "Finance Model", labelled Confidential, has the role "Region Managers".
- Fails: "Campaign Spend Upload" has no label (so it counts as confidential) and no role: "no RLS role (level
  confidential)".

Microsoft sometimes leaves a model's roles out of a scan. When the model's RLS flag says roles exist but none are
listed, the rule shows **not checked**, not failed.

### R-076: roles have members, and members are groups

Groups are easier to review than lists of people, and leaving a company removes a person from every group at once.
Allowed member types are a setting (`allowed_member_types`, `[Group]` by default; never `User`).

- Passes: the role "All Sales" has one member, a security group.
- Fails: the role "Region Managers" has a person as a member: "1 individual member (members must be groups)". A role
  with nobody in it fails with "no members".

The rule sees only a role's direct members, because the scan doesn't expand groups. Adding a person to a group that
is a member puts them in the role through the group and isn't flagged; adding them to the role itself is.

### R-077: every role filters something, safely

Countersign reads each filter's text without running it.

- **Filters nothing**: no table filters, or every filter is blank or always true (`TRUE()`, `1=1` and the like).
  Everyone in the role sees every row.
- **Identity functions**: a filter that uses `USERPRINCIPALNAME()` or another function on the approved list
  (`identity_functions`) passes. A function not on the list fails, for example `USERNAME()`, which returns a different
  value in Desktop than in the Service. You can make it a note instead (`other_identity_functions: note`).
- **Static filters** (no identity function, for example `[Region] = "West"`) pass with a note by default, or fail
  (`static_filters: fail`).
- **A person typed into a filter** fails: an email address, an object ID, a `DOMAIN\name` sign-in name, or a quoted
  value compared with a person column. A person column is one whose *whole* name matches `person_columns`, for example
  `[Owner]`, `[User Email]` or `[UPN]`. `[Account Type] = "Premium"`, `[User Region] = "West"` and
  `[Manager Level] = "Senior"` are not people.

- Passes: the role "All Sales" filters `Sales` on the signed-in user's address.
- Fails: the role "Cost Centre" has an address typed into its filter: "filter on table CostCentre holds a hard-coded
  address". The address itself is never shown.

If a filter's quotes or brackets don't balance, or its text wasn't returned, the rule shows **not checked** for that
role rather than guessing.

### R-078: nobody outside the owning team can skip RLS

RLS limits only Viewers. Workspace Admins, Members and Contributors see every row, and so does anyone with Write
permission on the model itself. So for each workspace that holds an RLS model, Countersign lists who holds those
rights, leaving out the workspace's owning groups.

- Passes: only the group "Sales Team" is a Member of "Sales Analytics", and it owns that workspace.
- Fails: "1 guest user with Member access (guests are always flagged)", "1 individual with Admin access (access should
  come through an owning group)", or "1 individual with write permission on 2 semantic models (Finance Model, Sales
  Model)".

A person who holds these rights directly fails by default. If your organization adds people one by one on purpose, set
`individuals: not_checked`: they then show as **not checked**, because the scan can't tell whether a person belongs to
the owning group. Guests and groups outside the owning team always fail.

## Data sources

Countersign turns each data source in the scan into one key: its type, its server or host, and its database or path,
with spelling differences removed (case, a `tcp:` prefix, a port). Two models reading `tcp:SQL01.contoso.example,1433`
and `sql01.contoso.example` read the same source. A finding shows the type, the server or host and the database, never
a path or anything after a URL's host.

**The environment map** (`service_rules.connections.environments`) says which sources are in which environment, for
example production is `{type: Sql, server: "sql0?.contoso.example"}` and test is `{server: "*-test.contoso.example"}`.
The first environment that matches wins. `production` lists the environments that count as production. A new
organization starts with an empty map, which makes both data source rules **not checked** (personal storage still
fails).

### R-079: every data source is in a known environment

- Passes: "Sql sql01.contoso.example / FinanceDW" matches production.
- Fails: "Web api.contoso.example (path not shown)": "matches no environment in
  service_rules.connections.environments". You can make that a note instead (`unknown: note`).
- Fails: "Web contoso-my.sharepoint.example (personal storage; path not shown)": "points at personal storage". A source
  is in personal storage when a person shows in its details (OneDrive and user folders, an email address, a pattern
  from `service_scan.identity_patterns`) or it is on a local drive. Personal storage is checked before the map, so no
  pattern can make it production. You can make it a note (`personal_storage: note`).

`--rules --where` lists where every data source points.

### R-080: certified models read only production sources

For each model with an endorsement in `endorsements_checked` (`[Certified]` by default; you may add Promoted),
Countersign follows its data sources and those of its upstream dataflows (one step).

- Passes: "Finance Model" reads one production source, and its dataflow "Customer Cleanup" reads one more.
- Fails: "Budget Model": "reads 1 data source in test (certified models must use production sources)". A source that
  matches no environment, or is in personal storage, is never production.

**Not checked** for the part Countersign can't follow: a model reading another semantic model (the lineage step, later),
a data source the scan doesn't describe, a misconfigured one, or a dataflow outside the scan. A certified model with no
listed sources is not checked by default (`no_sources: pass_with_note` for organizations that type data in). A
missing endorsement means not endorsed (that is how the scanner reports it); an endorsement value Countersign doesn't
know is not checked. `--rules` prints "Endorsed items seen in this scan": if your tenant has certified models and the
count is 0, tell the owner.

## Workspaces

On a workspace that holds an RLS model (or a model whose roles are unknown), R-078 already checks Admin, Member and
Contributor. There, the workspace rules check only how many admins there are and who holds Viewer, so nobody is
reported twice. Everywhere else they check all of it.

### R-081 admins: enough admins, and admins are groups

At least `min_admins` admins (2 by default). With `a_group_is_enough: true` (the default), one Admin group is enough on
its own, with the note "1 admin group (group membership isn't in the scan)": a group is the redundancy, but the scan
can't show how many people are in it. With `admins_must_be_groups: true` (the default), a person, guest or app holding
Admin fails.

- Passes: "Finance - Reports" has two Admin groups.
- Fails: "Finance": "1 admin (at least 2, or one admin group)". Elsewhere: "1 individual with Admin access (admins
  must be groups)".

### R-081 roles: Member and Contributor go to owning groups

Member and Contributor only to the workspace's owning groups. A person or guest fails, and so does another group.
Viewer goes to any group by default (`viewers: groups`), or only to owning groups (`owning_team`), or to anyone
(`anyone`). Admin is the admins rule's.

- Passes: "Sales Analytics" gives Viewer to one group (with the note that R-078 checks the rest there).
- Fails: "Finance - Reports": "1 group outside the owning team with Contributor access".

No owning team for the workspace: Member and Contributor are **not checked**. A workspace with nothing to look at shows
nothing to check.

### R-081 naming: names follow your patterns

The name matches one of `patterns` (`*` and `?`, ignoring case). The default `["?* - ?*"]` means "Department -
Purpose". Replace it with your own, for example `["Sales - *", "Finance - *", "* - * [TEST]"]`. A pattern of only `*`
and `?` is refused: to stop checking names, switch the rule off.

- Passes: "Finance - Reports".
- Fails: "Marketing Sandbox": "name doesn't match service_rules.workspaces.naming.patterns".

### App copies of reports

When you publish a workspace as an app, the scan lists a second copy of each report in it, named "[App] ..." (Microsoft
documents this). The workspace and report rules skip an **app copy**, since the original is judged already, and the output
shows one count line, "App copies of reports not judged separately (...): N". A copy is recognized in one of two ways:

- **By Microsoft's link.** `originalReportId` holds the ID of another report in the same workspace. Microsoft's scanner page
  documents that name; the trial tenant sent `originalReportObjectId` instead (2026-12-24), so both are read.
- **By name, only when there is no link.** The copy has an `appId`; the original has none or the same one, is in the same
  workspace, reads the same model, and has the same name without "[App] "; and exactly one report fits. The count line then
  says how many were "matched by name".

If two or more reports fit, or the two links disagree, nothing is matched: the report is judged itself, and the line says
"App reports whose original can't be told". The name alone never makes a report a copy, and a copy whose link points to a
report that isn't in the scan is judged like any report.

### R-081 separation: thin reports

A report that reads a semantic model in its own workspace is noted by default (`same_workspace: note`), because many
teams don't separate models and reports yet. Set `same_workspace: fail` if you require thin reports. A paginated
report with no model is ignored.

- Passes: "Finance - Reports" holds only reports that read models in "Finance".
- Passes with a note: "Sales Analytics": "2 reports in the same workspace as their semantic models".

## Reports

### R-082 owner: the report's workspace has an owning team

The scan's creator and modifier are people, and Countersign never shows them; a person leaving says nothing about
whether a report is owned. So a report has an owner when its workspace has an owning team. None: **not checked**. A
named, accountable person comes later, as an attestation.

### R-082 endorsement: endorsed where you require it

Reports in workspaces matching `required_in` (empty by default: nowhere) must have an endorsement in `accepted`
(Promoted or Certified by default; Certified is always accepted).

- Passes: "Budget Summary" is promoted.
- Fails: "Budget vs Actual" in "Finance": "not promoted or certified (required in this workspace)".

### R-082 label: labelled, and at least as high as the model

A report needs a sensitivity label when its model's level is in `levels_needing_label` (always confidential and
restricted). With `at_least_model_level: true` (the default), the report's label must not be lower than its model's:
Power BI passes a model's label down to its reports by default, so a lower label means someone lowered it. A report
with no model, or whose model isn't in the scan, counts as `sensitivity.unclassified_as`.

- Passes: "Sales Overview" is labelled Confidential, like its model.
- Fails: "Orders Detail": "no sensitivity label (its semantic model is confidential)".
- Fails: "Budget vs Actual": "label internal is lower than its semantic model's level, confidential".

When the model isn't in the scan, the comparison is **not checked** and says so beside the result.

### R-082 source model: the report reads a model in the scan

The report's model is in the scan and, when `model_endorsement` is set (empty by default: any model), has one of those
endorsements.

- Passes: "Budget Summary" reads "Budget Model" in "Finance", which is certified.
- Not checked: "Partner Revenue": "its semantic model is in a workspace this scan doesn't cover". A model the scan
  can't see is never failed.

A paginated report with no model has nothing to check.

### R-082 visuals: reserved

Visual checks need the report's definition files (PBIR), not the scan. Until they are built, this line always shows
**not checked**: "visual checks aren't built (reserved: they will read report definition files, PBIR, later)", and its
switch must stay `false`. The line shows **not built**, and it is left out of the tenant's roll-up, which says so
("Tenant: failed (2 reserved checks not built: not counted)"). Every other not checked still counts.

## Tenant settings

These two rules judge the newest saved tenant capture of the configured adapter: Microsoft's list of tenant settings,
read with `python scripts/scan_service.py --tenant --live` (`docs/setup/powerbi-trial-tenant.md`, 9g). They make no
Microsoft call themselves, so a capture saved while a tenant existed can still be judged later:
`python scripts/scan_service.py --rules --tenant-run RUN_ID` judges that capture as of its own time (the output says
"judged as of DATE, not today"). A RUN_ID may be given whole or as its last six characters. With `--tenant-run` only
the rules on the capture are shown (this section and the next two), with their own roll-up line ("Tenant capture rules:
..."): no rule on a scan is run, so a scan's results and a capture's are never added up as one tenant. Where a capture
rule needs a workspace (pipeline stages, an app's workspace), it is looked up in the saved scan of the same adapter and
the same tenant taken nearest the capture, within `service_scan.full_scan_every_hours` either side; the output names
that scan, or says why none was used.

Settings are named by Microsoft's `settingName` and title, for example `PublishToWeb ("Publish to web")`. Security
groups are only ever counted: a group's name or ID is never shown, and a setting's property value is shown only when
it is a Boolean or a whole number.

### R-070 baseline: nothing changed since the baseline

You choose a capture whose settings are the way you want them, and make it the baseline:

```powershell
python scripts/scan_service.py --tenant --set-baseline RUN_ID
```

It copies that capture's settings into `scans/tenant/baseline.json` (git-ignored, like every capture; the previous
baseline is kept once as `baseline.previous.json`, and the capture a baseline came from is never pruned). It refuses a
capture whose tenant settings are missing or partial. Each setting in the newest capture is then compared with the
baseline:

- **Passed**: unchanged. A new title alone isn't a change (Microsoft rewords titles).
- **Failed**: changed, with each change listed: on or off, who it applies to (the whole organization or how many
  security groups; "security groups changed (2 -> 2)" when one group was swapped for another), excluded groups, whether
  it can be limited to groups, whether capacity, domain or workspace admins may override it, the settings group, and
  each property ("property MaxRows 100000 -> 150000"; other property types show "changed (value not shown)").

  ```
  (tenant) / Printing ("Print dashboards and reports"): changed since the baseline: enabled true -> false
  ```
- **New since the baseline** (Microsoft adds settings often): passed with a note, or failed with `new_settings: fail`.
- **In the baseline but not returned any more**: one tenant line counts them, as a note, or failed with
  `removed_settings: fail`. Setting a fresh baseline clears both.

Not checked: no baseline ("set one with python scripts/scan_service.py --tenant --set-baseline"), a baseline of another
tenant, a baseline file that can't be read, and every reason in the table below. The fixture tenant's baseline is
committed in `fixtures/powerbi_service/contoso/tenant/baseline.json`; a real tenant's never is.

### R-083 settings: your tenant settings policy

You list the settings you care about in `service_rules.tenant_settings.expected`, by Microsoft's `settingName`
(`python scripts/scan_service.py --tenant --setting-names` prints them all):

```yaml
expected:
  - setting: PublishToWeb              # "Publish to web": must be off
    enabled: false
  - setting: ExportToExcelSetting      # "Export to Excel": on, for security groups only
    enabled: true
    scope: specific_groups             # whole_organization | specific_groups | any
    excluded_groups: allowed           # allowed | not_allowed
  - setting: CertifyDatasets           # "Certification": nobody may override it
    enabled: true
    delegation: {capacity: false, domain: false, workspace: false}
```

- **Passed**: the setting is as listed.
- **Failed**: on when it should be off ("enabled for the whole organization (the rulebook expects it off)"), off when it
  should be on, for the whole organization when it should be limited to groups (or the other way round), excluding
  groups when that isn't allowed, or overridable by capacity, domain or workspace admins when `delegation` says `false`.
- **Not checked**: the tenant doesn't return a setting you named (a typo, or Microsoft renamed it), Microsoft didn't say
  whether admins may override it, and every reason in the table below.
- **Nothing to check**: `expected: []`, as in the template.

### When the tenant settings rules can't run

| Cause | Shows |
|---|---|
| `adapters.service_scanner` is `none` | not checked: no Service scanner configured |
| No capture saved | not checked: no tenant capture yet, with the command to take one |
| The capture's tenant settings part is missing or wasn't asked for | not checked, with Microsoft's reason |
| The part is partial (stopped at `tenant_capture.max_pages`) | the settings it has are judged; the rest, and the count of removed settings, are not checked |
| The capture is older than `tenant_capture.max_age_hours` (168) | not checked: capture again (a capture named with `--tenant-run` is judged as of its own time) |
| `service_rules.tenant_settings.baseline.enabled` is false | the baseline rule shows not checked |

### Security groups: reserved

Reviewing who is in a security group needs Microsoft Graph with admin consent, which Countersign doesn't use. The
`service.security_groups` line always shows **not built**, its switch must stay `false`, and it isn't counted in the
roll-up, like R-082 visuals.

## Connections and gateways

These rules read the connections and gateways in the tenant capture. Microsoft returns only those **shared with the
scanner's app**, so how many others exist is unknown: when none are shared, one tenant line says so (not checked), and
the output adds "only connections shared with the scanner are seen". A connection's credential details are never saved,
and its path is never shown.

### R-079 names: the name says the environment

You give name patterns per environment (`service_rules.connections.names.patterns`, each environment one of
`connections.environments`):

```yaml
names:
  enabled: true
  patterns:
    production: ["PROD - *"]
    test: ["TEST - *"]
  no_pattern: fail          # fail | note
```

The connection's own target (its type and path, turned into the same key as a scan's data sources) is matched against
the environment map, and its name against the patterns:

- **Passed**: the name matches a pattern of the environment it points at.
- **Failed**: the name says one environment and the target is in another ("the name says production, but it points at
  test (Sql sql-test.contoso.example)"); the name matches no pattern (or a note, with `no_pattern: note`); the target is
  in personal storage.
- **Not checked**: the target matches no environment in the map ("can't tell which environment it points at"). A
  public web source such as `www.fec.gov` needs its own source in the map, for example `{type: Web, host: www.fec.gov}` under the
  production environment's `sources`.
- **Nothing to check**: `patterns: {}`, as in the template.

Two counts go with these rules: data sources in the scan that use a gateway or connection the scanner can't see, and
workspaces in the scan on a capacity the capacity list doesn't show.

### R-083 gateway setup

- **Failed**: a personal gateway (unless `gateways.setup.allow_personal: true`); an on-premises cluster with fewer
  member gateways than `min_members` (2).
- **Passed**: an on-premises cluster with enough members; a virtual network gateway.
- **Not checked**: Microsoft didn't give the member count, or a gateway type Countersign doesn't know.

## Capacities, pipelines and apps

### R-083 capacity state and admins

- `service.capacity.state`: **Active** passes; Suspended, Deleted, ProvisionFailed and Invalid fail with the state;
  any other state is not checked.
- `service.capacity.admins`: the capacity lists at least `min_admins` (2) admins. Microsoft gives the list as plain
  text, so a group can't be told from a person: they are only counted ("1 admin listed (at least 2)"). A list below
  `min_admins` fails. An empty list is not checked ("Microsoft listed no admins for this capacity (trial capacities may
  not report them)"): every capacity has at least one admin, so an empty list means Microsoft didn't report them. A
  missing list is not checked too.

### R-083 pipeline users and stages

- `service.pipeline.users`: a pipeline with no users is **orphaned** and fails. With `users_must_be_groups: true` an
  individual or app user fails; a guest always fails. Users are counted, never named.
- `service.pipeline.stages`: each stage with a workspace assigned must name a workspace in the scan of the same tenant
  (a stale workspace, or no such scan, is not checked). A stage with no workspace is a note. A pipeline whose stages
  are all unassigned has nothing to check.

### R-083 app users

`service.app.users` reads the app users (`tenant_capture.app_users`). With `users_must_be_groups: true` an individual
or app user fails; a guest always fails. An app whose users weren't read is not checked; an app with no users has
nothing to check. If the app's workspace is in the scan and stale, the app is not checked.

### People in the capture

The capture's summary counts each person once, even when the same person is an app publisher, an app user and a
pipeline user: forms that can be matched safely in memory (a graph ID, a sign-in name, an email address, ignoring case)
are joined. A display name is never used to match, so a person written only by display name in one place may still be
counted twice.

## What the results mean

- **Passed**: the rule ran on everything it needs, and nothing was wrong.
- **Failed**: the rule ran and found a problem. The reason says what, without naming anyone.
- **Not checked**: the rule couldn't run, for example the scan is missing a part, Microsoft couldn't read the model,
  the workspace is stale, the access data is older than `service_scan.full_scan_every_hours`, there is no environment
  map or no owning team for the workspace, or an endorsement value is unknown. The reason says which and what to do.
  Not checked never counts as passed.
- **Nothing to check**: the rule had nothing to look at, for example R-076 on a model with no roles (R-075 reports that
  model), R-078 on a workspace with no RLS model, or endorsement on a report where it isn't required. It is not a pass
  either.

The tenant's result is failed if anything failed, else not checked if anything wasn't checked, else passed.

## What the scan can't see

- **Who is inside a group.** The scan lists a group, not its members, so a person in an owning group is fine and a
  group's membership isn't reviewed here. Review group membership in Entra ID.
- **Object-level security.** Microsoft's scanner can't read models that use it.
- **What a filter returns.** Countersign reads the filter's text; it doesn't run it against data.
- **Roles Microsoft left out.** Shown as not checked (R-075 above).
- **A report's visuals.** Not in the scan (R-082 visuals above).
- **Connections and gateways not shared with the scanner.** Microsoft returns only those shared with its app.
- **Who a capacity admin is.** The list is plain text; it is counted, never matched to a group.
- **Who is in a tenant setting's security groups.** Only the number of groups is compared, never their members (that
  needs Microsoft Graph, which Countersign doesn't use).

## Settings

All in `governance/organization.yml`, under `service_rules`. `python scripts/check_settings.py` lists them and refuses
values that would weaken a rule:

- `levels_needing_role` always includes confidential and restricted; `allowed_member_types` never includes `User`;
  `access_rights` always includes Admin, Member and Contributor; `model_write_rights` always includes all four Write
  rights.
- A production data source must name a server, host or path that isn't only `*` and `?`, and a source can't give a type
  alone; `production` is never empty and names environments in the map; `endorsements_checked` always includes
  Certified.
- `min_admins` is 1 to 20; naming `patterns` is never empty and never a pattern of only `*` and `?`; `accepted` always
  includes Certified; `levels_needing_label` always includes confidential and restricted; `visuals.enabled` must stay
  `false`.
- `tenant_settings.expected` names each setting once (Microsoft's `settingName`, a plain word), at most 500; each entry
  has `enabled`; `scope` and `excluded_groups` only go with `enabled: true`; `delegation` keys are `capacity`, `domain`
  and `workspace`. `new_settings` and `removed_settings` are `note` or `fail`.
- `connections.names.patterns` maps environments to non-empty pattern lists, never a pattern of only `*` and `?`;
  `no_pattern` is `fail` or `note`. `capacities.admins.min_admins` is 1 to 20; `gateways.setup.min_members` is 1 to 11.
  `security_groups.enabled` must stay `false`.

A new organization starts from `governance/templates/organization.yml`, which has no owning teams and no environment
map, so the rules that need them show not checked until you add them, no expected tenant settings and no connection
name patterns.
