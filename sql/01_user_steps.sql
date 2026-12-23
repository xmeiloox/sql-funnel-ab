-- One row per signup with the first time they reached each step.
-- A step only counts if the step before it happened first.
-- The other queries read from this view.
-- Times are day numbers since the sample started (1.5 is noon on day 1), so week 1 is days 1 to 7.
DROP VIEW IF EXISTS user_steps;
CREATE VIEW user_steps AS
WITH firsts AS (
  SELECT
    u.user_id,
    u.channel,
    u.company_size,
    CAST((u.signed_up_at - 1) / 7 AS INTEGER) + 1 AS signup_week,
    MIN(CASE WHEN e.event_name = 'activated' THEN e.occurred_at END) AS activated_at,
    MIN(CASE WHEN e.event_name = 'trial_started' THEN e.occurred_at END) AS trial_at,
    MIN(CASE WHEN e.event_name = 'paid' THEN e.occurred_at END) AS paid_at
  FROM users u
  LEFT JOIN events e ON e.user_id = u.user_id
  GROUP BY u.user_id
)
SELECT
  user_id, channel, company_size, signup_week,
  activated_at IS NOT NULL AS activated,
  (activated_at IS NOT NULL AND trial_at >= activated_at) AS trial,
  (activated_at IS NOT NULL AND trial_at >= activated_at AND paid_at >= trial_at) AS paid
FROM firsts;
