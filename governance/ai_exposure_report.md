# AI exposure report

Generated 2026-12-23T13:55:40 from `governance/ai_gateway_log.jsonl`.
Period covered: 2026-11-25T23:33:40 to 2026-12-22T23:00:54 (25 log entries).
Latest leak tests (`scripts/check_ai_safety.py`): 198 of 198 passed at 2026-12-23T13:55:39.

## Who received content

Model providers receive requests from Countersign; `mcp_agent` is any agent calling Countersign's MCP server. The ceiling is the current policy's limit for that audience.

| Audience | Calls | Delivered | Blocked before sending | Answer discarded | Refused (provider not allowed) | Highest level delivered | Ceiling | Within ceiling |
|---|---|---|---|---|---|---|---|---|
| claude | 1 | 0 | 0 | 0 | 0 | none | internal | yes |
| gemini | 20 | 11 | 0 | 0 | 0 | public | public | yes |
| mcp_agent | 3 | 3 | 0 | 0 | 0 | public | internal | yes |

## Requests with no answer

The provider's rate limit was reached (`rate_limited`) or the call failed (`call_failed`: no key, a refused key, no connection). The content may have reached the provider; it isn't counted as delivered.

| Audience | Decision | Times |
|---|---|---|
| claude | call_failed | 1 |
| gemini | call_failed | 9 |

## What was delivered

| Kind of content | Pieces |
|---|---|
| evidence | 235 |
| model_metadata | 76 |
| definition | 33 |
| instruction | 25 |
| description | 18 |
| expression | 4 |
| status | 3 |
| request | 1 |
| test_name | 1 |

| Sensitivity | Pieces |
|---|---|
| public | 396 |
| internal | 0 |
| confidential | 0 |
| restricted | 0 |

| Source | Pieces |
|---|---|
| dbt | 151 |
| pbi | 127 |
| ref | 86 |
| countersign | 28 |
| request | 1 |
| draft | 1 |
| metric | 1 |
| catalog | 1 |

Sample data values delivered: **0**.

## What was withheld

| Kind | Sensitivity | Reason | Times |
|---|---|---|---|
| sample_values | public | kind 'sample_values' is not on the allow-list | 18 |

## Blocks

No sensitive-looking content was detected in any request, answer or draft.

## Content agents sent in

1 submissions scanned: 1 accepted, 0 rejected.

## Power BI Service scan

Adapter (`organization.yml`, `adapters.service_scanner`): fixture.
Real tenant client (`scripts/powerbi_admin_api.py`): built; not in use. It never runs in CI or the pipeline.
Latest saved scan: content fingerprint 89f04229460e (complete, full scan, a stand-in (the made-up fixture tenant)): 4 workspaces, 6 people and 2 values with a person inside text classified restricted, never sent to AI. Run IDs: `python scripts/scan_service.py --list`.
Pieces from a Service scan delivered to AI: **0** (counted from the audit log). Nothing in Countersign sends scan content to AI yet.
Service rule findings delivered to AI: **0** (counted from the audit log). Nothing in Countersign sends findings to AI.

## Writes to Power BI models

Writes: **3** (44 descriptions, 5 metric endings, 6 metric links). Undos: **0** (0 descriptions). Refusals: 0. Counted from `governance/model_writes.jsonl`. Only descriptions and metric links a person signed, and the metric endings built from those links, are written, by a person, and no AI takes part.

## Writes to the catalog

Writes: **2** (4 fields). Undos: **0** (0 fields). Not known: 0. Refusals: 0. Counted from `governance/catalog_writes.jsonl`. Only text a person signed is written, by a person, and no AI takes part.

## Policy versions in effect

| Policy fingerprint | Log entries |
|---|---|
| 6b3e75fe035a4aeb | 21 |
| 86981843dfb0b0b4 | 3 |

To verify a request: its `prompt_sha256` in the log is the SHA-256 of the system instructions followed by the prompt text stored with it.
