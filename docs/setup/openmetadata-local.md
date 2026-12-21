# Setup: your local OpenMetadata 2.1.2, read only (Connectors C8b)

This sets up OpenMetadata on your own machine so Countersign can read it (`scan_catalog.py --read --live`). Countersign
only reads: it never writes to the catalog, and nothing it reads goes to AI or the sign-off ledger. Every step here is
yours; Claude installs, downloads and starts nothing. Plan: `docs/plans/catalog_openmetadata.md`.

Countersign reaches only `http://127.0.0.1:8585` or `http://localhost:8585`, with GET calls only, never in CI or with
offline mode on (`scripts/openmetadata_api.py`, `ALLOWED_CALLS`).

**Never write in this repo** the default admin account's address, any password, or a token. The only token Countersign
uses is the bot's, in this repo's git-ignored `.env`.

Times and sizes are estimates.

| Step | What | Time | Disk |
|---|---|---|---|
| 1 | Docker Desktop for Windows | 20 min | about 3 GB |
| 2 | The 2.1.2 compose file | 5 min | tiny |
| 3 | Ports to 127.0.0.1 only | 5 min | |
| 4 | Passwords, first start | 30 min | about 10 GB |
| 5 | The read-only role | 5 min | |
| 6 | The bot | 3 min | |
| 7 | The bot's token in `.env` | 2 min | |
| 8 | The catalog's content | 35 min | |
| 9 | Point Countersign at it, locally | 2 min | |
| 10 | The three commands | 5 min | |
| 11 | Stop it | 1 min | |

## 1. Docker Desktop

Install Docker Desktop for Windows with the WSL 2 backend and Ubuntu. Download it from Docker's own site, and read and
accept its terms yourself. In Settings, Resources, give it at least **6 GB of memory and 4 CPUs**.

## 2. The compose file

From OpenMetadata's GitHub release page for **2.1.2**, download its `docker-compose.yml` (the MySQL one) into a folder
**outside this repo**, for example `C:\OpenMetadata\2.1.2`. Read it before you run it, and note its hash:

```powershell
Get-FileHash C:\OpenMetadata\2.1.2\docker-compose.yml -Algorithm SHA256
```

Countersign is checked against 2.1.2 (`catalog.openmetadata.version`). Another 2.1 patch reads with a warning; another
minor or major release stops the read.

## 3. Ports to 127.0.0.1 only

In the compose file, change every published port so it listens on this machine only: 8585 and 8586 (OpenMetadata),
8080 (Airflow), 9200 and 9300 (Elasticsearch) and 3306 (MySQL). No port may stay without `127.0.0.1:`.

Before:

```yaml
    ports:
      - "8585:8585"
      - "8586:8586"
```

After:

```yaml
    ports:
      - "127.0.0.1:8585:8585"
      - "127.0.0.1:8586:8586"
```

After the first start (step 4), check that nothing else listens. Every line must show `127.0.0.1` as the local address,
never `0.0.0.0` or `::`:

```powershell
Get-NetTCPConnection -State Listen -LocalPort 8585,8586,8080,9200,9300,3306 | Select-Object LocalAddress, LocalPort
```

## 4. Passwords before the first start

The compose file reads Airflow's admin password from two variables (one for the ingestion container, one for the
server; they must match). Set both to a new password of yours in a `.env` file **beside the compose file**, never in
this repo. Then start it from that folder:

```powershell
docker compose up --detach
```

```powershell
docker compose ps
```

The first start downloads about 6 GB of images and takes 5 to 10 minutes; wait until the server shows healthy. Open
http://127.0.0.1:8585 and sign in with the default admin account from OpenMetadata's quickstart page, then **change its
password at once** (your profile, Change password).

## 5. The read-only role

1. Settings, Policies, add **Countersign read only** with one rule: all resources, operation `ViewAll`, allow.
2. Settings, Roles, add **Countersign Reader** with only that policy.

5c. If a read later warns that the bot "may do more than view" (it names the operations, such as `EditOwners`), the
rights come from your install's default organization policy, which every user and bot inherits. On your local install
only, open Settings, Policies, the organization's policy, and narrow the rule that allows those operations, or check the
bot's team. The warning never stops a read: Countersign sends GET calls only, so it can't use those rights.

