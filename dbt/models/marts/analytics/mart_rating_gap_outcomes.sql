-- Q: How reliably does the higher-rated player win, and does reality match the Elo formula?
-- Everything is from the higher-rated player's ("favorite's") point of view.
-- Gaps are bucketed by 50 points, capped at 600 (= "600 or more").
with games as (
    select
        speed,
        elo_band,
        least(floor(abs(elo_diff) / 50) * 50, 600)::int            as rating_gap,
        case when elo_diff > 0 then white_score else 1 - white_score end
                                                                    as favorite_score,
        case when elo_diff > 0 then white_expected_score else 1 - white_expected_score end
                                                                    as favorite_expected_score
    from {{ ref('fct_games') }}
    where elo_diff is not null and elo_diff <> 0
)

select
    speed,
    elo_band,
    rating_gap,
    count(*)                                            as games,
    count(*) filter (where favorite_score = 1)          as favorite_wins,
    count(*) filter (where favorite_score = 0.5)        as draws,
    count(*) filter (where favorite_score = 0)          as upsets,
    sum(favorite_expected_score)                        as expected_score_sum,
    sum(favorite_score)                                 as actual_score_sum
from games
group by speed, elo_band, rating_gap
