INSERT INTO audit VALUES (987654,NULL,'demo_history','orders',1,'{"результат":"проверен"}','2026-01-03T10:00:00+00:00');
INSERT INTO order_history VALUES (987654,1,1,'demo_history','{"заказ":"сверен"}','2026-01-03T10:00:00+00:00');
INSERT INTO interactions VALUES (987654,1,'Комментарий','DEMO история','Проверка переноса','2026-01-02T10:00:00+00:00',1,'2026-01-03T10:00:00+00:00','2026-01-03T10:00:00+00:00');
INSERT INTO clients(id,name,kind,city,status,owner_id,created,updated,merged_into)
VALUES (987654,'DEMO объединённый клиент','Физлицо','','Активный',1,'2026-01-03T10:00:00+00:00','2026-01-03T10:00:00+00:00',2);
INSERT INTO client_merges VALUES (987654,987654,2,'{"источник":987654}',1,'2026-01-03T10:00:00+00:00');
INSERT INTO local_projects VALUES (987654,5,'DEMO объект','B2B','Согласование',2,'2026-03-01','Этап проверен',4,'2026-01-03T10:00:00+00:00','2026-01-03T10:00:00+00:00');
INSERT INTO local_project_deals VALUES (987654,1);
INSERT INTO local_training_events VALUES (987654,'DEMO обучение','2026-03-01','Учебный зал',20,'Завершено',3,'2026-01-03T10:00:00+00:00','2026-01-03T10:00:00+00:00');
INSERT INTO local_training_people VALUES (987654,987654,1,'DEMO участник','demo участник','Инженер','Присутствовал',1,2,'2026-01-03T10:00:00+00:00','2026-01-03T10:00:00+00:00');
INSERT INTO local_price_columns VALUES (1,NULL,0,9007199254740993,4);
INSERT INTO local_dealer_terms VALUES (1,3,2);
INSERT INTO local_dealer_prices VALUES (1,1,NULL,3),(1,2,0,4);

INSERT INTO partner_reports VALUES (987654,1,1,1,'DEMO материалы','',0,0,'Полностью','2026-01-03T10:00:00+00:00');
INSERT INTO partner_photos VALUES (987654,987654,'image/png',X'89504e470d0a1a0a0000000d4948445200000001000000010804000000b51c0c020000000b4944415478da63fcff1f0003030200efa37f690000000049454e44ae426082');
INSERT INTO call_audio VALUES (1,'audio/mpeg','364c131c17af7ed4512160a1a04b955300d50d1da18aab0e343b3b2f0192e379',X'49443304000000000000');

INSERT INTO exchange_events VALUES (987654,'DEMO exchange','hash-original','{"событие":"сверка"}','error','DEMO error',1,3,'2026-01-03T10:00:00+00:00','2026-01-04T10:00:00+00:00');
INSERT INTO unf_demo_seq VALUES (987654,'order');
INSERT INTO unf_links VALUES ('order',1,'SIM-ORDER-987654',2);
INSERT INTO unf_commands VALUES (987654,1,'export_order','{"заказ":1}','pending','','',0,'2026-01-03T10:00:00+00:00','2026-01-04T10:00:00+00:00');
INSERT INTO unf_events VALUES (987654,'DEMO unf','digest-original','done','','2026-01-03T10:00:00+00:00','2026-01-04T10:00:00+00:00');
INSERT INTO unf_finance VALUES (1,'SIM-INVOICE-987654',1200,1000,'2026-01-04T10:00:00+00:00');
INSERT INTO local_notification_reads VALUES (2,'task',1,'DEMO revision','2026-01-03T10:00:00+00:00');
INSERT INTO quotes(id,deal_id,version,client_snapshot,title,tier,total,valid_until,terms,status,owner_id,created,updated) VALUES
 (987654,1,1,'DEMO клиент','DEMO КП','retail',10000,'2026-12-01','','Готово',2,'2026-01-03T10:00:00+00:00','2026-01-03T10:00:00+00:00'),
 (987655,1,2,'DEMO клиент','DEMO КП v2','retail',10000,'2026-12-01','','Готово',2,'2026-01-04T10:00:00+00:00','2026-01-04T10:00:00+00:00');
INSERT INTO quote_items VALUES
 (987654,987654,1,'DEMO','Демо',1,10000,0,10000),
 (987655,987655,1,'DEMO','Демо',1,10000,0,10000);
INSERT INTO local_quote_revisions VALUES (987654,987655,'DEMO quote hash','2026-01-04T10:00:00+00:00');
INSERT INTO customer_ticket_receipts VALUES (1,'DEMO receipt','DEMO payload hash',1,'2026-01-03T10:00:00+00:00');
