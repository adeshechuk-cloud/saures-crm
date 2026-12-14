"""Apply the versioned Core prototype series to the dedicated synthetic database."""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

from build_gate import NEXT, GateError, demo_database

SERIES = NEXT / 'migration/core-dev'
NAME = re.compile(r'(\d{3})_[a-z][a-z0-9_]*\.sql')

BOOTSTRAP = r"""
\set ON_ERROR_STOP on
SET search_path = pg_catalog;
SET lock_timeout = '15s';
SET statement_timeout = '45s';
SELECT pg_advisory_lock(1533124402, 222);
DO $guard$
BEGIN
 IF (__CORE_SCOPE__) IS DISTINCT FROM TRUE
    OR (SELECT value FROM saures_pilot.meta WHERE key = 'mode') IS DISTINCT FROM 'demo' THEN
   RAISE EXCEPTION 'Core prototype requires the dedicated synthetic CRM database';
 END IF;
 IF to_regclass('saures_core_dev.outbox') IS NOT NULL THEN
   IF EXISTS (SELECT 1 FROM saures_core_dev.outbox
                WHERE state = 'leased' AND lease_until > clock_timestamp()) THEN
     RAISE EXCEPTION 'Core migration blocked by a live outbox lease';
   END IF;
 END IF;
END
$guard$;
BEGIN;
CREATE SCHEMA IF NOT EXISTS saures_core_dev;
CREATE TABLE IF NOT EXISTS saures_core_dev.migration_history (
 version integer PRIMARY KEY CHECK (version > 0),
 filename text NOT NULL,
 sha256 text NOT NULL CHECK (sha256 ~ '^[0-9a-f]{64}$'),
 applied_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
COMMIT;
"""

DEMO_SCOPE = "current_database() = 'saures_demo' AND current_user = 'saures_demo'"
REHEARSAL_SCOPE = """
 current_database() ~ '^saures_core_(source|restore)_[a-f0-9]{12}$'
 AND current_user ~ '^saures_core_owner_[a-f0-9]{12}$'
 AND session_user ~ '^saures_core_migrator_[a-f0-9]{12}$'
 AND right(current_user, 12) = right(current_database(), 12)
 AND right(session_user, 12) = right(current_database(), 12)
"""

STAGE_SCOPE = """
 current_database() = 'saures_demo'
 AND current_user = 'saures_stage_owner'
 AND session_user = 'saures_stage_migrator'
 AND (SELECT value FROM saures_pilot.meta WHERE key = 'stage_core') = 'demo'
"""

STAGE_GRANTS = """
BEGIN;
REVOKE ALL ON SCHEMA saures_core_dev FROM PUBLIC, saures_demo, saures_stage_backup;
REVOKE ALL ON ALL TABLES IN SCHEMA saures_core_dev FROM PUBLIC, saures_demo, saures_stage_backup;
REVOKE ALL ON ALL SEQUENCES IN SCHEMA saures_core_dev FROM PUBLIC, saures_demo, saures_stage_backup;
REVOKE ALL ON ALL FUNCTIONS IN SCHEMA saures_core_dev FROM PUBLIC, saures_demo, saures_stage_backup;
GRANT USAGE ON SCHEMA saures_core_dev TO saures_demo;
GRANT SELECT ON saures_core_dev.runtime_projection, saures_core_dev.queue_metrics TO saures_demo;
GRANT EXECUTE ON FUNCTION saures_core_dev.require_runtime_version(integer),
 saures_core_dev.claim_internal(uuid,integer),
 saures_core_dev.receive_internal(uuid,uuid,bigint,text,integer),
 saures_core_dev.finish_internal(uuid,uuid,bigint,text,integer),
 saures_core_dev.write_runtime_projection(uuid,uuid,bigint,integer),
 saures_core_dev.module_flag_snapshot(),
 saures_core_dev.update_module_flag(text,boolean,bigint,text,bigint,text,uuid) TO saures_demo;
COMMIT;
"""

