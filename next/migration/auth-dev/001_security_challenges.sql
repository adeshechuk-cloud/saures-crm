-- Explicit synthetic Auth fixture extension. This file is not a deployed Core migration.
BEGIN;
DO $$ BEGIN
    IF current_database() <> 'saures_demo' OR
        (SELECT value FROM saures_pilot.meta WHERE key = 'mode') IS DISTINCT FROM 'demo'
    THEN
        RAISE EXCEPTION 'Synthetic Auth requires the demo database';
    END IF;
END $$;
CREATE TABLE saures_pilot.pilot_auth_challenges (
    digest text PRIMARY KEY CHECK (digest ~ '^[0-9a-f]{64}$'),
    purpose text NOT NULL CHECK (purpose IN ('invite', 'reset', 'mfa-enroll', 'mfa-login')),
    user_id bigint NOT NULL REFERENCES saures_pilot.users(id) ON DELETE CASCADE,
    issued_role text NOT NULL,
    issuer_id bigint REFERENCES saures_pilot.users(id) ON DELETE CASCADE,
    login text,
    credential_digest text,
    session_digest text,
    key_version text,
    encrypted_factor text,
    expires_at timestamptz NOT NULL,
    attempts integer NOT NULL DEFAULT 0 CHECK (attempts BETWEEN 0 AND 5),
    consumed_at timestamptz,
    CHECK ((purpose = 'invite') = (issuer_id IS NOT NULL AND login IS NOT NULL)),
    CHECK ((purpose = 'invite') = (credential_digest IS NULL)),
    CHECK ((purpose = 'mfa-enroll') = (key_version IS NOT NULL AND encrypted_factor IS NOT NULL AND session_digest IS NOT NULL))
);
CREATE INDEX pilot_auth_challenges_recent
  ON saures_pilot.pilot_auth_challenges (user_id, purpose, expires_at)
  WHERE consumed_at IS NULL;
CREATE TABLE saures_pilot.pilot_auth_factors (
    user_id bigint PRIMARY KEY REFERENCES saures_pilot.users(id) ON DELETE CASCADE,
    key_version text NOT NULL,
    encrypted_factor text NOT NULL,
    last_step bigint NOT NULL CHECK (last_step >= 0)
);
CREATE TABLE saures_pilot.pilot_auth_recovery (
    user_id bigint NOT NULL REFERENCES saures_pilot.pilot_auth_factors(user_id) ON DELETE CASCADE,
    digest text NOT NULL CHECK (digest ~ '^[0-9a-f]{64}$'),
    PRIMARY KEY (user_id, digest)
);
CREATE TABLE saures_pilot.pilot_first_admin (
    singleton boolean PRIMARY KEY CHECK (singleton),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
COMMIT;
