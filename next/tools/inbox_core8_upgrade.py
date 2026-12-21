"""Explicit, paired Core 7 + installed Inbox 001 -> Core 8 upgrade (synthetic only).

The ordinary Core runner deliberately refuses a legacy Inbox. This separate
runner performs the immutable Core 008 and Inbox 002 in one transaction.
Stop old workers/inbox writers before invoking; active leases fail closed.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess

from core_migrate import SERIES, demo_database, validate_sql, GateError

INBOX = SERIES.parent / 'integration-dev'
LEGACY = '001_inbox_foundation.sql'
UPGRADE = '002_inbox_core8_upgrade.sql'
CORE_008 = '008_projection_invariant.sql'
LEGACY_SHA = '979a88506b995e09b8b534aa2427ea270ab196e2660b036fd9d5f5563b8fb5d6'
CORE_008_SHA = 'edf5f3090bc40b956ac86ad6433fd2ee511b95e32ac257bca4cdfda0237c0ddf'
UPGRADE_SHA = '397376c3e01fac914f16fd2da8dceec11ac0b7aedaf7788306f55524ab81bf73'
APPLY = 'saures_inbox_dev.apply(text,text,bigint,text,text,jsonb,bigint,text,text,text,bigint)'
CHANGE = 'saures_inbox_dev.change_connection(text,bigint,text,text,name,text)'


def sha(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def source_body(sql: str, name: str) -> str:
    match = re.search(r'CREATE (?:OR REPLACE )?FUNCTION saures_inbox_dev\.' + name +
                      r'\(.*?\bAS\s+\$\$(.*?)\$\$;', sql, flags=re.S)
    if not match:
        raise GateError('Missing canonical Inbox function')
    return match.group(1).replace('\r\n', '\n')


# Canonical columns, in ordinal order, including types and NOT NULL. The
# legacy schema has neither user triggers nor table-level service grants.
COLUMNS = {
    'connection': ['id:text', 'scope:text', 'stream:text', 'service_role:name',
                   'credential_ref:text', 'version:bigint', 'generation:bigint', 'state:text',
                   'admitted_timeline:text'],
    'cursor_state': ['connection_id:text', 'stream:text', 'checkpoint:text', 'version:bigint'],
    'command_receipt': ['connection_id:text', 'command_id:text', 'canonical_hash:text'],
    'inbox': ['connection_id:text', 'stream:text', 'delivery_id:text', 'external_id:text',
              'external_version:bigint', 'command_id:text', 'canonical_hash:text',
              'event_id:uuid', 'received_at:timestamp with time zone'],
    'reconciliation': ['connection_id:text', 'generation:bigint', 'evidence_sha256:text',
                       'confirmed_at:timestamp with time zone'],
    'core8_upgrade_history': ['version:integer', 'filename:text', 'sha256:text',
                              'inbox_001_sha256:text', 'core_008_sha256:text', 'applied_at:timestamp with time zone'],
}
CONSTRAINTS = {
    'connection': ['c:CHECK ((credential_ref ~ \'^mock-ref:[a-z0-9-]{1,64}$\'::text))',
                   'c:CHECK ((version > 0))', 'c:CHECK ((generation > 0))',
                   "c:CHECK ((state = ANY (ARRAY['active'::text, 'revoked'::text, 'unknown'::text])))",
                   "c:CHECK ((admitted_timeline ~ '^[A-F0-9]{8}$'::text))",
                   'p:PRIMARY KEY (id)', 'u:UNIQUE (service_role)', 'u:UNIQUE (id, stream)'],
    'cursor_state': ['c:CHECK ((version > 0))', 'p:PRIMARY KEY (connection_id, stream)',
                     'f:FOREIGN KEY (connection_id, stream) REFERENCES saures_inbox_dev.connection(id, stream)'],
    'command_receipt': ["c:CHECK ((canonical_hash ~ '^[0-9a-f]{64}$'::text))",
                        'p:PRIMARY KEY (connection_id, command_id)',
                        'f:FOREIGN KEY (connection_id) REFERENCES saures_inbox_dev.connection(id)'],
    'inbox': ['c:CHECK ((external_version > 0))', "c:CHECK ((canonical_hash ~ '^[0-9a-f]{64}$'::text))",
              'p:PRIMARY KEY (connection_id, delivery_id)', 'u:UNIQUE (event_id)',
              'u:UNIQUE (connection_id, stream, external_id, external_version)',
              'f:FOREIGN KEY (event_id) REFERENCES saures_core_dev.outbox(event_id)',
              'f:FOREIGN KEY (connection_id, stream) REFERENCES saures_inbox_dev.connection(id, stream)',
              'f:FOREIGN KEY (connection_id, command_id) REFERENCES saures_inbox_dev.command_receipt(connection_id, command_id)'],
    'reconciliation': ["c:CHECK ((evidence_sha256 ~ '^[a-f0-9]{64}$'::text))",
                       'p:PRIMARY KEY (connection_id, generation)',
                       'f:FOREIGN KEY (connection_id) REFERENCES saures_inbox_dev.connection(id)'],
    'core8_upgrade_history': ['c:CHECK ((version = 2))', 'p:PRIMARY KEY (version)',
                              "c:CHECK ((sha256 ~ '^[a-f0-9]{64}$'::text))",
                              "c:CHECK ((inbox_001_sha256 ~ '^[a-f0-9]{64}$'::text))",
                              "c:CHECK ((core_008_sha256 ~ '^[a-f0-9]{64}$'::text))"],
}
DEFAULTS = {
    'connection': ['version:1', 'generation:1', "state:'active'::text",
                   'admitted_timeline:"left"(pg_walfile_name(pg_current_wal_lsn()), 8)'],
    'cursor_state': ['version:1'], 'command_receipt': [],
    'inbox': ['received_at:clock_timestamp()'], 'reconciliation': ['confirmed_at:clock_timestamp()'],
    'core8_upgrade_history': ['applied_at:clock_timestamp()'],
}


def literal_json(value) -> str:
    return "'" + json.dumps(value, separators=(',', ':'), sort_keys=True).replace("'", "''") + "'::jsonb"


IDENTITIES = """
 SELECT 'schema' AS kind, oid, nspowner AS owner, nspacl::text AS acl
 FROM pg_namespace WHERE nspname='saures_inbox_dev'
 UNION ALL
 SELECT 'relation', c.oid, c.relowner, c.relacl::text FROM pg_class c
 WHERE c.relnamespace=to_regnamespace('saures_inbox_dev')
 UNION ALL
 SELECT 'function', p.oid, p.proowner, p.proacl::text FROM pg_proc p
 WHERE p.pronamespace=to_regnamespace('saures_inbox_dev')
