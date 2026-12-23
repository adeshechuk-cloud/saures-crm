-- Fresh managed synthetic DEMO only; atomic combiner keeps this guard in the
-- initialization transaction. Not an upgrade script for an existing database.
BEGIN;
SET LOCAL search_path = pg_catalog;
SET LOCAL lock_timeout = '10s';
DO $guard$
DECLARE token text := current_setting('saures.local_demo_schema_token', true);
BEGIN
 IF current_database() <> 'saures_demo' OR current_user <> 'saures_demo'
    OR pg_is_in_recovery() OR inet_server_addr() IS DISTINCT FROM '127.0.0.1'::inet
    OR token IS NULL OR token !~ '^[0-9a-f]{64}$'
    OR (SELECT value FROM saures_pilot.meta WHERE key='mode') IS DISTINCT FROM 'demo'
    OR (SELECT count(*) FROM saures_pilot.meta WHERE key LIKE 'owned-local-demo:%') <> 1
    OR (SELECT value FROM saures_pilot.meta WHERE key='owned-local-demo:'||token) IS DISTINCT FROM 'demo'
    OR NOT saures_pilot.auth_restore_ready()
    OR EXISTS (SELECT 1 FROM pg_roles WHERE rolname=current_user AND (rolsuper OR rolcreaterole OR rolcreatedb OR rolreplication OR rolbypassrls))
    OR EXISTS (SELECT 1 FROM saures_pilot.users)
    OR EXISTS (SELECT 1 FROM saures_pilot.clients)
    OR EXISTS (SELECT 1 FROM saures_pilot.pilot_credentials)
    OR EXISTS (SELECT 1 FROM saures_pilot.pilot_sessions)
    OR to_regclass('saures_pilot.pilot_client_timeline_comments') IS NOT NULL
    OR to_regprocedure('saures_pilot.r31_timeline_comment_immutable()') IS NOT NULL
 THEN RAISE EXCEPTION 'Update 019 requires fresh owned managed synthetic DEMO initialization'; END IF;
END $guard$;

CREATE TABLE saures_pilot.pilot_client_timeline_comments (
 id bigint GENERATED ALWAYS AS IDENTITY CONSTRAINT pilot_client_timeline_comments_pkey PRIMARY KEY,
 client_id bigint NOT NULL CONSTRAINT pilot_client_timeline_comments_client_fk REFERENCES saures_pilot.clients(id) ON DELETE RESTRICT,
 author_id bigint NOT NULL CONSTRAINT pilot_client_timeline_comments_author_fk REFERENCES saures_pilot.users(id) ON DELETE RESTRICT,
 occurred_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 body text NOT NULL CONSTRAINT pilot_client_timeline_comments_body_check CHECK(char_length(btrim(body)) BETWEEN 1 AND 4096 AND octet_length(body)<=16384),
 request_key uuid NOT NULL CONSTRAINT pilot_client_timeline_comments_key_check CHECK(request_key::text ~ '^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$'),
 CONSTRAINT pilot_client_timeline_comments_request_unique UNIQUE(client_id,author_id,request_key)
);
CREATE INDEX pilot_client_timeline_comments_client_at ON saures_pilot.pilot_client_timeline_comments(client_id,occurred_at DESC,id DESC);
CREATE FUNCTION saures_pilot.r31_timeline_comment_immutable() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $$
BEGIN
 RAISE EXCEPTION 'Client timeline comment is immutable' USING ERRCODE='23514';
END $$;
CREATE TRIGGER pilot_client_timeline_comments_immutable BEFORE UPDATE OR DELETE ON saures_pilot.pilot_client_timeline_comments FOR EACH ROW EXECUTE FUNCTION saures_pilot.r31_timeline_comment_immutable();
CREATE TRIGGER pilot_client_timeline_comments_no_truncate BEFORE TRUNCATE ON saures_pilot.pilot_client_timeline_comments FOR EACH STATEMENT EXECUTE FUNCTION saures_pilot.r31_timeline_comment_immutable();
REVOKE ALL ON TABLE saures_pilot.pilot_client_timeline_comments FROM PUBLIC;
REVOKE ALL ON FUNCTION saures_pilot.r31_timeline_comment_immutable() FROM PUBLIC;
COMMIT;
