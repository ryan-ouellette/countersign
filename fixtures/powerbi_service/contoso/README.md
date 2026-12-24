# Fixture tenant: Contoso (made up)

A stand-in Power BI tenant for `adapters.service_scanner: fixture`. Every name, address and server here is
made up (`contoso.example` is a reserved example domain). It is shaped like Microsoft's documented scanner
responses (`GetModifiedWorkspaces` and `GetScanResult`), as Countersign reads those docs; it is not a recording
of a real tenant. Checked against the trial tenant's real scan on 2026-12-09 (`scan_service.py --compare-fixture`:
field paths, types and counts only) and corrected to its shape with made-up values (`docs/plans/service_scan_fixture.md`).
Fields the real tenant didn't return but Microsoft documents (RLS roles, dashboards, dataflows, labels, endorsements,
parameters, summarize settings) are kept and listed in `field_names.json`; two real fields Microsoft doesn't document
(`configuredById` on a semantic model, a calculated column's `expression`) are added and noted there. The uploaded
CSV's model has no summarize settings, as the real scanner returned none. Error answers (401, 403, 429, 5xx) are still
Microsoft's documented shapes, not recordings.

| File | What it stands in for |
|---|---|
| `modified.json` | `GET admin/workspaces/modified`: every workspace ID, including a personal and a deleted one |
| `changes.json` | when each workspace last changed, in minutes before now, for changed-only runs (`modifiedSince`, Connectors C2) |
| `scan_result.json` | the whole tenant as `GET admin/workspaces/scanResult` would return it with every option on. From C4b commit 3, an app copy of a report ("[App] Sales Overview" in Sales Analytics, with `appId` and, as the trial tenant sent it on 2026-12-24, `originalReportObjectId` naming the original), which the report and workspace rules skip and count |
| `tenant_settings.json` | which admin API tenant settings this tenant has on (what the fixture scanner allows; not the tenant capture's settings) |
| `tenant/` | the tenant capture's answers (Connectors C4b), in the shapes of Microsoft's pages: `tenantsettings.json` (9 settings: groups enabled and excluded, delegation, properties of several types), `connections.json` (two pages joined by a continuation token; a production and a test server, a shareable cloud one, and a OneDrive one with a person in its path; every connection carries credential details, which must never be saved), `gateways.json` (with public keys, never saved), `capacities.json` (admins), `pipelines.json` (a group user, an unassigned stage, an empty pipeline), `apps.json` and `app_users.json` (a group, a person and a guest). Read by `scan_service.py --tenant` with the fixture adapter and by the fake transport. From C4b commit 2, `baseline.json`: the tenant settings baseline the fixture adapter reads (a real tenant's is set by the owner in the git-ignored `scans/tenant/`), with one case of each change against `tenantsettings.json` (on or off, scope, groups swapped, delegation, an Integer property), a title reworded (not a change), a setting added since and one removed since. Setting names `PublishToWeb`, `ExportToExcelSetting`, `CertifyDatasets` and `Printing` are Microsoft's, confirmed by the owner's capture. Shapes checked against the trial tenant's capture on 2026-12-13 (`scan_service.py --tenant --compare-fixture`): each Power BI answer has `@odata.context` (never saved), connections carry all five recency times (null where the tenant gave null), capacities and apps a `users` list and app users a `userType` (seen, not documented; restricted) |
| `activity/` | the activity log's answers (lineage step L1), in the shape of Microsoft's page: `activityevents.json`, with pages by how many days ago, an empty page with a next token, people in every person field (none may ever be saved), a report the scan doesn't list and an activity nobody mapped. Read by `scan_service.py --activity` with the fixture adapter and by the fake transport |
| `../field_names.json` | the only words `scan_service.py --compare-fixture` may print as a field or header name (Microsoft's documented names plus this fixture's keys); anything else shows as `(unlisted key)` |
| `expected_rules.json` | what the Service rules (Connectors C3 and C4a, R-075 to R-082) must give on this tenant with the default settings, and from C4b the tenant settings rules (R-070, R-083) on the fixture capture against `tenant/baseline.json`, and from C4b commit 3 the connection, gateway, capacity,
pipeline and app rules and the reserved security groups line on the same capture: one row per result, 106 rows; the pipeline (`scan_service.py --rules --expect-fixture`), the tests and a safety check compare against it |
| `api/responses.json` | recorded responses for the real client's tests (Connectors C1b): sign-in, modified, getInfo, each scan status, scanResult (headers as the trial tenant sent them: `RequestId` and `Date`), and the errors (401, 403, 429 with and without Retry-After, 503, an expired result, a refused secret). From C4b: a second fake token for Fabric, a refused Fabric sign-in, each tenant call's answer (`body_from` names its file in `tenant/`), and Fabric's error shapes (403, 429 with Retry-After and for a capacity limit, 503). Fake tokens, made-up request IDs; used only by `tests/fake_powerbi.py` with the network blocked |

It carries things later rules must catch: an individual (not a group) as an RLS role member, a role with no
members or filter, a hard-coded address in an RLS filter, an ID column summarized as Sum, a semantic model whose
schema couldn't be read, a contractor with Member access, and a personal and a deleted workspace that the
default options leave out. It also carries a CSV uploaded in the browser (Connectors C1c): the file lives in the
uploader's OneDrive, so their username sits inside the data source's URL and the table's query
(`/personal/jordan_contoso_example/`), as the first live scan showed. Both values must come back restricted. The RLS
rules' expected results on this tenant are in `expected_rules.json` (C3). From C4a it also carries certified models
reading production, test, unknown and personal sources (a test server, `sql-test.contoso.example`, was added), a
promoted model, labels on two reports (one lower than its model's level), and a fourth workspace, "Finance -
Reports", holding thin reports only (groups as users, one report whose model isn't in the scan).
