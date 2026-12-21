-- materialized: view
-- Earliest onset date of each chronic-condition group per patient.
select
    patient_id,
    chronic_group,
    min(onset_date) as first_onset_date
from {{ ref('stg_conditions') }}
where chronic_group is not null
group by patient_id, chronic_group
