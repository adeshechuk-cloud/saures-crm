-- Read-only post-import and post-smoke verification. Run only on disposable demo DB.
\set ON_ERROR_STOP on
BEGIN TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY;
SET LOCAL search_path TO saures_pilot, pg_catalog;
DO $$ DECLARE failures text; BEGIN
IF (SELECT value FROM meta WHERE key='mode') IS DISTINCT FROM 'demo' THEN RAISE EXCEPTION 'Demo only'; END IF;
SELECT string_agg(rule, ', ' ORDER BY rule) INTO failures FROM (
 SELECT 'queue_attempt_count' AS rule WHERE EXISTS (SELECT 1 FROM pilot_integration_events e LEFT JOIN (SELECT event_id,count(*) n,min(attempt) lo,max(attempt) hi FROM pilot_integration_attempts GROUP BY event_id) a ON a.event_id=e.id WHERE e.attempts<>coalesce(a.n,0) OR (a.n>0 AND (a.lo<>1 OR a.hi<>a.n)))
 UNION ALL SELECT 'queue_state' WHERE EXISTS (SELECT 1 FROM pilot_integration_events e LEFT JOIN pilot_integration_attempts a ON a.event_id=e.id AND a.attempt=e.attempts WHERE (e.state='queued' AND e.attempts<>0) OR (e.state='retry_wait' AND (e.attempts NOT BETWEEN 1 AND 2 OR a.outcome IS DISTINCT FROM 'transient')) OR (e.state='succeeded' AND a.outcome IS DISTINCT FROM 'ok') OR (e.state='failed' AND NOT coalesce(a.outcome='permanent' OR (a.outcome='transient' AND e.attempts=3),false)))
 UNION ALL SELECT 'bitrix_order_task' WHERE EXISTS (SELECT 1 FROM pilot_bitrix_order_snapshots b JOIN orders o ON o.id=b.order_id JOIN tasks t ON t.id=b.task_id WHERE o.source<>'bitrix' OR o.external_id IS DISTINCT FROM b.external_id OR t.client_id IS DISTINCT FROM o.client_id OR t.owner_id<>o.owner_id)
 UNION ALL SELECT 'telephone_call_task' WHERE EXISTS (SELECT 1 FROM pilot_telephony_calls p JOIN calls c ON c.id=p.call_id LEFT JOIN tasks t ON t.id=p.task_id WHERE c.provider<>'telephony-pilot' OR c.external_id<>p.external_id OR (c.direction='incoming' AND c.outcome='missed' AND p.task_id IS NULL) OR (p.task_id IS NOT NULL AND (t.client_id IS DISTINCT FROM c.client_id OR t.owner_id<>c.owner_id)))
 UNION ALL SELECT 'mail_task' WHERE EXISTS (SELECT 1 FROM pilot_mail_messages m JOIN tasks t ON t.id=m.task_id WHERE t.client_id IS DISTINCT FROM m.client_id OR t.owner_id<>m.owner_id)
 UNION ALL SELECT 'messenger_task' WHERE EXISTS (SELECT 1 FROM pilot_messenger_messages m JOIN tasks t ON t.id=m.task_id WHERE t.client_id IS DISTINCT FROM m.client_id OR t.owner_id<>m.owner_id)
 UNION ALL SELECT 'deal_task' WHERE EXISTS (SELECT 1 FROM deal_tasks l JOIN deals d ON d.id=l.deal_id JOIN tasks t ON t.id=l.task_id WHERE t.client_id IS DISTINCT FROM d.client_id)
 UNION ALL SELECT 'cdek_latest_event' WHERE EXISTS (SELECT 1 FROM pilot_cdek_shipments s LEFT JOIN pilot_cdek_shipment_events e ON e.shipment_ref=s.shipment_ref AND e.revision=s.revision WHERE e.id IS NULL OR e.status<>s.status OR e.payload_hash<>s.payload_hash OR e.observed_at<>s.observed_at OR EXISTS (SELECT 1 FROM pilot_cdek_shipment_events h WHERE h.shipment_ref=s.shipment_ref AND h.revision>s.revision))
 UNION ALL SELECT 'ai_source_owner' WHERE EXISTS (SELECT 1 FROM pilot_ai_reviews r LEFT JOIN calls c ON r.channel='call' AND c.id=r.source_id LEFT JOIN pilot_mail_messages m ON r.channel='mail' AND m.id=r.source_id LEFT JOIN pilot_messenger_messages g ON r.channel='messenger' AND g.id=r.source_id WHERE r.owner_id IS DISTINCT FROM coalesce(c.owner_id,m.owner_id,g.owner_id))
 UNION ALL SELECT 'internal_action_task' WHERE EXISTS (SELECT 1 FROM pilot_internal_actions a JOIN tasks t ON t.id=a.task_id WHERE a.client_id IS DISTINCT FROM t.client_id OR a.owner_id<>t.owner_id)
 UNION ALL SELECT 'internal_deal_task' WHERE EXISTS (SELECT 1 FROM pilot_internal_actions a LEFT JOIN deal_tasks l ON l.task_id=a.task_id AND l.deal_id=a.source_id WHERE a.kind='deal.followup' AND l.task_id IS NULL)
 UNION ALL SELECT 'order_total' WHERE EXISTS (SELECT 1 FROM orders o LEFT JOIN (SELECT order_id,sum(line_total) total FROM order_items GROUP BY order_id) i ON i.order_id=o.id WHERE o.total<>coalesce(i.total,0)+o.delivery_fee)
 UNION ALL SELECT 'quote_total' WHERE EXISTS (SELECT 1 FROM quotes q LEFT JOIN (SELECT quote_id,sum(line_total) total FROM quote_items GROUP BY quote_id) i ON i.quote_id=q.id WHERE q.total<>coalesce(i.total,0))
) checks;
IF failures IS NOT NULL THEN RAISE EXCEPTION 'Integration integrity failure: %',failures; END IF;
END $$;
COMMIT;
SELECT 'integration integrity checks passed' AS result;