"""


def catalog_guard(old_apply: str, new_apply: str, change: str, *, final: bool) -> str:
    # Check every original relation shape, constraint, default, owner and
    # privilege; a v8 rerun additionally admits only its own history table.
    columns = literal_json(COLUMNS)
    constraints = literal_json({k: sorted(v) for k, v in CONSTRAINTS.items()})
    defaults = literal_json({k: sorted(v) for k, v in DEFAULTS.items()})
    expected_body = f"'{new_apply}'" if final else f"(CASE WHEN core_version=7 THEN '{old_apply}' ELSE '{new_apply}' END)"
    return f"""
DO $catalog$
DECLARE ns oid := to_regnamespace('saures_inbox_dev');
        owner_id oid := current_user::regrole; core_version integer;
        apply_oid oid := to_regprocedure('{APPLY}'); change_oid oid := to_regprocedure('{CHANGE}');
BEGIN
 SELECT max(version) INTO core_version FROM saures_core_dev.migration_history;
 IF ns IS NULL OR to_regnamespace('saures_inbox_dev_core8_transition') IS NOT NULL
    OR NOT EXISTS (SELECT 1 FROM pg_namespace n WHERE n.oid=ns AND n.nspowner=owner_id)
    OR EXISTS (SELECT 1 FROM pg_namespace n,
      LATERAL aclexplode(COALESCE(n.nspacl, acldefault('n',n.nspowner))) a
      WHERE n.oid=ns AND (a.grantee=0 OR (a.grantee<>owner_id AND
             (a.privilege_type<>'USAGE' OR a.is_grantable)))) THEN
   RAISE EXCEPTION 'Inbox upgrade namespace or owner/ACL mismatch';
 END IF;
 IF (SELECT count(*) FROM pg_proc WHERE pronamespace=ns) <> 2
    OR NOT EXISTS (SELECT 1 FROM pg_proc p WHERE p.oid=apply_oid
      AND p.proowner=owner_id AND p.prosecdef AND p.prokind='f' AND p.provolatile='v'
      AND p.prorettype='text'::regtype AND p.prolang=(SELECT oid FROM pg_language WHERE lanname='plpgsql')
      AND p.proconfig=ARRAY['search_path=pg_catalog'] AND NOT p.proisstrict AND p.proparallel='u'
      AND p.proargnames=ARRAY['p_connection','p_scope','p_generation','p_stream','p_delivery','p_payload',
        'p_expected_version','p_checkpoint','p_command','p_external_id','p_external_version']
      AND encode(sha256(convert_to(replace(p.prosrc, chr(13)||chr(10), chr(10)), 'UTF8')), 'hex')={expected_body})
    OR NOT EXISTS (SELECT 1 FROM pg_proc p WHERE p.oid=change_oid
      AND p.proowner=owner_id AND NOT p.prosecdef AND p.prokind='f' AND p.provolatile='v'
      AND p.prorettype='text'::regtype AND p.prolang=(SELECT oid FROM pg_language WHERE lanname='plpgsql')
      AND p.proconfig=ARRAY['search_path=pg_catalog'] AND NOT p.proisstrict AND p.proparallel='u'
      AND p.proargnames=ARRAY['connection','expected','operation','new_reference','new_identity','evidence']
      AND encode(sha256(convert_to(replace(p.prosrc, chr(13)||chr(10), chr(10)), 'UTF8')), 'hex')='{change}')
    OR EXISTS (SELECT 1 FROM pg_proc p,
      LATERAL aclexplode(COALESCE(p.proacl, acldefault('f',p.proowner))) a
      WHERE p.pronamespace=ns AND (a.grantee=0 OR (a.grantee<>owner_id AND
         (p.oid<>apply_oid OR a.privilege_type<>'EXECUTE' OR a.is_grantable)))) THEN
   RAISE EXCEPTION 'Inbox upgrade function definition or ACL mismatch';
 END IF;
 IF (SELECT count(*) FROM pg_class c WHERE c.relnamespace=ns AND c.relkind='r')
      <> (CASE WHEN core_version=7 THEN 5 ELSE 6 END)
    OR EXISTS (SELECT 1 FROM pg_class c WHERE c.relnamespace=ns AND
      (c.relkind NOT IN ('r','i') OR c.relpersistence<>'p' OR c.relowner<>owner_id OR c.relrowsecurity OR c.relforcerowsecurity))
    OR EXISTS (SELECT 1 FROM pg_class c,
      LATERAL aclexplode(COALESCE(c.relacl, acldefault('r',c.relowner))) a
      WHERE c.relnamespace=ns AND c.relkind='r' AND a.grantee<>owner_id)
    OR EXISTS (SELECT 1 FROM pg_trigger t JOIN pg_class c ON c.oid=t.tgrelid
      WHERE c.relnamespace=ns AND (NOT t.tgisinternal OR t.tgenabled<>'O'))
    OR EXISTS (SELECT 1 FROM pg_constraint k JOIN pg_class c ON c.oid=k.conrelid
      WHERE c.relnamespace=ns AND NOT k.convalidated)
    OR EXISTS (SELECT 1 FROM pg_attribute a JOIN pg_class c ON c.oid=a.attrelid
      WHERE c.relnamespace=ns AND c.relkind='r'
       AND a.attnum>0 AND (a.attisdropped OR NOT a.attnotnull OR a.attidentity<>'' OR a.attgenerated<>''
                           OR a.attacl IS NOT NULL)) THEN
   RAISE EXCEPTION 'Inbox upgrade relation or ACL mismatch';
 END IF;
 IF EXISTS (SELECT 1 FROM jsonb_each({columns}) x
   WHERE (x.key<>'core8_upgrade_history' OR core_version=8) AND x.value IS DISTINCT FROM (SELECT jsonb_agg(a.attname||':'||format_type(a.atttypid,a.atttypmod) ORDER BY a.attnum)
       FROM pg_attribute a JOIN pg_class c ON c.oid=a.attrelid WHERE c.relnamespace=ns AND c.relname=x.key
       AND a.attnum>0 AND NOT a.attisdropped))
    OR EXISTS (SELECT 1 FROM jsonb_each({constraints}) x WHERE (x.key<>'core8_upgrade_history' OR core_version=8) AND x.value IS DISTINCT FROM (
      SELECT jsonb_agg((k.contype::text||':'||pg_get_constraintdef(k.oid)) ORDER BY
                     (k.contype::text||':'||pg_get_constraintdef(k.oid)) COLLATE "C")
      FROM pg_constraint k JOIN pg_class c ON c.oid=k.conrelid WHERE c.relnamespace=ns AND c.relname=x.key
        AND k.convalidated))
    OR EXISTS (SELECT 1 FROM jsonb_each({defaults}) x WHERE (x.key<>'core8_upgrade_history' OR core_version=8) AND x.value IS DISTINCT FROM (
      SELECT COALESCE(jsonb_agg((a.attname||':'||pg_get_expr(d.adbin,d.adrelid)) ORDER BY
                   (a.attname||':'||pg_get_expr(d.adbin,d.adrelid)) COLLATE "C"), '[]'::jsonb)
      FROM pg_attrdef d JOIN pg_attribute a ON a.attrelid=d.adrelid AND a.attnum=d.adnum
      JOIN pg_class c ON c.oid=d.adrelid WHERE c.relnamespace=ns AND c.relname=x.key)) THEN
   RAISE EXCEPTION 'Inbox upgrade table definition mismatch';
 END IF;
