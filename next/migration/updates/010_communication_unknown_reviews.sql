-- Apply once to an isolated synthetic pilot already upgraded with update 009.
BEGIN;
SET LOCAL search_path TO pg_catalog;
SET LOCAL lock_timeout TO '5s';
SELECT pg_catalog.pg_advisory_xact_lock(1533124402, 222);
DO $$ BEGIN
 IF current_database() <> 'saures_demo' OR current_user <> 'saures_demo'
    OR (SELECT value FROM saures_pilot.meta WHERE key='mode') IS DISTINCT FROM 'demo'
    OR to_regclass('saures_pilot.pilot_mail_imap_cursors') IS NULL
    OR to_regclass('saures_pilot.pilot_mail_imap_receipts') IS NULL
    OR to_regclass('saures_pilot.pilot_mail_send_preparations') IS NULL
    OR to_regclass('saures_pilot.pilot_provider_inbound_entities') IS NULL
    OR to_regclass('saures_pilot.pilot_provider_inbound_receipts') IS NULL
    OR to_regclass('saures_pilot.pilot_speechkit_runs') IS NULL THEN
   RAISE EXCEPTION 'Synthetic pilot database with update 009 required';
 END IF;
 IF to_regclass('saures_pilot.pilot_mail_unknown_reviews') IS NOT NULL
    OR to_regclass('saures_pilot.pilot_messenger_send_preparations') IS NOT NULL
    OR to_regclass('saures_pilot.pilot_messenger_unknown_reviews') IS NOT NULL
    OR to_regclass('saures_pilot.pilot_speechkit_unknown_reviews') IS NOT NULL THEN
   RAISE EXCEPTION 'Update 010 already applied or partial staging schema';
 END IF;
END $$;

-- R18 synthetic SMTP UNKNOWN manual closure. Append after pilot_mail_send_preparations.
CREATE TABLE saures_pilot.pilot_mail_unknown_reviews (
 message_id bigint PRIMARY KEY REFERENCES saures_pilot.pilot_mail_send_preparations(message_id),
 actor_id bigint NOT NULL REFERENCES saures_pilot.users(id),
 reason text NOT NULL CHECK(reason IN ('unverified_outcome','duplicate_risk','operator_closed')),
 reviewed_at timestamptz NOT NULL DEFAULT now()
);

-- Synthetic Bot API draft snapshot, one-shot fixture fence and immutable UNKNOWN review.
-- No provider recipient identifiers, secrets, transport credentials or actual send receipt.
CREATE TABLE saures_pilot.pilot_messenger_send_preparations (
 message_id bigint PRIMARY KEY REFERENCES saures_pilot.pilot_messenger_messages(id),
 draft_revision bigint NOT NULL CHECK(draft_revision>0),
 channel text NOT NULL CHECK(channel IN ('telegram','max')),
 owner_id bigint NOT NULL REFERENCES saures_pilot.users(id),
 client_id bigint NOT NULL REFERENCES saures_pilot.clients(id),
 account_alias text NOT NULL CHECK(account_alias ~ '^DEMO-[A-Za-z0-9._-]{1,90}$'),
 chat_alias text NOT NULL CHECK(chat_alias ~ '^DEMO-[A-Za-z0-9._-]{1,90}$'),
 body text NOT NULL CHECK(length(body) BETWEEN 1 AND 4000),
 snapshot_sha256 text NOT NULL CHECK(snapshot_sha256 ~ '^[0-9a-f]{64}$'),
 request_id text NOT NULL UNIQUE CHECK(request_id ~ '^DEMO-BOT-[0-9a-f]{64}$'),
 prepared_by bigint NOT NULL REFERENCES saures_pilot.users(id),
 prepared_at timestamptz NOT NULL DEFAULT now(),
 status text NOT NULL CHECK(status IN ('awaiting_provider','claimed','unknown','simulated_accepted','simulated_rejected')),
 claim_token text CHECK(claim_token ~ '^[0-9a-f]{64}$'),
 fixture_id text CHECK(fixture_id ~ '^DEMO-[A-Za-z0-9._-]{1,90}$'),
 fixture_sha256 text CHECK(fixture_sha256 ~ '^[0-9a-f]{64}$'),
 claimed_by bigint REFERENCES saures_pilot.users(id),
 claimed_at timestamptz,
 claim_expires_at timestamptz,
 outcome_at timestamptz,
 UNIQUE(message_id,request_id),
 CHECK((status='awaiting_provider' AND claim_token IS NULL AND fixture_id IS NULL AND fixture_sha256 IS NULL AND claimed_by IS NULL AND claimed_at IS NULL AND claim_expires_at IS NULL AND outcome_at IS NULL)
 OR (status='claimed' AND claim_token IS NOT NULL AND fixture_id IS NOT NULL AND fixture_sha256 IS NOT NULL AND claimed_by IS NOT NULL AND claimed_at IS NOT NULL AND claim_expires_at IS NOT NULL AND claim_expires_at>claimed_at AND outcome_at IS NULL)
 OR (status IN ('unknown','simulated_accepted','simulated_rejected') AND claim_token IS NOT NULL AND fixture_id IS NOT NULL AND fixture_sha256 IS NOT NULL AND claimed_by IS NOT NULL AND claimed_at IS NOT NULL AND claim_expires_at IS NOT NULL AND claim_expires_at>claimed_at AND outcome_at IS NOT NULL))
);
CREATE TABLE saures_pilot.pilot_messenger_unknown_reviews (
 message_id bigint PRIMARY KEY,
 request_id text NOT NULL,
 decision text NOT NULL CHECK(decision='closed_without_resend'),
 reason text NOT NULL CHECK(reason IN ('unverified_outcome','duplicate_risk','operator_closed')),
 reviewed_by bigint NOT NULL REFERENCES saures_pilot.users(id),
 reviewed_at timestamptz NOT NULL DEFAULT now(),
 FOREIGN KEY(message_id,request_id) REFERENCES saures_pilot.pilot_messenger_send_preparations(message_id,request_id)
);

-- R18 synthetic SpeechKit UNKNOWN manual closure. Append after pilot_speechkit_runs.
CREATE TABLE saures_pilot.pilot_speechkit_unknown_reviews (
 call_id bigint PRIMARY KEY REFERENCES saures_pilot.pilot_speechkit_runs(call_id),
 run_id text NOT NULL CHECK(run_id ~ '^[0-9a-f]{64}$'),
 call_revision bigint NOT NULL CHECK(call_revision >= 0),
 actor_id bigint NOT NULL REFERENCES saures_pilot.users(id),
 reason text NOT NULL CHECK(reason IN ('unverified_outcome','duplicate_risk','operator_closed')),
 reviewed_at timestamptz NOT NULL DEFAULT now()
);
COMMIT;
