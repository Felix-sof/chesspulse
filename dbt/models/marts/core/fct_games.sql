-- Fact table. Grain: one rated game. Foreign keys point to the dim_* tables.
with games as (
    select * from {{ ref('stg_lichess__games') }}
),

openings as (
    select opening_id, eco, opening_name from {{ ref('dim_openings') }}
)

select
    g.game_id,

    -- keys
    g.played_date                                                   as date_day,
    g.white_player_id,
    g.black_player_id,
    o.opening_id,
    g.time_control,
    g.tournament_id,

    -- context
    g.played_at_utc,
    hour(g.played_at_utc)                                           as hour_utc,
    g.speed,
    g.event_type,
    g.termination,
    g.source_month,

    -- ratings
    g.white_elo,
    g.black_elo,
    (g.white_elo + g.black_elo) / 2.0                               as avg_elo,
    g.white_elo - g.black_elo                                       as elo_diff,
    -- 200-point bands on the average rating: 1400 means [1400, 1600)
    (floor((g.white_elo + g.black_elo) / 2.0 / 200) * 200)::int     as elo_band,
    -- Elo-formula expectation for white; compare with white_score to measure "upsets"
    1 / (1 + pow(10, (g.black_elo - g.white_elo) / 400.0))          as white_expected_score,
    g.white_rating_diff,
    g.black_rating_diff,

    -- outcome
    g.result,
    g.winner,
    g.white_score,

    -- game shape
    g.ply_count,
    g.has_clock,
    g.has_eval
from games g
left join openings o
    on g.eco is not distinct from o.eco
   and g.opening_name is not distinct from o.opening_name
