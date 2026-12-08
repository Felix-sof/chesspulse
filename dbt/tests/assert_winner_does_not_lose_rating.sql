-- Business rule: in Glicko-2 a win can never lower your rating, a loss can never raise it.
-- A violation means we mis-parsed results or rating diffs.
{{ config(severity = 'warn') }}

select game_id, winner, white_rating_diff, black_rating_diff
from {{ ref('fct_games') }}
where (winner = 'white' and (white_rating_diff < 0 or black_rating_diff > 0))
   or (winner = 'black' and (black_rating_diff < 0 or white_rating_diff > 0))
