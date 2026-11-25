{# Parse an FEC date string that may arrive as 06-OCT-24, 10/06/2024 or 2024-10-06. Returns a DATE or null. #}
{% macro parse_fec_date(column_name) %}
    cast(coalesce(
        try_strptime(nullif(trim({{ column_name }}), ''), '%d-%b-%y'),
        try_strptime(nullif(trim({{ column_name }}), ''), '%m/%d/%Y'),
        try_strptime(nullif(trim({{ column_name }}), ''), '%Y-%m-%d'),
        try_strptime(nullif(trim({{ column_name }}), ''), '%d-%b-%Y')
    ) as date)
{% endmacro %}
