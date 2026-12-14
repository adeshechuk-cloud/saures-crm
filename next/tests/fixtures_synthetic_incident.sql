-- Disposable incident-store integration fixture; never a production migration.
CREATE SCHEMA saures_incident_dev;
REVOKE ALL ON SCHEMA saures_incident_dev FROM PUBLIC;
CREATE TABLE saures_incident_dev.grant_row (
  scope text NOT NULL, actor text NOT NULL, session_id text NOT NULL,
  active boolean NOT NULL, may_read boolean NOT NULL, may_respond boolean NOT NULL, may_contain boolean NOT NULL,
  PRIMARY KEY(scope,actor,session_id)
);
CREATE TABLE saures_incident_dev.evidence_acl (
  scope text NOT NULL, actor text NOT NULL, digest text NOT NULL CHECK(digest ~ '^[0-9a-f]{64}$'),
  allowed boolean NOT NULL, PRIMARY KEY(scope,actor,digest)
);
CREATE TABLE saures_incident_dev.incident (
  scope text NOT NULL, id text NOT NULL, version integer NOT NULL CHECK(version > 0),
  body jsonb NOT NULL CHECK(jsonb_typeof(body)='object'), PRIMARY KEY(scope,id)
);
CREATE TABLE saures_incident_dev.audit (
  scope text NOT NULL, id text NOT NULL, version integer NOT NULL,
  body jsonb NOT NULL, PRIMARY KEY(scope,id,version),
  FOREIGN KEY(scope,id) REFERENCES saures_incident_dev.incident(scope,id)
);
CREATE TABLE saures_incident_dev.notice (
  scope text NOT NULL, id text NOT NULL, version integer NOT NULL,
  body jsonb NOT NULL, PRIMARY KEY(scope,id,version),
  FOREIGN KEY(scope,id,version) REFERENCES saures_incident_dev.audit(scope,id,version)
);
INSERT INTO saures_incident_dev.grant_row VALUES ('security-a','operator','fixture-session',true,true,true,true);
INSERT INTO saures_incident_dev.evidence_acl VALUES
  ('security-a','operator',repeat('a',64),true), ('security-a','operator',repeat('b',64),true);
