-- materialized: table
-- Monthly 30-day readmission rates by facility, for BI dashboards.
select
    r.facility_id,
    f.facility_name,
    f.facility_type,
    r.discharge_month,
    count(*)                                        as index_discharges,
    sum(r.readmitted_30d)                           as readmissions_30d,
    round(avg(r.readmitted_30d), 4)                 as readmission_rate_30d,
    round(avg(r.length_of_stay_days), 2)            as avg_length_of_stay_days
from {{ ref('fct_readmissions') }} as r
inner join {{ ref('dim_facility') }} as f using (facility_id)
where r.is_eligible_index
group by all
