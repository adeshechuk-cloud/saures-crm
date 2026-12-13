-- Disposable identities with only the service entry point and no table/secret access.
CREATE ROLE saures_inbox_fixture_a NOLOGIN;
CREATE ROLE saures_inbox_fixture_b NOLOGIN;
CREATE ROLE saures_inbox_fixture_b2 NOLOGIN;
CREATE ROLE saures_inbox_fixture_b3 NOLOGIN;
GRANT USAGE ON SCHEMA saures_inbox_dev TO saures_inbox_fixture_a,saures_inbox_fixture_b,saures_inbox_fixture_b2,saures_inbox_fixture_b3;
GRANT EXECUTE ON FUNCTION saures_inbox_dev.apply(text,text,bigint,text,text,jsonb,bigint,text,text,text,bigint)
 TO saures_inbox_fixture_a,saures_inbox_fixture_b,saures_inbox_fixture_b2,saures_inbox_fixture_b3;
INSERT INTO saures_inbox_dev.connection (id,scope,stream,service_role,credential_ref) VALUES
 ('a','scope-a','orders','saures_inbox_fixture_a','mock-ref:a1'),
 ('b','scope-b','orders','saures_inbox_fixture_b','mock-ref:b1');
INSERT INTO saures_inbox_dev.cursor_state(connection_id,stream,checkpoint) VALUES
 ('a','orders','initial-a'), ('b','orders','initial-b');
