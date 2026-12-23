# The catalog checks

Countersign reads your governance catalog (the metrics, business terms and model records in it) and checks it against
the Power BI models it governs. This page explains each check for the person who looks after the catalog. The checks
only read: nothing is written to the catalog or to a model, nothing is sent to AI, and nothing goes into the sign-off
ledger. (A separate step, AI drafting, may use a public metric's definition as evidence: `docs/model_drafting.md`.)

```powershell
python scripts\scan_catalog.py --read
```

```powershell
python scripts\scan_catalog.py --checks
```

The first command reads the catalog and saves the read on this machine, in `scans/catalog/`, which git ignores. The
second checks the newest saved read; it never reads the catalog itself. People in the catalog (owners, reviewers) are
kept only as short codes, counted and never named, so no finding names a person. Findings name models, tables,
measures and metrics (by their ID and name), never a description or a formula.

## Each result

Every line is **passed**, **failed**, **not checked** (with the reason) or **nothing to check**. Not checked never
counts as passed: it means Countersign couldn't tell, and the reason says what to do.

Every check is not checked when:

- no catalog is set up (`adapters.governance_catalog: none` in `governance/organization.yml`);
- there is no saved read, or the newest is older than `catalog.max_age_hours` (24 by default): run `--read` again;
- the part of the catalog a check needs wasn't fully read (the read says which part and why).

Each check has a switch in `catalog.checks`. A switched-off check shows not checked.

## The links between measures and metrics

A Power BI measure says which catalog metric it computes with a small note on the measure, an annotation named
`Countersign_MetricLink`. It holds the catalog's own ID for the metric, which stays the same when the metric is
renamed. The note never changes a measure's formula and never voids a signed description. Anyone can type such a note, so
it counts only once the model's owner has signed the link. `docs/metric_links.md` explains how to sign one.

## The checks on each model

**The metric table** (`catalog.metric_table`, R-061). A model with business-metric measures should have a table listing
the metric IDs it covers, with a column named by `catalog.metric_table.id_column` (`METRIC_ID` in the demo; any table
name unless `catalog.metric_table.name` is set). Countersign never adds this table: the model's developer does. A
model whose measures are all supporting measures (hidden, or in a helper folder) has nothing to check. If
`id_column` isn't set, the check is not checked.

**A catalog record with no model on disk** (`catalog.model_shell`, R-061 again, same switch). A model can have a record in
the catalog without its files being in `model_source.folders`. Countersign then judges the metric table from the record
alone, by `catalog.model_metric_table.from`:

- `columns` (the demo): the record lists the model's tables and their columns (OpenMetadata's data model `columns`). A
  table with the `id_column` column passes (and its name must match `metric_table.name` if that is set).
- `property`: a true or false custom property on the record, named by `catalog.model_metric_table.property`.

A record that lists metrics but no such table fails, and the finding says the model's developer adds the table. A record
with no metric table and no metrics linked is a note, "no metric table and no metrics linked: needs one only if the model
has business metrics", not a failure: a model of supporting measures only needs none. It is not checked when the record
lists none of the model's tables, when a table name was withheld (a person is inside it), when the property is missing,
or when the catalog's metrics part is missing.

**A link nobody signed** (`catalog.link.signed`, R-056). One line for each link, and each signed "supporting measure" choice,
that is signed or found in the model. It passes when it is signed and the model says the same. It fails when nobody signed the
note in the model, when the model names something else than what was signed, and when a signed link isn't in the model yet.
A model with no link has nothing to check. This check has no switch.

**The metric ending** (`catalog.link.ending`, R-056). One line for each measure that has a signed metric, or a metric ending under its
description ("Metric: Net revenue (MET-0101)"). It passes when the ending is the one the signed link and the catalog give. It fails
when the ending is missing, out of date, or there with no signed link. It is not checked when the description itself isn't signed, was
changed in the model, or the catalog can't say what the ending should be. `apply_model.py` puts it right
(`docs/metric_links.md`). This check has no switch.

**A covered metric nothing links to** (`catalog.coverage.unlinked_metric`, R-060 check 1). The catalog says which
metrics a model covers. Each one should have a signed link from a measure in that model; a link nobody signed doesn't count,
and the finding says so. A retired metric has nothing to check.

