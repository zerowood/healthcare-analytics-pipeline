-- materialized: view
-- One row per patient. Standardizes demographics from the raw extract.
select
    patient_id,
    cast(birth_date as date)        as birth_date,
    sex,
    coalesce(race, 'Unknown')       as race,
    coalesce(ethnicity, 'Unknown')  as ethnicity,
    zip3,
    coalesce(payer, 'Unknown')      as payer
from {{ source('raw', 'patients') }}
