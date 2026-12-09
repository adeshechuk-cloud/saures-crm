DO $$
BEGIN
 IF NOT EXISTS (
   SELECT 1 FROM saures_pilot.audit WHERE id=987654 AND user_id IS NULL
     AND action='demo_history' AND entity='orders' AND entity_id=1
     AND detail='{"результат":"проверен"}' AND created='2026-01-03T10:00:00+00:00'
 ) OR NOT EXISTS (
   SELECT 1 FROM saures_pilot.order_history WHERE id=987654 AND order_id=1 AND actor_id=1
     AND action='demo_history' AND detail='{"заказ":"сверен"}' AND created='2026-01-03T10:00:00+00:00'
 ) OR NOT EXISTS (
   SELECT 1 FROM saures_pilot.interactions WHERE id=987654 AND client_id=1 AND author_id=1
     AND kind='Комментарий' AND subject='DEMO история' AND notes='Проверка переноса'
     AND occurred='2026-01-02T10:00:00+00:00' AND created='2026-01-03T10:00:00+00:00'
     AND updated='2026-01-03T10:00:00+00:00'
 ) OR NOT EXISTS (
   SELECT 1 FROM saures_pilot.client_merges m
     JOIN saures_pilot.clients c ON c.id=m.source_id AND c.merged_into=m.target_id
     WHERE m.id=987654 AND m.source_id=987654 AND m.target_id=2
     AND m.actor_id=1 AND m.snapshot='{"источник":987654}' AND m.created='2026-01-03T10:00:00+00:00'
 ) THEN RAISE EXCEPTION 'Migrated history differs from the synthetic source'; END IF;
END $$;