END $catalog$;
"""


def render() -> str:
    old_raw = (INBOX / LEGACY).read_bytes()
    new_raw = (INBOX / UPGRADE).read_bytes()
    files = sorted(SERIES.glob('*.sql'))
    if len(files) != 8 or files[-1].name != CORE_008 or sha(old_raw) != LEGACY_SHA:
        raise GateError('Inbox upgrade requires the canonical Core 8 and Inbox 001 series')
    if sha(new_raw) != UPGRADE_SHA:
        raise GateError('Inbox upgrade requires immutable Inbox 002')
    snapshots = [(p.name, p.read_bytes()) for p in files]
    if sha(snapshots[-1][1]) != CORE_008_SHA or any(not name.startswith(f'{i:03d}_') for i, (name, _) in enumerate(snapshots, 1)):
        raise GateError('Inbox upgrade requires immutable Core 008')
    core_sql = snapshots[-1][1].decode('utf-8')
    inbox_sql = new_raw.decode('utf-8')
    validate_sql(core_sql)
    validate_sql(inbox_sql)
    old_sql = old_raw.decode('utf-8')
    old_body = source_body(old_sql, 'apply')
    new_body = source_body(inbox_sql, 'apply')
    if old_body.count('require_runtime_version(7)') != 1 or new_body != old_body.replace('require_runtime_version(7)', 'require_runtime_version(8)'):
        raise GateError('Inbox 002 must preserve the canonical apply body except its Core version')
    old_apply, new_apply, change = [sha(body.encode('utf-8')) for body in
                                    (old_body, new_body, source_body(old_sql, 'change_connection'))]
    manifest = literal_json([{'version': i, 'filename': name, 'sha256': sha(raw)}
                            for i, (name, raw) in enumerate(snapshots, 1)])
    digest = sha(new_raw)
    marker = f"version=2 AND filename='{UPGRADE}' AND sha256='{digest}' AND inbox_001_sha256='{LEGACY_SHA}' AND core_008_sha256='{CORE_008_SHA}'"
    return r"""
