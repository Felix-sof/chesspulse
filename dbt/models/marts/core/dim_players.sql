-- One row per player. SCD type 1: we keep the latest username casing, title and rating
-- (historical ratings live on the fact table, per game).
with appearances as (
    select white_player_id as player_id, white_username as username, white_title as title,
           white_elo as elo, played_at_utc
    from {{ ref('stg_lichess__games') }}
    union all
    select black_player_id, black_username, black_title, black_elo, played_at_utc
    from {{ ref('stg_lichess__games') }}
)

select
    player_id,
    arg_max(username, played_at_utc)                                as username,
    arg_max(title, played_at_utc) filter (where title is not null)  as title,
    coalesce(arg_max(title, played_at_utc) filter (where title is not null) = 'BOT', false)
                                                                    as is_bot,
    min(played_at_utc)                                              as first_game_at,
    max(played_at_utc)                                              as last_game_at,
    count(*)                                                        as games_played,
    arg_max(elo, played_at_utc) filter (where elo is not null)      as latest_elo,
    max(elo)                                                        as peak_elo
from appearances
group by player_id
