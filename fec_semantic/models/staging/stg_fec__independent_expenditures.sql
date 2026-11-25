-- Staging: one row per row in the raw FEC file. Renames, trims and types columns.
-- No rows are removed here; amendment handling happens in fct_independent_expenditures.

with source as (
    select * from {{ source('fec_raw', 'independent_expenditures') }}
),

cleaned as (
    select
        nullif(trim(spe_id), '')            as spender_id,
        nullif(trim(spe_nam), '')           as spender_name,
        nullif(trim(cand_id), '')           as candidate_id,
        nullif(trim(cand_name), '')         as candidate_name,
        nullif(trim(can_office), '')        as candidate_office_code,
        nullif(trim(can_office_state), '')  as candidate_state,
        nullif(trim(can_office_dis), '')    as candidate_district,
        nullif(trim(cand_pty_aff), '')      as candidate_party,
        nullif(trim(ele_type), '')          as election_type_code,
        upper(nullif(trim(sup_opp), ''))    as support_oppose_code,

        -- Amounts: keep the raw text too, so a parse failure is visible in tests.
        nullif(trim(exp_amo), '')           as amount_raw,
        try_cast(replace(nullif(trim(exp_amo), ''), ',', '') as decimal(14, 2)) as amount,
        try_cast(replace(nullif(trim(agg_amo), ''), ',', '') as decimal(14, 2)) as aggregate_amount_reported,

        -- Dates: the bulk file uses DD-MON-YY (06-OCT-24); the file description says MM/DD/YYYY.
        -- Try both, plus ISO, so a format change shows up as a failed test instead of silent nulls.
        nullif(trim(exp_date), '')          as expenditure_date_raw,
        {{ parse_fec_date('exp_date') }}    as expenditure_date,
        {{ parse_fec_date('dissem_dt') }}   as dissemination_date,
        {{ parse_fec_date('receipt_dat') }} as filing_received_date,

        nullif(trim(pur), '')               as purpose,
        nullif(trim(pay), '')               as payee_name,
        try_cast(nullif(trim(file_num), '') as bigint)       as file_num,
        try_cast(nullif(trim(prev_file_num), '') as bigint)  as prev_file_num,
        upper(nullif(trim(amndt_ind), ''))  as amendment_indicator,
        nullif(trim(tran_id), '')           as transaction_id,
        nullif(trim(image_num), '')         as image_number,
        try_cast(nullif(trim(fec_election_yr), '') as integer) as election_cycle,

        _source_file,
        _loaded_at
    from source
)

select
    *,
    case support_oppose_code
        when 'S' then 'support'
        when 'O' then 'oppose'
    end as support_oppose,
    case candidate_office_code
        when 'H' then 'House'
        when 'S' then 'Senate'
        when 'P' then 'President'
    end as candidate_office,
    case left(election_type_code, 1)
        when 'P' then 'primary'
        when 'G' then 'general'
        when 'S' then 'special'
        when 'R' then 'runoff'
        when 'C' then 'convention'
        when 'O' then 'other'
        else election_type_code
    end as election_type
from cleaned
