-- Fails if any raw amount or expenditure date is present but could not be parsed.
-- A failure here means the FEC file format changed; fix parsing before trusting any metric.
select
    file_num,
    transaction_id,
    amount_raw,
    expenditure_date_raw
from {{ ref('stg_fec__independent_expenditures') }}
where (amount_raw is not null and amount is null)
   or (expenditure_date_raw is not null and expenditure_date is null)
