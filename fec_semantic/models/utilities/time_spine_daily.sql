-- Daily calendar MetricFlow uses for time-based queries. Covers every cycle the FEC IE file offers (2010 on).
select cast(range as date) as date_day
from range(date '2009-01-01', date '2031-01-01', interval 1 day)
