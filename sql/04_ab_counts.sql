-- Users and conversions per test arm. A conversion is the test's metric event
-- happening at or after the moment the user was assigned.
SELECT
  a.experiment,
  a.variant,
  COUNT(*) AS users,
  SUM(CASE WHEN EXISTS (
        SELECT 1 FROM events e
        WHERE e.user_id = a.user_id
          AND e.event_name = x.metric_event
          AND e.occurred_at >= a.assigned_at) THEN 1 ELSE 0 END) AS conversions,
  CAST(MAX(a.assigned_at) AS INTEGER) AS last_assigned
FROM assignments a
JOIN experiments x ON x.name = a.experiment
GROUP BY a.experiment, a.variant
ORDER BY a.experiment, a.variant;
