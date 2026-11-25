-- One-row reconciliation from the raw FEC file to the fact table:
-- what the amendment rule removed, what reviewed exclusions removed, and what is left.
-- Use it for the site's methodology note and when comparing totals with fec.gov.

with raw_side as (
    select count(*) as raw_rows, sum(amount) as raw_amount
    from {{ ref('stg_fec__independent_expenditures') }}
),

current_side as (
    select count(*) as current_rows, sum(amount) as current_amount
    from {{ ref('int_ie__current_filings') }}
),

kept_side as (
    select count(*) as kept_rows, sum(amount) as kept_amount
    from {{ ref('fct_independent_expenditures') }}
)

select
    raw_rows,
    raw_rows - current_rows          as rows_from_superseded_filings,
    current_rows - kept_rows         as rows_excluded_after_review,
    kept_rows,
    raw_amount,
    raw_amount - current_amount      as amount_from_superseded_filings,
    current_amount - kept_amount     as amount_excluded_after_review,
    kept_amount,
    current_timestamp                as audited_at
from raw_side, current_side, kept_side
