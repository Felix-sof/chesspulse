-- Q: Which slices of games behave differently? (serves the dashboard's cross-filter explorer)
--
-- A small pre-aggregated cube: every combination of the explorer's dimensions with additive
-- measures. The browser cross-filters THIS table (~15k rows), never the raw games, so linked
-- brushing stays instant however many millions of games sit in the fact table.
select
    g.speed,
    g.elo_band,
    coalesce(o.opening_family, 'Unknown')   as opening_family,
    g.termination,
    g.winner,
    count(*)                                as games,
    sum(g.white_score)::double              as white_score_sum,
    sum(g.ply_count)                        as ply_count_sum
from {{ ref('fct_games') }} g
left join {{ ref('dim_openings') }} o using (opening_id)
group by all
