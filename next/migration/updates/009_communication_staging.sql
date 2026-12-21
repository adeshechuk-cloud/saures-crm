-- Apply once to an isolated synthetic pilot already upgraded with update 008.
BEGIN;
SET LOCAL search_path TO pg_catalog;
SET LOCAL lock_timeout TO '5s';
SELECT pg_catalog.pg_advisory_xact_lock(1533124402, 222);
DO $$ BEGIN
 IF current_database() <> 'saures_demo' OR current_user <> 'saures_demo'
    OR (SELECT value FROM saures_pilot.meta WHERE key='mode') IS DISTINCT FROM 'demo'
    OR to_regclass('saures_pilot.pilot_speechkit_jobs') IS NULL
    OR to_regclass('saures_pilot.pilot_mail_messages') IS NULL
    OR to_regclass('saures_pilot.pilot_messenger_messages') IS NULL
    OR to_regclass('saures_pilot.pilot_telephony_calls') IS NULL THEN
   RAISE EXCEPTION 'Synthetic pilot database with update 008 required';
 END IF;
END $$;

-- R17 synthetic-only durable mail boundary. Requires existing core mail tables.
CREATE TABLE saures_pilot.pilot_mail_imap_cursors (
 mailbox_alias text PRIMARY KEY CHECK(mailbox_alias ~ '^DEMO-[A-Za-z0-9._-]{1,90}$'),
 owner_id bigint NOT NULL REFERENCES saures_pilot.users(id),
 uidvalidity bigint NOT NULL CHECK(uidvalidity BETWEEN 1 AND 4294967295),
 last_uid bigint NOT NULL DEFAULT 0 CHECK(last_uid BETWEEN 0 AND 4294967295),
 revision bigint NOT NULL DEFAULT 0 CHECK(revision>=0),
 previous_last_uid bigint CHECK(previous_last_uid BETWEEN 0 AND 4294967295),
 batch_sha256 text CHECK(batch_sha256 ~ '^[0-9a-f]{64}$'),
 updated_at timestamptz NOT NULL DEFAULT now(),
 UNIQUE(mailbox_alias,uidvalidity),
 CHECK((revision=0 AND last_uid=0 AND previous_last_uid IS NULL AND batch_sha256 IS NULL)
       OR (revision>0 AND previous_last_uid IS NOT NULL AND previous_last_uid<last_uid AND batch_sha256 IS NOT NULL))
);

CREATE TABLE saures_pilot.pilot_mail_imap_receipts (
 mailbox_alias text NOT NULL,
 uidvalidity bigint NOT NULL CHECK(uidvalidity BETWEEN 1 AND 4294967295),
 uid bigint NOT NULL CHECK(uid BETWEEN 1 AND 4294967295),
 disposition text NOT NULL CHECK(disposition IN ('message','hole')),
 raw_sha256 text CHECK(raw_sha256 ~ '^[0-9a-f]{64}$'),
 payload_sha256 text CHECK(payload_sha256 ~ '^[0-9a-f]{64}$'),
 message_id bigint UNIQUE REFERENCES saures_pilot.pilot_mail_messages(id),
 PRIMARY KEY(mailbox_alias,uidvalidity,uid),
 FOREIGN KEY(mailbox_alias,uidvalidity) REFERENCES saures_pilot.pilot_mail_imap_cursors(mailbox_alias,uidvalidity),
 CHECK((disposition='hole' AND raw_sha256 IS NULL AND payload_sha256 IS NULL AND message_id IS NULL)
       OR (disposition='message' AND raw_sha256 IS NOT NULL AND payload_sha256 IS NOT NULL AND message_id IS NOT NULL))
);

