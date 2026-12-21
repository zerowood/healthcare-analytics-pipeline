-- materialized: table
-- Encounter fact table at encounter grain, limited to known patients and facilities.
select
    e.encounter_id,
    e.patient_id,
    e.facility_id,
    e.encounter_class,
    e.start_ts,
    e.end_ts,
    e.start_date,
    date_trunc('month', e.start_date)   as start_month,
    e.duration_days,
    e.primary_dx_code,
    e.dx_category,
    e.discharge_disposition,
    e.payer
from {{ ref('stg_encounters') }} as e
inner join {{ ref('dim_patient') }} as p using (patient_id)
inner join {{ ref('dim_facility') }} as f using (facility_id)
