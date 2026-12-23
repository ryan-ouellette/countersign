# Setup: your local OpenMetadata 2.1.2, read only (Connectors C8b)

This sets up OpenMetadata on your own machine so Countersign can read it (`scan_catalog.py --read --live`). Steps 1 to 11
only read: nothing is written to the catalog, and nothing read goes to AI or the sign-off ledger. Step 12 is for later. Every step here is
yours; Claude installs, downloads and starts nothing. Plan: `docs/plans/catalog_openmetadata.md`.

Countersign reaches only `http://127.0.0.1:8585` or `http://localhost:8585`, with GET calls only, never in CI or with
offline mode on (`scripts/openmetadata_api.py`, `ALLOWED_CALLS`).

**Never write in this repo** the default admin account's address, any password, or a token. The only token Countersign
uses is the bot's, in this repo's git-ignored `.env`.

This was followed end to end once, on 2026-12-21, and rewritten from what went wrong. That run took about three hours;
with this version, allow about two. Times and sizes are estimates.

| Step | What | Time |
|---|---|---|
| 1 | Docker Desktop for Windows | 20 min |
| 2 | The 2.1.2 compose file | 5 min |
| 3 | Ports to 127.0.0.1 only | 5 min |
| 4 | Passwords, first start | 30 min, about 10 GB of disk |
| 5 | The read-only policy and role | 5 min |
| 6 | The bot | 5 min |
| 7 | The bot's token in Countersign's `.env` | 2 min |
| 8 | The catalog's content | 40 min |
| 9 | Point Countersign at it, locally | 2 min |
| 10 | The three commands | 5 min |
| 11 | Put things back, and stop it | 2 min |
| 12 | The writer bot: **only for a real write (C8d)** | 10 min |

**Two `.env` files. Don't mix them up:**

| File | Holds | Read by |
|---|---|---|
| `C:\OpenMetadata\2.1.2\.env`, beside the compose file | the two Airflow passwords (step 4) | Docker |
| `C:\Development\Countersign\.env`, in this repo (git-ignored) | `OPENMETADATA_JWT`, the bot's token (step 7) | Countersign |

## 1. Docker Desktop

Download Docker Desktop for Windows from https://www.docker.com/products/docker-desktop/ and install it with the WSL 2
backend. Read and accept its terms yourself. Start it, then open a **new** PowerShell window and check it answers:

```powershell
docker version
```

| If you see | Do this |
|---|---|
| "Virtual Machine Platform is not enabled" | in PowerShell **as administrator**, run the command below, then restart Windows |
| `docker` is not recognized | Docker Desktop isn't installed or isn't started; and a PowerShell window opened before the install doesn't know the command, so open a new one |
| no memory or CPU sliders in Settings, Resources | normal: under WSL 2, Windows manages both. See below |

```powershell
wsl --install --no-distribution
```

(`Enable-WindowsOptionalFeature -Online -FeatureName VirtualMachinePlatform -All` turns on the same feature.)

**Memory:** OpenMetadata needs about 6 GB. WSL 2 may use half of the machine's memory by default, so with 16 GB or more
there is nothing to do. With less, create `C:\Users\<you>\.wslconfig` with:

```ini
[wsl2]
memory=6GB
processors=4
```

Then close Docker Desktop, run this, and start Docker Desktop again:

```powershell
wsl --shutdown
```

## 2. The compose file

Make a folder **outside this repo**, `C:\OpenMetadata\2.1.2`, and save this file into it:
https://github.com/open-metadata/OpenMetadata/releases/download/2.1.2-release/docker-compose.yml

Check its hash **before you change anything in it** (any edit changes the hash):

```powershell
Get-FileHash C:\OpenMetadata\2.1.2\docker-compose.yml -Algorithm SHA256
```

