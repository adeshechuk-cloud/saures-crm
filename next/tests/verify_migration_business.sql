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

DO $$
BEGIN
 IF NOT EXISTS (
   SELECT 1 FROM saures_pilot.local_project_deals l
     JOIN saures_pilot.local_projects p ON p.id=l.project_id
     JOIN saures_pilot.deals d ON d.id=l.deal_id AND d.client_id=p.client_id
     WHERE p.id=987654 AND d.id=1 AND p.client_id=5 AND p.title='DEMO объект'
       AND p.stage='Согласование' AND p.sites=2 AND p.notes='Этап проверен' AND p.revision=4
 ) OR NOT EXISTS (
   SELECT 1 FROM saures_pilot.local_training_people p
     JOIN saures_pilot.local_training_events e ON e.id=p.event_id
     WHERE p.id=987654 AND e.id=987654 AND p.dealer_id=1 AND e.capacity=20
       AND e.status='Завершено' AND e.revision=3 AND p.name_key='demo участник'
       AND p.status='Присутствовал' AND p.completion=1 AND p.revision=2
 ) OR NOT EXISTS (
   SELECT 1 FROM saures_pilot.local_price_columns c
     JOIN saures_pilot.local_dealer_prices p ON p.product_id=c.product_id AND p.client_id=1
     JOIN saures_pilot.local_dealer_terms t ON t.client_id=p.client_id
     WHERE c.product_id=1 AND c.col1 IS NULL AND c.col2=0 AND c.col3=9007199254740993
       AND c.revision=4 AND t.column_no=3 AND t.revision=2 AND p.price IS NULL AND p.revision=3
 ) OR NOT EXISTS (
   SELECT 1 FROM saures_pilot.local_dealer_prices WHERE client_id=1 AND product_id=2
     AND price=0 AND revision=4
 ) THEN RAISE EXCEPTION 'Migrated projects, training or prices differ from the synthetic source'; END IF;
END $$;
