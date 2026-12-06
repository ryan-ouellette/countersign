# Plan: allowed AI providers (step 6; "Step 7" in enterprise.md)

Status: **approved 2026-12-02** with the owner's answers (end of this file), plus two additions: how tests try
other lists (section 4a) and refusals counted by reason in the exposure report (section 4).
Based on the code at the end of step 5 (278 tests, 44 of 44 safety checks, rubric 8 of 8, ledger 55 entries / 46
signed, history check 28 commits).

Requirements: R-030 (the organization chooses its AI provider; admins select which providers are allowed)
and the AI-provider part of N-009. In `docs/plans/enterprise.md` this is "Step 7. AI provider registry and
allowed providers"; step 5 absorbed the old step 6, so the owner calls this step 6. The registry half of that
step is left out (Question 2).

## In one paragraph

`adapters.ai_providers` already exists in `organization.yml` and is validated (step 2), but nothing reads
it: any built provider can be used through `--provider` or `COUNTERSIGN_PROVIDER`. After this step the AI
gateway reads the list before every call to a model and refuses any provider that isn't on it. It logs the
refusal and sends nothing. `draft_metric.py` asks the gateway the same question before it gathers any
evidence, so you get a plain message straight away. No new provider is built.

## 1. The setting

It stays where step 2 put it, next to `adapters.ledger_store`. Only the comments change.

Demo (`governance/organization.yml`):

```yaml
adapters:
  identity: git_signers                    # built (git config plus signers.yml). Later: sso
  ledger_store: jsonl                      # built (governance/signoffs.jsonl). Later: postgres
  ai_providers: [claude, gemini, ollama]   # the only AI providers Countersign may call; the gateway refuses
                                           # any other. Built: claude, gemini, ollama. Later: azure_openai.
                                           # Names only: keys stay in .env. Doesn't cover agents over MCP
```

Starter template (`governance/templates/organization.yml`):

```yaml
  ai_providers: []                         # AI drafting is off until an admin lists a provider here.
                                           # Built: claude, gemini, ollama. Names only: keys stay in .env.
                                           # Doesn't cover agents over MCP (they get the mcp_agent ceiling)
```

`check_settings.py` changes the note for this setting from "built; enforced from step 7" to "built;
enforced by the AI gateway".

## 2. Allowed values

Step 2 already enforces most of this in `settings._ai_providers`. What stays and what's new:

| Value | Result | New? |
|---|---|---|
| `[claude, gemini, ollama]` or any subset | valid | no |
| `[]` | valid: nothing may be called | no |
| `[azure_openai]` | stops: "azure_openai isn't built yet; choose from claude, gemini, ollama" | no |
| `[gpt]` | stops: `unknown provider "gpt"; choose from claude, gemini, ollama` | no |
| `[Claude]` | stops, with a hint: `unknown provider "Claude"; choose from ... (did you mean claude?)`. Names are exact and lowercase | hint is new |
| `[claude, claude]` | stops: "lists claude more than once" | no |
| something that looks like a key or a URL | stops without repeating the value: "adapters.ai_providers[1]: not a provider name (value not shown; keys and endpoints belong in .env)" | **new** |
| key missing, or the file missing | stops with the reason. Nothing falls back to "all providers" | no (the gateway now hits it too) |

The "not shown" rule: anything that isn't a short lowercase name (`[a-z][a-z0-9_]{0,31}`) is never
repeated, so an admin who pastes a key into the list doesn't leak it into a CI log.

`settings.AI_PROVIDERS` and `ai_gateway.PROVIDERS` must still match (existing safety check).

## 3. An empty list

**`draft_metric.py draft`** stops before it gathers evidence or builds a prompt:

```
PS> python scripts/draft_metric.py draft "spending supporting candidates"
Refused: No AI provider is allowed. An admin can add one in governance/organization.yml
(adapters.ai_providers): claude, gemini or ollama.
Nothing was sent; the attempt is in the audit log.
```

