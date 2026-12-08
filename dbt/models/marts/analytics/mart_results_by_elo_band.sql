-- Q: Does white's first-move advantage change with skill level and game speed?
-- Additive measures only (counts/sums): the dashboard can re-aggregate any filter slice
-- and compute rates afterwards, which averaging pre-computed rates would get wrong.
select
    speed,
    elo_band,
    count(*)                                            as games,
    count(*) filter (where winner = 'white')            as white_wins,
    count(*) filter (where winner = 'draw')             as draws,
    count(*) filter (where winner = 'black')            as black_wins,
    sum(ply_count)                                      as ply_count_sum
from {{ ref('fct_games') }}
group by speed, elo_band
