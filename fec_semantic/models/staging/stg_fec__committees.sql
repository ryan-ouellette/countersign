-- Staging: one row per row in the FEC committee master file. Renames and trims.
-- Code meanings: https://www.fec.gov/campaign-finance-data/committee-master-file-description/
-- and https://www.fec.gov/campaign-finance-data/committee-type-code-descriptions/

select
    nullif(trim(cmte_id), '')                         as committee_id,
    nullif(trim(cmte_nm), '')                         as committee_name,
    upper(nullif(trim(cmte_tp), ''))                  as committee_type_code,
    upper(nullif(trim(cmte_dsgn), ''))                as designation_code,
    upper(nullif(trim(cmte_pty_affiliation), ''))     as party_code,
    upper(nullif(trim(cmte_filing_freq), ''))         as filing_frequency_code,
    upper(nullif(trim(org_tp), ''))                   as organization_type_code,
    nullif(trim(connected_org_nm), '')                as connected_organization,
    upper(nullif(trim(cmte_st), ''))                  as mailing_state,
    nullif(trim(cand_id), '')                         as candidate_id,
    _source_file,
    _loaded_at
from {{ source('fec_raw', 'committees') }}