\set ON_ERROR_STOP on
BEGIN;
SET LOCAL search_path = pg_catalog;
SET LOCAL lock_timeout = '15s';
SET LOCAL statement_timeout = '45s';
SELECT pg_advisory_xact_lock(1533124402, 222);
DO $guard$
BEGIN
 IF current_database()<>'saures_demo' OR current_user<>'saures_demo' OR session_user<>'saures_demo'
    OR pg_is_in_recovery() OR (SELECT value FROM saures_pilot.meta WHERE key='mode') IS DISTINCT FROM 'demo'
    OR EXISTS (SELECT 1 FROM saures_pilot.meta WHERE key='stage_core') THEN
   RAISE EXCEPTION 'Inbox upgrade requires the dedicated synthetic database';
 END IF;
 IF to_regnamespace('saures_inbox_dev') IS NULL OR to_regnamespace('saures_inbox_dev_core8_transition') IS NOT NULL THEN
   RAISE EXCEPTION 'Inbox upgrade namespace missing or transition collision';
 END IF;
 IF EXISTS (SELECT 1 FROM saures_core_dev.outbox WHERE state='leased' AND lease_until>clock_timestamp()) THEN
   RAISE EXCEPTION 'Inbox upgrade blocked by a live outbox lease';
 END IF;
