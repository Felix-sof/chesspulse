-- One row per (ECO code, opening name) as Lichess labels it.
-- "Sicilian Defense: Najdorf Variation" -> family "Sicilian Defense", variation "Najdorf Variation"
with openings as (
    select distinct eco, opening_name
    from {{ ref('stg_lichess__games') }}
)

select
    md5(coalesce(eco, '') || '|' || coalesce(opening_name, ''))     as opening_id,
    eco,
    left(eco, 1)                                                    as eco_volume,
    case left(eco, 1)
        when 'A' then 'Flank openings'
        when 'B' then 'Semi-open games'
        when 'C' then 'Open games & French'
        when 'D' then 'Closed & semi-closed games'
        when 'E' then 'Indian defenses'
        else 'Unknown'
    end                                                             as eco_volume_name,
    opening_name,
    trim(split_part(opening_name, ':', 1))                          as opening_family,
    nullif(trim(split_part(opening_name, ':', 2)), '')              as opening_variation
from openings
