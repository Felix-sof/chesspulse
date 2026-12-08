-- Calendar spanning every day that has games (gaps included, so "0 games" days are visible).
--
-- Completeness: Lichess cuts its monthly files on French server time, not UTC. The
-- 2013-01 file starts 2012-12-31 23:00 UTC and ends 2013-01-31 22:59 UTC, so the last
-- hour(s) of every UTC day D live in the file of D + 1 day's month. A UTC day is complete
-- only when the files for both month(D) and month(D + 1) are loaded. Works for UTC+1 and +2.
with bounds as (
    select min(played_date) as first_day, max(played_date) as last_day
    from {{ ref('stg_lichess__games') }}
),

loaded_months as (
    select distinct source_month from {{ ref('stg_lichess__games') }}
),

days as (
    select unnest(generate_series(first_day, last_day, interval 1 day))::date as date_day
    from bounds
)

select
    d.date_day,
    year(d.date_day)                        as year,
    month(d.date_day)                       as month,
    strftime(d.date_day, '%Y-%m')           as year_month,
    quarter(d.date_day)                     as quarter,
    isodow(d.date_day)                      as iso_day_of_week,
    dayname(d.date_day)                     as day_name,
    isodow(d.date_day) in (6, 7)            as is_weekend,
    strftime(d.date_day, '%Y-%m') in (select source_month from loaded_months)
        and strftime(d.date_day + interval 1 day, '%Y-%m') in (select source_month from loaded_months)
                                            as is_complete_day
from days d
