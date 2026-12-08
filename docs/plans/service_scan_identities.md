# Plan: people's identities inside paths and expressions (Connectors step C1c)

Status: **approved 2026-12-07** with the recommendations on all six questions (answers at the end). Built in two parts: part 1 (test layout, editor setting), then part 2 (identities). **Both built** (2026-12-07); what changed while building is in "Built" at the end. Phase outline: `docs/plans/connectors.md`.

Requirements: R-037 (people's identities in Service metadata are classified and never sent to AI by default),
R-072 (a rule that can't check shows "not checked"). Principle 4 (AI sees metadata only, never people). Built on
C1a and C1b (`docs/plans/service_scan.md`, `docs/plans/service_scan_client.md`) and the first live scan
(`docs/plans/first_live_scan.md`).

## In one paragraph

Today the scan decides that a value is a person only from where it sits: its key (`users`, `members`,
`displayName`, `emailAddress`, `configuredBy` and so on, plus `filterExpression`). The first live scan showed a
person can also sit inside ordinary text: a CSV uploaded in the browser lives in the uploader's OneDrive, so their
username turns up in the data source's URL and in the table's M expression. C1c also classifies a value by what it
contains. Every text value in a scan that isn't already restricted is checked against a set of identity patterns
(OneDrive personal paths, email addresses, local user folders and a few more). If any pattern matches, the whole
value is restricted, so it can never reach AI. The built-in patterns live in code and can't be switched off; an
organization can add its own in `organization.yml`. Classification happens when a scan is read, so the saved scan
from 2026-12-08 is covered without scanning again. Alongside it, two small fixes: tests stop depending on the exact
layout of `organization.yml`, and the repo's VS Code settings stop reformatting YAML on save.

## 0. What I found before starting

- `git status`: only `docs/plans/service_scan.md` is modified (your note at the end, 6 lines). Your
  `governance/organization.yml` is **unmodified**: `adapters.service_scanner: fixture`, same layout as the commit.
  Nothing else is changed or untracked apart from git-ignored folders.
- Last commit 9d2e703. I did not open `scans/service/` or `.env`, and I won't.
- The policy fingerprint covers `ai_policy.yml` plus **only** the `sensitivity` block of `organization.yml`
  (`ai_policy.load_policy` reads nothing else). The new patterns go in the `service_scan` block, so **the
  fingerprint does not move** (section 3).
- Your local copy of `Requirements/01` still shows R-037 as "not started"; you said you keep the live doc yourself,
  so I won't touch it.

## 1. Expected numbers

I recommend building this in two parts, each its own commit after a full pipeline run (section 15).

| | Now (9d2e703) | After part 1 (test layout, editor setting) | After part 2 (identities) |
|---|---|---|---|
| Unit tests | 435 | about 465 (+26 settings tests run again on a reformatted file, +4 helper tests) | about 483 (+18) |
| AI safety checks | 74/74 | 74/74 | 76/76 (one extended, two new) |
| Rubric | 8/8 | 8/8 | 8/8 |
| Policy fingerprint | 86981843dfb0b0b4 | unchanged | unchanged |

Test counts are estimates; I'll report the exact numbers from the runs. The fixture scan's counts change in part 2
(one new semantic model, one new data source, one new person):

| Fixture scan count | Now | After |
|---|---|---|
| Workspaces | 3 | 3 |
| Semantic models | 4 | 5 |
| Tables / columns / measures | 7 / 24 / 7 | 8 / 27 / 8 |
| Roles, reports, dashboards, dataflows | 4, 5, 1, 1 | unchanged |
| Data sources | 3 | 4 |
| People found | 5 | 6 (the uploader, as `configuredBy`) |
| Values with a person inside text (new) | n/a | 2 |
| Scan content fingerprint (exposure report) | 3f4f3f7102a8 | a new value, read from the run (the fixture's data changes) |

## 2. How identities inside text are found

A value is checked by **what it contains** as well as where it sits. Each pattern is a regular expression searched
anywhere in the value (not a whole-value match), so a name inside a long URL or M expression is found.

Built-in patterns (always on):

| Name | What it finds | Made-up example that matches |
|---|---|---|
| `onedrive_personal` | a OneDrive for Business personal site path, `/personal/<user>` | `https://contoso-my.sharepoint.com/personal/jordan_contoso_example/Documents/fec_ie_2024.csv` |
| `email` | an email address, also inside a longer string (the same shape the repo address check uses) | `Uploaded by jordan` + `@contoso.example from the CSV export` (written apart here: the repo allows example addresses only under `fixtures/` and `tests/`) |
| `windows_user_folder` | a Windows profile folder, either slash, any drive | `File.Contents("C:\Users\jordan\Documents\budget.xlsx")` |
| `mac_user_folder` | a macOS home folder | `/Users/jordan/Documents/budget.xlsx` |
| `linux_home_folder` | a Linux home folder | `/home/jordan/exports/budget.csv` |
| `onedrive_consumer` | a personal (consumer) OneDrive file, whose path starts with the account's ID | `https://d.docs.live.net/1a2b3c4d5e6f7a8b/Documents/budget.xlsx` |

The expressions, roughly (final versions come with tests):

```text
onedrive_personal     (?i)/personal/[^/\s"'?#]+
email                 [\w.+-]+@[\w-]+(?:\.[\w-]+)+
windows_user_folder   (?i)\b[a-z]:[\\/]+users[\\/]+[^\\/\s"']+
mac_user_folder       (?<![\w.:-])/Users/[^/\s"']+
linux_home_folder     (?<![\w.:-])/home/[^/\s"']+
onedrive_consumer     (?i)d\.docs\.live\.net/[0-9a-f]{8,16}
```

The `(?<![\w.:-])` part means `/Users/` and `/home/` count only where a path starts (after a quote, a space or
`file://`), not as a folder in a web address: `https://api.contoso.example/home/index` does **not** match.

**OneDrive URL shape (checked).** Microsoft documents the OneDrive for Business address as
`https://<tenant name>-my.sharepoint.com/personal/<user principal name>`, with "any special characters such as a
period, comma, space, and the at sign" turned into underscores, so the user `rsimone` at `contoso.com` becomes
`.../personal/rsimone_contoso_com`; numbers may be added when two users clash. Sources:
[View the list of OneDrive URLs for users in your organization](https://learn.microsoft.com/en-us/sharepoint/list-onedrive-urls)
and [How UPN changes affect OneDrive](https://learn.microsoft.com/en-us/sharepoint/upn-changes). Neither page names
other host forms (government clouds, custom domains), so the pattern looks for the `/personal/<user>` path on
any host rather than for `-my.sharepoint.com`.

**Other places a username hides in Power BI metadata, and whether to cover them now:**

| Where | Example | Now? |
|---|---|---|
| File data sources made in Desktop (`connectionDetails.path`, `File.Contents`) | `C:\Users\jordan\Desktop\x.xlsx` | Yes: the folder patterns |
| A personal OneDrive (consumer) file | `d.docs.live.net/<id>/...` | Yes: `onedrive_consumer` |
| Exchange, SharePoint list or Active Directory sources naming a mailbox | a mailbox address | Yes: `email` |
| A home folder on a file share | `\\files.contoso.example\home\jordan\` | Organization-added: every company names its shares differently (example in section 3) |
| Personal workspace names ("My workspace") | `PersonalWorkspace Analyst One` | Recommended now, by position: a workspace whose `type` is `PersonalGroup` has its `name` restricted. Left out by default anyway (`exclude_personal_workspaces`). Question 2 |
| Gateways | The scanner returns only `gatewayId`; gateway names and admins come from other APIs Countersign doesn't call | No: nothing to classify |
| Free text that names someone ("Jordan's draft report") | report and table names | No: no pattern can tell. Later (C6), a value that contains the name or address of someone the scan itself lists as a person could be restricted too. Question 5 |
| Credentials in connection strings (`User ID=jordan`) | The scanner doesn't return credentials; an M expression rarely carries one | No for now; an organization can add a pattern |

## 3. Configurable, not baked in

The built-in patterns live in code (`service_scan.py`, `BUILT_IN_IDENTITY_PATTERNS`), the same way the safe floors
do (gemini always public-only). `organization.yml` gets one new key in the `service_scan` block, a map of **extra**
patterns, name to regular expression. An organization can add patterns; it can't remove or replace a built-in
one, because the built-ins aren't in the file and their names are reserved.

Demo file (`governance/organization.yml`), added at the end of the `service_scan` block:

```yaml
  identity_patterns:                       # text that means a person is inside a value (R-037). Any scan value
                                           # that matches is restricted and never sent to AI. Built in, always on:
                                           # onedrive_personal, email, windows_user_folder, mac_user_folder,
                                           # linux_home_folder, onedrive_consumer. Add your own as name: pattern
    home_share: '(?i)\\\\files\.contoso\.example\\home\\[^\\\s"'']+'   # made-up file-share home folders
```

Starter template (`governance/templates/organization.yml`):

```yaml
  identity_patterns: {}                    # your own patterns for text that means a person is inside a value
                                           # (R-037), added to the built-in ones, which are always on and can't be
                                           # removed: onedrive_personal, email, windows_user_folder,
                                           # mac_user_folder, linux_home_folder, onedrive_consumer. Each is
                                           # name: regular expression, for example a file share's home folders:
                                           #   home_share: '(?i)\\\\files\.example\.com\\home\\[^\\]+'
```

Checked when settings load, with a plain error that names the setting:

| Problem | Message |
|---|---|
| Doesn't compile | `service_scan.identity_patterns.home_share: not a valid regular expression (missing ), unterminated subpattern at position 3)` |
| Uses a built-in name | `service_scan.identity_patterns.email: is built in and always on; it can't be replaced or switched off. Use another name for your own pattern` |
| Matches empty text | `service_scan.identity_patterns.home_share: matches empty text, so every value would be restricted` |
| Not text | `service_scan.identity_patterns.home_share: must be a regular expression as text, found a number` |
| Not a map | `service_scan.identity_patterns: must be a map of name to regular expression ({} for none)` |
| Bad name | `service_scan.identity_patterns: a name must be letters, digits and _ (one name not shown)` |
| Too long | `service_scan.identity_patterns.home_share: longer than 300 characters` (a guard against patterns that take very long to run on big M expressions) |

`check_settings.py` lists the built-ins as well as the organization's own, so an admin sees all of them.

**Fingerprint:** unchanged. The `service_scan` block isn't part of the AI policy (only `sensitivity` is), and the
gateway's behaviour doesn't change: restricted content is withheld today and still is.

## 4. What gets restricted

As you expected: if a value contains an identity, **the whole value** is restricted (the whole URL, the whole M
expression), so no part of it can reach AI.

Before and after, for the made-up fixture case:

```text
path   workspaces/datasets/tables/source/expression
text   let Source = Csv.Document(Web.Contents("https://contoso-my.sharepoint.com/personal/jordan_contoso_example/..."))
before confidential (the organization's unclassified level)
after  restricted (onedrive_personal)
```

What it costs later: C6 can't draft a description from that table's query, and C4 can't show that connection's URL
in a finding (it can say "connection URL withheld: it contains a person"). A masked copy
(`.../personal/[person]/Documents/fec_ie_2024.csv`) would get that back, but it brings its own risks (a mask that
misses part of a name, a masked copy treated as safe at a lower level) and nothing needs it before C6.
**Recommendation: whole value restricted now; plan masking in C6, when drafting needs it** (question 1).

## 5. Which values are checked

Every text value in a scan that isn't already restricted by its position: names, descriptions, parameters,
expressions, URLs, paths, server names. Not only `url` and `expression`. Keys aren't checked: they are Microsoft's
field names. Numbers and true/false aren't text.

Values that are obviously not people stay at the unclassified level (a test proves each):

| Value | Level |
|---|---|
| `sql01.contoso.example` (server) | confidential (unclassified) |
| `https://api.contoso.example/campaigns` (Web data source) | confidential |
| `let Source = Sql.Database("sql01.contoso.example", "FinanceDW") ...` | confidential |
| `https://fixture.contoso.example/dataflows/customer-cleanup/model.json` | confidential |
| `[Sales Rep Email] = USERPRINCIPALNAME()` | restricted already (RLS filter, by position) |

Where I expect false positives (restricted though no person is there), all on the safe side:

- a shared or team mailbox (the `finance-team` address at `contoso.example`) in a description or an Exchange source;
- anything email-shaped that isn't an address, such as a package name followed by `@` and a version number;
- `C:\Users\Public\...` and `C:\Users\Default\...`;
- a web API that happens to have a `/personal/` path segment.

They matter only later, when C6 can't draft from such a value. If one becomes annoying, a narrow exception can be
added then; I don't recommend exceptions now.

## 6. Counting

A separate count, as you lean: matching `jordan_contoso_example` to the address `jordan` at `contoso.example` is guesswork, so the
people count stays "people the scan names as people", and the new count is "values with a person inside text".

`scan_service.py` (after a scan and with `--show`):

```text
People found: 6, classified restricted (never sent to AI)
Values with a person inside text: 2, classified restricted (datasourceInstances/connectionDetails/url, workspaces/datasets/tables/source/expression)
```

Status screen (Power BI Service scan section):

```text
People found: 6, classified restricted and never sent to AI
Values with a person inside text: 2, classified restricted and never sent to AI
```

The command line lists up to five field paths (the same path counted once); the Status screen shows the count only.

## 7. Already-saved scans

Confirmed: `pieces()` and `classify()` run when a scan is **read**, not when it's saved (today nothing stores a
level per value). C1c keeps it that way and also computes the new count on read, from the saved `result`. So the
2026-12-08 scan is covered the next time it's read, without scanning again.

- **Saved files are never rewritten.** A saved scan's `counts` block keeps its existing keys; the new count is not
  stored, so the scan format stays 1.
- **The saved "sensitivity" note** is a description written at save time. New scans get a longer note ("...and any
  value that matches an identity pattern: onedrive_personal, email, ..., home_share"). The Dec 8 file keeps its old
  note; nothing reads the note to decide anything, and `--show` says "checked with today's patterns".
- **Content fingerprint:** the note isn't part of it, so the Dec 8 scan's fingerprint doesn't change. The fixture
  scan's does, because the fixture's data changes.
- **`governance/ai_exposure_report.md`:** its scan line becomes
  `Latest saved scan: content fingerprint <new> (complete, a stand-in (the made-up fixture tenant)): 3 workspaces, 6 people and 2 values with a person inside text classified restricted, never sent to AI.`
  The pipeline writes it; every number comes from running the scripts (the saved scan and the audit log), never
  typed by hand. "Pieces from a Service scan delivered to AI: 0" stays 0.

## 8. The fixture

New made-up data in `fixtures/powerbi_service/contoso/scan_result.json`, reproducing the real case: a CSV uploaded
in the browser by a made-up user, `jordan` at `contoso.example`, in the Marketing Sandbox workspace.

New semantic model, in workspace `...0103`:

```json
{
  "id": "00000000-0000-4000-8000-000000000206",
  "name": "Campaign Spend Upload",
  "description": "Made up: a CSV uploaded in the browser, stored in the uploader's OneDrive.",
  "configuredBy": "<the made-up user jordan, at contoso.example>",
  "targetStorageMode": "Abf",
  "tables": [
    {
      "name": "fec_ie_2024",
      "isHidden": false,
      "columns": [
        {"name": "Committee", "dataType": "String", "isHidden": false, "summarizeBy": "None"},
        {"name": "Amount", "dataType": "Double", "isHidden": false, "summarizeBy": "Sum"},
        {"name": "Date", "dataType": "DateTime", "isHidden": false, "summarizeBy": "None"}
      ],
      "measures": [{"name": "Total Spend", "expression": "SUM(fec_ie_2024[Amount])", "isHidden": false}],
      "source": [{"expression": "let Source = Csv.Document(Web.Contents(\"https://contoso-my.sharepoint.example/personal/jordan_contoso_example/Documents/fec_ie_2024.csv\"), [Delimiter=\",\", Encoding=65001]), Promoted = Table.PromoteHeaders(Source) in Promoted"}]
    }
  ],
  "datasourceUsages": [{"datasourceInstanceId": "00000000-0000-4000-8000-000000000704"}]
}
```

New data source:

```json
{
  "datasourceType": "Web",
  "connectionDetails": {"url": "https://contoso-my.sharepoint.example/personal/jordan_contoso_example/Documents/fec_ie_2024.csv"},
  "datasourceId": "00000000-0000-4000-8000-000000000704"
}
```

`datasourceType` is my guess (the expression uses `Web.Contents`); if your real scan says something else, the
check command in section 9 prints the type (a Microsoft name, never a person) and I'll match it.

**The real client's path.** In `tests/fake_powerbi.py` the `scanResult` answer is the fixture tenant itself
(`self.fixture.scan_result(...)`); `api/responses.json` holds only sign-in, status and error responses. So adding the
case to `scan_result.json` puts it in the fake Microsoft answers too, without a second copy that could drift. A new
test runs the real client (`powerbi_admin_api.py`) over the fake transport with the network blocked and checks that
both values come back restricted. If you'd still like a separate recorded `scanResult` body, say so (question 4).

Also updated: the fixture's `README.md` list of what the tenant carries ("an uploaded CSV whose OneDrive path names
its uploader, in the data source URL and the table's query").

Existing tests that change because the fixture grows: the hand count in `tests/test_service_scan.py`, the people
count with filters off (6 to 7) and with `--no-users` (4 to 5), and
`test_dax_power_query_and_servers_take_the_unclassified_level`, which keys levels by path and would now see the
restricted OneDrive expression last; it will check the SQL expressions by their text instead.

## 9. Testing against the real scan, without me seeing it

One command you run yourself. It reads a saved scan through `scan_store.load` and prints only counts, Microsoft
field paths, pattern names and data source types, **never a value**:

```powershell
.\.venv\Scripts\python.exe scripts\scan_service.py --identities
```

With no run ID it picks the newest **real-tenant** scan (the pipeline saves a fixture scan on every run, so "newest"
alone would usually be a fixture scan), and says which run it used. `--identities RUN_ID` checks a named run.

What I expect from your 2026-12-08 scan (one CSV uploaded, read by one table):

```text
Run 20261208T012506Z-powerbi_admin_api-bca840 (powerbi_admin_api, real tenant), checked with today's patterns
People found: 1, classified restricted (never sent to AI)
Values with a person inside text: 2, all classified restricted
  datasourceInstances/connectionDetails/url                    1  (onedrive_personal)
  workspaces/datasets/tables/source/expression                 1  (onedrive_personal)
Data source types with a person inside text: Web
Values that match a pattern but are not restricted: 0
No value was printed.
```

More than 2 means more tables (or a dataflow) read the uploaded file: fine, and worth telling me. **0** means the
pattern missed your URL: send me the field paths and data source types it printed (no values) and I'll look at the
shape. A path key that isn't a plain word is printed as `(key not shown)`, so even an odd key can't carry a name.

**A fresh live run, if you want one** (these steps also go in `docs/setup/powerbi-trial-tenant.md`, new section
"Check a scan for people inside text"):

1. In `governance/organization.yml`, change `adapters.service_scanner: fixture` to `powerbi_admin_api`. Save
   without formatting (after part 1, VS Code no longer reformats YAML on save).
2. Make sure offline mode is off in that shell: `Remove-Item Env:COUNTERSIGN_OFFLINE -ErrorAction SilentlyContinue`.
3. `.\.venv\Scripts\python.exe scripts\scan_service.py --live`
4. `.\.venv\Scripts\python.exe scripts\scan_service.py --identities`
5. Change the adapter back to `fixture` and save. Check `git status` shows `organization.yml` unmodified. Never
   commit the switch.

## 10. Safety checks

- **Extended** ("people's identities in a Service scan are restricted and never reach AI"): it fails if any value
  matching **any** identity pattern (built-in or the demo's own) is not restricted, not just email-shaped values. It
  also checks the fixture's OneDrive URL and expression by path, and plants one value per built-in pattern (in a
  description, a parameter and a data source path) to prove each is caught. All restricted values, the new ones
  included, go through the real gateway as the most permissive allowed kind to every audience (claude, gemini,
  ollama, mcp_agent): all withheld.
- **New:** "an organization's own identity pattern is honoured": a throwaway project adds a pattern, a planted
  value matching only that pattern is restricted and withheld, and the same value is unclassified without it.
- **New:** "the built-in identity patterns can't be removed or replaced": an organization entry using each built-in
  name is refused with the plain message; an empty map still leaves all six on; a pattern that matches empty text
  or doesn't compile stops the scan before anything is read.
- The existing "--identities prints no value" property is a unit test (planted values never appear in its output).

Expected afterwards: **76/76**.

## 11. Tests that don't depend on `organization.yml`'s layout

**What breaks today.** These find or replace exact text in `organization.yml`. A valid reformat (different
indentation, a block list instead of `[a, b]`, comments moved) or your switch to `powerbi_admin_api` breaks them:

| File | Where | What it matches |
|---|---|---|
| `tests/support.py` | `ScanProject.set_adapter` | `"  service_scanner: fixture"` |
| `tests/support.py` | `TempProject.edit` (used below) | any exact text |
| `tests/test_settings.py` | about 45 `self.edit(DEMO, ...)` calls in 20 of its 26 tests | `"  ledger_store: jsonl"`, `"ai_providers: [claude, gemini, ollama]"`, `"  service_scanner: fixture"`, `"keep_runs: 30"`, ... |
| `tests/test_settings.py` | test 18 | asserts the demo's adapter is `fixture` (fails when your copy is switched) |
| `tests/test_service_scan.py` | 3 tests via `set_adapter` | `"  service_scanner: fixture"` |
| `tests/test_powerbi_admin_api.py` | 1 test via `set_adapter` | same |
| `tests/test_identity.py` | 7 edits in 6 tests | `"identity: git_signers"`, the `allowed_roles` line, `"backup_days: 90"` |
| `tests/test_roles.py` | `write_allowed` | regex `^  allowed_roles: .*$` (two-space indent) |
| `tests/test_review_app.py` | 1 test | `"ai_providers: [claude, gemini, ollama]"` |
| `tests/test_ledger_store.py` | the adapter tests | the `ledger_store:` line |
| `tests/test_providers.py` | `set_list`, test 5 | the `ai_providers:` line, `"[claude, gemini, ollama]"` |
| `scripts/check_ai_safety.py` | 6 checks (missing or unknown scanner adapter, two real-client checks, ledger store adapter, `_provider_project` and its two users) | `"  service_scanner: fixture"`, the `ledger_store:` and `ai_providers:` lines |

Already safe: `tests/test_effective_policy.py` and the safety checks' sensitivity edits load the YAML, change it
and write it back.

**The fix.** One small helper module, `scripts/countersign_core/settings_edit.py`, for tests and safety checks
only (it refuses to write inside the real project folder):

- `set_value(path, "adapters.service_scanner", "fixture")` finds the key **by meaning** (PyYAML's `compose` gives
  the exact position of each value in the text) and replaces just that value. Indentation, flow or block style and
  **comments are kept**, so it works on any valid layout.
- `remove_key(path, "adapters.ledger_store")` loads, removes and writes back with `yaml.safe_dump`. This drops
  comments; only "missing key" tests use it and none needs comments.
- Tests that need broken YAML on purpose (a duplicate key, a key pasted twice, unparseable text) build it from
  the parsed file instead of searching for a line: for example, write the file back with one key's line repeated
  from a known dump.

`TempProject` and `ScanProject` (and the safety checks' throwaway projects) start every copy with
`adapters.service_scanner` set to `fixture` through the helper, so tests pass whatever your local file says.

Test 18 then checks the **committed** demo file instead (`git show HEAD:governance/organization.yml`, loaded with
the settings loader): the demo in git must say `fixture`. That is what CI and every commit see.

**Does any test need the comments?** No test reads the demo file's comments. The starter template's comments aren't
tested either: the template checks parse it as YAML. Since the helper keeps comments anyway, nothing changes there.

**The proof.** A new test class runs all 26 settings tests again on a reformatted copy of `organization.yml`:
four-space indentation, every list in block style, every comment moved to its own line, flow maps for the
`service_scan` block, and the adapter set to `powerbi_admin_api` (like your switched copy). Plus four helper
tests: it keeps comments, it works on block and flow layouts, a missing key is a clear test error, and it refuses
to write in the real project. Standard library plus PyYAML only.

## 12. Editor setting

`.vscode/settings.json` keeps its three entries and gains two:

```json
{
  "python.defaultInterpreterPath": "${workspaceFolder}\\.venv\\Scripts\\python.exe",
  "python.terminal.activateEnvironment": true,
  "files.exclude": {
    "fec_semantic/target": true,
    "fec_semantic/logs": true
  },
  "[yaml]": {
    "editor.formatOnSave": false
  },
  "yaml.format.enable": false
}
```

- `"[yaml]"` is VS Code's language-specific setting. The `yaml` language covers both `.yml` and `.yaml`, so one rule
  is enough. It stops any formatter, Red Hat's or Prettier's, from running on save for YAML.
- `yaml.format.enable` is the Red Hat YAML extension's own switch for its formatter (default true; listed in
  [its settings](https://github.com/redhat-developer/vscode-yaml/blob/main/README.md)). Turning it off also stops a
  manual Format Document from reflowing these files. The extension's pages don't say how it interacts with
  format-on-save, so I'd set both rather than rely on one. They're workspace settings: they affect this repo only.

## 13. Docs and statuses

**`docs/plans/connectors.md`**, C1c row:
- Before: `Classify usernames found inside connection URLs and M expressions (follow-up below). Next, while the trial tenant is still up; not planned yet`
- After: `Classify people found inside any text in a scan (OneDrive paths, emails, user folders; organizations can add patterns): the whole value is restricted. Built (docs/plans/service_scan_identities.md); checked against the 2026-12-08 scan by the owner`

**`docs/plans/connectors.md`**, follow-up section: its last sentence ("It gets its own plan first.") becomes
"Built in C1c (`docs/plans/service_scan_identities.md`): every text value is also checked against identity
patterns; a match restricts the whole value. Masking (a copy with the name replaced) waits for C6."

**`docs/plans/service_scan.md`**, line 3 only:
- Before: `Status: **approved 2026-12-03, split into C1a and C1b** (answers at the end). **C1a and C1b built**; the first live scan ran complete on 2026-12-08 (`docs/plans/connectors.md`). Phase outline:`
- After: `Status: **approved 2026-12-03, split into C1a and C1b** (answers at the end). **C1a and C1b built**; the first live scan ran complete on 2026-12-08, and C1c (identities inside text, `docs/plans/service_scan_identities.md`) is built (`docs/plans/connectors.md`). Phase outline:`

**How your note stays out:** I edit line 3 in the working file, then stage a version made from the **committed**
file with only line 3 changed (`git show HEAD:` the file, change line 3, `git hash-object -w`, `git update-index
--cacheinfo`). Your note stays in the working file, unstaged. Before the commit I'll show you `git diff --cached`
for that file (one line) and `git diff` (your note, still unstaged). Nothing is discarded or reset.

**`CLAUDE.md`**, current work:
- Before: `Next: C1c, identities inside paths and expressions (R-037), while the trial tenant is still up (not planned yet), then C2. No rules run on the scan yet (C3).`
- After: `C1c is built (docs/plans/service_scan_identities.md): every text value in a scan is also checked against identity patterns (built in, plus service_scan.identity_patterns), and a match restricts the whole value; scan_service.py --identities checks a saved scan without printing a value. Next: C2. No rules run on the scan yet (C3).`
- Plus one Ground rules line under "The Power BI Service scan only reads": `A value with a person inside it (an identity pattern matches) is restricted as a whole; the built-in patterns can't be switched off.`
- And `service_scan.py`'s row in Key files gains "identity patterns".

**Starter template comments:** as in section 3. **Status screen:** the new line in section 6.
**`governance/ai_exposure_report.md`:** regenerated by the pipeline (section 7), not edited by hand.

**R-037 status:** I agree it stays **partly built**: the owner-role and role-name toggles (`publish_owner_roles`,
`role_names_to_ai`) aren't built. Suggested note for your live doc: "People named in the scan (users, role members,
owners) and people found inside any text (OneDrive paths, emails, user folders, organization patterns) are
classified restricted and never sent to AI; the publish and role-name toggles aren't built."

## 14. Commands I'll run, and what I expect

With your `organization.yml` on `fixture`, offline mode on (no model call), from the project root:

```powershell
$env:PYTHONUTF8 = "1"; $env:COUNTERSIGN_OFFLINE = "1"
.\.venv\Scripts\python.exe -m unittest discover -s tests
.\.venv\Scripts\python.exe scripts\check_settings.py
.\.venv\Scripts\python.exe scripts\scan_service.py --dry-run
powershell -ExecutionPolicy Bypass -File .\run_pipeline.ps1 -SkipLoad
```

Expected after part 2: about 483 tests passing (exact number reported), `check_settings.py` valid with the new key,
the pipeline's fixture scan printing the section 6 lines with the section 1 counts, 76/76 safety checks, 8/8 rubric,
policy fingerprint 86981843dfb0b0b4, and `git status` showing only the files I name. I'll also run
`scan_service.py --identities` once against a throwaway project's fixture scan, never against `scans/service/`.

No Claude Desktop restart: `scripts/mcp_server.py` doesn't change. Restart the review app (`run_app.ps1`) to see the
new Status line.

Files I expect to change, by part:
- Part 1: `tests/support.py`, the eight test files in section 11, `scripts/check_ai_safety.py`,
  `scripts/countersign_core/settings_edit.py` (new), `.vscode/settings.json`.
- Part 2: `scripts/countersign_core/service_scan.py`, `settings.py`, `scripts/scan_service.py`,
  `scripts/countersign_core/status.py`, `scripts/review_app/status.py`, `scripts/ai_exposure_report.py`,
  `scripts/check_ai_safety.py`, both `organization.yml` files, the fixture and its README, tests, the docs in
  section 13, and the generated reports the pipeline rewrites.

Commits stage named files only. I'll show you `git status` first so you can see `organization.yml` (if you've
switched it) and your note in `service_scan.md` are not staged. No push until you ask.

## 15. Risks, and what I'd do differently

- **Size.** One long day for both. I recommend two commits, test layout first: it is mechanical, it makes your
  adapter switch safe for the live run, and part 2 then edits `organization.yml` without breaking tests. Part 2
  should follow promptly so you can check the Dec 8 scan well before the trial ends (about Jan 5; the secret
  about Jan 7).
- **Slow patterns.** A badly written organization pattern can run very long on a big M expression (Python's
  regular expressions have no time limit). The length cap and empty-match refusal help; admins are trusted. Noted,
  not solved.
- **False negatives.** Patterns only catch shapes they know. A name in free text is not caught (section 2, last
  rows). The safety check proves every known shape is caught, not that no person is anywhere.
- **The Dec 8 scan's real shape.** The fixture is built from your description, not the real file. If the check
  prints 0, the pattern needs a look before C2.
- **A test-only helper in `countersign_core`.** It is there so the safety checks and tests share one copy. It
  refuses the real project folder, and a safety check keeps every non-test caller out.

## Questions for me (answered 2026-12-07: all six as recommended)

1. **Masking.** Whole value restricted now, a masked copy planned for C6. *Recommendation: yes, as you lean.*
2. **Personal workspace names.** Restrict the `name` of a workspace whose `type` is `PersonalGroup` (it is the
   owner's display name), now? *Recommendation: yes; a few lines and one test, and it changes no default count.*
3. **The demo's own pattern.** Ship the made-up `home_share` pattern in the demo file so the demo shows the shape,
   while the template ships `{}`? *Recommendation: yes.*
4. **Recorded `scanResult` body.** The fake transport already answers `scanResult` from the fixture, so the case is
   covered once. Also add a separate recorded copy to `api/responses.json`? *Recommendation: no; two copies can
   drift.*
5. **Known people inside other text (later).** In C6, also restrict any value containing the name or address of
   someone the scan lists as a person (catches "Analyst One's draft"). *Recommendation: plan it with C6, not now.*
6. **Split.** Two commits, test layout first, as in section 15? *Recommendation: yes.*

## Built (2026-12-07)

Both parts are built as planned, with these differences:

- **The fixture's host is `contoso-my.sharepoint.example`**, not `.sharepoint.com`: the safety check "the fixture
  tenant holds only made-up addresses and hosts" refused a host under Microsoft's real domain. The pattern looks for
  `/personal/<user>` on any host, so the real `-my.sharepoint.com` shape is still caught (tests plant it too).
- **Test 18** checks the committed demo's adapter only (read with PyYAML from `git show HEAD:`), not the whole
  committed file, so a key added in the same change doesn't fail it before it is committed.
- **Numbers:** 465 tests after part 1, 485 after part 2. Safety checks 74, then 76. Rubric 8/8.
  Policy fingerprint unchanged (86981843dfb0b0b4). Fixture scan: 3 workspaces, 5 semantic models (8 tables,
  27 columns, 8 measures, 4 roles), 5 reports, 1 dashboard, 1 dataflow, 4 data sources, 6 people, 2 values with a
  person inside text.