**A link the catalog doesn't expect** (`catalog.coverage.unknown_to_catalog`, R-060 check 2). Each measure's link should
name a metric the catalog lists for that model, signed or not. A link is not checked when its annotation can't be read, when two
measures share one lineage tag, when it names another catalog, or when its metric is no longer in the catalog.

**Definition fit** (`catalog.coverage.definition_fit`, R-060 check 3) compares each linked measure,
signed or not, with two facts the catalog gives about its metric. No AI is involved.

| Compared | Fits |
|---|---|
| the metric's calculation type and the formula's outermost calculation | SUM with `SUM` or `SUMX`; COUNT with `COUNT`, `COUNTA`, `COUNTROWS` or `DISTINCTCOUNT`; AVERAGE, MIN and MAX alike; RATIO or PERCENTAGE with `DIVIDE` or `/` |
| the metric's unit and the measure's format | DOLLARS with a dollar format; PERCENTAGE with `%`; COUNT with a whole number |

It fails only when one of the two clearly says something else, such as a ratio linked to a sum. A measure that only passes
another one on, `CALCULATE([Other Measure], ...)`, is judged by that other measure. Anything the check can't be sure about is not
checked, with the reason: variables, `IF`, `SWITCH`, a result multiplied or divided by a fixed number, a type, unit or format
that isn't in the table, or an average written as a division, which is common. The finding names the kinds of calculation, never
the formula. If it calls a good measure wrong, look at the catalog's type and unit first; `catalog.checks.definition_fit` turns the
check off.

**Whether the words fit** (`catalog.coverage.definition_words`) stays with a person. When you sign a link, the screen shows the
formula beside the definition. This line always says "not built" and is left out of the totals; the totals line says so.

**One metric, two measures** (`catalog.coverage.one_metric_two_measures`, R-060 check 4). A metric should be linked
from one measure only. The finding names both measures.

When a real catalog doesn't have the custom property that says what a model covers (the demo's `models` on a metric, or
`modelKey` on a model record), these coverage checks and the record-only metric table line are not checked, with the
property's name. They never say "nothing to check", because Countersign can't tell what is covered.

A model with no record in the catalog has these coverage checks not checked. A catalog record for a model that isn't in
`model_source.folders` has its coverage checks not checked too: Countersign has no model files to compare it with (only
the record-only metric table line above is judged).

## The checks on each metric

**Status** (`catalog.metric.status`, R-052). Each catalog status means one of four things to Countersign: candidate, in
progress, accepted or retired. `catalog.statuses` lists your catalog's words for them. A status that isn't listed is
not checked, with the word, so you can add it to the list. Who owns the status, and what "Approved" does and doesn't
prove, is below ("The status belongs to the catalog").

A metric Countersign created gets its first status from the catalog, not from a person. While that status is an accepted one, the check fails with
"Approved by catalog default, nobody signed off", and the metric isn't counted as certified. It clears when a saved read shows another status.
Approved again after that passes, with a note that who approved it isn't recorded. If the catalog gave it another status and it is accepted
later with no change seen in between, the check is not checked. Metrics Countersign didn't create aren't covered by this.
`docs/catalog_writes.md` says how to clear it.

**Required attributes** (`catalog.metric.required_attributes`, R-059). Every attribute marked `required` in
`catalog.attribute_map` should be filled in; one marked `required_for_ratios` only when the metric's calculation type
is a ratio. This applies from "in progress" on: a candidate is still being defined, and a retired metric is done, so
both have nothing to check. A value Countersign withheld because a person is inside it counts as filled in.

**Description** (`catalog.metric.description`, R-053). The same rule as a dbt metric's description in
`governance/rubric.yml` (at least 60 characters, saying what is counted and what is excluded), and not one of the
placeholder phrases in `model_checks.descriptions.vague`. A description Countersign withheld is not checked.

**Does the catalog hold what was signed?** (`catalog.entry.held`, R-049 and R-063). One line for each metric whose catalog text a
person signed (`docs/catalog_writes.md`). It passes when the catalog holds every signed value; spacing may differ. It fails when a value
is signed and not in the catalog yet, or changed there since Countersign wrote it, and names the fields. It is not checked when the metric
is gone, a value was withheld, the signed text can't be read, or the read is older than the last write. When nothing is signed there is
no line. A change in the catalog never voids the signature.

## What changed since the read before

`catalog.metric.changed` (R-063) lists the metrics changed, added or removed in the catalog since the read before, and
which fields changed. These are notes, never passed or failed: an edit made straight in the catalog is worth a look,
not wrong in itself. A metric whose version number moved with nothing else changed is left out. To see it on the
made-up catalog, run `scan_catalog.py --read --fixture-previous`, then `--read`, then `--checks`.

