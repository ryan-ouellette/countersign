{{ config(severity = 'warn') }}
-- Warns when an expenditure's spender ID is not in the committee master file.
-- Those rows count in totals but have no committee type, party or official name,
-- so they drop out of anything filtered or grouped by committee__ dimensions.
select
    f.spender_id,
    f.spender_name_reported,
    count(*)      as n_rows,
    sum(f.amount) as amount
from {{ ref('fct_independent_expenditures') }} as f
left join {{ ref('dim_committees') }} as c
    on c.committee_id = f.spender_id
where c.committee_id is null
group by 1, 2
