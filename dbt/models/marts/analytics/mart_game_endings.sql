-- Q: How do games end at each speed? (checkmate/resignation vs. flagging on time)
select
    speed,
    elo_band,
    termination,
    winner,
    count(*)                    as games,
    sum(ply_count)              as ply_count_sum
from {{ ref('fct_games') }}
group by speed, elo_band, termination, winner
