-- The explorer cross-filters mart_game_cube in the browser. Past ~50k rows the page gets
-- heavy, so warn early: the fix is a coarser dimension (e.g. top-N openings + 'Other').
{{ config(severity='warn') }}

select count(*) as cube_rows
from {{ ref('mart_game_cube') }}
having count(*) > 50000
