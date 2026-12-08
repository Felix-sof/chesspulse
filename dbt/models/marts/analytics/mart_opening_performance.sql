-- Q: Which openings are popular, and how do they score for white, by speed and rating?
select
    f.speed,
    f.elo_band,
    o.opening_family,
    any_value(o.eco_volume_name)                        as eco_volume_name,
    count(*)                                            as games,
    count(*) filter (where f.winner = 'white')          as white_wins,
    count(*) filter (where f.winner = 'draw')           as draws,
    count(*) filter (where f.winner = 'black')          as black_wins,
    sum(f.white_score)                                  as white_score_sum,
    sum(f.ply_count)                                    as ply_count_sum
from {{ ref('fct_games') }} f
join {{ ref('dim_openings') }} o using (opening_id)
group by f.speed, f.elo_band, o.opening_family
