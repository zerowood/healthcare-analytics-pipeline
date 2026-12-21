-- materialized: table
-- Patient dimension. Ages are computed at a point in time downstream; no direct identifiers.
with enc as (
    select
        patient_id,
        min(start_date)                                             as first_encounter_date,
        max(start_date)                                             as last_encounter_date,
        count(*)                                                    as total_encounters,
        count(*) filter (where encounter_class = 'inpatient')       as total_inpatient_stays
    from {{ ref('stg_encounters') }}
    group by patient_id
)

select
    p.patient_id,
    p.birth_date,
    p.sex,
    p.race,
    p.ethnicity,
    p.zip3,
    p.payer,
    enc.first_encounter_date,
    enc.last_encounter_date,
    coalesce(enc.total_encounters, 0)       as total_encounters,
    coalesce(enc.total_inpatient_stays, 0)  as total_inpatient_stays
from {{ ref('stg_patients') }} as p
left join enc using (patient_id)
