-- materialized: table
-- Facility dimension.
select * from {{ ref('stg_facilities') }}
