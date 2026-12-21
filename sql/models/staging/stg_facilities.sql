-- materialized: view
-- One row per facility.
select
    facility_id,
    facility_name,
    facility_type,
    state,
    zip3,
    cast(bed_count as integer) as bed_count
from {{ source('raw', 'facilities') }}
