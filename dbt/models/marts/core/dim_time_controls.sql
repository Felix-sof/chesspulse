-- One row per time control string ("300+3"). Speed follows Lichess' own rule:
-- estimated duration = base + 40 * increment.
with time_controls as (
    select distinct time_control, base_seconds, increment_seconds
    from {{ ref('stg_lichess__games') }}
)

select
    time_control,
    base_seconds,
    increment_seconds,
    base_seconds + 40 * increment_seconds                           as estimated_duration_seconds,
    case
        when base_seconds is null then 'correspondence'
        when base_seconds + 40 * increment_seconds < 30 then 'ultrabullet'
        when base_seconds + 40 * increment_seconds < 180 then 'bullet'
        when base_seconds + 40 * increment_seconds < 480 then 'blitz'
        when base_seconds + 40 * increment_seconds < 1500 then 'rapid'
        else 'classical'
    end                                                             as speed_by_duration
from time_controls
