-- materialized: view
-- One row per recorded diagnosis, mapped to the chronic-condition groups used as risk factors.
select
    condition_id,
    patient_id,
    code,
    description,
    onset_date,
    case left(code, 3)
        when 'E11' then 'diabetes'
        when 'I50' then 'heart_failure'
        when 'J44' then 'copd'
        when 'N18' then 'ckd'
        when 'I10' then 'hypertension'
        when 'F32' then 'depression'
    end as chronic_group
from {{ source('raw', 'conditions') }}
