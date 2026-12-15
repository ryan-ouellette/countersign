# AI drafts for Power BI model items: what is sent, and at what level

This page is for whoever owns a Power BI model checked by Countersign. It explains what Countersign may send to an AI
model when it drafts descriptions for the model's tables, columns and measures, what it never sends, and how a model
gets its sensitivity level. The plan is `docs/plans/model_drafting.md` (Connectors step C6).

**Built so far (C6 commit 1):** the levels, the suggestion, what may be sent and the formula stripping, shown on the
Status screen. **Not built yet:** the drafting command (commit 2), review and signing of Power BI items (commit 3). Until
commit 2, nothing from a model reaches any AI.

## The rule in one sentence

An AI drafts, a person signs, and only what the policy lets through leaves this machine: the model's own metadata at the
model's level, and never people, data, Power Query (M) text or connection details.

## How a model gets its level

Each model folder in `model_source.folders` (in `governance/organization.yml`) can carry a level:

```yaml
model_source:
  folders:
    - "fixtures/powerbi_model/contoso/Contoso Sales.SemanticModel"   # no level: unclassified
    - folder: "powerbi/FEC.SemanticModel"
      sensitivity: public
      owner: <signer ID>
```

- **No level** means unclassified, which counts as `sensitivity.unclassified_as` (confidential in the demo). The demo's
  ceiling for AI providers is internal, so nothing from an unclassified model is sent.
- **Countersign suggests a level** from lineage: the highest level among the dbt models the model's visible tables trace
  to. A visible table with its own source that traces to no dbt model makes the suggestion `unclassified_as`, because
  nothing says what that data is. Calculated tables and calculation groups are left out, since their rows come from the
  model's other tables. The FEC model's three tables trace to three public dbt marts, so its suggestion is public.
- **A level at or above the suggestion** needs nothing more.
- **A level below the suggestion** needs `lowered_because:` with a sentence saying why. Without it the model is not
  checked for drafting: nothing is sent, and the Status screen says why. In this file-based demo, the commit that adds
  the reason (by a listed signer, which the commit identity guard checks) is the admin's approval. The Status screen
  shows every lowered model and its reason.
- **`restricted`** is allowed, and means nothing from the model reaches AI.
- The demo's levels are pinned (`DEMO_MODEL_LEVELS` in `scripts/countersign_core/policy_baseline.py`). A different level
  in the demo's file fails the pipeline until the pin is changed on purpose, in the same commit.

Power BI sensitivity labels could raise the suggestion later (to confirm on a real model whether PBIP files hold one).
A label never lowers a level.

## What may be sent for one item

| Piece | Kind | Level |
|---|---|---|
| Its kind, table, name, data type, display folder, format string, hidden or not | `model_metadata` | the model's level |
| Its current description, if any | `model_metadata` | the model's level |
| The names (never values) of other columns and measures in its table | `model_metadata` | the model's level |
| Its table's source kind ("file", "native SQL"), and the dbt model's name only when the table links to one | `model_metadata` | the model's level |
| The formula (DAX) of a measure or calculated column, stripped (below) | `expression` | the model's level when string literals are stripped; at least confidential when they are kept |

Any piece with a person inside it (an email, a OneDrive path, a user folder: the identity patterns) is restricted and
withheld, whatever the model's level. An item whose own name, or whose table's name, has a person inside it isn't sent
at all. The gateway then applies the allow-list, each audience's ceiling (gemini always public only) and the detectors,
and logs every request.

## What is never sent

Power Query (M) text, connection details, server and database names, file paths, parameter values, row-level security
filter text, role members, entered-data rows, data values and sample values. These are never built into a request, so no
level or setting can send them. A table whose source has a person inside its path sends nothing about its source.

## Formulas (DAX)

`expression_text` in `governance/ai_policy.yml` says what is removed from a formula before it may be sent:

- comments (`//`, `--`, `/* */`) are always removed;
- `strip_literals_and_comments` (the default) also replaces each string literal with `"…"`, because a quoted literal
  is where a customer name or a person tends to sit. Microsoft's own Copilot measure descriptions ignore literals and
  comments too.
- `strip_comments` keeps literals, and the formula then counts as at least confidential.

`'Table name'` and `[Column]` are names, not literals, and stay. For example:

```
In the file:  CALCULATE([Total Independent Expenditures], 'Independent Expenditures'[support_oppose] = "oppose")
Sent:         CALCULATE([Total Independent Expenditures], 'Independent Expenditures'[support_oppose] = "…")
```

An organization can stop sending formulas altogether by taking `expression` out of `allowed_kinds`.
