#!/bin/sh
# Locally exercise the opt-in synthetic worker without enabling a transport.
set -eu
db() { docker compose -f compose.yaml exec -T db psql -X -qAt -v ON_ERROR_STOP=1 -U saures_stage_admin -d saures_demo "$@"; }
db <<'SQL'
DO $verify$
BEGIN
 IF has_schema_privilege('saures_demo', 'saures_core_dev', 'CREATE')
    OR has_table_privilege('saures_demo', 'saures_core_dev.migration_history', 'SELECT,INSERT,UPDATE,DELETE')
    OR has_table_privilege('saures_demo', 'saures_core_dev.outbox', 'SELECT,INSERT,UPDATE,DELETE')
    OR has_table_privilege('saures_demo', 'saures_core_dev.consumer_receipt', 'SELECT,INSERT,UPDATE,DELETE')
    OR has_table_privilege('saures_demo', 'saures_core_dev.runtime_projection', 'INSERT,UPDATE,DELETE')
    OR has_function_privilege('saures_demo', 'saures_core_dev.claim_unfenced(uuid,boolean)', 'EXECUTE')
    OR has_function_privilege('saures_demo', 'saures_core_dev.replay(uuid)', 'EXECUTE')
    OR has_schema_privilege('saures_stage_backup', 'saures_core_dev', 'USAGE')
    OR NOT has_function_privilege('saures_demo', 'saures_core_dev.write_runtime_projection(uuid,uuid,bigint,integer)', 'EXECUTE')
    OR NOT EXISTS (SELECT 1 FROM pg_namespace WHERE nspname='saures_core_dev' AND nspowner='saures_stage_owner'::regrole)
 THEN RAISE EXCEPTION 'Unexpected staging Core ACL'; END IF;
END
$verify$;
SQL
pair="$(db -c "SELECT gen_random_uuid(),gen_random_uuid();")"
internal="${pair%|*}"
external="${pair#*|}"
db <<SQL
INSERT INTO saures_core_dev.outbox
(event_id,event_type,schema_version,aggregate_id,aggregate_version,correlation_id,payload,delivery)
VALUES
('$internal','core.synthetic.projection',1,'closed-stage',1,'$internal','{}','internal'),
('$external','core.synthetic.projection',1,'closed-stage',1,'$external','{}','external');
SQL
for delay in 1 1 1 1 1 1 1 1 1 1; do
  result="$(db -c "SELECT state FROM saures_core_dev.outbox WHERE event_id='$internal';")"
  [ "$result" != done ] || break
  sleep "$delay"
done
[ "$result" = done ]
[ "$(db -c "SELECT state FROM saures_core_dev.outbox WHERE event_id='$external';")" = pending ]
[ "$(db -c "SELECT count(*) FROM saures_core_dev.runtime_projection WHERE event_id='$internal';")" = 1 ]
[ "$(db -c "SELECT count(*) FROM saures_core_dev.consumer_receipt WHERE event_id='$internal';")" = 1 ]
db -c 'SET ROLE saures_demo; SELECT state, events FROM saures_core_dev.queue_metrics ORDER BY state;'
printf '%s\n' 'Staged Core ACL, projection, receipt and external dispatch denial passed'
