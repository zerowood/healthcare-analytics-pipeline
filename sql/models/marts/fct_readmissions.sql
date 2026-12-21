-- materialized: table
-- One row per inpatient discharge (index stay) with point-in-time features and the
-- 30-day readmission label. Feature values only use information available at admission,
-- which prevents target leakage in the model.
--
-- Eligibility (simplified CMS-style definition):
--   * patient discharged alive
--   * a full 30-day follow-up window exists before the end of the data (no right-censoring)
with stays as (
    select * from {{ ref('int_inpatient_stays') }}
),

data_window as (
    select max(start_date) as data_end_date from {{ ref('stg_encounters') }}
),

comorbidity as (
    select
        s.encounter_id,
        count(c.chronic_group)                                              as chronic_condition_count,
        coalesce(max((c.chronic_group = 'diabetes')::int), 0)               as has_diabetes,
        coalesce(max((c.chronic_group = 'heart_failure')::int), 0)          as has_heart_failure,
        coalesce(max((c.chronic_group = 'copd')::int), 0)                   as has_copd,
        coalesce(max((c.chronic_group = 'ckd')::int), 0)                    as has_ckd,
        coalesce(max((c.chronic_group = 'hypertension')::int), 0)           as has_hypertension,
        coalesce(max((c.chronic_group = 'depression')::int), 0)             as has_depression
    from stays as s
    left join {{ ref('int_chronic_conditions') }} as c
        on c.patient_id = s.patient_id
        and c.first_onset_date <= s.admit_date
    group by s.encounter_id
),

prior_inpatient as (
    select s.encounter_id, count(p.encounter_id) as prior_inpatient_365d
    from stays as s
    left join stays as p
        on p.patient_id = s.patient_id
        and p.discharge_ts < s.admit_ts
        and p.discharge_ts >= s.admit_ts - interval 365 day
    group by s.encounter_id
),

prior_ed as (
    select s.encounter_id, count(e.encounter_id) as prior_ed_visits_365d
    from stays as s
    left join {{ ref('stg_encounters') }} as e
        on e.patient_id = s.patient_id
        and e.encounter_class = 'emergency'
        and e.start_ts < s.admit_ts
        and e.start_ts >= s.admit_ts - interval 365 day
    group by s.encounter_id
),

ages as (
    select
        s.encounter_id,
        -- HIPAA Safe Harbor: ages over 89 are aggregated into a single 90+ category.
        least(
            date_diff('year', p.birth_date, s.admit_date)
            - case when strftime(s.admit_date, '%m%d') < strftime(p.birth_date, '%m%d')
                   then 1 else 0 end,
            90
        ) as age_at_admission
    from stays as s
    inner join {{ ref('dim_patient') }} as p using (patient_id)
)

select
    s.encounter_id,
    s.patient_id,
    s.facility_id,
    s.admit_date,
    s.discharge_date,
    date_trunc('month', s.discharge_date)       as discharge_month,
    a.age_at_admission,
    case
        when a.age_at_admission < 45 then '18-44'
        when a.age_at_admission < 65 then '45-64'
        when a.age_at_admission < 75 then '65-74'
        when a.age_at_admission < 85 then '75-84'
        else '85+'
    end                                         as age_band,
    p.sex,
    p.race,
    p.ethnicity,
    s.payer,
    s.length_of_stay_days,
    s.admission_dx_category,
    s.discharge_disposition,
    c.chronic_condition_count,
    c.has_diabetes,
    c.has_heart_failure,
    c.has_copd,
    c.has_ckd,
    c.has_hypertension,
    c.has_depression,
    pi.prior_inpatient_365d,
    pe.prior_ed_visits_365d,
    s.days_to_next_admission,
    s.readmitted_30d::int                       as readmitted_30d,
    (
        s.discharge_disposition <> 'expired'
        and s.discharge_date + interval 30 day <= w.data_end_date
    )                                           as is_eligible_index
from stays as s
inner join {{ ref('dim_patient') }} as p using (patient_id)
inner join ages as a using (encounter_id)
inner join comorbidity as c using (encounter_id)
inner join prior_inpatient as pi using (encounter_id)
inner join prior_ed as pe using (encounter_id)
cross join data_window as w
