-- Dimension: one row per FEC candidate ID in the loaded cycle, with codes decoded into plain language.
-- Candidate names, party, office and state come from this one governed source, not from whatever
-- each filer typed on an expenditure report.

select
    candidate_id,
    candidate_name,
    party_code,

    -- GOVERNANCE DECISION: DFL (Minnesota's Democratic-Farmer-Labor Party) is the state affiliate
    -- of the Democratic Party, so it is grouped with Democratic. Every other code is "Other or none".
    case
        when party_code in ('DEM', 'DFL') then 'Democratic'
        when party_code = 'REP' then 'Republican'
        else 'Other or none'
    end as party,

    case office_code
        when 'H' then 'House'
        when 'S' then 'Senate'
        when 'P' then 'President'
    end as office,
    state,
    district,

    case incumbent_challenger_code
        when 'I' then 'incumbent'
        when 'C' then 'challenger'
        when 'O' then 'open seat'
    end as incumbent_challenger,

    case candidate_status_code
        when 'C' then 'statutory candidate'
        when 'F' then 'statutory candidate for future election'
        when 'N' then 'not yet a statutory candidate'
        when 'P' then 'statutory candidate in prior cycle'
    end as candidate_status,

    election_year,
    principal_campaign_committee_id
from {{ ref('stg_fec__candidates') }}
