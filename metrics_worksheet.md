# Metric definition worksheet

How to write a metric definition that holds up. The certified metrics in
`fec_semantic/models/marts/fct_independent_expenditures.yml` are the examples the AI drafter
copies in build step 4, so the quality of everything it drafts depends on how precise they are.

**The test for any definition:** could two careful analysts read it and still get different
numbers? If so, it isn't finished.

## Decisions every metric inherits

Settle and certify these before trusting any metric.

| Decision | Current rule in the project | Where it lives |
|---|---|---|
| Amendments | Keep only the latest filing in each amendment chain | `models/intermediate/int_ie__current_filings.sql` |
| Implausible filings | Seven 2024 filings with single amounts of $255M to $9.98B are excluded, pending sign-off; any new $50M+ row fails a test until reviewed | `seeds/filing_reviews.csv` |
| Which date a dollar belongs to | Expenditure date (dissemination and FEC receipt dates also available). Some large rows have no expenditure date: they count in totals but land in a blank bucket in by-month views | `agg_time_dimension` in the model YAML |
| Candidate-level numbers | Money is spent about candidates, never given to them. Never add support and oppose together under one candidate | Metric filters and descriptions |
| Candidate and committee attributes | Official names, party, office and committee type come from the FEC master files, never from what filers typed | `dim_candidates`, `dim_committees` |
| Party grouping | DEM and DFL count as Democratic, REP as Republican, everything else as Other or none | `dim_candidates.sql`, `dim_committees.sql` |
| Committee categories | FEC committee types grouped to match FEC's Independent Expenditure Table 1 | `dim_committees.sql` |
| Interest groups (optional) | One group per committee, from a list you maintain with a source for every entry. Ships empty | `seeds/committee_interest_groups.csv` |

Reconcile against outside figures before certifying, and write each comparison down. Those
comparisons become your evaluation questions with known answers.

## One block per metric

```
Metric name (snake_case):
Plain-language name (label):
Question it answers:
Definition in one sentence:
Counts:
Does not count:
Filter (if any):
Aggregation: sum / count / count_distinct / average / ratio
Default date: expenditure_date / dissemination_date / filing_received_date
Known answer to test it against (and where you got it):
Known limitations:
```

## Good next metrics to draft

- **Spending supporting candidates**: the mirror of the opposing metric. A good first test for
  the AI drafter: does it copy the pattern correctly?
- **Hybrid PAC and party independent expenditures**: filters on `committee__committee_category`,
  each with an FEC Table 1 figure to reconcile against.
- **Spending in the final 30 days before the general election**: a time-window metric that forces
  a decision about which date counts.

## YAML patterns (tested with dbt 1.12.7 and MetricFlow 0.214)

Put each metric under `metrics:` on the model, with the same `config.meta` governance block
as the existing metrics. Set `drafted_by: human` for metrics you write yourself.

```yaml
# Simple metric with a filter on the expenditure itself
- name: example_support_spending
  label: Example support spending
  type: simple
  agg: sum
  expr: amount
  filter: "{{ Dimension('independent_expenditure__support_oppose') }} = 'support'"

# Simple metric filtered through a join (the spender's committee type)
- name: example_hybrid_pac_spending
  label: Example hybrid PAC spending
  type: simple
  agg: sum
  expr: amount
  filter: "{{ Dimension('committee__committee_category') }} = 'hybrid_pac'"

# Distinct count
- name: example_candidates_targeted
  label: Example candidates targeted
  type: simple
  agg: count_distinct
  expr: candidate_id

# Ratio. Build the numerator as its own metric that adds 0 for rows that don't qualify,
# so a slice with spending but no opposing spending shows 0 instead of a blank.
# (A filtered numerator returned blanks there, and without an alias it returned 1.0.)
- name: example_opposing_amount
  label: Example opposing amount
  type: simple
  agg: sum
  expr: "case when support_oppose = 'oppose' then amount else 0 end"

- name: example_oppose_share
  label: Example oppose share
  type: ratio
  numerator: example_opposing_amount
  denominator: total_independent_expenditures
```

Everything you can filter or group by: run `mf list dimensions --metrics total_independent_expenditures`
from the `fec_semantic` folder.

## After writing a metric

1. `dbt parse`, then `python scripts/check_governance.py` until it passes.
2. Query it with `mf query` and check it against its known answer.
3. Only then sign it: `python scripts/sign.py sign metric:<name> --signer <you>`. A metric that
   filters or groups through `committee__` or `candidate__` also needs `dim_committees` or
   `dim_candidates` signed before the AI can use it.
