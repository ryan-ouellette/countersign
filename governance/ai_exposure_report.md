# AI exposure report

Generated 2026-12-12T00:05:35 from `governance/ai_gateway_log.jsonl`.
Period covered: 2026-11-25T23:33:40 to 2026-11-25T23:34:22 (4 log entries).
Latest leak tests (`scripts/check_ai_safety.py`): 105 of 105 passed at 2026-12-11T23:59:21.

## Who received content

Model providers receive requests from Countersign; `mcp_agent` is any agent calling Countersign's MCP server. The ceiling is the current policy's limit for that audience.

| Audience | Calls | Delivered | Blocked before sending | Answer discarded | Refused (provider not allowed) | Highest level delivered | Ceiling | Within ceiling |
|---|---|---|---|---|---|---|---|---|
| mcp_agent | 3 | 3 | 0 | 0 | 0 | public | internal | yes |

## What was delivered

| Kind of content | Pieces |
|---|---|
| evidence | 61 |
| definition | 33 |
| description | 18 |
| status | 3 |
| instruction | 3 |
| request | 1 |
| test_name | 1 |

| Sensitivity | Pieces |
|---|---|
| public | 120 |
| internal | 0 |
| confidential | 0 |
| restricted | 0 |

| Source | Pieces |
|---|---|
| dbt | 109 |
| countersign | 6 |
| ref | 3 |
| request | 1 |
| draft | 1 |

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
Latest saved scan: content fingerprint 39e8a220b1d9 (complete, full scan, a stand-in (the made-up fixture tenant)): 4 workspaces, 6 people and 2 values with a person inside text classified restricted, never sent to AI. Run IDs: `python scripts/scan_service.py --list`.
Pieces from a Service scan delivered to AI: **0** (counted from the audit log). Nothing in Countersign sends scan content to AI yet.
Service rule findings delivered to AI: **0** (counted from the audit log). Nothing in Countersign sends findings to AI.

## Policy versions in effect

| Policy fingerprint | Log entries |
|---|---|
| 86981843dfb0b0b4 | 3 |

To verify a request: its `prompt_sha256` in the log is the SHA-256 of the system instructions followed by the prompt text stored with it.
