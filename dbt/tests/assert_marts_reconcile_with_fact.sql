-- Every additive mart must sum back to the fact table's game count.
-- (rating_gap excludes unrated and equal-rating games by design, so it is checked separately.)
with fact as (select count(*) as n from {{ ref('fct_games') }}),
totals as (
    select 'mart_results_by_elo_band' as mart, sum(games) as n from {{ ref('mart_results_by_elo_band') }}
    union all
    select 'mart_opening_performance', sum(games) from {{ ref('mart_opening_performance') }}
    union all
    select 'mart_activity_heatmap', sum(games) from {{ ref('mart_activity_heatmap') }}
    union all
    select 'mart_daily_activity', sum(games) from {{ ref('mart_daily_activity') }}
    union all
    select 'mart_game_endings', sum(games) from {{ ref('mart_game_endings') }}
    union all
    select 'mart_game_cube', sum(games) from {{ ref('mart_game_cube') }}
)
select totals.mart, totals.n as mart_games, fact.n as fact_games
from totals, fact
where totals.n <> fact.n