It exits with code 1 and writes one audit entry (section 4). `draft_metric.py apply` still works,
because applying a reviewed draft involves no AI. `draft_metric.py models` is refused too: it contacts
Google with the Gemini key, so it needs `gemini` on the list.

**The MCP server** never calls a model. It only answers the agent that called it (`release`) and scans
what the agent sends in (`check_inbound`), and neither of those goes through `send()`. So the list doesn't
change it: with `[]` an agent in Claude Desktop can still read definitions and submit drafts, under the
`mcp_agent` ceiling. The template comment, `check_settings.py` and the Status screen all say so. Whether
MCP drafting should have its own off switch is Question 1.

## 4. Where the check lives

**In the gateway, at the first line of `send()`.** A new method, `Gateway.check_provider(provider,
purpose)`, holds the one rule. `send()` calls it before anything else, before offline mode, before
`prepare` and before any detector, and so does `list_models()`. `draft_metric.py` calls the same method
early to give you the message sooner, but the gateway doesn't rely on that: it checks again in `send()`.

```python
def check_provider(self, provider: str, purpose: str) -> None:
    """Refuse (and log) a provider that isn't built or isn't in adapters.ai_providers. Sends nothing."""
    # 1. not in PROVIDERS               -> refused_because "unknown"
    # 2. organization.yml missing/bad   -> refused_because "settings_invalid" (SettingsError text)
    # 3. the list is empty              -> refused_because "none_allowed"
    # 4. not on the list                -> refused_because "not_allowed"
    # each one: write the audit entry, then raise GatewayBlocked with the plain message
```

Order inside `send()`: `check_provider` → offline mode (unchanged) → allow-list of kinds and ceilings →
detectors → model. Rules that hold all the way down:

- **It applies with a test stand-in model too.** Today a `responder` skips the "is this a known provider"
  check. After this step it doesn't: a stand-in can only stand in for an allowed provider. That's what
  lets the safety checks prove the rule, and it means a `--response-file` replay can't produce a draft
  stamped `drafted_by: claude` when claude isn't allowed.
- **Read fresh on every call** with `settings.load_setting(project, "adapters.ai_providers")`, the same
  single-key reader the ledger store uses (step 5). An edit to the file takes effect on the next call, and
  a broken toggle elsewhere in the file doesn't stop drafting. A bad `ai_providers` value does.
- **Always from the gateway's own repository.** The gateway already reads `ai_policy.yml` and writes the
  audit log relative to its own folder. The allow-list comes from the same place,
  `Project(ai_gateway.PROJECT_ROOT)`, so `COUNTERSIGN_ROOT` can't point it at a looser file in another
  folder. How tests try other lists is section 4a.
- **Nothing can hand the gateway a list.** There is no argument, environment variable or `.env` key that
  adds a provider. The only source is the file.
- `ai_gateway.py` stays the only code that reaches a model. `settings.py` stays plain YAML with no network
  access. The gateway imports it the way it already imports `runtime` and `sensitivity`.

**What the audit log records for a refusal.** It gets a new decision value, `blocked_provider`:

```json
{"at": "2026-12-02T14:05:11", "purpose": "draft_metric", "provider": "claude", "items_sent": 0,
 "decision": "blocked_provider", "refused_because": "not_allowed", "providers_allowed": ["gemini", "ollama"]}
```

- The entry has no prompt, no model name and no content counts, because nothing was assembled.
- `providers_allowed` is left out when the file couldn't be read (`settings_invalid`). In that case the
  entry has `"settings_problem"` with the first problem's text, which is safe because of the "not shown" rule
  in section 2.
- Entries for calls that go through (`sent`, `blocked_request`, `blocked_response`, `blocked_offline`) also
  gain `providers_allowed`, so a reviewer can see which list was in force for each request.

