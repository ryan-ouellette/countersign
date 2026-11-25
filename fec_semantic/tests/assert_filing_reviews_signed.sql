{{ config(severity = 'warn') }}
-- Warns while any review in seeds/filing_reviews.csv is unsigned.
-- Proposed exclusions still apply, but they are not countersigned until reviewed_by and reviewed_on are filled.
select file_num, transaction_id, decision, reason, proposed_by
from {{ ref('filing_reviews') }}
where reviewed_by is null or reviewed_on is null