## 6. The bot

Settings, Bots, add **countersign-reader**, with the role **Countersign Reader** only (never an admin role), and a token
expiry of **30 days**. A read stops if the token belongs to a person or to an admin.

## 7. The bot's token

Copy the bot's token and add one line to this repo's `.env` (git-ignored; see `.env.example`):

```
OPENMETADATA_JWT=<the bot's token>
```

Never paste it anywhere else. Countersign reads only that key, only from `.env`, never prints or saves it, and reads its
expiry date: 7 days before it expires each read warns, and an expired token stops before any call. To renew it,
regenerate it on the bot's page and replace the line.

## 8. The catalog's content

The examples are FEC's public names and one made-up team only.

**Custom properties** (Settings, Custom properties). The names must match the demo's `catalog` settings exactly.

On **Metric**:

| Property | Type |
|---|---|
| `metricId` | string |
| `exclusions` | string |
| `numerator` | string |
| `denominator` | string |
| `dataSource` | string |
| `notes` | string |
| `models` | enum, multi-select, values `fec` and `fec-archive` (if there is no multi-select enum, a string holding one key) |

On **Dashboard Data Model**: `modelKey`, string.

Use `string` rather than `markdown`, so the values read back plain. If a required property is missing, the checks say
"not set up" for it rather than treating every metric as empty.

**A team and a glossary.** Settings, Teams, add **FEC Analysts** (no members needed). Add a glossary **FEC** with one
term, **Independent expenditure**, set to Approved.

**The five metrics** (Explore, Metrics, Add). For each: the description (copy the dbt metric's description from
`fec_semantic/`, except MET-0003's), the metric expression (language SQL, the dbt metric's measure expression), owner
**FEC Analysts**, `exclusions` ("None." is fine) and `dataSource` ("FEC bulk independent expenditures, 2024 cycle").
Tag MET-0001 with the glossary term.

| Name | Display name | metricId | Type, unit | Status | models | On purpose |
|---|---|---|---|---|---|---|
| `total_independent_expenditures` | Total independent expenditures | MET-0001 | SUM, DOLLARS | Approved | fec | nothing wrong |
| `independent_expenditures_opposing` | Independent expenditures opposing | MET-0002 | SUM, DOLLARS | Approved | fec | nothing wrong |
| `candidates_targeted` | Candidates targeted | MET-0003 | COUNT, COUNT | In Review | fec | description "Candidates." (too short) |
| `share_of_spending_opposing` | Share of spending opposing | MET-0004 | RATIO, PERCENTAGE | In Review | fec | `numerator` filled, `denominator` empty |
| `super_pac_independent_expenditures` | Super PAC independent expenditures | MET-0005 | SUM, DOLLARS | Rejected | fec-archive | a status not in the map |

The status is set on the metric's page (Draft, In Review and Approved are shared across entities from 2.1.0). If a
governance workflow owns the stage: add yourself as reviewer and approve the task for Approved, leave a reviewer and no
approval for In Review, and reject one for Rejected. If metrics have no stage at all in your install, add one more
Metric property, `governanceStatus` (enum: Draft, In Review, Approved, Deprecated, Rejected), and set
`catalog.status: {from: property, property: extension.governanceStatus}` in your local `organization.yml`.

**The two data model records.** Settings, Services, Dashboards: add a service named **fec-local** (a Custom Dashboard
service needs no connection details; to confirm in 2.1.2). If its page lets you add a data model, add the two below by
hand and skip the PowerShell. Otherwise save these two files **outside the repo**, beside the compose file:

`C:\OpenMetadata\2.1.2\fec-model.json`:

```json
{"name": "fec", "displayName": "FEC", "service": "fec-local", "dataModelType": "PowerBIDataModel",
 "extension": {"modelKey": "fec"},
 "columns": [
  {"name": "Candidates", "dataType": "TABLE", "children": [
   {"name": "candidate_id", "dataType": "STRING"}, {"name": "candidate_name", "dataType": "STRING"},
   {"name": "party", "dataType": "STRING"}]},
  {"name": "Committees", "dataType": "TABLE", "children": [
   {"name": "committee_id", "dataType": "STRING"}, {"name": "committee_name", "dataType": "STRING"},
   {"name": "committee_type", "dataType": "STRING"}]},
  {"name": "Independent Expenditures", "dataType": "TABLE", "children": [
   {"name": "ie_id", "dataType": "STRING"}, {"name": "spender_id", "dataType": "STRING"},
   {"name": "candidate_id", "dataType": "STRING"}]}]}
```

