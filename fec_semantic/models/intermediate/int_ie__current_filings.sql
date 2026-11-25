-- Rows from the current version of each filing, before any review-based exclusions.
--
-- GOVERNANCE DECISION (certify this before trusting any total):
--   The FEC file keeps rows from original filings after they are amended, so raw sums double count.
--   Rule used here: follow each amendment's prev_file_num back to the original filing, treat that
--   whole chain as one report, and keep only the rows from the most recent filing in the chain
--   (latest receipt date, then highest file number). This assumes an amendment restates the whole
--   report, which is how FEC electronic amendments work.
--   See models/utilities/audit_ie_reconciliation for how many rows and dollars this removes.

with recursive

stg as (
    select * from {{ ref('stg_fec__independent_expenditures') }}
),

filings as (
    select
        file_num,
        max(prev_file_num)        as prev_file_num,
        max(filing_received_date) as filing_received_date
    from stg
    group by file_num
),

-- Walk from each filing back through prev_file_num links (depth-capped as a safety net).
walk(file_num, root_file_num, depth) as (
    select file_num, file_num, 0
    from filings
    union all
    select w.file_num, f.prev_file_num, w.depth + 1
    from walk as w
    join filings as f on f.file_num = w.root_file_num
    where f.prev_file_num is not null
      and w.depth < 50
),

chain_roots as (
    select file_num, arg_max(root_file_num, depth) as root_file_num
    from walk
    group by file_num
),

current_filings as (
    select r.file_num
    from chain_roots as r
    join filings as f using (file_num)
    qualify row_number() over (
        partition by r.root_file_num
        order by f.filing_received_date desc nulls last, r.file_num desc
    ) = 1
)

select stg.*
from stg
join current_filings using (file_num)