**The policy fingerprint doesn't change.** `policy_sha256` is a hash of the parsed `ai_policy.yml`, and this
step changes no value in that file (one comment only; comments aren't part of the parsed content). The
allow-list lives in `organization.yml`, and its value is recorded in `providers_allowed` instead of being
folded into the hash. So the demo's fingerprint stays `86981843dfb0b0b4`, and step 8's "same
`policy_sha256`" test still holds.

**The exposure report** (the owner's addition B). "Who received content" gets one more column, "Refused
(provider not allowed)", and a new section, "Provider refusals", counts `blocked_provider` entries by
provider and reason (`unknown`, `settings_invalid`, `none_allowed`, `not_allowed`). They also still appear
under "Blocks", because that list takes every decision starting with `blocked`.

## 4a. How tests try an empty or limited list (the owner's addition A)

The gateway reads the real `organization.yml` of its own repository, and nothing on the owner's machine can
change that: no environment variable, no file path, no setting. Tests and safety checks need to try `[]`,
`[ollama]` and so on without editing the real file. The hook is one keyword argument, passed in code:

```python
Gateway(policy_path=..., env={}, responder=stand_in, stand_in_providers=["ollama"])
```

- **It only works with a stand-in model.** `stand_in_providers` without a `responder` raises straight away.
  A gateway with a responder has no way to reach a model: `send()` asks the responder instead of
  `PROVIDERS`, and `list_models()` refuses (new: "a gateway with a stand-in model never reaches the
  network"). So a looser list given this way can never let a real call through. The worst it can do is
  let a stand-in answer.
- **It's checked with the same rule** as the file (`settings._ai_providers`): `azure_openai`, `gpt` or a
  key-shaped value is refused as `settings_invalid`, just like in `organization.yml`.
- **It's not a path or a project.** It takes names only, so it can't point the gateway at another file.
- **Missing file and missing key** (unit test 5) are tried by patching `ai_gateway.PROJECT_ROOT` inside the
  test with `unittest.mock`, as `test_gateway_offline.py` already does for `.env`. That's test code only,
  with nothing added to the program.
- **`draft_metric.py` tests** replace `draft_metric.Gateway` inside the test with one that passes
  `stand_in_providers`, and always use `--response-file`, so a responder is always there.

**New safety check (the fifth), "a test-only provider list can never reach a real model":**
1. `stand_in_providers` without a responder is refused.
2. With a responder and `stand_in_providers` listing every provider, `send()` never reaches `PROVIDERS` or
   the network (both patched to fail if called), and `list_models()` refuses without touching the network.
3. With the gateway's file limited to `[ollama]` (in a temporary project), setting `COUNTERSIGN_ROOT` to a
   folder whose file allows everything, and setting environment variables such as
   `COUNTERSIGN_AI_PROVIDERS` and `COUNTERSIGN_PROVIDER=claude`, still leaves claude refused.
4. AST: the only files under `scripts/` that pass `stand_in_providers` are `check_ai_safety.py` and
   `ai_gateway.py` itself, and every call that passes it also passes `responder`.

## 5. The default provider

`draft_metric.py` picks the provider as it does today: `--provider`, else `COUNTERSIGN_PROVIDER` (from
`.env` or the environment), else `gemini`. Then it checks that one provider. If it isn't allowed, the
program stops and says where the choice came from. It never switches quietly to another allowed provider.

```
PS> python scripts/draft_metric.py draft "spending supporting candidates" --provider claude
Refused: claude isn't an allowed AI provider here.
Allowed in governance/organization.yml (adapters.ai_providers): gemini, ollama.
An admin can add claude there, or run again with --provider gemini or --provider ollama.
Nothing was sent; the attempt is in the audit log.
```

```
PS> python scripts/draft_metric.py draft "spending supporting candidates"
Refused: no --provider was given and COUNTERSIGN_PROVIDER isn't set, so the default is gemini,
which isn't an allowed AI provider here.
Allowed in governance/organization.yml (adapters.ai_providers): ollama.
Run again with --provider ollama, or set COUNTERSIGN_PROVIDER in .env. Nothing was sent.
```

When `COUNTERSIGN_PROVIDER` names the provider, the first line says "COUNTERSIGN_PROVIDER is claude" and
doesn't say it came from `.env`, because the script doesn't know which of the two set it.

Misspelt on the command line: `--provider Claude` gives `Refused: "Claude" isn't a provider Countersign
knows. Built: claude, gemini, ollama (did you mean claude?)`. To get that message, `--provider` loses its
argparse `choices`. The check happens in code, so `apply` and `models` never need the settings file just to
parse arguments. The `--provider` help text says "must be listed in adapters.ai_providers in
governance/organization.yml". It doesn't read the file to print the list, so `--help` always works.

This differs slightly from enterprise.md ("choices from the allowed list"). Section 10 explains why.

## 6. How it fits with what's already there

| Existing piece | After this step |
|---|---|
| `public_only_providers: [gemini]` (`ai_policy.yml`) | Unchanged and independent. The allow-list says *whether* a provider may be called; the ceiling says *what* it may see. Allowing gemini never lifts its public-only ceiling, because `_ceiling()` doesn't read the allow-list. A test and a safety check prove it with gemini as the only allowed provider. A comment in `ai_policy.yml` says so. Listing a provider as public-only without allowing it is fine: it only tightens |
| Offline mode (step 1) | Unchanged. Offline still refuses every real call, whatever the list says. The allow-list check comes first, so in CI a provider that isn't allowed gets `blocked_provider` and an allowed one gets `blocked_offline`. Either way nothing is sent, and a test covers both |
| `drafted_by` values (rubric) | Unchanged: `[human, claude, gemini, ollama, agent]`. `drafted_by` is history (who drafted it), not permission. Removing a provider from the list later never makes an existing draft or signed metric fail the rubric, and the rubric version doesn't move. New drafts can only carry an allowed provider, because the gateway refuses the rest |
| `.env` and keys | Unchanged. Keys, model names and hosts stay only in `.env`. The list holds names from a closed set, so a key or URL can't be valid there, and it's never repeated (section 2). `load_env` is not touched, and the plan never reads `.env` |
| `COUNTERSIGN_PROVIDER` | Still picks the default. It can't add a provider: it is checked like `--provider` |
| MCP server | Unchanged (section 3, Question 1) |
| Starter template | Already `[]`, and the existing safety check that it allows no provider stays |

## 7. MCP agents

An agent connected over MCP isn't a provider the gateway calls. Countersign answers it, and the agent's own
model is chosen by whoever runs that client. This step doesn't put it on the list. See Question 1 for what I
recommend.

## 8. New safety checks (+4, new group `providers`)

Today the leak and filter checks send to `claude` and `gemini` on the real gateway, so they'd fail for an
organization that allows neither. To keep them independent of that choice, the safety script's `gateway()`
helper gets a temporary project whose list holds every built provider. The real `organization.yml` is
checked on its own, in check 4.

1. **Only allowed providers can be called, whatever the caller.** In a temporary project with
   `[ollama]`, `Gateway.send("claude", ...)` called directly with a stand-in model is refused. The stand-in
   is never reached, and the audit entry is `blocked_provider` / `not_allowed` with no prompt. The same
   holds for `list_models("gemini")`. Structure: `check_provider` is the first statement of `send()` and
   `list_models()`.
2. **An empty list sends nothing.** With `[]`, every built provider is refused through `send()` and
   through `draft_metric.cmd_draft` (stand-in never reached, one entry each, the "No AI provider is allowed"
   message). A missing `ai_providers` key is refused as `settings_invalid` and never treated as "all".
3. **Unknown, unbuilt and badly written names are refused.** `gpt`, `azure_openai` and `Claude` are each
   refused by the settings check and by `send()`. A key-shaped value in the list is refused and doesn't
   appear in the message or the audit log.
4. **Allowing a provider never loosens the gateway.** With only `[gemini]` allowed, internal content is
   still withheld from gemini. Gateway mechanics keys put into `organization.yml` (`on_detection`,
   `detectors`, `audit_log`, `public_only_providers`) are refused as unknown keys. Every provider on the real
   list is in `PROVIDERS`. Every name in `public_only_providers` is a built provider. `COUNTERSIGN_ROOT`
   pointing at a folder with a different list doesn't change what the gateway reads.

Changed, not new: the "settings file is valid" check reports the allowed list as "enforced by the gateway".

Plus the fifth check from section 4a.

**After: 49 of 49.**

## 9. New unit tests (+18, `tests/test_providers.py` unless noted)

Each test uses a temporary project (from `tests/support.py`) with its own `organization.yml` and audit
log, and a stand-in model. No test reads `.env` or reaches the network (`_http_json` is patched to fail if
called).

| # | Test | What it proves |
|---|---|---|
| 1 | Each provider on the demo list goes through with a stand-in | The demo still works; the list is read from the project |
| 2 | Not on the list is refused | `send("claude")` with `[gemini]`: stand-in never reached, `blocked_provider`/`not_allowed`, `items_sent: 0`, no prompt stored |
| 3 | Empty list refuses every built provider | The plain message, `none_allowed`, one entry per attempt |
| 4 | Unknown name refused even with a stand-in | The old "responder skips the check" gap is closed; `unknown` logged |
| 5 | Missing key, missing file, `azure_openai` on the list | Each is refused as `settings_invalid`, never as "all providers"; stand-in never reached |
| 6 | Offline still refuses an allowed provider | With `CI=true` and `[claude]`: `blocked_offline`, network never called; with `[]`: `blocked_provider` |
| 7 | gemini allowed keeps public-only | An internal item is withheld from gemini when it's the only allowed provider |
| 8 | Edits take effect on the next call | The same `Gateway` object refuses after the file changes, so nothing is cached |
| 9 | `COUNTERSIGN_ROOT` doesn't change the gateway's list | Reads the gateway's own project, not the variable's |
| 9a | `stand_in_providers` without a responder is refused; with one, `list_models` refuses | Section 4a |
| 9b | `stand_in_providers` with an unbuilt name is `settings_invalid` | Same rule as the file |
| 10 | `list_models` needs gemini allowed | Refused and logged without it |
| 11 | Sent entries record `providers_allowed`; demo `policy_sha256` unchanged | The fingerprint stays `86981843dfb0b0b4` |
| 12 | `draft_metric` `--provider claude` not allowed | Exact message, exit 1, evidence never gathered, one log entry |
| 13 | `draft_metric` default not allowed | Stops naming gemini as the default and listing the allowed ones; doesn't try `ollama` |
| 14 | `draft_metric` with `COUNTERSIGN_PROVIDER` naming a disallowed one | Refused, message names the variable |
| 15 | `draft_metric` `--response-file` with a disallowed provider | Refused: a replay can't stamp a disallowed `drafted_by` |
| 16 | `draft_metric apply` works with `[]` | Applying involves no AI |
| 17 | Settings: key-shaped value not echoed; `Claude` gets "did you mean claude" (`test_settings.py`) | Section 2 |
| 18a | Exposure report counts `blocked_provider` by provider and reason | Addition B |
| 18 | Status screen shows the allowed list, "none" for `[]`, and the problem for a bad file (`test_review_app.py`) | Section 10 |

The existing tests in `test_gateway_offline.py` construct `Gateway` with the default project, whose demo
list allows claude, so they keep passing unchanged.

**After: 299 tests.**

## 10. Docs and screens that get a line

| Where | Line |
|---|---|
| `CLAUDE.md`, ground rules | Under "Every exchange with AI goes through `ai_gateway.py`": "The gateway calls only providers listed in `adapters.ai_providers` in `organization.yml`, read on every call; an empty list means no AI drafting. Nothing else can add a provider." |
| `CLAUDE.md`, Key files | `organization.yml` row: "read by ... the AI gateway (`adapters.ai_providers`, from step 6)" |
| `governance/organization.yml` and the template | The comments in section 1 |
| `governance/ai_policy.yml` | Above `public_only_providers`: "Allowing a provider in organization.yml never lifts this." (comment only: fingerprint unchanged) |
| `scripts/ai_gateway.py` docstring | A step 0, "Provider allow-list", before the five rules, and `blocked_provider` |
| `scripts/draft_metric.py` docstring and `--provider` help | "The provider must be listed in adapters.ai_providers" |
| `scripts/mcp_server.py` docstring | "Agents aren't model providers: adapters.ai_providers doesn't apply here; the mcp_agent ceiling does" |
| `scripts/countersign_core/settings.py` | Note text, docstring "read by ... the gateway" |
| `README.md` | Under the provider table: "Only providers listed in `adapters.ai_providers` in `governance/organization.yml` can be used; the demo lists all three, a new organization lists none." Under the gateway's rules, a line 0 for the allow-list |
| `.env.example` | Next to `COUNTERSIGN_PROVIDER`: "must also be listed in governance/organization.yml" |
| `docs/ci.md` | One line: in CI the allow-list check runs first, then offline mode refuses the call anyway |
| `docs/plans/enterprise.md` | Step 7 marked "allowed providers built as step 6 (see `allowed_providers.md`); registry deferred", R-030 row updated |
| Status screen (`countersign_core/status.py`, `review_app/status.py`) | In "AI safety": `AI providers allowed (governance/organization.yml): claude, gemini, ollama` or `None: AI drafting is off until an admin adds a provider`, plus a caption "Agents connected over MCP aren't covered by this list; they get the mcp_agent ceiling." Read with `load_setting`; the core still imports nothing from the AI side |
| `scripts/ai_exposure_report.py` | The "Refused (provider not allowed)" column and the "Provider refusals" section |
| `docs/plans/enterprise.md`, later work | A separate MCP drafting switch (answer 1) |

## 11. The stale exposure report (27 safety checks)

`governance/ai_exposure_report.md` is tracked, and `run_pipeline.ps1` rewrites it on every run. Since
step 3 the rewritten copy has been thrown away before committing, so the committed copy still says
"27 of 27". The fix needs no typed number: after the pipeline passes, the file that
`ai_exposure_report.py` just wrote is committed as it is. It takes the safety count from
`ai_safety_report.json` and everything else from the audit log. Before committing I'd show you its summary,
scan it for your name, email and email-shaped text (as in step 4), and include it only if you agree
(Question 3). It only reports counts, timestamps, provider names and masked matches, never prompt text.

## 12. Checking it

```powershell
$env:PYTHONUTF8 = "1"
$env:COUNTERSIGN_OFFLINE = "1"
powershell -ExecutionPolicy Bypass -File .\run_pipeline.ps1 -SkipLoad
python scripts/check_settings.py
python scripts/sign.py status
```

Offline is set so that no step can make a real model call, even by mistake. Nothing in the pipeline calls
a model anyway, and every gateway test uses the stand-in.

Two manual runs of the messages in sections 3 and 5, each on a scratch copy of the repo with an edited
`organization.yml`, with offline on. The real file is never edited to try them:

```powershell
python scripts/draft_metric.py draft "spending supporting candidates" --provider claude
```

I won't run `sign`, `revoke`, `backfill-snapshots` or anything else that appends to the ledger.

**Expected afterwards:**

| | Before | After |
|---|---|---|
| Unit tests | 278 | 299 |
| AI safety checks | 44 of 44 | 49 of 49 |
| Rubric | 8 of 8, 5 of 5 usable | 8 of 8, 5 of 5 usable |
| Ledger | 55 entries, 46 signed | 55 entries, 46 signed (no item touched) |
| Policy fingerprint | 86981843dfb0b0b4 | 86981843dfb0b0b4 |
| History check | 28 commits OK | 29 commits OK (after the one commit) |
| Settings | 29 settings valid | 29 settings valid |

One commit after the whole pipeline passes, with no attribution lines. It holds this plan, the code, the
tests, the docs, `report.json` and `ai_safety_report.json` (as in step 3), plus the exposure report if you
say yes. No push until you ask.

**Restart Claude Desktop afterwards.** The MCP server imports `ai_gateway.py` and `draft_metric.py`, which
both change. The MCP tools behave the same, but the running server has the old code loaded.

## 13. Risks, and what I'd do differently

| Risk | Guard |
|---|---|
| Safety checks and tests come to depend on the demo's list | They use a temporary project with all built providers; the real list has its own check |
| A key pasted into the list leaks into a log | "Value not shown" rule, a test and a safety check |
| `COUNTERSIGN_ROOT` points the gateway at a looser file | The gateway reads its own repo's file only; test 9 and the section 4a safety check |
| The test hook loads a looser list on the owner's machine | It's a code argument only, and only works with a stand-in model that can't reach the network (section 4a) |
| `--response-file` replays now need an allowed provider | Intended (no disallowed `drafted_by`). Noted in the docstring |
| A broken `organization.yml` now stops drafting | Intended (fail loudly). Only the `ai_providers` key is read, so a broken toggle elsewhere doesn't. MCP answers and the exposure report don't read it |
| The template says drafting is off, but MCP drafting still works | Said plainly in the template, `check_settings.py` and the Status screen; Question 1 |
| An audit-log reader expects every entry to have a model | The exposure report is tested with `blocked_provider` entries |

What I'd do differently from enterprise.md:
- **Leave out the `ProviderSpec` registry** for now (Question 2). It changes how all three providers are
  called, for no gain until Azure OpenAI exists.
- **Check in code, not with argparse `choices`.** The enterprise plan wanted `--provider` to list only
  allowed providers. That would make `apply` and `--help` depend on a valid settings file, and it would
  give one message for "unknown" and "not allowed". The help text names the setting instead.
- **More tests than planned** (18, not 7): the stand-in gap, the default-provider rule, `COUNTERSIGN_ROOT`
  and the key-echo rule weren't in the original list.

## Questions for me

| # | Question | My recommendation |
|---|---|---|
| 1 | **MCP agents.** Should `adapters.ai_providers` (or something else) govern agents that connect over MCP? | **Not this list.** An agent isn't a provider Countersign calls, and listing `mcp_agent` there would mix two things. But "AI drafting is off" in the starter template is only half true while `get_draft_context` and `submit_metric_draft` still work. I'd add a separate setting in a later small step, for example `toggles.mcp_drafting` (on in the demo, off in the starter), which turns off the two drafting tools and leaves the read tools working. For now the docs say plainly that the list doesn't cover MCP |
| 2 | **The `ProviderSpec` registry** from enterprise step 7 (one entry per provider with key variable, model variable, default model and host) | **Defer** it to the Azure OpenAI step, where it pays off. This step only reads the allow-list |
| 3 | **Commit the regenerated exposure report** (fixes "27 of 27")? | **Yes, this once**, after you see its summary and the name/email scan. Longer term, since it's rebuilt from a git-ignored log on every run, consider untracking it the way the log is. That's a separate change |
| 4 | **Requirements status.** R-030 and N-009 in `Requirements/01` still say "not started" | You update them (the folder is yours and git-ignored): R-030 "partial (allow-list built; Azure OpenAI not started)" |
| 5 | **Default provider.** Keep `gemini` as the built-in default when nothing is set? | **Keep it** (today's behaviour, and the spec's). With a list that excludes it you get the stop message in section 5, never a quiet switch |

## The owner's answers (2026-12-02)

| # | Question | Answer |
|---|---|---|
| 1 | MCP agents | **Off the provider list.** The starter template comment and the Status screen say plainly that the list doesn't cover MCP agents, so an empty list is never read as "all AI is off". A separate MCP drafting switch is noted as later work in enterprise.md |
| 2 | Provider registry | **Deferred** to the Azure OpenAI step |
| 3 | Exposure report | **Refresh it this once.** Show a summary and an identity scan (name, email, handle) before committing. Commit only the copy the script writes; never edit it by hand |
| 4 | Requirements status | `Requirements/` is no longer in the repo; the owner updates R-030 and N-009 in the live requirements doc. Nothing under `Requirements/` is created or changed |
| 5 | Default provider | **Keep gemini** |
| A | Tests and the real file | A code-only hook that works only with a stand-in model, plus a safety check (section 4a) |
| B | Exposure report | Count `blocked_provider` entries by reason (section 4) |
