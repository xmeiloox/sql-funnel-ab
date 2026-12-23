-- Signup to paid funnel by signup week (week 1 is days 1 to 7).
SELECT
  'week ' || signup_week AS week,
  COUNT(*) AS signups,
  SUM(activated) AS activated,
  SUM(trial) AS trial,
  SUM(paid) AS paid,
  ROUND(100.0 * SUM(paid) / COUNT(*), 1) AS paid_pct
FROM user_steps
GROUP BY signup_week
ORDER BY signup_week;