CREATE TABLE saures_pilot.pilot_mail_send_preparations (
 message_id bigint PRIMARY KEY REFERENCES saures_pilot.pilot_mail_messages(id),
 draft_revision bigint NOT NULL CHECK(draft_revision>0),
 owner_id bigint NOT NULL REFERENCES saures_pilot.users(id),
 client_id bigint NOT NULL REFERENCES saures_pilot.clients(id),
 mailbox_alias text NOT NULL CHECK(mailbox_alias ~ '^DEMO-[A-Za-z0-9._-]{1,90}$'),
 sender_alias text NOT NULL CHECK(sender_alias ~ '^DEMO-[A-Za-z0-9._-]{1,90}$'),
 subject text NOT NULL CHECK(length(subject) BETWEEN 1 AND 250),
 body text NOT NULL CHECK(length(body) BETWEEN 1 AND 10000),
 snapshot_sha256 text NOT NULL CHECK(snapshot_sha256 ~ '^[0-9a-f]{64}$'),
 request_id text NOT NULL UNIQUE CHECK(request_id ~ '^DEMO-SMTP-[0-9a-f]{64}$'),
 prepared_by bigint NOT NULL REFERENCES saures_pilot.users(id),
 prepared_at timestamptz NOT NULL DEFAULT now(),
 status text NOT NULL CHECK(status IN ('awaiting_provider','claimed','unknown','simulated_accepted','simulated_rejected')),
 claim_token text CHECK(claim_token ~ '^[0-9a-f]{64}$'),
 wire_sha256 text CHECK(wire_sha256 ~ '^[0-9a-f]{64}$'),
 claimed_at timestamptz,
 claim_expires_at timestamptz,
 outcome_at timestamptz,
 CHECK((status='awaiting_provider' AND claim_token IS NULL AND wire_sha256 IS NULL AND claimed_at IS NULL AND claim_expires_at IS NULL AND outcome_at IS NULL)
       OR (status='claimed' AND claim_token IS NOT NULL AND wire_sha256 IS NOT NULL AND claimed_at IS NOT NULL AND claim_expires_at IS NOT NULL AND claim_expires_at>claimed_at AND outcome_at IS NULL)
       OR (status IN ('unknown','simulated_accepted','simulated_rejected') AND claim_token IS NOT NULL AND wire_sha256 IS NOT NULL AND claimed_at IS NOT NULL AND claim_expires_at IS NOT NULL AND claim_expires_at>claimed_at AND outcome_at IS NOT NULL))
);

-- Synthetic provider bridge identity and event receipts. Add after core projection tables.
-- No raw provider body, secret, recording link or external delivery claim is stored.
CREATE TABLE saures_pilot.pilot_provider_inbound_entities (
 provider text NOT NULL CHECK(provider IN ('telegram','max','westcall')),
 account_id text NOT NULL CHECK(account_id ~ '^DEMO-[A-Za-z0-9._-]{1,90}$'),
 entity_key text NOT NULL CHECK(entity_key ~ '^[0-9a-f]{64}$'),
 payload_hash text NOT NULL CHECK(payload_hash ~ '^[0-9a-f]{64}$'),
 binding_hash text NOT NULL CHECK(binding_hash ~ '^[0-9a-f]{64}$'),
 external_id text NOT NULL CHECK(external_id ~ '^DEMO-[A-Za-z0-9._-]{1,90}$'),
 owner_id bigint NOT NULL REFERENCES saures_pilot.users(id),
 client_id bigint NOT NULL REFERENCES saures_pilot.clients(id),
 messenger_message_id bigint UNIQUE REFERENCES saures_pilot.pilot_messenger_messages(id),
 call_id bigint UNIQUE REFERENCES saures_pilot.pilot_telephony_calls(call_id),
 created_at timestamptz NOT NULL DEFAULT now(),
 PRIMARY KEY(provider,account_id,entity_key),
 CHECK((provider IN ('telegram','max') AND messenger_message_id IS NOT NULL AND call_id IS NULL)
    OR (provider='westcall' AND messenger_message_id IS NULL AND call_id IS NOT NULL))
);
CREATE TABLE saures_pilot.pilot_provider_inbound_receipts (
 provider text NOT NULL,
 account_id text NOT NULL,
 event_key text NOT NULL CHECK(event_key ~ '^[0-9a-f]{64}$'),
 entity_key text NOT NULL,
 received_by bigint NOT NULL REFERENCES saures_pilot.users(id),
 received_at timestamptz NOT NULL DEFAULT now(),
 PRIMARY KEY(provider,account_id,event_key),
 FOREIGN KEY(provider,account_id,entity_key)
   REFERENCES saures_pilot.pilot_provider_inbound_entities(provider,account_id,entity_key)
);

CREATE TABLE saures_pilot.pilot_speechkit_runs (
 call_id bigint PRIMARY KEY REFERENCES saures_pilot.pilot_speechkit_jobs(call_id),
 claim_token uuid NOT NULL UNIQUE,
 claimed_by bigint NOT NULL REFERENCES saures_pilot.users(id),
 mode text NOT NULL CHECK(mode='synthetic-fixture'),
 status text NOT NULL CHECK(status IN ('unknown','pending','ready','failed','rejected','stored')),
 operation_id text UNIQUE CHECK(operation_id ~ '^DEMO-[A-Za-z0-9_-]{1,120}$'),
 result_text text,
 result_sha256 text CHECK(result_sha256 ~ '^[0-9a-f]{64}$'),
 claimed_at timestamptz NOT NULL DEFAULT now(),
 updated_at timestamptz NOT NULL DEFAULT now(),
 CHECK(status='unknown' OR operation_id IS NOT NULL),
 CHECK((status='stored' AND result_text IS NOT NULL AND char_length(result_text) BETWEEN 1 AND 30000 AND result_sha256 IS NOT NULL)
    OR (status<>'stored' AND result_text IS NULL AND result_sha256 IS NULL))
);
COMMIT;
