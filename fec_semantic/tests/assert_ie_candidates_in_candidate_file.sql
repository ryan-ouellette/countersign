{{ config(severity = 'warn') }}
-- Warns when an expenditure names a candidate ID that is not in the candidate master file
-- for the loaded cycle. Those rows count in totals but have no official name, party or office,
-- so they drop out of anything filtered or grouped by candidate__ dimensions.
select
    f.candidate_id,
    f.candidate_name_reported,
    count(*)      as n_rows,
    sum(f.amount) as amount
from {{ ref('fct_independent_expenditures') }} as f
left join {{ ref('dim_candidates') }} as c
    on c.candidate_id = f.candidate_id
where f.candidate_id is not null
  and c.candidate_id is null
group by 1, 2
