{#- Generic test: the given columns together identify a row (the model's grain).
    NULLs count as a value, so (blitz, NULL band) twice is a duplicate. -#}
{% test unique_combination(model, columns) %}
select {{ columns | join(', ') }}, count(*) as n
from {{ model }}
group by {{ columns | join(', ') }}
having count(*) > 1
{% endtest %}
