-- Initial content only, for the explicitly confirmed owned DEMO cluster.
-- The launcher supplies the random ownership marker in the SAME transaction.
-- No real person, contact endpoint, credentials, delivery, price or inventory.
DO $seed$
DECLARE
  tok text := current_setting('saures.local_demo_seed_token', true);
  tbl text; nonempty boolean; item record; c bigint; l bigint; d bigint; t bigint;
  old_stage bigint; new_stage bigint;
  client_ids bigint[] := ARRAY[]::bigint[];
  lead_ids bigint[] := ARRAY[]::bigint[];
  stamp text := to_char(CURRENT_TIMESTAMP AT TIME ZONE 'UTC','YYYY-MM-DD"T"HH24:MI:SS.MS"Z"');
  due text; target text; p text;
BEGIN
  IF current_database() <> 'saures_demo' OR current_user <> 'saures_demo'
    OR inet_server_addr() IS DISTINCT FROM '127.0.0.1'::inet
    OR tok IS NULL OR tok !~ '^[0-9a-f]{64}$'
    OR NOT EXISTS (SELECT 1 FROM saures_pilot.meta WHERE key='mode' AND value='demo')
    OR NOT EXISTS (SELECT 1 FROM saures_pilot.meta WHERE key='owned-local-demo:'||tok AND value='demo')
    OR NOT saures_pilot.auth_restore_ready()
    OR EXISTS (SELECT 1 FROM pg_roles WHERE rolname=current_user AND (rolsuper OR rolcreatedb OR rolcreaterole OR rolreplication OR rolbypassrls))
  THEN RAISE EXCEPTION 'Owned fresh synthetic fixture required'; END IF;
  LOCK TABLE saures_pilot.meta IN EXCLUSIVE MODE;
  IF EXISTS (SELECT 1 FROM saures_pilot.meta WHERE key='r29-business-fixture-v1')
    OR (SELECT count(*) FROM saures_pilot.users) <> 1
    OR NOT EXISTS (SELECT 1 FROM saures_pilot.users WHERE id=1 AND role='admin' AND active=1)
    OR (SELECT count(*) FROM saures_pilot.pilot_credentials) <> 1
    OR NOT EXISTS (SELECT 1 FROM saures_pilot.pilot_credentials WHERE user_id=1 AND login='admin')
    OR EXISTS (SELECT 1 FROM saures_pilot.pilot_sessions)
    OR EXISTS (SELECT 1 FROM saures_pilot.pilot_audit WHERE action<>'credential-bootstrap')
  THEN RAISE EXCEPTION 'Fixture refuses initialized or nonfresh data'; END IF;
  -- Lock every table the fixture will populate/whose emptiness is required.
  -- There is no API process at bootstrap time. Reject any existing content.
  FOREACH tbl IN ARRAY ARRAY['clients','products','leads','deals','tasks','deal_tasks','calls',
    'legacy_client_details','pilot_client_contacts','pilot_client_requisites','interactions',
    'pilot_lead_stage_history','pilot_deal_stage_history','pilot_mail_messages','pilot_messenger_messages',
    'pilot_mail_mappings','pilot_messenger_mappings','pilot_integration_events','pilot_integration_accounts',
    'pilot_mail_send_preparations','pilot_messenger_send_preparations','orders'] LOOP
    EXECUTE format('LOCK TABLE saures_pilot.%I IN EXCLUSIVE MODE',tbl);
    EXECUTE format('SELECT EXISTS(SELECT 1 FROM saures_pilot.%I)',tbl) INTO nonempty;
    IF nonempty THEN RAISE EXCEPTION 'Fixture refuses existing records'; END IF;
  END LOOP;

  FOR item IN SELECT * FROM (VALUES
    (1,'DEMO · УК «Учебный квартал»','Организация','Москва','Активный'),
    (2,'DEMO · ООО «Учебный монтаж»','Организация','Казань','Потенциальный'),
    (3,'DEMO · ТСЖ «Учебное»','Организация','Пермь','Активный'),
    (4,'DEMO · ООО «Демо-Интеграция»','Организация','Екатеринбург','Потенциальный'),
    (5,'DEMO · ООО «Учебный склад»','Организация','Самара','Активный'),
    (6,'DEMO · ТСЖ «Тестовый дом»','Организация','Тула','Неактивный'),
    (7,'DEMO · ИП Учебный партнёр','ИП','Новосибирск','Потенциальный'),
    (8,'DEMO · ООО «Учебный офис»','Организация','Москва','Активный'),
    (9,'DEMO · Частный клиент А','Физлицо','Москва','Потенциальный'),
    (10,'DEMO · Частный клиент Б','Физлицо','Казань','Активный'),
    (11,'DEMO · Частный клиент В','Физлицо','Пермь','Потенциальный'),
    (12,'DEMO · Частный клиент Г','Физлицо','Самара','Приостановлен')
  ) AS v(n,name,kind,city,status) ORDER BY n LOOP
    INSERT INTO saures_pilot.clients(name,kind,city,status,owner_id)
      VALUES(item.name,item.kind,item.city,item.status,1) RETURNING id INTO c;
    client_ids := array_append(client_ids,c);
    INSERT INTO saures_pilot.pilot_client_contacts(client_id,name,position,phone,email,messenger,notes)
      VALUES(c,'DEMO · Контакт '||item.n,CASE WHEN item.kind='Физлицо' THEN '' ELSE 'Ответственный за оборудование' END,'','','','Учебная запись; контактных адресов нет.');
  END LOOP;

  INSERT INTO saures_pilot.products(sku,name,category,retail,dealer,stock,active,description,created,updated) VALUES
    ('DEMO-R1','DEMO · Контроллер Wi-Fi, 4 канала','Контроллеры',490000,350000,12,1,'Синтетический товар и условная цена; не прайс и не остатки SAURES.',stamp,stamp),
    ('DEMO-R5','DEMO · Контроллер Wi-Fi, 8 каналов','Контроллеры',1190000,810000,6,1,'Учебный каталог; условные цена и остатки.',stamp,stamp),
    ('DEMO-N7','DEMO · Контроллер DIN NB-IoT','Контроллеры',990000,690000,8,1,'Учебный каталог; условные цена и остатки.',stamp,stamp),
    ('DEMO-WM','DEMO · Счётчик воды','Учёт воды',150000,110000,40,1,'Учебный каталог; условные цена и остатки.',stamp,stamp),
    ('DEMO-LEAK','DEMO · Датчик протечки','Защита от протечек',55000,40000,35,1,'Учебный каталог; условные цена и остатки.',stamp,stamp),
    ('DEMO-VALVE','DEMO · Электроприводной кран','Защита от протечек',650000,450000,10,1,'Учебный каталог; условные цена и остатки.',stamp,stamp),
    ('DEMO-TEMP','DEMO · Датчик температуры','Датчики',90000,60000,20,1,'Учебный каталог; условные цена и остатки.',stamp,stamp),
    ('DEMO-PSU','DEMO · Блок питания','Комплектующие',99000,70000,15,1,'Учебный каталог; условные цена и остатки.',stamp,stamp);

  FOR item IN SELECT * FROM (VALUES
    (1,1,'Учёт воды в учебном квартале','B2B','Новый'),
    (2,2,'Комплект для монтажной компании','B2B','Квалифицирован'),
    (3,3,'Автоматизация учебного дома','B2B','Конвертирован'),
    (4,4,'Датчики для учебного ИТП','B2B','Отклонён'),
    (5,5,'Контроль температуры склада','B2B','Новый'),
    (6,8,'Учёт ресурсов офиса','B2B','Квалифицирован'),
    (7,9,'Передача показаний воды','Розница','Новый'),
    (8,10,'Защита от протечек квартиры','Розница','Квалифицирован'),
    (9,7,'Условия сотрудничества','Дилеры','Новый'),
    (10,6,'Диспетчеризация учебного дома','ЖКХ','Квалифицирован')
  ) AS v(n,cn,title,pipeline,status) ORDER BY n LOOP
    INSERT INTO saures_pilot.leads(client_id,owner_id,title,pipeline,source,need,status,reason,created,updated)
      VALUES(client_ids[item.cn],1,'DEMO · '||item.title,item.pipeline,'Учебный пример','Синтетическая заявка: '||item.title,'Новый','',stamp,stamp)
      RETURNING id,pipeline_stage_id INTO l,old_stage;
    lead_ids := array_append(lead_ids,l);
    INSERT INTO saures_pilot.pilot_lead_stage_history(record_id,from_stage_id,to_stage_id,actor_id,action) VALUES(l,NULL,old_stage,1,'create');
    IF item.status IN ('Квалифицирован','Отклонён') THEN
      UPDATE saures_pilot.leads SET status=item.status,reason=CASE WHEN item.status='Отклонён' THEN 'DEMO: не подтверждён срок проекта' ELSE '' END WHERE id=l RETURNING pipeline_stage_id INTO new_stage;
      INSERT INTO saures_pilot.pilot_lead_stage_history(record_id,from_stage_id,to_stage_id,actor_id,action) VALUES(l,old_stage,new_stage,1,'move');
    END IF;
  END LOOP;

  FOR item IN SELECT * FROM (VALUES
    (1,1,'Учёт воды: уточнение объекта','B2B','Выявление потребностей',4800000,10,'Уточнить число точек учёта',0,0),
    (2,2,'Подбор контроллеров','B2B','Подбор оборудования',3250000,30,'Сверить список контроллеров',1,0),
    (3,3,'Учебная автоматизация дома','B2B','КП отправлено',14300000,50,'Обсудить учебное предложение',2,3),
    (4,4,'Датчики ИТП: согласование','B2B','Переговоры',7800000,65,'Уточнить условия монтажа',3,0),
    (5,5,'Мониторинг холодильного склада','B2B','Счёт выставлен',5240000,85,'Проверить учебный статус оплаты',4,0),
    (6,6,'Учебная поставка завершена','B2B','Успешна',2900000,100,'',0,0),
    (7,8,'Учебный запрос отклонён','B2B','Проиграна',3800000,0,'',0,0),
    (8,1,'Расширение проекта на следующий период','B2B','Отложена',9500000,20,'Вернуться к учебному проекту',10,0),
    (9,10,'Защита от протечек','Розница','Подбор оборудования',2350000,40,'Согласовать учебный комплект',1,0),
    (10,7,'Дилерский комплект','Дилеры','Переговоры',4500000,65,'Уточнить учебные требования',2,0),
    (11,3,'Диспетчеризация общедомовых счётчиков','ЖКХ','Выявление потребностей',8900000,10,'Подготовить перечень ресурсов',-1,0),
    (12,8,'Учебный проект мониторинга','Проекты','Выявление потребностей',7400000,15,'Согласовать пример ТЗ',5,0)
  ) AS v(n,cn,title,pipeline,stage,amount,probability,next_action,days,lead_n) ORDER BY n LOOP
    due := (CURRENT_DATE+item.days)::text;
    INSERT INTO saures_pilot.deals(client_id,owner_id,lead_id,title,pipeline,stage,need,amount,probability,next_action,next_due,reason,created,updated)
      VALUES(client_ids[item.cn],1,CASE WHEN item.lead_n=0 THEN NULL ELSE lead_ids[item.lead_n] END,'DEMO · '||item.title,item.pipeline,'Выявление потребностей','Синтетический сценарий; без реального клиента и суммы',item.amount,10,'Уточнить потребность',due,'',stamp,stamp)
      RETURNING id,pipeline_stage_id INTO d,old_stage;
    INSERT INTO saures_pilot.pilot_deal_stage_history(record_id,from_stage_id,to_stage_id,actor_id,action)
      VALUES(d,NULL,old_stage,1,CASE WHEN item.lead_n=0 THEN 'create' ELSE 'convert' END);
    IF item.lead_n<>0 THEN
      l := lead_ids[item.lead_n];
      SELECT pipeline_stage_id INTO old_stage FROM saures_pilot.leads WHERE id=l;
      UPDATE saures_pilot.leads SET status='Конвертирован' WHERE id=l RETURNING pipeline_stage_id INTO new_stage;
      INSERT INTO saures_pilot.pilot_lead_stage_history(record_id,from_stage_id,to_stage_id,actor_id,action) VALUES(l,old_stage,new_stage,1,'convert');
      SELECT pipeline_stage_id INTO old_stage FROM saures_pilot.deals WHERE id=d;
    END IF;
    UPDATE saures_pilot.deals SET stage=item.stage,probability=item.probability,next_action=item.next_action,next_due=due,
      reason=CASE WHEN item.stage='Проиграна' THEN 'DEMO · учебный отказ' ELSE '' END WHERE id=d RETURNING pipeline_stage_id INTO new_stage;
    IF old_stage<>new_stage THEN
      INSERT INTO saures_pilot.pilot_deal_stage_history(record_id,from_stage_id,to_stage_id,actor_id,action) VALUES(d,old_stage,new_stage,1,'move');
    END IF;
    IF item.stage NOT IN ('Успешна','Проиграна') THEN
      INSERT INTO saures_pilot.tasks(title,client_id,owner_id,due,status,created,updated,notes)
        VALUES(item.next_action,client_ids[item.cn],1,due,CASE WHEN item.n%2=0 THEN 'В работе' ELSE 'Открыта' END,stamp,stamp,'DEMO · учебная связанная задача') RETURNING id INTO t;
      INSERT INTO saures_pilot.deal_tasks(deal_id,task_id) VALUES(d,t);
    END IF;
  END LOOP;

  INSERT INTO saures_pilot.tasks(title,client_id,owner_id,due,status,created,updated,notes)
    VALUES('DEMO · Проверить учебное обращение',client_ids[9],1,CURRENT_DATE::text,'Выполнена',stamp,stamp,'Синтетический пример выполненной задачи.');

  -- Local generated training snapshots only; not received from an external provider,
  -- and no account, token, network receipt, send preparation or dispatch is created.
  INSERT INTO saures_pilot.calls(provider,external_id,direction,outcome,occurred,duration,owner_id,client_id,transcript,transcript_source,status,revision,created,updated) VALUES
    ('manual-pilot','1-DEMO-r29-call-a','incoming','answered',stamp,120,1,client_ids[1],'DEMO · Учебная запись звонка: запрос автоматизации счётчиков. Реального звонка не было.','manual','Новый',0,stamp,stamp),
    ('manual-pilot','1-DEMO-r29-call-b','incoming','missed',stamp,0,1,client_ids[9],'','','Новый',0,stamp,stamp);

  INSERT INTO saures_pilot.tasks(title,client_id,owner_id,due,status,created,updated,notes)
    VALUES('DEMO · Обработать учебное письмо',client_ids[2],1,CURRENT_DATE::text,'Открыта',stamp,stamp,'Локальный учебный пример, без внешнего обмена') RETURNING id INTO t;
  INSERT INTO saures_pilot.pilot_mail_messages(mailbox_alias,sender_alias,external_id,thread_id,received_at,subject,body,client_id,owner_id,task_id,payload_hash)
    VALUES('DEMO-r29-local-mailbox','DEMO-r29-local-sender','DEMO-r29-mail-1','DEMO-r29-mail-thread',CURRENT_TIMESTAMP,'DEMO · Запрос цены на учебный комплект','Синтетическое письмо: уточните комплектацию учебного заказа. Не получено из реальной почты.',client_ids[2],1,t,encode(sha256(convert_to('R29 fixture mail 1','UTF8')),'hex'));
  FOR item IN SELECT * FROM (VALUES ('telegram',3,'Синтетический запрос по счётчикам воды'),('max',9,'Синтетический вопрос по защите от протечек')) AS v(channel,cn,body) LOOP
    INSERT INTO saures_pilot.tasks(title,client_id,owner_id,due,status,created,updated,notes)
      VALUES('DEMO · Обработать учебное сообщение '||item.channel,client_ids[item.cn],1,CURRENT_DATE::text,'Открыта',stamp,stamp,'Без внешнего обмена') RETURNING id INTO t;
    INSERT INTO saures_pilot.pilot_messenger_messages(channel,account_alias,chat_alias,external_id,received_at,body,client_id,owner_id,task_id,payload_hash)
      VALUES(item.channel,'DEMO-r29-local-account','DEMO-r29-local-'||item.channel,'DEMO-r29-message-'||item.channel,CURRENT_TIMESTAMP,'DEMO · '||item.body||'. Локальный учебный пример; не получено из мессенджера.',client_ids[item.cn],1,t,encode(sha256(convert_to('R29 fixture '||item.channel,'UTF8')),'hex'));
  END LOOP;
  INSERT INTO saures_pilot.pilot_audit(actor_id,action) VALUES(1,'demo.fixture.r29.bootstrap');
  INSERT INTO saures_pilot.meta(key,value) VALUES('r29-business-fixture-v1','demo');
END
$seed$;
