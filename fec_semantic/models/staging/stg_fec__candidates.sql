-- Staging: one row per row in the FEC candidate master file. Renames, trims and decodes.
-- Code meanings: https://www.fec.gov/campaign-finance-data/candidate-master-file-description/

select
    nullif(trim(cand_id), '')                         as candidate_id,
    nullif(trim(cand_name), '')                       as candidate_name,
    upper(nullif(trim(cand_pty_affiliation), ''))     as party_code,
    try_cast(nullif(trim(cand_election_yr), '') as integer) as election_year,
    upper(nullif(trim(cand_office_st), ''))           as state,
    upper(nullif(trim(cand_office), ''))              as office_code,
    nullif(trim(cand_office_district), '')            as district,
    upper(nullif(trim(cand_ici), ''))                 as incumbent_challenger_code,
    upper(nullif(trim(cand_status), ''))              as candidate_status_code,
    nullif(trim(cand_pcc), '')                        as principal_campaign_committee_id,
    _source_file,
    _loaded_at
from {{ source('fec_raw', 'candidates') }}
