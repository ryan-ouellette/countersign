# Service rules: row-level security

This page is for a Power BI admin. It explains what Countersign checks about row-level security (RLS) on the
semantic models in your Power BI Service, what each result means, and what the checks can't see.

The rules run on the newest saved scan (`python scripts/scan_service.py --rules`, and the Status screen's
"Service rules" section). They only read the saved scan: nothing is sent to Microsoft, to AI or to the sign-off
ledger, and results are worked out each time you look, never stored. A finding names workspaces, models, roles and
tables, and counts people. It never names a person, an email address, an ID, a group or a filter's text.

## The four rules

| Rule | Checks | Looks at |
|---|---|---|
| `service.rls.has_role` (R-075) | Every confidential or restricted model has at least one RLS role | each model |
| `service.rls.members_are_groups` (R-076) | Every role has members, and every member is a group, not a person | each role |
| `service.rls.filters` (R-077) | Every role filters something, uses approved identity functions, and has no person typed into it | each role |
| `service.rls.bypass` (R-078) | Nobody outside the workspace's owning team holds rights that skip RLS | each workspace with an RLS model |

Each rule can be switched off in `governance/organization.yml` (`service_rules.rls.<rule>.enabled`). A rule that is
switched off shows **not checked**, never passed.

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
rights, leaving out the workspace's owning groups (`service_rules.owning_teams`: workspace name patterns with `*` and
`?`, and the groups that own them; the later workspace and report rules use the same list).

- Passes: only the group "Sales Team" is a Member of "Sales Analytics", and it owns that workspace.
- Fails: "1 guest user with Member access (guests are always flagged)", "1 individual with Admin access (access should
  come through an owning group)", or "1 individual with write permission on 2 semantic models (Finance Model, Sales
  Model)".

A person who holds these rights directly fails by default. If your organization adds people one by one on purpose, set
`individuals: not_checked`: they then show as **not checked**, because the scan can't tell whether a person belongs to
the owning group. Guests and groups outside the owning team always fail.

## What the results mean

- **Passed**: the rule ran on everything it needs, and nothing was wrong.
- **Failed**: the rule ran and found a problem. The reason says what, without naming anyone.
- **Not checked**: the rule couldn't run, for example the scan is missing a part, Microsoft couldn't read the model,
  the workspace is stale, the access data is older than `service_scan.full_scan_every_hours`, or no owning team is set
  for the workspace. The reason says which and what to do. Not checked never counts as passed.
- **Nothing to check**: the rule had nothing to look at, for example R-076 on a model with no roles (R-075 reports that
  model), or R-078 on a workspace with no RLS model. It is not a pass either.

The tenant's result is failed if anything failed, else not checked if anything wasn't checked, else passed.

## What the scan can't see

- **Who is inside a group.** The scan lists a group, not its members, so a person in an owning group is fine and a
  group's membership isn't reviewed here. Review group membership in Entra ID.
- **Object-level security.** Microsoft's scanner can't read models that use it.
- **What a filter returns.** Countersign reads the filter's text; it doesn't run it against data.
- **Roles Microsoft left out.** Shown as not checked (R-075 above).

## Settings

All in `governance/organization.yml`, under `service_rules`. `python scripts/check_settings.py` lists them and refuses
values that would weaken a rule: `levels_needing_role` always includes confidential and restricted,
`allowed_member_types` never includes `User`, `access_rights` always includes Admin, Member and Contributor, and
`model_write_rights` always includes all four Write rights. A new organization starts from
`governance/templates/organization.yml`, which has no owning teams, so R-078 shows not checked until you add them.
