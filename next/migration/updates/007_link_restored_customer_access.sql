-- Apply once to a synthetic pilot already upgraded with update 006.
BEGIN;
SET LOCAL search_path TO pg_catalog;
SET LOCAL lock_timeout TO '5s';
DO $$ BEGIN
 IF current_database() <> 'saures_demo' OR current_user <> 'saures_demo'
    OR (SELECT value FROM saures_pilot.meta WHERE key='mode') IS DISTINCT FROM 'demo'
    OR to_regclass('saures_pilot.legacy_client_details') IS NULL THEN
   RAISE EXCEPTION 'Synthetic pilot database with update 006 required';
 END IF;
END $$;
ALTER TABLE saures_pilot.pilot_customer_accounts ADD COLUMN legacy_account_id bigint;
ALTER TABLE saures_pilot.pilot_customer_accounts ADD CONSTRAINT pilot_customer_accounts_legacy_account_id_key UNIQUE (legacy_account_id);
ALTER TABLE saures_pilot.pilot_customer_accounts ADD CONSTRAINT pilot_customer_accounts_legacy_account_id_fkey FOREIGN KEY (legacy_account_id) REFERENCES saures_pilot.client_accounts(id);
COMMIT;
