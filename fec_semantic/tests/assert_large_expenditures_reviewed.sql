-- Fails if any single expenditure at or above the review threshold (var large_expenditure_review_threshold)
-- has not been reviewed. To clear it, add the filing to seeds/filing_reviews.csv with decision
-- keep (it is real) or exclude (it is not), plus a reason and your sign-off.
select
    f.file_num,
    f.transaction_id,
    f.spender_name_reported,
    f.candidate_name_reported,
    f.amount
from {{ ref('fct_independent_expenditures') }} as f
where f.amount >= {{ var('large_expenditure_review_threshold') }}
  and not exists (
      select 1
      from {{ ref('filing_reviews') }} as r
      where r.decision = 'keep'
        and r.file_num = f.file_num
        and (r.transaction_id is null or r.transaction_id = f.transaction_id)
  )
