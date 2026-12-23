-- The same funnel split by acquisition channel, with the step-to-step rates
-- so you can see where each channel leaks.
SELECT
  channel AS segment,
  COUNT(*) AS signups,
  ROUND(100.0 * SUM(activated) / COUNT(*), 1) AS activate_pct,
  ROUND(100.0 * SUM(trial) / NULLIF(SUM(activated), 0), 1) AS trial_of_active_pct,
  ROUND(100.0 * SUM(paid) / NULLIF(SUM(trial), 0), 1) AS paid_of_trial_pct,
  ROUND(100.0 * SUM(paid) / COUNT(*), 1) AS paid_pct
FROM user_steps
GROUP BY channel
ORDER BY paid_pct DESC;
