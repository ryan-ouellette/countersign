# The catalog checks

Countersign reads your governance catalog (the metrics, business terms and model records in it) and checks it against
the Power BI models it governs. This page explains each check for the person who looks after the catalog. The checks
only read: nothing is written to the catalog or to a model, nothing is sent to AI, and nothing goes into the sign-off
ledger.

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
renamed. Countersign reads it; signing a link comes in a later step (C8c), so for now every link counts as unsigned.
The note never changes a measure's formula and never voids a signed description.

## The checks on each model

**The metric table** (`catalog.metric_table`, R-061). A model with business-metric measures should have a table listing
the metric IDs it covers, with a column named by `catalog.metric_table.id_column` (`METRIC_ID` in the demo; any table
name unless `catalog.metric_table.name` is set). Countersign never adds this table: the model's developer does. A
model whose measures are all supporting measures (hidden, or in a helper folder) has nothing to check. If
`id_column` isn't set, the check is not checked.

**A covered metric nothing links to** (`catalog.coverage.unlinked_metric`, R-060 check 1). The catalog says which
metrics a model covers. Each one should be linked from a measure in that model. A retired metric has nothing to check.

**A link the catalog doesn't expect** (`catalog.coverage.unknown_to_catalog`, R-060 check 2). Each measure's link should
name a metric the catalog lists for that model. A link is not checked when its annotation can't be read, when two
measures share one lineage tag, when it names another catalog, or when its metric is no longer in the catalog.

**Definition fit** (`catalog.coverage.definition_fit`, R-060 check 3) is reserved: it will compare a measure's name and
formula with its metric's definition, and comes in C8c. Its switch must stay false, and its line always says "not
built". It is left out of the totals, and the totals line says so.

**One metric, two measures** (`catalog.coverage.one_metric_two_measures`, R-060 check 4). A metric should be linked
from one measure only. The finding names both measures.

A model with no record in the catalog has these coverage checks not checked. A catalog record for a model that isn't in
`model_source.folders` is not checked too: Countersign has no model files to compare it with.

## The checks on each metric

**Status** (`catalog.metric.status`, R-052). Each catalog status means one of four things to Countersign: candidate, in
progress, accepted or retired. `catalog.statuses` lists your catalog's words for them. A status that isn't listed is
not checked, with the word, so you can add it to the list.

**Required attributes** (`catalog.metric.required_attributes`, R-059). Every attribute marked `required` in
`catalog.attribute_map` should be filled in; one marked `required_for_ratios` only when the metric's calculation type
is a ratio. This applies from "in progress" on: a candidate is still being defined, and a retired metric is done, so
both have nothing to check. A value Countersign withheld because a person is inside it counts as filled in.

**Description** (`catalog.metric.description`, R-053). The same rule as a dbt metric's description in
`governance/rubric.yml` (at least 60 characters, saying what is counted and what is excluded), and not one of the
placeholder phrases in `model_checks.descriptions.vague`. A description Countersign withheld is not checked.

## What changed since the read before

`catalog.metric.changed` (R-063) lists the metrics changed, added or removed in the catalog since the read before, and
which fields changed. These are notes, never passed or failed: an edit made straight in the catalog is worth a look,
not wrong in itself. A metric whose version number moved with nothing else changed is left out. To see it on the
made-up catalog, run `scan_catalog.py --read --fixture-previous`, then `--read`, then `--checks`.

## On the made-up catalog

The pipeline and CI run the checks on the made-up Contoso catalog and compare every result with
`fixtures/catalog/contoso/expected_checks.json`; any difference fails. What it finds is listed in
`fixtures/catalog/contoso/README.md`. The FEC model has no metric table yet, so it fails the metric-table check, and the
made-up catalog has no record for it, so its coverage checks are not checked.
