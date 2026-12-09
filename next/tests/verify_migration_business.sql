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

DO $$
BEGIN
 IF NOT EXISTS (
   SELECT 1 FROM saures_pilot.partner_photos WHERE id=987654 AND report_id=987654
     AND mime='image/png' AND encode(content,'hex')='89504e470d0a1a0a0000000d4948445200000001000000010804000000b51c0c020000000b4944415478da63fcff1f0003030200efa37f690000000049454e44ae426082'
 ) OR NOT EXISTS (
   SELECT 1 FROM saures_pilot.call_audio WHERE call_id=1 AND mime='audio/wav'
     AND sha256='c4450004957cf0b9d54e9c3483278c699502bd8ade43327dd68fb29789e9b2ab' AND encode(pg_catalog.sha256(content),'hex')=sha256
 ) THEN RAISE EXCEPTION 'Migrated attachment bytes or metadata differ from the synthetic source'; END IF;
END $$;

DO $$
BEGIN
 IF NOT EXISTS (
   SELECT 1 FROM saures_pilot.exchange_events WHERE id=987654 AND event_key='DEMO exchange'
     AND payload='{"событие":"сверка"}' AND status='error' AND attempts=3 AND order_id=1
 ) OR NOT EXISTS (
   SELECT 1 FROM saures_pilot.unf_links l
     JOIN saures_pilot.unf_commands c ON c.order_id=l.local_id
     JOIN saures_pilot.unf_finance f ON f.order_id=c.order_id
     CROSS JOIN saures_pilot.unf_demo_seq s
     WHERE l.kind='order' AND l.local_id=1 AND l.external_id='SIM-ORDER-987654' AND l.revision=2
       AND c.id=987654 AND c.status='pending' AND c.attempts=0 AND c.payload='{"заказ":1}'
       AND f.invoice_number='SIM-INVOICE-987654' AND f.paid=1200 AND f.realized=1000
       AND s.id=987654 AND s.kind='order'
 ) OR NOT EXISTS (
   SELECT 1 FROM saures_pilot.unf_events WHERE id=987654 AND digest='digest-original' AND status='done'
 ) OR NOT EXISTS (
   SELECT 1 FROM saures_pilot.local_notification_reads WHERE user_id=2 AND kind='task'
     AND source_id=1 AND revision='DEMO revision'
 ) OR NOT EXISTS (
   SELECT 1 FROM saures_pilot.local_quote_revisions WHERE source_id=987654 AND new_id=987655
     AND request_hash='DEMO quote hash'
 ) OR NOT EXISTS (
   SELECT 1 FROM saures_pilot.customer_ticket_receipts r JOIN saures_pilot.client_accounts a ON a.id=r.account_id
     JOIN saures_pilot.service_tickets t ON t.id=r.ticket_id AND t.client_id=a.client_id
     WHERE r.request_key='DEMO receipt' AND r.payload_hash='DEMO payload hash' AND a.active=1
 ) THEN RAISE EXCEPTION 'Migrated exchange or customer history differs from the synthetic source'; END IF;
END $$;

DO $$
BEGIN
 IF NOT EXISTS (
   SELECT 1 FROM saures_pilot.legacy_client_details WHERE id=1 AND phone='+70000000001'
     AND email='legacy-profile@example.invalid' AND address='DEMO адрес' AND region='DEMO регион'
     AND source='DEMO источник' AND notes='DEMO примечание' AND inn='0000000000' AND kpp='000000000'
 ) OR NOT EXISTS (
   SELECT 1 FROM saures_pilot.legacy_dealer_details WHERE id=1 AND messenger='demo-dealer'
     AND website='https://example.invalid/dealer'
 ) OR NOT EXISTS (
   SELECT 1 FROM saures_pilot.legacy_call_details WHERE id=1 AND phone='+70000000002'
     AND phone_key='70000000002' AND proposal='{"тип":"DEMO"}' AND result='{"результат":"DEMO"}'
 ) THEN RAISE EXCEPTION 'Migrated contacts or call details differ from the synthetic source'; END IF;
END $$;
