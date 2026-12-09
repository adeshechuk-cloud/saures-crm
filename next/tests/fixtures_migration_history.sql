INSERT INTO audit VALUES (987654,NULL,'demo_history','orders',1,'{"результат":"проверен"}','2026-01-03T10:00:00+00:00');
INSERT INTO order_history VALUES (987654,1,1,'demo_history','{"заказ":"сверен"}','2026-01-03T10:00:00+00:00');
INSERT INTO interactions VALUES (987654,1,'Комментарий','DEMO история','Проверка переноса','2026-01-02T10:00:00+00:00',1,'2026-01-03T10:00:00+00:00','2026-01-03T10:00:00+00:00');
INSERT INTO clients(id,name,kind,city,status,owner_id,created,updated,merged_into)
VALUES (987654,'DEMO объединённый клиент','Физлицо','','Активный',1,'2026-01-03T10:00:00+00:00','2026-01-03T10:00:00+00:00',2);
INSERT INTO client_merges VALUES (987654,987654,2,'{"источник":987654}',1,'2026-01-03T10:00:00+00:00');
