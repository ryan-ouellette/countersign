-- Fact table: one row per independent expenditure, counting each transaction once.
--
-- Built in two governed steps:
--   1. int_ie__current_filings keeps only the latest version of each amended filing.
--   2. Rows set aside in seeds/filing_reviews.csv (decision = exclude) are removed here.
--      Each exclusion carries a reason and must be signed in the sign-off ledger (scripts/sign.py).
-- See models/utilities/audit_ie_reconciliation for the rows and dollars each step removes.
--
-- Candidate and committee attributes (official names, party, office, committee type) live in
-- dim_candidates and dim_committees. The names kept here are only what the filer typed, for
-- rows whose candidate or spender ID is blank or not found in those files.

with current_rows as (
    select * from {{ ref('int_ie__current_filings') }}
),

exclusions as (
    select file_num, transaction_id
    from {{ ref('filing_reviews') }}
    where decision = 'exclude'
),

kept_rows as (
    select c.*
    from current_rows as c
    where not exists (
        select 1
        from exclusions as e
        where e.file_num = c.file_num
          and (e.transaction_id is null or e.transaction_id = c.transaction_id)
    )
)

select
    md5(concat_ws('|',
        cast(file_num as varchar),
        coalesce(transaction_id, ''),
        coalesce(image_number, ''),
        cast(row_number() over (
            partition by file_num, transaction_id, image_number
            order by amount, expenditure_date, candidate_id
        ) as varchar)
    )) as ie_id,

    spender_id,
    candidate_id,
    spender_name   as spender_name_reported,
    candidate_name as candidate_name_reported,

    election_cycle,
    election_type,
    support_oppose,

    amount,
    expenditure_date,
    dissemination_date,
    filing_received_date,

    purpose,
    payee_name,
    file_num,
    transaction_id,
    amendment_indicator,
    image_number
from kept_rows
