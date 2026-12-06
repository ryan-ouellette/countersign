# Plan: sensitivity settings move to organization.yml (last enterprise foundations step)

Status: **approved 2026-12-03** with the recommendations for Q1 to Q7 and three additions (see "the owner's
answers" at the end). This is "Step 8. Sensitivity settings move to `organization.yml`" in
`docs/plans/enterprise.md`. Based on the code just before step 8.

Requirements: R-091 (sensitivity defaults and ceilings are organization settings), R-033 (a ceiling per
audience), R-004 (unclassified counts as confidential), product principle 9 (configurable, with a starter
template). Where this plan differs from the step 8 notes in `enterprise.md`, it says so and why.

Starting point (just before step 8): 299 tests, 49 of 49 safety checks, rubric 8 of 8 (5 of 5 metrics usable), ledger
55 entries / 46 signed, history check 30 commits OK, policy fingerprint `86981843dfb0b0b4` (I recomputed it
from today's `ai_policy.yml` before writing this: it matches).

**In one sentence:** the six sensitivity settings move, word for word, into a `sensitivity:` block in
`organization.yml`; one core function joins them with the gateway's mechanics from `ai_policy.yml` into the same
policy the gateway uses today, so for the demo nothing sent changes and the fingerprint stays `86981843dfb0b0b4`.

---

## 1. Which settings move and which stay

I agree with your starting view. The test I used: **an organization choice about how much to share** moves;
**machinery that keeps the gateway safe whatever the choice** stays.

| Key in `ai_policy.yml` today | Moves or stays | Why |
|---|---|---|
| `max_sensitivity_sent` | **Moves** | A sensitivity ceiling: an organization's choice (R-091, R-033) |
| `public_only_providers` | **Moves** | Which providers count as "public only" depends on the contracts an organization has. gemini stays public-only by a floor in code (section 4) |
| `audience_ceilings` | **Moves** | Ceilings per audience (R-033) |
| `unclassified_as` | **Moves** | A sensitivity default (R-091), with a floor of confidential (R-004) |
| `user_input_as` | **Moves** | A sensitivity default; the requirements already decided demo public, organizations internal |
| `sample_values_allowed_for` | **Moves** | A sensitivity rule, with a floor: only public columns, ever |
| `allowed_kinds` | Stays | The allow-list is the gateway's first safety layer. Turning on `sample_values` stays a deliberate edit to the mechanics file, not a settings switch |
| `detectors` | Stays | Safety machinery. An organization adds its own patterns here (record or account numbers) |
| `detector_exceptions` | Stays | Belongs next to the detectors it loosens, so a reviewer sees both together |
| `on_detection` | Stays | Only `block` exists; it is not a choice |
| `audit_log`, `log_full_prompt` | Stay | Safety machinery: every exchange is logged whatever the settings say |
| `mcp_sources` | Stays | Connector machinery (which tools Countersign may call), not a sensitivity choice. Its per-source `sensitivity` is a label on incoming content, not a ceiling |

**Key names stay exactly as they are today** (`max_sensitivity_sent`, `user_input_as`, ...), just nested
under `sensitivity:`. `enterprise.md` sketched shorter names (`typed_text`, `max_sent`); keeping today's names
means the build spec's gateway table, the audit log and anyone reading old notes still match, and the combined
policy has the same keys as today, which is what keeps the fingerprint (section 6). See question Q3.

### The new block in `governance/organization.yml` (the demo)

Placed after `signing:` and before `toggles:`. The values are today's, unchanged:

```yaml
sensitivity:                               # what may reach AI, by level (R-091, R-033). Levels, lowest to highest:
                                           # public, internal, confidential, restricted. The gateway's safety
                                           # machinery (allow-list, detectors, block, audit log) is in ai_policy.yml
  max_sensitivity_sent: internal           # the highest level any AI model provider may receive
  unclassified_as: confidential            # content with no level counts as this; never below confidential (R-004)
  user_input_as: public                    # what people type (requests, --context). Detectors still scan it.
                                           # public for this demo; internal for organizations
  sample_values_allowed_for: [public]      # sample values, if ai_policy.yml ever allows them, go out only for
                                           # these levels: [] or [public], nothing higher
  public_only_providers: [gemini]          # providers that may only receive public content (for example free tiers
                                           # that may train on prompts). gemini is always on this list.
                                           # Allowing a provider in adapters.ai_providers never lifts this
  audience_ceilings:                       # a ceiling for one audience instead of max_sensitivity_sent
    mcp_agent: internal                    # any AI agent calling Countersign's MCP server (Claude Desktop, Copilot...)
```

### The same block in `governance/templates/organization.yml` (the starter)

Identical except one value, plus the comment telling an admin what to change:

```yaml
sensitivity:                               # what may reach AI, by level (R-091, R-033). Levels, lowest to highest:
                                           # public, internal, confidential, restricted
  max_sensitivity_sent: internal           # the highest level any AI model provider may receive
  unclassified_as: confidential            # content with no level counts as this; confidential or restricted only
  user_input_as: internal                  # what people type counts as internal: kept away from public-only providers
  sample_values_allowed_for: [public]      # [] or [public]; sample values are off unless ai_policy.yml allows them
  public_only_providers: [gemini]          # gemini is always public-only; add any other provider your contracts don't cover
  audience_ceilings:
    mcp_agent: internal                    # any AI agent calling Countersign's MCP server
```

Note: `enterprise.md` had the starter's `public_only_providers` as `[]`. Because gemini must always be on the list
(section 4), the starter lists it too. See question Q4.

### What's left in `governance/ai_policy.yml`

The six keys are deleted and the header says where they went:

```yaml
# The sensitivity choices (the ceilings, what unclassified content and typed text count as, public-only
# providers and sample-value levels) are organization settings: see the sensitivity block in
# governance/organization.yml. This file holds the machinery that applies whatever those settings say.
# A sensitivity key written here as well stops the gateway with the reason.
```

---

## 2. The starter template

- `user_input_as: internal`; the demo keeps `public` (decided in the requirements, R-033 row).
- Level names only from the generic four: public, internal, confidential, restricted. No organization's own
  names, examples or providers beyond the built ones.
- The template comment for `adapters.ai_providers` today says agents "get the mcp_agent ceiling in ai_policy.yml";
  it changes to "in the sensitivity block below".
- The existing safety check on the starter template gains the line planned in step 2: "typed text is internal".

---

## 3. Allowed values (validated by `countersign_core/settings.py`, same rules as every other setting)

| Setting | Allowed | Anything else |
|---|---|---|
| `max_sensitivity_sent`, `unclassified_as`, `user_input_as`, each `audience_ceilings` value | One of public, internal, confidential, restricted (lower case) | Stops: `unknown level "internl" (did you mean internal?)`. A value that isn't word-shaped is never repeated in the message (same rule as provider names: a pasted key never reaches a log) |
| `unclassified_as` | confidential or restricted | Stops (floor, section 4) |
| `sample_values_allowed_for` | `[]` or `[public]` | Stops (floor) |
| `public_only_providers` | A list of built provider names (claude, gemini, ollama), no repeats, must include gemini | Unknown name stops with did-you-mean; `azure_openai` stops as "not built yet"; missing gemini stops (floor) |
| `audience_ceilings` | A map; each name is `mcp_agent` or a built provider | An unknown audience stops: `unknown audience "mcp_agents" (did you mean mcp_agent?); choose from mcp_agent, claude, gemini, ollama` |

- **Missing:** a missing `sensitivity:` block, or any missing key in it, stops with `sensitivity.user_input_as:
  missing`. Nothing falls back to a default. That includes code: today `mcp_server.py` and `draft_metric.py` read
  `policy.get("user_input_as", "public")`, and the gateway reads `policy.get("unclassified_as", "confidential")`
  and `.get("max_sensitivity_sent", "internal")`. Those fallbacks are removed: the combined policy is complete or
  nothing starts.
- **Duplicate keys** inside `organization.yml` are already refused by the loader.
- The settings file count goes from 29 to 35 settings (as built; the plan first said 28 to 34). `check_settings.py` labels each new one
  "built; read by the AI gateway".

---

## 4. Safe floors that no setting can loosen

Each floor is enforced twice: the settings loader refuses the file, and the gateway's own code applies the
floor anyway (so a policy that somehow got past the loader still can't loosen it).

| Floor | If `organization.yml` tries it | Gateway's own backstop |
|---|---|---|
| `unclassified_as` is never below confidential | Stops (message below) | `_level()` already treats an unknown level as restricted |
| gemini stays public-only | `public_only_providers` without gemini stops: `sensitivity.public_only_providers: gemini is always public-only (its free tier may train on prompts) and can't be removed; add providers, don't remove gemini`. Allowing gemini in `adapters.ai_providers` changes nothing (already true and tested since step 6) | A fixed `ALWAYS_PUBLIC_ONLY = ("gemini",)` in the core; `_ceiling()` gives gemini public whatever the list says |
| A public-only provider can't be given a higher ceiling | `audience_ceilings: {gemini: internal}` (or any provider on the public-only list above public) stops: `sensitivity.audience_ceilings.gemini: gemini is public-only; its ceiling can only be public` | **Behaviour fix:** today `_ceiling()` lets `audience_ceilings` override the public-only list. It changes to "the lowest ceiling that applies wins". The demo gives the same answer for every audience (gemini isn't in `audience_ceilings`; `mcp_agent` isn't a provider) |
| Sample values stay off by default, public columns only | `sample_values_allowed_for: [internal]` stops: `may only be [] or [public]`. Turning them on at all needs `sample_values` in `allowed_kinds` in `ai_policy.yml`, which `organization.yml` can't name | `prepare()` also refuses sample values for any level other than public, whatever the list says |
| No ceiling switches off detectors, block-on-detection or the audit log | Impossible by shape: `organization.yml` can't name `detectors`, `on_detection`, `audit_log`, `allowed_kinds` (unknown key, already tested since step 6, now also under `sensitivity.`). A ceiling only decides what is withheld *before* the detectors run; it can't skip them | A test and a safety check set every ceiling to the highest allowed level and prove a planted SSN still blocks the request and an audit entry is still written |
| No ceiling is ever `restricted` (answer Q1) | `max_sensitivity_sent: restricted` or any audience ceiling at restricted stops: `restricted content never goes to AI; the highest ceiling is confidential` | `_ceiling()` caps every audience at confidential |

`ai_policy.yml` gets a closed key list too (the seven mechanics keys plus `log_full_prompt`), each required, with
`on_detection` only `block`, at least one detector and an audit log path. Today a misspelled `detector:` would be
silently ignored until the safety check noticed. This is what makes "a key in both files" reliable: a sensitivity
key in `ai_policy.yml` is named as such, any other stray key is "unknown".

**The message you'd see if `organization.yml` set `unclassified_as: public`** (from `check_settings.py`,
`draft_metric.py`, the MCP server's log, the safety checks and the pipeline):

```
governance/organization.yml has 1 problem; nothing that reads it will start until they are fixed:
  - sensitivity.unclassified_as: is public, but content with no level always counts as at least
    confidential (R-004); use confidential or restricted
```

An MCP agent gets only a short message ("Countersign's settings have a problem; the owner can see it in the
server log"), the same way tool errors work today.

---

## 5. Where the two files are combined

One new plain-Python function in the core, **`countersign_core/ai_policy.py`**:

```python
load_policy(project, mechanics_path=None) -> dict   # raises SettingsError
```

1. Reads `ai_policy.yml` (or a test copy at `mechanics_path`), checks its closed key list.
2. If any of the six sensitivity keys appears there, stops:
   ```
   governance/ai_policy.yml has 1 problem; nothing that reads it will start until they are fixed:
     - max_sensitivity_sent: is set here and in governance/organization.yml (sensitivity.max_sensitivity_sent).
       It belongs only in organization.yml; remove it from ai_policy.yml
   ```
   It never picks one.
3. Reads the `sensitivity:` block from the project's `organization.yml` with the same rules as `load_settings`
   (like `adapters.ai_providers` in step 6, a broken toggle elsewhere in the file doesn't block AI; a problem
   in the sensitivity block does).
4. Returns one flat dict, mechanics plus the six keys under today's names: exactly the shape the gateway has
   used all along.

No network, no Streamlit, nothing from the AI side, so the core rule holds.

**Who uses it:**

| Reader | Today | After |
|---|---|---|
| `ai_gateway.Gateway.__init__` | `yaml.safe_load(ai_policy.yml)` | `load_policy(Project(PROJECT_ROOT), policy_path)`. The sensitivity half always comes from the gateway's own repository, like the provider list: no variable, path or argument changes it. Tests vary it with a temporary project, the pattern step 6 already uses |
| `mcp_server.py` (`_user_level`) | `gateway.policy.get("user_input_as", "public")` | `gateway.policy["user_input_as"]` (no fallback) |
| `draft_metric.py` | same `.get(..., "public")` | same fix |
| `check_ai_safety.py` | reads `ai_policy.yml` itself (`REAL_POLICY`) | `REAL_POLICY = load_policy(...)`; its temporary test copy holds only the mechanics (with the test audit log path) |
| `ai_exposure_report.py` | `Gateway(env={})._ceiling()` | unchanged code; gets the combined policy through the gateway |

`ai_gateway.py` stays the only code that reaches a model; the new module only reads two local files. A new safety
check (section 9) proves nothing else under `scripts/` reads `ai_policy.yml` or uses a `user_input_as` fallback.

---

## 6. The policy fingerprint

**It does not change: it stays `86981843dfb0b0b4`.**

Why: `policy_sha256` is a hash of the policy dict the gateway holds, written as sorted JSON. After the move the
gateway holds the combined dict, which has the same 13 keys with the same values as today's parsed
`ai_policy.yml`. Same dict, same hash. Comments and the move between files don't enter it.

What it covers from now on: both halves, the mechanics from `ai_policy.yml` and the sensitivity block from
`organization.yml`. Editing either one gives a new fingerprint, which is what an auditor wants. Old audit entries
need no translation: the fingerprint they carry is the one new entries will carry while the policy is unchanged.

(If the keys had been renamed, as `enterprise.md` sketched, the combined dict would still have to map back to
today's names to keep the hash; keeping the names avoids that mapping altogether.)

`check_ai_safety.py`'s report and `tests/test_providers.py` (`DEMO_POLICY_SHA`) already pin the value; both keep
passing unchanged.

---

## 7. How it fits with what's already there

- **`adapters.ai_providers` (step 6):** unchanged and still separate. The list says *whether* a provider may be
  called; the sensitivity block says *what* it may see. `public_only_providers` names must be built providers but
  don't have to be allowed (listing one that isn't allowed only tightens).
- **Offline mode (step 1):** unchanged. Loading the policy reads two local files and never `.env`. CI still runs
  offline and refuses every real call; the tests and safety checks use the stand-in model.
- **"Not checked" (step 3):** the policy files are always in the repository, so the new checks never need dbt
  access and are never "not checked". A missing or bad file is a failure that stops things, never "not checked"
  and never "passed".
- **`.env`:** no key or secret goes in either file. Level values have to be one of four words; anything else is
  refused without repeating the value, so a key pasted into the wrong place can't reach a log or a CI message.
- **Status screen:** it shows no sensitivity settings today. One line in `countersign_core/status.py` says agents
  get "the mcp_agent ceiling in ai_policy.yml"; it changes to "in organization.yml". Nothing else changes on it
  (a sensitivity panel is question Q7).

---

## 8. MCP agents (R-094, not built)

Nothing of R-094 is built here. `audience_ceilings.mcp_agent` keeps meaning "any agent that calls the MCP server",
which is exactly R-094's "default ceiling" for agents that aren't approved. See question Q2 for whether to shape
anything now.

---

## 9. New safety checks (+5: 49 to 54)

| Check | What it proves |
|---|---|
| Settings can't loosen the gateway's safe floors | In a temporary project, each attempt is refused: `unclassified_as` public and internal; gemini removed from `public_only_providers`; `audience_ceilings.gemini: internal`; `sample_values_allowed_for: [internal]`; an unknown level; an unknown audience; an unknown provider; `detectors`, `on_detection`, `audit_log`, `allowed_kinds` under `sensitivity:`. Then with every ceiling at its highest allowed level, a planted SSN still blocks and an audit entry is still written |
| The combined policy is the one pinned in this check | The demo's combined policy hashes to `86981843dfb0b0b4`. A future deliberate policy change updates the pin in the same commit (as `DEMO_POLICY_SHA` works today) |
| A sensitivity key in both files stops the gateway | Each of the six keys added to a temporary `ai_policy.yml` is refused with the "set here and in" message |
| Nothing sent changes for the demo | A fixed set of pieces (each level, unclassified, sample values, each kind) through claude, gemini, ollama and mcp_agent gives exactly the sent and withheld lists recorded from today's gateway before the change; gemini receives public content only |
| One reader of the policy | Under `scripts/`, only `countersign_core/ai_policy.py` reads `ai_policy.yml`, and nothing reads `user_input_as` (or any sensitivity key) with a fallback value |

Existing checks updated, not added: "the policy keeps its safe defaults" reads the combined policy; the starter
template check adds "typed text is internal" and "gemini public-only"; "allowing a provider never loosens the
gateway" also tries the new keys at top level and under `sensitivity:`.

---

## 10. New unit tests (+18: 299 to 317), in `tests/test_effective_policy.py` unless noted

As built, the numbering differs slightly from the list below: the owner's addition 1 ("lowest ceiling wins" changes no
audience's ceiling) and the Q1 hard limit each became a test of their own, and the fixed piece set with its
recorded results lives in `scripts/countersign_core/policy_baseline.py`, recorded from the gateway just before step 8,
before any code changed.

| # | Test | Proves |
|---|---|---|
| 1 | Demo combined policy equals today's | Pinned dict of all 13 keys and fingerprint `86981843dfb0b0b4` |
| 2 | Demo gives the same results as today | The fixed piece set from the safety check, sent/withheld per audience, pinned |
| 3 | A sensitivity key in `ai_policy.yml` stops | Each of the six, message names both files, nothing picked |
| 4 | A missing block or key stops | No block; each of the six missing; never a default |
| 5 | Unknown level stops | Typo gets did-you-mean; a non-word value isn't repeated |
| 6 | `unclassified_as` below confidential stops | public and internal refused with the R-004 message; restricted accepted |
| 7 | gemini can't leave the public-only list | List without gemini refused; gemini allowed in `ai_providers` still gets only public content |
| 8 | Public-only providers can't get a higher ceiling | `audience_ceilings.gemini: internal` refused; and the gateway's backstop gives gemini public even with a hand-built policy that says otherwise |
| 9 | Lowest ceiling wins | A provider on the public-only list and in `audience_ceilings` gets public |
| 10 | `public_only_providers` names | Unknown, not built (`azure_openai`), repeated: each refused |
| 11 | Unknown audience stops | With did-you-mean |
| 12 | Sample values floor | Only `[]` or `[public]` accepted; the gateway refuses internal sample values even with a hand-built policy |
| 13 | Ceilings can't switch off the machinery | Every ceiling at its highest allowed: SSN still blocks, audit entry written |
| 14 | `ai_policy.yml` closed keys | Unknown key, missing mechanics key, `on_detection: allow`, empty detectors: each stops |
| 15 | Starter template | Loads, combines with `ai_policy.yml` into a valid policy, `user_input_as` is internal, gemini public-only |
| 16 | Drafting and the MCP server use the combined policy | Typed-text level comes from `organization.yml` (a temporary project set to internal changes it); a missing key stops instead of falling back to public |

Existing tests updated, not added: `tests/test_settings.py` (planned demo values, demo and template have the same
35 keys), and the temporary policy copies in `test_gateway_offline.py` and `test_providers.py` (they copy the real
`ai_policy.yml`, which simply no longer has the six keys).

---

## 11. Docs and other files that get a line

| File | Change |
|---|---|
| `governance/organization.yml` | The `sensitivity:` block; drop "Coming later: the sensitivity defaults..." |
| `governance/templates/organization.yml` | The block; fix the `ai_providers` comment that points to `ai_policy.yml` |
| `governance/ai_policy.yml` | Six keys removed; header points to `organization.yml` |
| `scripts/countersign_core/settings.py` | The six settings and their rules; `ALWAYS_PUBLIC_ONLY`; docstring "arrive in step 8" becomes "read by the gateway" |
| `scripts/countersign_core/ai_policy.py` (new) | `load_policy` |
| `scripts/ai_gateway.py` | Uses `load_policy`; lowest ceiling wins; gemini and sample-value backstops; no fallback values; docstring names both files |
| `scripts/mcp_server.py`, `scripts/draft_metric.py` | No fallback for `user_input_as`; settings problems reported cleanly; docstrings point to `organization.yml` for ceilings |
| `scripts/check_ai_safety.py` | Combined policy, 5 new checks |
| `scripts/countersign_core/status.py` | The one line about the `mcp_agent` ceiling |
| `CLAUDE.md` | Key files: the `organization.yml` row ("the sensitivity keys move here in step 8" becomes "and the sensitivity defaults and ceilings, combined with `ai_policy.yml` by `countersign_core/ai_policy.py`"); the gateway row; a new row for `ai_policy.py` |
| `README.md` | Lines 28, 99 and 199 name `ai_policy.yml` as where sensitivity rules live: add `organization.yml` |
| `reference/README.md` | Line 12: the policy is in `ai_policy.yml` and `organization.yml` |
| `docs/plans/enterprise.md` | Step 8 marked built with real numbers; the section 4 table rows corrected (key names, starter `public_only_providers`) |
| `governance/ai_exposure_report.md` | Regenerated by `python scripts/ai_exposure_report.py`, never written by hand. I expect the same content (same fingerprint, same ceilings) apart from anything the script itself dates |

Not touched: `fec_semantic/dbt_project.yml` has a comment naming `ai_policy.yml`. It's in the dbt project, so I'll
leave it rather than risk anything near signed items; it's still roughly true (the gateway's file). The git-ignored
`Requirements/02` gateway table still lists the six keys under `ai_policy.yml`; that's your document (Q6).

---

## 12. Commands and the numbers I expect

All offline, no real model call (the safety checks and tests use the stand-in model), nothing that signs or appends
to the ledger:

```powershell
.\.venv\Scripts\Activate.ps1
```
```powershell
$env:PYTHONUTF8 = "1"; $env:COUNTERSIGN_OFFLINE = "1"
```
```powershell
python scripts/check_settings.py
```
```powershell
python -m unittest discover -s tests
```
```powershell
python scripts/check_ai_safety.py
```
```powershell
python scripts/ai_exposure_report.py
```
```powershell
python scripts/sign.py verify
```
```powershell
powershell -ExecutionPolicy Bypass -File .\run_pipeline.ps1 -SkipLoad
```

Then, after the commit (no push until you ask):

```powershell
python scripts/check_commit_identity.py --history
```

| | Before | Expected after |
|---|---|---|
| Unit tests | 299 | 317 (+18) |
| AI safety checks | 49 of 49 | 54 of 54 (+5) |
| Settings | 29 valid | 35 valid; starter template valid |
| Rubric | 8 of 8, 5 of 5 usable | same |
| Ledger | 55 entries, 46 signed, 0 edited | same (nothing signed is touched) |
| History check | 30 commits OK | 31 commits OK |
| Policy fingerprint | `86981843dfb0b0b4` | `86981843dfb0b0b4` |


**You need to fully quit and reopen Claude Desktop** afterwards: `mcp_server.py` and the gateway it loads change.

---

## 13. Risks, and what I'd do differently

| Risk | Guard |
|---|---|
| The combined policy differs from today's by a detail (a list vs a string, a missing key) | Test 1 pins the whole dict and the hash; the safety check pins the hash |
| Changing `_ceiling()` to "lowest wins" changes what is sent | Test 2 and the "nothing sent changes" check compare against results recorded from today's gateway *before* the change |
| Removing the `.get(..., default)` fallbacks makes a code path crash | The policy is validated complete before anyone reads it; test 16 covers drafting and the MCP server with a missing key |
| A temporary test copy of `ai_policy.yml` made the old way now holds sensitivity keys and stops | Intended; every copier is updated; the "both files" message says exactly what to remove |
| Making `ai_policy.yml` keys required stops someone with an odd file | It's this repo's file only; the message names the key |
| `organization.yml` changes now change what AI sees, and those changes are tracked only in git | Same as every setting today (answer 8 in `enterprise.md`); signed admin entries come with L2 |
| The MCP server fails at start if the settings break | Intended (fail loudly); the agent gets a short message, the details go to the server log |

What I'd do differently from the step 8 notes in `enterprise.md`: keep today's key names (Q3), list gemini in the
starter (Q4), add the "lowest ceiling wins" fix (it closes a real gap where `audience_ceilings` could override
public-only), and validate `ai_policy.yml`'s own keys. Counts are higher than that plan's estimate (+6 tests, +1
check) because each floor gets its own test.

---

## Questions for me

| | Question | My recommendation |
|---|---|---|
| Q1 | Should any ceiling have a hard upper limit? | **Yes: no ceiling may be `restricted`**, for model providers or agents. Restricted content is by definition never for AI; allowing it would make the level meaningless. `confidential` stays possible for an organization with a contract that covers it. Message: `sensitivity.max_sensitivity_sent: restricted content never goes to AI; the highest ceiling is confidential`. The demo (internal everywhere) is unaffected |
| Q2 | Lay out `audience_ceilings` now for per-agent ceilings (R-094)? | **No.** Keep it a flat map with `mcp_agent` as the ceiling for any agent. R-094 needs sign-in proof of which agent is calling; until then a named-agent entry would claim a protection Countersign can't give. R-094 can later add an approved-agents block whose ceilings must be at or below a limit, with `mcp_agent` staying the default for every other agent, without changing this key |
| Q3 | Key names: keep today's (`max_sensitivity_sent`, `user_input_as`, ...) or use the shorter ones sketched in `enterprise.md` (`max_sent`, `typed_text`)? | **Keep today's.** They match the build spec, the audit log and the docs, and the fingerprint stays the same without any mapping |
| Q4 | Starter template `public_only_providers`: `[gemini]` (forced by the gemini floor) instead of `[]` | **`[gemini]`**, so the starter is valid and says plainly what it does |
| Q5 | Should the "combined policy is pinned" safety check stay pinned permanently? | **Yes**, like `DEMO_POLICY_SHA`: any future policy change must update the pin in the same commit, so a loosening can't slip through unnoticed |
| Q6 | `Requirements/02` gateway table lists the six keys under `ai_policy.yml` | You update it (I don't edit `Requirements/`): split the table into "organization settings (`organization.yml`, sensitivity block)" and "gateway mechanics (`ai_policy.yml`)" |
| Q7 | Show the sensitivity settings on the Status screen? | **Later, not in this step**: alongside the Inbox showing each item's level (R-004), so levels and ceilings appear together |

---

## The owner's answers (2026-12-03)

| | Answer | Where it landed |
|---|---|---|
| Q1 | No ceiling may be restricted; confidential is the highest | Settings rule on `max_sensitivity_sent` and every audience ceiling; `_ceiling()` backstop; test 8; floors safety check |
| Q2 | Don't lay out per-agent ceilings for R-094 yet | `audience_ceilings` stays a flat map; `mcp_agent` is any agent |
| Q3 | Keep today's key names | `sensitivity.max_sensitivity_sent` etc.; fingerprint unchanged without any mapping |
| Q4 | The starter lists `[gemini]` as public-only | `governance/templates/organization.yml`; starter template safety check |
| Q5 | Keep the pinned-policy safety check permanently; a policy change updates the pin in the same commit, on purpose | `DEMO_POLICY_SHA` in `countersign_core/policy_baseline.py`, checked by "the combined policy is the pinned demo policy" |
| Q6 | Don't touch `Requirements/`; the owner updates the build spec | Nothing in `Requirements/` changed |
| Q7 | Status screen sensitivity panel later | Only the one line about the `mcp_agent` ceiling changed |

**Additions:**

1. A test that "lowest ceiling wins" changes nothing for the demo: for claude, gemini, ollama and mcp_agent the
   effective ceiling equals the one `_ceiling()` gave just before step 8 (test 3, `test_lowest_ceiling_wins_changes_nothing_for_the_demo`).
2. A safety check that only `countersign_core/ai_policy.py` reads `ai_policy.yml`: "only countersign_core/ai_policy.py
   reads ai_policy.yml, and nothing falls back to a default" (it also requires the gateway's policy to come only
   from `load_policy()`, and refuses any policy key read with a fallback value).
3. After the step commit, `python scripts/ai_exposure_report.py` is rerun so `governance/ai_exposure_report.md`'s
   safety check count comes from the run, and that is committed separately.
