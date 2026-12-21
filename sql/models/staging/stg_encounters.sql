-- materialized: view
-- One row per encounter, with derived dates and a clinical grouping of the primary diagnosis.
select
    encounter_id,
    patient_id,
    facility_id,
    encounter_class,
    start_ts,
    end_ts,
    cast(start_ts as date)                                  as start_date,
    cast(end_ts as date)                                    as end_date,
    date_diff('minute', start_ts, end_ts) / 1440.0          as duration_days,
    primary_dx_code,
    case left(primary_dx_code, 3)
        when 'I50' then 'heart_failure'
        when 'J44' then 'copd'
        when 'J18' then 'pneumonia'
        when 'A41' then 'sepsis'
        when 'I21' then 'acute_mi'
        when 'N39' then 'uti'
        when 'K35' then 'surgical'
        when 'S72' then 'hip_fracture'
        else 'other'
    end                                                     as dx_category,
    discharge_disposition,
    payer
from {{ source('raw', 'encounters') }}