`C:\OpenMetadata\2.1.2\fec-archive-model.json`:

```json
{"name": "fec-archive", "displayName": "FEC Archive", "service": "fec-local", "dataModelType": "PowerBIDataModel",
 "extension": {"modelKey": "fec-archive"},
 "columns": [
  {"name": "Archive", "dataType": "TABLE", "children": [
   {"name": "ie_id", "dataType": "STRING"}, {"name": "election_cycle", "dataType": "STRING"}]}]}
```

Then, in your profile, create a personal access token for your admin account with an expiry of **1 day**. Open a new
PowerShell window in `C:\OpenMetadata\2.1.2` and read the token without echoing it. `Read-Host -AsSecureString` keeps
it out of the screen and out of PowerShell's history file (history keeps the commands you type, not what you type at a
prompt):

```powershell
$token = [System.Net.NetworkCredential]::new("", (Read-Host -AsSecureString "Admin token, 1 day")).Password
```

Then run these two lines, one per record:

```powershell
Invoke-RestMethod -Method Put -Uri http://127.0.0.1:8585/api/v1/dashboard/datamodels -Headers @{Authorization = "Bearer $token"} -ContentType application/json -InFile .\fec-model.json
```

```powershell
Invoke-RestMethod -Method Put -Uri http://127.0.0.1:8585/api/v1/dashboard/datamodels -Headers @{Authorization = "Bearer $token"} -ContentType application/json -InFile .\fec-archive-model.json
```

Close that PowerShell window, then **revoke the admin token right away** (your profile, Access token, revoke). It is
never saved in this repo or in `.env`. This is you writing to your own catalog by hand, as the rest of the setup is;
Countersign writes nothing.

If 2.1.2 refuses `"dataType": "TABLE"` (to confirm), tell Claude what it accepts: the reader treats a column with
`children` as a table either way.

## 9. Point Countersign at it, locally

In your local `governance/organization.yml` (don't commit this change, as for the Service scan):

```yaml
adapters:
  governance_catalog: openmetadata
catalog:
  openmetadata:
    base_url: http://127.0.0.1:8585
```

`base_url` may only be `http://127.0.0.1:8585` or `http://localhost:8585`. Put the adapter back to `fixture` when you're
done; the pipeline then never reaches your catalog (with `openmetadata` it says real reads run only by hand).

## 10. The three commands

A dry run first: it lists every call it would make and the token's state (set, a JWT, its expiry), and calls nothing:

```powershell
.\.venv\Scripts\python.exe scripts\scan_catalog.py --read --dry-run
```

The read:

```powershell
.\.venv\Scripts\python.exe scripts\scan_catalog.py --read --live
```

It prints counts only, the bot line (a bot, not an admin; its rights; the token's expiry), the custom properties found,
the calls made, and what changed since your previous read. The read is saved in the git-ignored `scans/catalog/`.
`--checks` then runs on it as on the made-up catalog.

The comparison of your catalog's answers with the made-up ones (field paths, types and counts; never a value):

```powershell
.\.venv\Scripts\python.exe scripts\scan_catalog.py --compare-fixture | Out-File -Encoding utf8 Requirements\c8b-catalog-compare-fixture.txt
```

Tell Claude it's there; the fixture is then corrected to your catalog's real shapes.

If a read stops: "isn't answering" means OpenMetadata isn't running (step 4); "refused the token (401)" means the
token is wrong or revoked (step 7); "belongs to a person, not a bot (or to an admin)" means the wrong token is in `.env`
(step 6). A stopped read saves nothing.

## 11. Stop it

```powershell
docker compose down
```

This keeps your catalog for the later steps (C8c to C8e). `docker compose down -v` deletes its data too; don't run it
until C8e is done.
