-- Dimension: one row per FEC committee or filer ID in the loaded cycle, with codes decoded.
-- Includes non-committee filers (committee type I: individuals and groups that report
-- independent expenditures), so most independent expenditure spenders can be found here.

with committees as (
    select * from {{ ref('stg_fec__committees') }}
),

interest_groups as (
    select committee_id, interest_group
    from {{ ref('committee_interest_groups') }}
)

select
    c.committee_id,
    c.committee_name,
    c.committee_type_code,

    case c.committee_type_code
        when 'C' then 'Communication cost'
        when 'D' then 'Delegate committee'
        when 'E' then 'Electioneering communication'
        when 'H' then 'House campaign committee'
        when 'I' then 'Independent expenditor (person or group)'
        when 'N' then 'PAC, nonqualified'
        when 'O' then 'Super PAC (independent expenditure-only)'
        when 'P' then 'Presidential campaign committee'
        when 'Q' then 'PAC, qualified'
        when 'S' then 'Senate campaign committee'
        when 'U' then 'Single-candidate independent expenditure'
        when 'V' then 'Hybrid PAC, nonqualified'
        when 'W' then 'Hybrid PAC, qualified'
        when 'X' then 'Party, nonqualified'
        when 'Y' then 'Party, qualified'
        when 'Z' then 'National party nonfederal account'
    end as committee_type,

    -- GOVERNANCE DECISION: broad categories chosen to line up with the filer types in FEC's
    -- Independent Expenditure Table 1, so totals by category can be reconciled against it.
    case
        when c.committee_type_code = 'O' then 'super_pac'
        when c.committee_type_code in ('V', 'W') then 'hybrid_pac'
        when c.committee_type_code in ('N', 'Q') then 'pac'
        when c.committee_type_code in ('X', 'Y', 'Z') then 'party'
        when c.committee_type_code = 'I' then 'non_committee_filer'
        when c.committee_type_code in ('H', 'S', 'P') then 'candidate_committee'
        else 'other'
    end as committee_category,

    case c.designation_code
        when 'A' then 'authorized by a candidate'
        when 'B' then 'lobbyist/registrant PAC'
        when 'D' then 'leadership PAC'
        when 'J' then 'joint fundraiser'
        when 'P' then 'principal campaign committee'
        when 'U' then 'unauthorized'
    end as designation,

    c.party_code,
    case
        when c.party_code in ('DEM', 'DFL') then 'Democratic'
        when c.party_code = 'REP' then 'Republican'
        else 'Other or none'
    end as party,

    case c.organization_type_code
        when 'C' then 'corporation'
        when 'L' then 'labor organization'
        when 'M' then 'membership organization'
        when 'T' then 'trade association'
        when 'V' then 'cooperative'
        when 'W' then 'corporation without capital stock'
    end as organization_type,

    c.connected_organization,
    c.candidate_id,
    g.interest_group
from committees as c
left join interest_groups as g using (committee_id)
