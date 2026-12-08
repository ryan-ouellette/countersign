# Fixture tenant: Contoso (made up)

A stand-in Power BI tenant for `adapters.service_scanner: fixture`. Every name, address and server here is
made up (`contoso.example` is a reserved example domain). It is shaped like Microsoft's documented scanner
responses (`GetModifiedWorkspaces` and `GetScanResult`), as Countersign reads those docs; it is not a recording
of a real tenant. Connectors step C2 checks it against the trial tenant's real scan with
`scan_service.py --compare-fixture`, which prints field paths, types and counts only
(`docs/plans/service_scan_changed.md`).

| File | What it stands in for |
|---|---|
| `modified.json` | `GET admin/workspaces/modified`: every workspace ID, including a personal and a deleted one |
| `changes.json` | when each workspace last changed, in minutes before now, for changed-only runs (`modifiedSince`, Connectors C2) |
| `scan_result.json` | the whole tenant as `GET admin/workspaces/scanResult` would return it with every option on |
| `tenant_settings.json` | which admin API tenant settings this tenant has on |
| `../field_names.json` | the only words `scan_service.py --compare-fixture` may print as a field or header name (Microsoft's documented names plus this fixture's keys); anything else shows as `(unlisted key)` |
| `api/responses.json` | recorded responses for the real client's tests (Connectors C1b): sign-in, getInfo, each scan status, and the errors (401, 403, 429 with and without Retry-After, 503, an expired result, a refused secret). Fake tokens, made-up request IDs; used only by `tests/fake_powerbi.py` with the network blocked |

It carries things later rules must catch: an individual (not a group) as an RLS role member, a role with no
members or filter, a hard-coded address in an RLS filter, an ID column summarized as Sum, a semantic model whose
schema couldn't be read, a contractor with Member access, and a personal and a deleted workspace that the
default options leave out. It also carries a CSV uploaded in the browser (Connectors C1c): the file lives in the
uploader's OneDrive, so their username sits inside the data source's URL and the table's query
(`/personal/jordan_contoso_example/`), as the first live scan showed. Both values must come back restricted.
