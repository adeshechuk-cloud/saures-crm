-- Apply once to a synthetic pilot already upgraded with update 005.
BEGIN;
SET LOCAL search_path TO pg_catalog;
SET LOCAL lock_timeout TO '5s';
DO $$ BEGIN
 IF current_database() <> 'saures_demo' OR current_user <> 'saures_demo'
    OR (SELECT value FROM saures_pilot.meta WHERE key='mode') IS DISTINCT FROM 'demo'
    OR to_regclass('saures_pilot.customer_ticket_receipts') IS NULL THEN
   RAISE EXCEPTION 'Synthetic pilot database with update 005 required';
 END IF;
END $$;
CREATE TABLE saures_pilot.legacy_client_details (id bigint PRIMARY KEY REFERENCES saures_pilot.clients(id), country text NOT NULL, region text NOT NULL, address text NOT NULL, phone text NOT NULL, email text NOT NULL, inn text NOT NULL, kpp text NOT NULL, messenger text NOT NULL, website text NOT NULL, source text NOT NULL, notes text NOT NULL, created text NOT NULL, updated text NOT NULL);
CREATE TABLE saures_pilot.legacy_dealer_details (id bigint PRIMARY KEY REFERENCES saures_pilot.dealers(id), messenger text NOT NULL, website text NOT NULL);
CREATE TABLE saures_pilot.legacy_call_details (id bigint PRIMARY KEY REFERENCES saures_pilot.calls(id), phone text NOT NULL, phone_key text NOT NULL, proposal text NOT NULL, result text NOT NULL);
COMMIT;