## Reading a real OpenMetadata (C8b)

With `adapters.governance_catalog: openmetadata` the owner reads their own local OpenMetadata by hand,
`scan_catalog.py --read --live`; without `--live` it is a dry run. The checks then run on that saved read exactly as on
the made-up one. A few things are only known from a real read:

- **A custom property the catalog doesn't have.** If a required attribute (R-059) is read from a custom property
  (`extension.X`) that isn't defined on metrics, the line says "not set up" and the check is not checked: an empty value
  and a missing property are different things. Names are case-sensitive in OpenMetadata, so when one with the same name in
  another case exists, the read and the check say so: `dataSource: not defined (a property "datasource" exists: names are
  case-sensitive)`. No other property the catalog has is ever named.
- **Metric tags.** The read counts the tags on metrics by where they come from (Classification, Glossary, or other), so you
  can see what the catalog added on its own. Counts only, never a tag's name.
- **Fields left out.** A field the reader doesn't know is counted and dropped. A metric's change descriptions (what its last
  edit changed, which can carry an owner's details) are known to the reader and dropped on purpose.
- **The bot's rights.** The read asks which operations the bot may do. Anything beyond viewing is a warning on the read
  and on the Status screen; it never stops the read, since Countersign only reads.
- **The token's expiry.** A token within 7 days of expiring is a warning; an expired one stops before any call.
- **Another release.** Another patch of 2.1 is a warning; another minor or major release stops the read until the
  reader is checked against it (`catalog.openmetadata.version`).

`--compare-fixture` prints the saved read's shape (field paths, types and counts, never a value) beside the made-up
answers, so the owner can see where the fixture differs from their catalog. Setup: `docs/setup/openmetadata-local.md`.

## The status belongs to the catalog

Countersign reads a metric's status and never sets it, not even when it writes signed text into the metric. On OpenMetadata it is the metric's `entityStatus`. Seen on the
owner's local OpenMetadata 2.1.2 (2026-12-21):

- A built-in workflow, **MetricApprovalWorkflow**, owns every metric's status. With no reviewers on a metric, it marks the
  new metric **Approved** by itself.
- While it is active, setting the status any other way is refused (403: the stage "is managed by the workflow
  'MetricApprovalWorkflow' and changes only through it").
- Resuming the workflow after suspending it approved the metrics again. For the demo it is suspended and stays so.

- With the workflow **suspended**, a new metric is Approved at once too (2026-12-22).

**So "Approved" may not mean that a person approved it.** The demo's status map reads Approved as accepted, and
`certified_by: status` counts accepted as certified, so a metric the workflow approved by itself counts as certified in
the catalog's numbers. In a real catalog, give metrics reviewers, or use `certified_by: attribute`. This never touches
Countersign's own sign-off: only a named person's signature in the ledger counts there.

### Signed and approved by the same person

The Status screen counts signed metrics that the signer also approved in the catalog (R-019). Separation of duties is off, so nothing is blocked.
Only a finished approval that names a person counts, made after the text was signed: a status doesn't, and neither does whoever last edited the
metric. People are matched by a hash and never named, and the count never goes in the ledger.

**Today this says "not checked".** Reading approvals from a real catalog isn't built: that call needs the owner's own yes. The matching is
tested on made-up answers. To prepare for it, `catalog.approvals.signers` joins a signer ID to the hash of their catalog user. This command asks for
the user's ID, prints the hash and saves nothing:

```powershell
python scripts\review_catalog.py person
```

## On the made-up catalog

The pipeline and CI run the checks on the made-up Contoso catalog and compare every result with
`fixtures/catalog/contoso/expected_checks.json`; any difference fails. What it finds is listed in
`fixtures/catalog/contoso/README.md`. The FEC model has no metric table yet, so it fails the metric-table check. Its
five linked measures pass the coverage checks, and the three metrics with signed entries hold what was signed.
One definition fit is not checked: *Independent Expenditures Opposing* uses an `IF` to show $0, and Countersign doesn't judge a formula
that chooses between results. A person compares it with MET-0002. Contoso Finance has a record listing two
metrics and one table with no `METRIC_ID` column, so its record-only line fails. When the adapter isn't `fixture`, the
comparison is skipped and says so.
