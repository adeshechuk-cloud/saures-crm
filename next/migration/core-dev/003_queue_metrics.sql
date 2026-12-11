REVOKE ALL ON SCHEMA saures_core_dev FROM PUBLIC;
REVOKE ALL ON ALL TABLES IN SCHEMA saures_core_dev FROM PUBLIC;
REVOKE ALL ON ALL FUNCTIONS IN SCHEMA saures_core_dev FROM PUBLIC;

CREATE VIEW saures_core_dev.queue_metrics AS
 SELECT state, count(*) AS events,
   COALESCE(extract(epoch FROM clock_timestamp() - min(occurred_at)), 0) AS oldest_age_seconds
 FROM saures_core_dev.outbox
 GROUP BY state;