END $guard$;
LOCK TABLE saures_inbox_dev.connection, saures_inbox_dev.cursor_state,
 saures_inbox_dev.command_receipt, saures_inbox_dev.inbox, saures_inbox_dev.reconciliation
 IN ACCESS EXCLUSIVE MODE;
LOCK TABLE saures_core_dev.migration_history IN SHARE ROW EXCLUSIVE MODE;
""" + f"""
DO $history$
DECLARE core_version integer;
BEGIN
 SELECT max(version) INTO core_version FROM saures_core_dev.migration_history;
 IF core_version IS NULL OR core_version NOT IN (7,8)
   OR (SELECT count(*) FROM saures_core_dev.migration_history)<>core_version
   OR EXISTS (SELECT 1 FROM saures_core_dev.migration_history h
       LEFT JOIN jsonb_to_recordset({manifest}) e(version integer,filename text,sha256 text) USING(version)
       WHERE (h.filename,h.sha256) IS DISTINCT FROM (e.filename,e.sha256)) THEN
   RAISE EXCEPTION 'Inbox upgrade Core migration history mismatch';
 END IF;
 IF core_version=7 AND to_regclass('saures_inbox_dev.core8_upgrade_history') IS NOT NULL THEN
   RAISE EXCEPTION 'Inbox upgrade unexpected prior marker';
 ELSIF core_version=8 THEN
   IF to_regclass('saures_inbox_dev.core8_upgrade_history') IS NULL THEN
     RAISE EXCEPTION 'Inbox upgrade Core 8 has no paired history marker';
   END IF;
   IF (SELECT count(*) FROM saures_inbox_dev.core8_upgrade_history)<>1 OR NOT EXISTS (
       SELECT 1 FROM saures_inbox_dev.core8_upgrade_history WHERE {marker}) THEN
     RAISE EXCEPTION 'Inbox upgrade paired history mismatch';
   END IF;
 END IF;
END $history$;
""" + catalog_guard(old_apply, new_apply, change, final=False) + rf"""
SELECT max(version)=7 AS needs_upgrade FROM saures_core_dev.migration_history
\gset
\if :needs_upgrade
CREATE TEMP TABLE inbox_upgrade_identity ON COMMIT DROP AS {IDENTITIES};
ALTER SCHEMA saures_inbox_dev RENAME TO saures_inbox_dev_core8_transition;
{core_sql}
INSERT INTO saures_core_dev.migration_history(version,filename,sha256)
 VALUES (8,'{CORE_008}','{CORE_008_SHA}');
ALTER SCHEMA saures_inbox_dev_core8_transition RENAME TO saures_inbox_dev;
{inbox_sql}
INSERT INTO saures_inbox_dev.core8_upgrade_history(version,filename,sha256,inbox_001_sha256,core_008_sha256)
 VALUES (2,'{UPGRADE}','{digest}','{LEGACY_SHA}','{CORE_008_SHA}');
DO $identity$
BEGIN
 IF EXISTS (SELECT * FROM pg_temp.inbox_upgrade_identity EXCEPT ({IDENTITIES})) THEN
   RAISE EXCEPTION 'Inbox upgrade changed original object identity or ACL';
 END IF;
END $identity$;
\endif
""" + catalog_guard(old_apply, new_apply, change, final=True) + "\nCOMMIT;\n"


def apply(url: str) -> None:
    env = {key: value for key, value in os.environ.items() if not key.upper().startswith('PG')}
    env.update(PGPASSWORD=demo_database(url), PGCONNECT_TIMEOUT='5', PGCLIENTENCODING='UTF8')
    subprocess.run([shutil.which('psql') or 'psql', '-X', '-q', '--no-password', '-h', '127.0.0.1',
                    '-p', '55432', '-U', 'saures_demo', '-d', 'saures_demo', '-v', 'ON_ERROR_STOP=1', '-f', '-'],
                   input=render(), text=True, encoding='utf-8', env=env, check=True, timeout=90)


if __name__ == '__main__':
    apply(os.environ['DATABASE_URL'])
