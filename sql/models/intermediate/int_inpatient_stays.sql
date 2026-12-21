-- materialized: table
-- One row per inpatient stay for a known patient, with the next admission
-- for the same patient and the 30-day readmission flag.
with stays as (
    select e.*
    from {{ ref('stg_encounters') }} as e
    inner join {{ ref('stg_patients') }} as p using (patient_id)
    where e.encounter_class = 'inpatient'
),

sequenced as (
    select
        *,
        lead(start_ts) over (partition by patient_id order by start_ts, encounter_id)
            as next_admit_ts,
        lead(encounter_id) over (partition by patient_id order by start_ts, encounter_id)
            as next_encounter_id
    from stays
)

select
    encounter_id,
    patient_id,
    facility_id,
    start_ts                                                    as admit_ts,
    end_ts                                                      as discharge_ts,
    start_date                                                  as admit_date,
    end_date                                                    as discharge_date,
    round(duration_days, 2)                                     as length_of_stay_days,
    primary_dx_code,
    dx_category                                                 as admission_dx_category,
    discharge_disposition,
    payer,
    next_encounter_id,
    date_diff('day', end_date, cast(next_admit_ts as date))     as days_to_next_admission,
    coalesce(
        date_diff('day', end_date, cast(next_admit_ts as date)) between 0 and 30, false
    )                                                           as readmitted_30d
from sequenced
