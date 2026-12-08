-- Reconciliation: every distinct game in the silver layer must reach the fact table.
-- Returns a row (= failure) if counts differ.
with silver as (
    select count(distinct game_id) as n from {{ source('lichess', 'silver_games') }}
),
gold as (
    select count(*) as n from {{ ref('fct_games') }}
)
select silver.n as silver_games, gold.n as fact_games
from silver, gold
where silver.n <> gold.n
