{{ config(severity = 'warn') }}
-- Warns when a candidate ID does not look like an FEC ID (H, S or P followed by 8 letters or digits).
-- Malformed IDs would inflate candidates_targeted.
select candidate_id, candidate_name_reported, count(*) as rows_affected
from {{ ref('fct_independent_expenditures') }}
where candidate_id is not null
  and not regexp_matches(candidate_id, '^[HSP][0-9A-Z]{8}$')
group by candidate_id, candidate_name_reported
