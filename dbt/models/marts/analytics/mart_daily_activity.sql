-- Q: How does volume develop over time? Zero-filled: every calendar day x speed x band
-- that exists, so "no games that day" shows as 0 instead of a missing point.
with daily as (
    select date_day, speed, elo_band, count(*) as games
    from {{ ref('fct_games') }}
    group by date_day, speed, elo_band
),

slices as (select distinct speed, elo_band from {{ ref('fct_games') }})

select
    d.date_day,
    d.year_month,
    d.is_complete_day,
    s.speed,
    s.elo_band,
    coalesce(daily.games, 0)            as games
from {{ ref('dim_dates') }} d
cross join slices s
left join daily
    on daily.date_day = d.date_day
   and daily.speed = s.speed
   and daily.elo_band is not distinct from s.elo_band
