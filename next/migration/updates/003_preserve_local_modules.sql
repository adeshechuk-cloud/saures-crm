-- Apply once to a synthetic pilot already upgraded with update 002.
BEGIN;
SET LOCAL search_path TO pg_catalog;
SET LOCAL lock_timeout TO '5s';
DO $$ BEGIN
 IF current_database() <> 'saures_demo' OR current_user <> 'saures_demo'
    OR (SELECT value FROM saures_pilot.meta WHERE key='mode') IS DISTINCT FROM 'demo'
    OR to_regclass('saures_pilot.client_merges') IS NULL THEN
   RAISE EXCEPTION 'Synthetic pilot database with update 002 required';
 END IF;
END $$;
CREATE TABLE saures_pilot.local_projects(id bigint PRIMARY KEY, client_id bigint NOT NULL REFERENCES saures_pilot.clients(id), title text NOT NULL, direction text NOT NULL CHECK(direction IN ('B2B','ЖКХ','Проекты')), stage text NOT NULL CHECK(stage IN ('Подготовка','Проектирование','Согласование','Реализация','Завершён','Отменён')), sites bigint NOT NULL CHECK(sites>=0), target_date text NOT NULL, notes text NOT NULL, revision bigint NOT NULL DEFAULT 1, created text NOT NULL, updated text NOT NULL);
CREATE TABLE saures_pilot.local_project_deals(project_id bigint NOT NULL REFERENCES saures_pilot.local_projects(id),deal_id bigint NOT NULL UNIQUE REFERENCES saures_pilot.deals(id),PRIMARY KEY(project_id,deal_id));
CREATE TABLE saures_pilot.local_training_events(id bigint PRIMARY KEY,title text NOT NULL,event_date text NOT NULL,place text NOT NULL,capacity bigint NOT NULL CHECK(capacity BETWEEN 1 AND 1000),status text NOT NULL,revision bigint NOT NULL DEFAULT 1,created text NOT NULL,updated text NOT NULL);
CREATE TABLE saures_pilot.local_training_people(id bigint PRIMARY KEY,event_id bigint NOT NULL REFERENCES saures_pilot.local_training_events(id),dealer_id bigint NOT NULL REFERENCES saures_pilot.dealers(id),name text NOT NULL,name_key text NOT NULL,position text NOT NULL,status text NOT NULL,completion bigint NOT NULL DEFAULT 0 CHECK(completion IN (0,1)),revision bigint NOT NULL DEFAULT 1,created text NOT NULL,updated text NOT NULL,UNIQUE(event_id,dealer_id,name_key));
CREATE TABLE saures_pilot.local_price_columns(
      product_id bigint PRIMARY KEY REFERENCES saures_pilot.products(id),
      col1 bigint CHECK(col1>=0), col2 bigint CHECK(col2>=0), col3 bigint CHECK(col3>=0),
      revision bigint NOT NULL CHECK(revision>0));
CREATE TABLE saures_pilot.local_dealer_terms(
      client_id bigint PRIMARY KEY REFERENCES saures_pilot.clients(id),
      column_no bigint NOT NULL CHECK(column_no BETWEEN 0 AND 3),
      revision bigint NOT NULL CHECK(revision>0));
CREATE TABLE saures_pilot.local_dealer_prices(
      client_id bigint NOT NULL REFERENCES saures_pilot.clients(id), product_id bigint NOT NULL REFERENCES saures_pilot.products(id),
      price bigint CHECK(price>=0), revision bigint NOT NULL CHECK(revision>0),
      PRIMARY KEY(client_id,product_id));
CREATE INDEX ON saures_pilot.local_projects (client_id);
COMMIT;
