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
 IF current_database() <> 'saures_demo' OR current_user <> 'saures_demo'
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



def render(directory: Path = SERIES) -> str:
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
    return BOOTSTRAP + f"""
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
""" + ''.join(changes) + '\nSELECT pg_advisory_unlock(1533124402, 222);\n'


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
