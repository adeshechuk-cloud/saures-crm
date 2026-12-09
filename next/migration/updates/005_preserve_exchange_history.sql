-- Apply once to a synthetic pilot already upgraded with update 004.
BEGIN;
SET LOCAL search_path TO pg_catalog;
SET LOCAL lock_timeout TO '5s';
DO $$ BEGIN
 IF current_database() <> 'saures_demo' OR current_user <> 'saures_demo'
    OR (SELECT value FROM saures_pilot.meta WHERE key='mode') IS DISTINCT FROM 'demo'
    OR to_regclass('saures_pilot.call_audio') IS NULL THEN
   RAISE EXCEPTION 'Synthetic pilot database with update 004 required';
 END IF;
END $$;
CREATE TABLE saures_pilot.exchange_events(id bigint PRIMARY KEY,event_key text NOT NULL UNIQUE,body_hash text NOT NULL,payload text NOT NULL,status text NOT NULL,error text NOT NULL DEFAULT '',order_id bigint REFERENCES saures_pilot.orders(id),attempts bigint NOT NULL DEFAULT 0,created text NOT NULL,updated text NOT NULL);
CREATE TABLE saures_pilot.unf_links(kind text NOT NULL CHECK(kind IN ('client','product','order')),local_id bigint NOT NULL,external_id text NOT NULL,revision bigint NOT NULL DEFAULT 0,PRIMARY KEY(kind,local_id),UNIQUE(kind,external_id));
CREATE TABLE saures_pilot.unf_commands(id bigint PRIMARY KEY,order_id bigint NOT NULL REFERENCES saures_pilot.orders(id),kind text NOT NULL CHECK(kind IN ('export_order','invoice')),payload text NOT NULL,status text NOT NULL DEFAULT 'pending',result text NOT NULL DEFAULT '',error text NOT NULL DEFAULT '',attempts bigint NOT NULL DEFAULT 0,created text NOT NULL,updated text NOT NULL,UNIQUE(order_id,kind));
CREATE TABLE saures_pilot.unf_events(id bigint PRIMARY KEY,event_key text NOT NULL UNIQUE,digest text NOT NULL,status text NOT NULL,error text NOT NULL DEFAULT '',created text NOT NULL,updated text NOT NULL);
CREATE TABLE saures_pilot.unf_finance(order_id bigint PRIMARY KEY REFERENCES saures_pilot.orders(id),invoice_number text NOT NULL DEFAULT '',paid bigint NOT NULL DEFAULT 0,realized bigint NOT NULL DEFAULT 0,updated text NOT NULL);
CREATE TABLE saures_pilot.unf_demo_seq(id bigint PRIMARY KEY,kind text NOT NULL);
CREATE TABLE saures_pilot.local_notification_reads(user_id bigint NOT NULL REFERENCES saures_pilot.users(id), kind text NOT NULL CHECK(kind IN ('task','deal','ticket')),
        source_id bigint NOT NULL, revision text NOT NULL, read_at text NOT NULL,
        PRIMARY KEY(user_id,kind,source_id));
CREATE TABLE saures_pilot.local_quote_revisions(source_id bigint PRIMARY KEY REFERENCES saures_pilot.quotes(id),
      new_id bigint NOT NULL UNIQUE REFERENCES saures_pilot.quotes(id),
      request_hash text NOT NULL, created text NOT NULL);
CREATE TABLE saures_pilot.client_accounts (id bigint PRIMARY KEY, client_id bigint NOT NULL REFERENCES saures_pilot.clients(id), active bigint NOT NULL CHECK(active IN (0,1)));
CREATE TABLE saures_pilot.customer_ticket_receipts (account_id bigint NOT NULL REFERENCES saures_pilot.client_accounts(id), request_key text NOT NULL, payload_hash text NOT NULL, ticket_id bigint NOT NULL UNIQUE REFERENCES saures_pilot.service_tickets(id), created text NOT NULL, PRIMARY KEY(account_id,request_key));
COMMIT;
