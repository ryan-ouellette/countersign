# Fixture tenant: Contoso (made up)

A stand-in Power BI tenant for `adapters.service_scanner: fixture`. Every name, address and server here is
made up (`contoso.example` is a reserved example domain). It is shaped like Microsoft's documented scanner
responses (`GetModifiedWorkspaces` and `GetScanResult`), as Countersign reads those docs; it is not a recording
of a real tenant. The first live scan (Connectors step C2) checks it against reality.

| File | What it stands in for |
|---|---|
| `modified.json` | `GET admin/workspaces/modified`: every workspace ID, including a personal and a deleted one |
| `scan_result.json` | the whole tenant as `GET admin/workspaces/scanResult` would return it with every option on |
| `tenant_settings.json` | which admin API tenant settings this tenant has on |

It carries things later rules must catch: an individual (not a group) as an RLS role member, a role with no
members or filter, a hard-coded address in an RLS filter, an ID column summarized as Sum, a semantic model whose
schema couldn't be read, a contractor with Member access, and a personal and a deleted workspace that the
default options leave out.
