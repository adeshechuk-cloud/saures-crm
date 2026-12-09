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
