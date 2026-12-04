# Plan: the Connectors phase (outline)

The enterprise foundations (`docs/plans/enterprise.md`) are done. This phase connects Countersign to Power BI
and the catalog, one read-only step at a time. Writes come last and only after sign-off. Each step gets its
own detailed plan and the owner's approval before it is built.

| # | Step | What it adds | Main requirements |
|---|---|---|---|
| C1 | **Service scan** (`docs/plans/service_scan.md`) | Read a tenant's metadata through the admin scanner APIs and save the scan with a record of which parts it has. Built against a made-up fixture tenant; the real API client is built and tested with the network blocked | R-073, R-072, R-037, R-051 (collects lineage), N-013 (full scan) |
| C2 | **First live scan, then changed workspaces only** | Run C1 against the trial tenant once; then hourly scans of changed workspaces (`modifiedSince`) merged into the latest full scan | R-073, N-013 |
| C3 | **Service rules, first set: RLS** | The Service rule runner on the scan, each rule declaring the scan parts it needs; RLS roles, members and filters, and the RLS bypass check. Findings on the Status screen | R-072, R-075 to R-078 |
| C4 | **Service rules, second set** | Connections, production-only connections for certified models, workspace and report rules; tenant settings baseline | R-079 to R-083, R-070 |
| C5 | **Model metadata from PBIP/TMDL** | The Power BI checker on a FEC PBIP model: tables, columns, measures, descriptions through the rubric; lineage from each table's own query | R-047, R-051, R-074 |
| C6 | **Drafting for Power BI items** | AI drafts descriptions and best guesses for measures and columns through the gateway, people's identities withheld. Needs a deliberate policy change (new content kinds), so the fingerprint pin moves then | R-037, principle 4 |
| C7 | **Write-back to the model** | Signed metadata written to PBIP/TMDL with a dry-run diff and a backup first | R-048 |
| C8 | **The catalog** | Stand-in catalog (OpenMetadata) read, then write after sign-off; Collibra behind the same adapter; status map | R-049, R-050, R-052 |

Source connectors (Snowflake, Fabric) and lineage across systems follow C8 (R-051 second phase, R-064).
