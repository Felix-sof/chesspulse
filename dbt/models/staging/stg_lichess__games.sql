-- Cleaned, renamed, de-duplicated games. One row per game_id.
with source as (
    select * from {{ source('lichess', 'silver_games') }}
),

-- Re-ingesting a month must never create duplicates: keep the most recent load per game.
deduplicated as (
    select *
    from source
    qualify row_number() over (partition by game_id order by ingested_at desc) = 1
)

select
    game_id,
    source_month,
    played_at::timestamp                                        as played_at_utc,
    played_at::date                                             as played_date,

    -- Lichess usernames are case-insensitive: lower-case is the stable key.
    lower(white)                                                as white_player_id,
    white                                                       as white_username,
    lower(black)                                                as black_player_id,
    black                                                       as black_username,
    white_title,
    black_title,

    white_elo,
    black_elo,
    white_rating_diff,
    black_rating_diff,

    result,
    case result when '1-0' then 1.0 when '0-1' then 0.0 when '1/2-1/2' then 0.5 end
                                                                as white_score,
    case result when '1-0' then 'white' when '0-1' then 'black' when '1/2-1/2' then 'draw' end
                                                                as winner,
    termination,

    -- Event looks like "Rated Blitz game" or "Rated Blitz tournament https://lichess.org/tournament/<id>"
    lower(regexp_extract(event, '^Rated (\S+)', 1))             as speed,
    case
        when event ilike '%tournament%' then 'arena'
        when event ilike '%swiss%' then 'swiss'
        else 'casual_pairing'
    end                                                         as event_type,
    nullif(regexp_extract(event, '/(?:tournament|swiss)/(\w+)', 1), '')
                                                                as tournament_id,

    eco,
    opening                                                     as opening_name,
    time_control,
    base_seconds,
    increment_seconds,

    ply_count,
    has_clock,
    has_eval,
    ingested_at
from deduplicated