It should be `ab42476026e22bb1d40cd0fba3cacb5fa4f99a928e58f8c8e4eaa171ee4079ec` (capitals don't matter). If it isn't,
don't run the file.

Countersign is checked against 2.1.2 (`catalog.openmetadata.version`). Another 2.1 patch reads with a warning; another
minor or major release stops the read.

## 3. Ports to 127.0.0.1 only

As shipped, the compose file opens its ports to your whole network. Put `127.0.0.1:` in front of each published port:
lines **29, 50, 51, 497, 498 and 547** of the untouched 2.1.2 file. Do this before step 4, which adds a line and moves
the ones after it.

| | One line |
|---|---|
| Before | `- "8585:8585"` |
| After | `- "127.0.0.1:8585:8585"` |

The six ports are 3306 (MySQL), 9200 and 9300 (Elasticsearch), 8585 and 8586 (OpenMetadata) and 8080 (Airflow). This
lists any you missed, with its line number; it should print nothing:

```powershell
Select-String -Path C:\OpenMetadata\2.1.2\docker-compose.yml -Pattern '^\s*-\s*"?\d+:\d+'
```

## 4. Passwords, then the first start

**The Airflow password.** Create `C:\OpenMetadata\2.1.2\.env`, **beside the compose file, not in Countersign's
folder**, with one new password of yours on both lines:

```
AIRFLOW_PASSWORD=<your password>
AIRFLOW_ADMIN_PASSWORD=<the same password>
```

| Variable | Used by |
|---|---|
| `AIRFLOW_PASSWORD` | the OpenMetadata server, to sign in to Airflow |
| `AIRFLOW_ADMIN_PASSWORD` | the ingestion container (Airflow), to create that account |

**One missing line.** The 2.1.2 compose file doesn't pass the second one to the ingestion container, so Docker warns
"AIRFLOW_ADMIN_PASSWORD variable is not set". Under the `ingestion` service's `environment:`, add the last line below
right after the `DB_PASSWORD` line (line 530 of the untouched file), with the same indent:

```yaml
      DB_USER: ${AIRFLOW_DB_USER:-airflow_user}
      DB_PASSWORD: ${AIRFLOW_DB_PASSWORD:-airflow_pass}
      AIRFLOW_ADMIN_PASSWORD: ${AIRFLOW_ADMIN_PASSWORD}
```

**MySQL's root password is written in the compose file as `password`.** That is acceptable only because step 3 keeps its
port on 127.0.0.1, so nothing outside this machine can reach it. Don't skip step 3.

**Start it from the compose file's own folder.** Anywhere else, Docker says "no configuration file provided".

```powershell
cd C:\OpenMetadata\2.1.2
```

```powershell
docker compose up --detach
```

The first start downloads about 6 GB and then takes 5 to 10 minutes. Check it:

```powershell
docker compose ps
```

Every container should be healthy and every port on `127.0.0.1`. It looks something like this (shortened):

```
NAME                        STATUS                   PORTS
openmetadata_mysql          Up 6 minutes (healthy)   127.0.0.1:3306->3306/tcp
openmetadata_elasticsearch  Up 6 minutes (healthy)   127.0.0.1:9200->9200/tcp, 127.0.0.1:9300->9300/tcp
openmetadata_server         Up 4 minutes (healthy)   127.0.0.1:8585-8586->8585-8586/tcp
openmetadata_ingestion      Up 4 minutes (healthy)   127.0.0.1:8080->8080/tcp
```

`0.0.0.0` or `[::]` in front of a port means step 3 missed it: fix the line and run `docker compose up --detach` again.
Windows' own view should agree, with `127.0.0.1` on every line:

```powershell
Get-NetTCPConnection -State Listen -LocalPort 8585,8586,8080,9200,9300,3306 | Select-Object LocalAddress, LocalPort
```

Open http://127.0.0.1:8585, sign in with the default admin account from OpenMetadata's quickstart page, and **change its
password at once** (your profile, Change password).

## 5. The read-only policy and role

A **policy** is only a named container. The **rule** inside it is what grants the rights. The role carries the policy,
and the bot gets the role.

**Settings, Access Control, Policies, Add Policy:**

| Field | What to enter | Why |
|---|---|---|
| Name (the policy's) | `Countersign read only` | names the container |
| Description | `Lets Countersign's bot read the catalog` | optional |
| Rule: Name | `View everything` | the rule has its own name |
| Rule: Resources | All | metrics, terms, data models and types are all read |
| Rule: Operations | `ViewAll` only | viewing, and nothing else |
| Rule: Effect | Allow | grants it |
| Rule: Condition | leave empty | applies always |

**Settings, Access Control, Roles, Add Role:**

| Field | What to enter | Why |
|---|---|---|
| Name | `Countersign Reader` | the role the bot gets in step 6 |
| Description | `Read only, for Countersign's bot` | optional |
| Policies | `Countersign read only`, and no other | any other policy could add edit rights |

5c. If a read later warns that the bot "may do more than view" (it names the operations, such as `EditOwners`), the
rights come from your install's default organization policy, which every user and bot inherits. On your local install
only, open Settings, Policies, the organization's policy, and narrow the rule that allows those operations, or check the
bot's team. The warning never stops a read: Countersign sends GET calls only, so it can't use those rights.

## 6. The bot

**Settings, Bots, Add Bot:**

| Field | What to enter | Why |
|---|---|---|
| Email | a made-up address: `countersign-reader`, an at sign, then `contoso.example` | the form requires one; nothing is ever sent to it. (Spelled out because this repo refuses made-up addresses in its docs) |
| Name / Display name | `countersign-reader` | how the bot is listed |
| Description | `Reads the catalog for Countersign` | optional |

The create form has **no authentication section**. Save, then open the bot's own page:

| On the bot's page | What to set | Why |
|---|---|---|
| Roles | `Countersign Reader` only; never an admin role | a read stops if the token belongs to an admin |
| Token | generate one, expiry **30 days** | the token Countersign reads with |

## 7. The bot's token

Copy the bot's token and add one line to **Countersign's** `.env`, `C:\Development\Countersign\.env` (not the one beside
the compose file; see `.env.example`):

```
OPENMETADATA_JWT=<the bot's token>
```

Never paste it anywhere else. Countersign reads only that key, only from `.env`, never prints or saves it, and reads its
expiry date: 7 days before it expires each read warns, and an expired token stops before any call. To renew it,
regenerate it on the bot's page (step 6) and replace the line.

## 8. The catalog's content

The examples are FEC's public names and made-up ones only.

### 8.1 Custom properties

**Settings, Custom Properties, Metrics, Add Property**, seven times:

| Name | Type | Why |
|---|---|---|
| `metricId` | String | the ID people see, such as MET-0001 |
| `exclusions` | String | a required attribute (R-059) |
| `numerator` | String | required for ratios |
| `denominator` | String | required for ratios |
| `dataSource` | String | a required attribute |
| `notes` | String | optional |
| `models` | Enum, multi-select, values `fec` and `fec-archive` | which models a metric covers (R-060) |

**Settings, Custom Properties, Dashboard Data Models, Add Property:** `modelKey`, String: Countersign's key for the model.

**The names are case-sensitive.** `datasource` is not `dataSource`. If you get one wrong, the read says so:

```
dataSource: not defined (a property "datasource" exists: names are case-sensitive)
```

A name can't be changed afterwards as far as we know: delete the property and add it again. While a property is missing,
the checks that need it are "not checked", never passed. Use String rather than Markdown, so values read back plain.

### 8.2 The team

**Settings, Team & User Management, Teams, Add Team:**

| Field | What to enter | Why |
|---|---|---|
| Name | `fec-analysts` | the fixed internal name: small letters, no spaces |
| Display name | `FEC Analysts` | what people see, and what you pick as owner |
| Type | Group, if asked | a team that can own things |
| Description | `Made-up team that owns the FEC demo metrics` | optional |

It needs no members.

### 8.3 The glossary

**Govern, Glossary, Add Glossary.** Not the ontology or RDF predicate page, which looks similar.

| Field | What to enter | Why |
|---|---|---|
| Name | `FEC` | the glossary |
| Description | `Terms for the FEC independent expenditures demo` | required |

Then **Add Term** inside it:

| Field | What to enter | Why |
|---|---|---|
| Name | `Independent expenditure` | the one term |
| Description | `Money spent to support or oppose a federal candidate without coordinating with the candidate's campaign. It is spent about a candidate, never given to one.` | required |
| Status | Approved (approve it if it starts as Draft or In Review) | a finished term |

### 8.4 The five metrics

**Explore, Metrics, Add Metric.** The form asks for some things only. **Custom properties, status and tags aren't on it**:
set those on the metric's page after saving.

| Field on the form | What to enter | Why |
|---|---|---|
| Name | from the table below, exactly | how the PowerShell in 8.5 finds it |
| Display Name | from the table below | a required attribute |
| Description | the dbt metric's description, from `fec_semantic/models/marts/fct_independent_expenditures.yml`; for MET-0003 only `Candidates.` | R-053 |
| Metric Type | from the table below | the calculation type; Ratio makes the denominator required |
| Granularity | leave empty | not used |
| Measurement Unit | from the table below | the unit |
| Parent Metric | leave empty | not used |
| Owners | the team `FEC Analysts` | the business owner is a required attribute |
| Reviewers | leave empty | with none, the workflow in 8.5 approves the metric by itself |
| Domains, Related Metrics | leave empty | not used |
| Language | SQL | the code's language |
| Code | from the second table below | the methodology, a required attribute |

| ID | Name | Display name | Type, unit |
|---|---|---|---|
| MET-0001 | `total_independent_expenditures` | Total independent expenditures | SUM, DOLLARS |
| MET-0002 | `independent_expenditures_opposing` | Independent expenditures opposing | SUM, DOLLARS |
| MET-0003 | `candidates_targeted` | Candidates targeted | COUNT, COUNT |
| MET-0004 | `share_of_spending_opposing` | Share of spending opposing | RATIO, PERCENTAGE |
| MET-0005 | `super_pac_independent_expenditures` | Super PAC independent expenditures | SUM, DOLLARS |

| ID | Code (SQL) |
|---|---|
| MET-0001 | `SUM(amount)` |
| MET-0002 | `SUM(CASE WHEN support_oppose = 'oppose' THEN amount ELSE 0 END)` |
| MET-0003 | `COUNT(DISTINCT candidate_id)` |
| MET-0004 | `independent_expenditures_opposing / total_independent_expenditures` |
| MET-0005 | `SUM(amount) WHERE committee_category = 'super_pac'` |

**After saving, on each metric's page**, fill in the custom properties. `dataSource` is
`FEC bulk independent expenditures, 2024 cycle` for all five.

| `metricId` | Owner | `exclusions` | `models` | Status (8.5) | On purpose |
|---|---|---|---|---|---|
| MET-0001 | FEC Analysts | `None.` | `fec` | Approved | nothing wrong |
| MET-0002 | FEC Analysts | `None.` | `fec` | Approved | nothing wrong |
| MET-0003 | FEC Analysts | `None.` | `fec` | In Review | description too short |
| MET-0004 | FEC Analysts | `None.` | `fec` | In Review | `numerator` is `independent_expenditures_opposing`; `denominator` left empty |
| MET-0005 | FEC Analysts | `None.` | `fec-archive` | Rejected | a status not in the map. That also hides anything missing on it (R-059 is not checked), so check its `exclusions` yourself |

**The glossary term:** on MET-0001's page, add **Independent expenditure** in the **Glossary Terms** box, not the Tags box:
FEC is a glossary, not a tag group. Don't use the page's **Add Asset** button.

### 8.5 The statuses

OpenMetadata 2.1.2 has a built-in workflow, **MetricApprovalWorkflow**, that owns every metric's status. With no reviewers
it marks each new metric **Approved** by itself, and while it runs any other change is refused with 403 ("managed by the
workflow 'MetricApprovalWorkflow' and changes only through it"). So:

1. Add all five metrics first. They all become Approved.
2. In OpenMetadata's governance workflows (under Govern), **suspend MetricApprovalWorkflow**.
3. Set the three other statuses with `Set-MetricStatuses` (8.7).
4. **Leave it suspended.** Resuming it approves the metrics again.

A metric added while it is suspended is Approved at once too. When Countersign made that metric (step 12), its checks call this a problem until you
set the metric to In Review and **read the catalog once while it's In Review** (`docs/catalog_writes.md`).

This is for the local demo only. In a real catalog, leave the workflow alone: it is how people approve metrics.

### 8.6 The data model service

**Settings, Services, Dashboards, Add New Service:**

| Field | What to enter | Why |
|---|---|---|
| Service type | **Custom Dashboard** | needs no connection details |
| Service name | `fec-local` | the two model records name it |
| Description | `Made-up service holding the FEC model records` | optional |

OpenMetadata then starts an automatic metadata run ("AutoPilot"), which fails. That is harmless: there is nothing to
ingest. The service's page has no "Add data model"; `Add-DataModels` (8.7) adds the two records.

### 8.7 The two PowerShell functions

These two jobs aren't in the UI, so you do them with your **admin** account's token. This is you writing to your own
catalog by hand; Countersign writes nothing.

**First, turn off clipboard history.** Windows can keep a copy of everything you copy, and sync it to other devices, and
clearing the clipboard may not clear that copy. In Windows Settings, System, Clipboard, turn off **Clipboard history** and
**Sync across devices**. (Win+V shows whether history is on.)

Then, for each function, **in this order**:

1. **Paste** the whole function into a PowerShell window and press Enter. This only defines it; nothing runs.
2. In OpenMetadata, in your profile's Access Token, make a token with an expiry of **1 day** and click its **copy** icon.
3. **Type** the function's name and press Enter. Don't copy the name from this page: copying anything replaces the token
   on the clipboard.

It prints the token's length only, never the token, and empties the clipboard at the end, so click the copy icon again
before the second function. A length under 100 means the clipboard held something else.

```powershell
function Set-MetricStatuses {
    $token = "$(Get-Clipboard -Raw)".Trim()
    try {
        Write-Host "Token length: $($token.Length)"
        if ($token.Length -lt 100) { Write-Host "That isn't a token. Click the copy icon, then type the name again."; return }
        $statuses = [ordered]@{
            candidates_targeted                = 'In Review'
            share_of_spending_opposing         = 'In Review'
            super_pac_independent_expenditures = 'Rejected'
        }
        foreach ($name in $statuses.Keys) {
            $body = '[{"op":"add","path":"/entityStatus","value":"' + $statuses[$name] + '"}]'
            $answer = Invoke-RestMethod -Method Patch -Uri "http://127.0.0.1:8585/api/v1/metrics/name/$name" `
                -Headers @{ Authorization = "Bearer $token" } -ContentType 'application/json-patch+json' `
                -Body $body -ErrorAction Stop
            Write-Host "$($answer.name): $($answer.entityStatus)"
        }
    }
    finally { Set-Clipboard -Value $null }
}
```

A 403 naming MetricApprovalWorkflow means the workflow is still running (8.5).

```powershell
function Add-DataModels {
    $token = "$(Get-Clipboard -Raw)".Trim()
    try {
        Write-Host "Token length: $($token.Length)"
        if ($token.Length -lt 100) { Write-Host "That isn't a token. Click the copy icon, then type the name again."; return }
        $fec = @'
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
'@
        $archive = @'
{"name": "fec-archive", "displayName": "FEC Archive", "service": "fec-local", "dataModelType": "PowerBIDataModel",
 "extension": {"modelKey": "fec-archive"},
 "columns": [
  {"name": "Archive", "dataType": "TABLE", "children": [
   {"name": "ie_id", "dataType": "STRING"}, {"name": "election_cycle", "dataType": "STRING"}]}]}
'@
        foreach ($body in $fec, $archive) {
            $answer = Invoke-RestMethod -Method Put -Uri 'http://127.0.0.1:8585/api/v1/dashboard/datamodels' `
                -Headers @{ Authorization = "Bearer $token" } -ContentType 'application/json' `
                -Body $body -ErrorAction Stop
            Write-Host $answer.fullyQualifiedName
        }
    }
    finally { Set-Clipboard -Value $null }
}
```

It should print `fec-local.model.fec` and `fec-local.model.fec-archive`. Neither record has a table with a `METRIC_ID`
column, on purpose (R-061).

**When both are done, revoke the admin token** (your profile, Access Token, Revoke), and close the PowerShell window. It
never goes in this repo or in any `.env`.

## 9. Point Countersign at it, locally

In `governance/organization.yml`, change one line, **save the file**, and don't commit it:

| Setting | Change it to | Why |
|---|---|---|
| `adapters.governance_catalog` | `openmetadata` (it says `fixture`) | reads your catalog instead of the made-up one |
| `catalog.openmetadata.base_url` | leave `http://127.0.0.1:8585` | only this and `http://localhost:8585` are allowed |

## 10. The three commands

From `C:\Development\Countersign`, run these **one at a time**, reading each answer before the next.

**The first line names the adapter.** If it says `fixture`, `organization.yml` wasn't changed or wasn't saved (step 9).

A dry run: it lists every call it would make and the token's state, and calls nothing:

```powershell
.\.venv\Scripts\python.exe scripts\scan_catalog.py --read --dry-run
```

The read:

```powershell
.\.venv\Scripts\python.exe scripts\scan_catalog.py --read --live
```

The checks on it:

```powershell
.\.venv\Scripts\python.exe scripts\scan_catalog.py --checks
```

**What a good read looks like** (the owner's, 2026-12-21; counts only):

| Line | What it said |
|---|---|
| Calls | 8, one of each |
| Bot | a bot, not an admin; rights: view only |
| Custom properties | Metric 7 of 7; Dashboard Data Model 1 of 1 |
| Metrics | 5: accepted 2, in progress 2, not in the map 1 ("Rejected"); 5 with an ID; certified 2 |
| Terms | 1, linked to 1 metric |
| Models | 2 records: 1 matches `model_source.folders`, 1 doesn't |
| Coverage | 5 metric-to-model pairs |
| People | 1 person and 1 team, counted only |
| Withheld | 0 values; 20 unknown fields left out (15 from commit 2 on, which knows one more field) |
| Checks | **12 passed, 8 failed, 6 not checked, 2 nothing to check** (from C8c, more nothing to check: see below) |

From commit 2 a line also counts the metrics' tags by where they come from (Classification or Glossary).

The eight failures are the deliberate ones, plus the links that come in C8c:

| Check | What failed |
|---|---|
| R-053 | MET-0003's description is too short |
| R-059 | MET-0004's denominator is empty |
| R-061 | `fec` has no metric table; `fec-archive`'s record lists a metric but no metric table |
| R-060 check 1 | MET-0001 to MET-0004: no measure links to them yet. Sign the links first (`docs/metric_links.md`) |

Section 8.4 gives MET-0003 and MET-0004 their mistakes on purpose. The owner's real run (C8e, 2026-12-22) corrected both through signed
entries and added MET-0006 from a measure, so the numbers above are for a catalog set up afresh.

MET-0005 is not checked, because "Rejected" isn't in the status map, and `contoso-sales` is not checked, because your
catalog has no record for it.

From C8c on, two more lines per model say whether its links are signed (`catalog.link.signed`) and whether the metric endings under
its descriptions are right (`catalog.link.ending`): nothing to check until there is a link. The made-up catalog holds the same FEC metrics, so if you change one here, tell Claude to change it there too.
`scan_catalog.py --metrics` lists your metrics with their stable IDs.

The read is saved in the git-ignored `scans/catalog/`. A second read also says what changed since the first.

After moving to another OpenMetadata release, compare its answers' shapes with the made-up ones (field paths, types and
counts; never a value):

```powershell
.\.venv\Scripts\python.exe scripts\scan_catalog.py --compare-fixture
```

**If a read stops** (nothing is saved):

| It says | Do this |
|---|---|
| "isn't answering" | OpenMetadata isn't running (step 4) |
| "refused the token (401)" | the token is wrong or revoked: copy it again (step 7) |
| "belongs to a person, not a bot", or to an admin | the wrong token is in `.env` (step 6) |
| the token expired | make a new one (step 6) and replace the line (step 7) |
| another release | Countersign reads 2.1.x (step 2) |

## 11. Put things back, and stop it

Look at what you changed in the settings. It should be only the adapter line:

```powershell
git diff governance\organization.yml
```

Then put the file back. **This throws away every uncommitted change in that file**, so if the line above showed anything
you want to keep, change the adapter back to `fixture` by hand instead:

```powershell
git restore governance\organization.yml
```

Stop OpenMetadata, from `C:\OpenMetadata\2.1.2`:

```powershell
docker compose down
```

This keeps your catalog for the later steps (C8c to C8e). `docker compose down -v` deletes its data too; don't run it
until C8e is done.

## 12. The writer bot (C8d): only for a real write

Only `scripts/apply_catalog.py --write` uses this bot (`docs/catalog_writes.md`). A dry run needs no token. Make the bot right
before a real write, and take it away afterwards. The read bot stays as it is, view only: Countersign never writes with it, and
refuses to start if both keys hold the same token.

**Settings, Access Control, Policies, Add Policy:**

| Field | What to enter | Why |
|---|---|---|
| Name (the policy's) | `Countersign metric writer` | names the container |
| Rule 1: Name | `View everything` | the metric is read back before and after each write |
| Rule 1: Resources, Operations, Effect | All, `ViewAll`, Allow | viewing, and nothing else |
| Rule 2: Name | `Write metric text` | the only writes |
| Rule 2: Resources | **Metric only** | never All |
| Rule 2: Operations | `Create`, `EditDescription`, `EditCustomFields` | exactly these three. The form may show them with spaces |
| Rule 2: Effect | Allow | grants it |
| Condition, on both rules | leave empty | a right that depends on a condition doesn't count |

**Settings, Access Control, Roles, Add Role:**

| Field | What to enter | Why |
|---|---|---|
| Name | `Countersign Writer` | the role this bot gets |
| Policies | `Countersign metric writer`, and no other | any other policy could add rights |

**Settings, Bots, Add Bot:**

| Field | What to enter | Why |
|---|---|---|
| Email | a made-up address: `countersign-writer`, an at sign, then `contoso.example` | the form requires one |
| Name / Display name | `countersign-writer` | how its edits show in a metric's history |

| On the bot's page | What to set | Why |
|---|---|---|
| Roles | `Countersign Writer` only; never an admin role | an admin's token stops the write |
| Token | the shortest expiry offered that covers the run, such as 7 days | this token can change the catalog |

Put the token in Countersign's `.env`, on its own line. Turn off clipboard history first (8.7):

```
OPENMETADATA_WRITE_JWT=<the writer bot's token>
```

**Before any write, Countersign checks the bot's rights and stops unless they are exactly these:** viewing everywhere, the three
above on metrics, and nothing more. It names whatever is missing or too much. Extra rights usually come from the default
organization policy (5c).

**Afterwards:** revoke the token on the bot's page and empty the line in `.env`.