# This series executes checked-in SQL. Recognize top-level transaction controls,
# preserving PostgreSQL function bodies and quoted literals as opaque text.
SQL_WORDS = re.compile(
    r"--[^\n]*|/\*.*?\*/|\$(?P<tag>[a-zA-Z_0-9]*)\$.*?\$(?P=tag)\$"
    r"|(?:[eE])?'(?:''|[^'])*'|\"(?:\"\"|[^\"])*\"|[a-zA-Z_][a-zA-Z_0-9]*|;",
    re.S,
)
TRANSACTION_HEADS = {'BEGIN', 'START', 'COMMIT', 'END', 'ABORT', 'ROLLBACK', 'SAVEPOINT', 'RELEASE', 'PREPARE'}


def validate_sql(content: str) -> None:
    if not content.strip() or '\\' in content:
        raise GateError('Core migrations must contain SQL without psql commands')
    first = True
    for match in SQL_WORDS.finditer(content):
        token = match[0]
        if token.startswith('/*') and '/*' in token[2:]:
            raise GateError('Nested block comments are unsupported in Core migrations')
        if token.startswith(('--', '/*')):
            continue
        if token == ';':
            first = True
        elif first:
            if token.upper() in TRANSACTION_HEADS:
                raise GateError('Core migration transactions are controlled by the runner')
            first = False
    if not first:
        raise GateError('Core migration must terminate with a semicolon')



def render(directory: Path = SERIES, *, role_rehearsal: bool = False, closed_stage: bool = False) -> str:
    """Snapshot bytes once so the applied content and checksum cannot diverge."""
    files = sorted(directory.glob('*.sql'))
    if not files:
        raise GateError('Empty Core migration series')
    manifest = []
    changes = []
    for version, path in enumerate(files, 1):
        match = NAME.fullmatch(path.name)
        if not match or int(match[1]) != version:
            raise GateError('Core migration versions must be unique and contiguous from 001')
        raw = path.read_bytes()
        content = raw.decode('utf-8')
        validate_sql(content)
        digest = hashlib.sha256(raw).hexdigest()
        manifest.append({'version': version, 'filename': path.name, 'sha256': digest})
        changes.append(rf"""
SELECT EXISTS (SELECT 1 FROM saures_core_dev.migration_history WHERE version = {version}) AS applied
\gset
\if :applied
\else
BEGIN;
{content}
INSERT INTO saures_core_dev.migration_history(version, filename, sha256)
 VALUES ({version}, '{path.name}', '{digest}');
COMMIT;
\endif
""")
    # Filenames and digests above are limited to ASCII and cannot terminate the literal.
    expected = json.dumps(manifest, separators=(',', ':'))
    if role_rehearsal and closed_stage:
        raise GateError('Select exactly one explicit Core migration scope')
    if closed_stage:
        scope = STAGE_SCOPE
    else:
        scope = REHEARSAL_SCOPE if role_rehearsal else DEMO_SCOPE
    setup = 'SET ROLE saures_stage_owner;\n' if closed_stage else ''
    grants = STAGE_GRANTS if closed_stage else ''
    return setup + BOOTSTRAP.replace('__CORE_SCOPE__', scope) + f"""
DO $verify$
BEGIN
 IF EXISTS (
   SELECT 1 FROM saures_core_dev.migration_history AS h
   LEFT JOIN jsonb_to_recordset('{expected}'::jsonb)
     AS e(version integer, filename text, sha256 text) USING (version)
   WHERE (h.filename, h.sha256) IS DISTINCT FROM (e.filename, e.sha256)
 ) OR (SELECT count(*) <> COALESCE(max(version), 0) FROM saures_core_dev.migration_history) THEN
   RAISE EXCEPTION 'Core migration history differs from the versioned series';
 END IF;
END
$verify$;
""" + ''.join(changes) + grants + '\nSELECT pg_advisory_unlock(1533124402, 222);\n'


def apply(url: str, directory: Path = SERIES) -> None:
    env = {key: value for key, value in os.environ.items() if not key.upper().startswith('PG')}
    env.update(PGPASSWORD=demo_database(url), PGCONNECT_TIMEOUT='5', PGCLIENTENCODING='UTF8')
    psql = shutil.which('psql') or 'psql'
    subprocess.run(
        [psql, '-X', '-q', '--no-password', '-h', '127.0.0.1', '-p', '55432',
         '-U', 'saures_demo', '-d', 'saures_demo', '-v', 'ON_ERROR_STOP=1', '-f', '-'],
        input=render(directory), text=True, encoding='utf-8', env=env, check=True, timeout=90,
    )


if __name__ == '__main__':
    apply(os.environ['DATABASE_URL'])
