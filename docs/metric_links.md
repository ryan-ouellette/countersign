# Metric links

A Power BI model has measures. A governance catalog has metrics. A **metric link** says "this measure is that catalog metric",
and it counts only once the model's owner has signed it. This page explains how, for the person who signs.

Countersign never changes a formula to make a link, never asks AI which metric a measure is, and never signs anything itself.

## The two choices

Every measure is one of two things (R-057):

| Choice | Meaning | Example |
|---|---|---|
| **Business metric** | the measure is a metric in the catalog. You name which one | `Candidates Targeted` is MET-0003 |
| **Supporting measure** | the measure only helps other measures. It has no metric | `_Rows`, a hidden row count |

Until you sign a choice, Countersign goes by a convention: a hidden measure, or one in a folder such as `Helpers`, is a supporting
measure, and every other one is a business metric. A signed choice always wins over the convention.

## Before the first link

1. **Name the catalog.** Set `catalog.id` in `governance/organization.yml` to a short name, such as `main`. Links hold a hash of this
   name, never the catalog's address, so the catalog can move to another server. Changing the name later voids every link.
2. **Read the catalog.** A link can only be signed against a complete read less than 24 hours old (`catalog.max_age_hours`).
3. **Look up the metric IDs:**

```powershell
python scripts\scan_catalog.py --metrics
```

It lists each metric's ID, name, status and stable ID from the newest saved read. It names no person and calls nothing.

## Sign one

```powershell
python scripts\sign.py sign --link "pbi:fec:measure:Independent Expenditures:Candidates Targeted" --metric MET-0003 --signer <your signer ID>
```

For a supporting measure, use `--supporting` instead of `--metric MET-0003`. Add `--dry-run` to see everything and sign nothing.

The screen shows the measure's formula and description beside the metric's definition, type and calculation. Read both, then type
`yes`. A line that starts with "look closer" isn't an error, but read it twice.

## Sign many

```powershell
python scripts\sign.py sign --batch --kind link --model fec --signer <your signer ID>
```

Countersign offers a metric only when its name is the same words as the measure's (capitals, spaces and underscores don't matter) and
the catalog lists it for that model. No match, or two, means no offer: sign that measure on its own. Supporting measures by the
convention are offered as supporting. You type `reviewed`, then the number of links.

A link that needs a closer look is left out, with the reason. Add it back by name with `--include "<measure>"`:

- the catalog doesn't list the metric for this model;
- another measure in the model has a signed link to the same metric, or two measures here would link it;
- the metric is retired in the catalog, or its status isn't in `catalog.statuses`;
- the model's own note names a different metric.

## What is refused

- The model isn't public, you aren't its owner, or your role may not sign.
- The measure has no lineage tag, or shares one. The lineage tag is Power BI's own ID for a measure. It stays the same when the measure
  is renamed, so renaming never voids a link. Save the model in Desktop to get one.
- `catalog.id` isn't set, or the read is missing, old or incomplete.
- The metric isn't in the catalog.
- The newest read is the made-up catalog. It is for the demo and the tests, and nothing real is signed against it.
- Anything on the screen changed before you typed your answer.

## The metric's status doesn't matter

A link says which metric a measure is, not that the metric is approved. You can link to a metric that is still in review, and the
screen says so. If the metric is later retired, the link stays signed and the status shows a note. Consider revoking it then.

## Is it signed?

```powershell
python scripts\sign.py status --kind link
```

| Status | Meaning | What to do |
|---|---|---|
| `LINK SIGNED` | signed, and the model says the same | nothing |
| `LINK NOT IN MODEL YET` | signed, but the model file doesn't hold it yet | write it into the model. The command for that comes in the next step of C8c |
| `LINK CHANGED IN MODEL` | the model now names something else than what you signed | find out who changed it. Sign again if they were right |
| `LINK NOT SIGNED` | a note in the model that nobody signed | sign it, or take the note out |
| `LINK REVOKED` | you withdrew it | nothing |
| `LINK NOT CHECKED` | Countersign can't tell, and says why | do what the reason says |

Only `LINK SIGNED` counts. The last lines count the business measures that have no signed link.

In the model file a link is a small note on the measure, an annotation named `Countersign_MetricLink`. It changes no formula and voids
no signed description. The catalog checks (`docs/catalog_checks.md`) look at the same links.

## Change your mind

To link another metric, sign the measure again: the new link replaces the old one. To withdraw a link, revoke it with the ID that
`status --kind link` shows:

```powershell
python scripts\sign.py revoke "pbilink:<model>:<lineage tag>" --signer <your signer ID> --reason "<why>"
```

Both leave the old entry in the ledger. Nothing in the ledger is ever erased, and a link's entry holds the catalog's stable ID for the
metric, so check that you are happy to keep that ID in git.
