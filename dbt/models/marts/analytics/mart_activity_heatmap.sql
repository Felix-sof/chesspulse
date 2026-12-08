-- Q: When do people play? Day of week x hour of day (UTC).
select
    f.speed,
    f.elo_band,
    d.iso_day_of_week,
    d.day_name,
    f.hour_utc,
    count(*)                    as games
from {{ ref('fct_games') }} f
join {{ ref('dim_dates') }} d using (date_day)
group by f.speed, f.elo_band, d.iso_day_of_week, d.day_name, f.hour_utc
