"""Run the Core split-role upgrade/restore rehearsal against isolated synthetic databases."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from core_migrate import SERIES, demo_database, render

SCHEMA = 'saures_core_dev'
WORKER = '10000000-0000-4000-8000-000000000001'
SUCCESSOR = '10000000-0000-4000-8000-000000000002'
DONE = '20000000-0000-4000-8000-000000000001'
EXTERNAL = '20000000-0000-4000-8000-000000000002'
ACTIVE = '20000000-0000-4000-8000-000000000003'
VERSION = 8


class Rehearsal:
    def __init__(self, connection_password=None):
        token = secrets.token_hex(6)
        self.databases = [f'saures_core_{target}_{token}' for target in ('source', 'restore')]
        self.roles = {role: f'saures_core_{role}_{token}'
                      for role in ('owner', 'migrator', 'runtime', 'backup')}
        self.env = {key: value for key, value in os.environ.items() if not key.upper().startswith('PG')}
        password = demo_database(os.environ['DATABASE_URL']) if connection_password is None else connection_password
        self.env.update(PGPASSWORD=password, PGCONNECT_TIMEOUT='5',
                        PGCLIENTENCODING='UTF8')
        source_port = self.port('SAURES_CORE_REHEARSAL_PORT', '55432')
        restore_port = self.port('SAURES_CORE_REHEARSAL_RESTORE_PORT', source_port)
        self.ports = dict(zip(self.databases, (source_port, restore_port)))
        self.created_databases = []
        self.created_roles = []

    @staticmethod
    def port(key, default):
        port = os.environ.get(key, default)
        if not port.isascii() or not port.isdecimal() or not 1024 <= int(port) <= 65535:
            raise ValueError('Expected a valid unprivileged loopback test port')
        return port

    def connection(self, db, port=None):
        return ['-h', '127.0.0.1', '-p', port or self.ports[db], '-U', 'saures_demo', '--no-password']

    def command(self, tool, db, args):
        result = subprocess.run([tool, *self.connection(db), '-d', db, *args], env=self.env,
                                capture_output=True, text=True, timeout=60)
        if result.returncode != 0:
            raise AssertionError(result.stderr)
        return result.stdout.strip()

    def psql_options(self, db):
        return ['-X', '-qAt', '-v', 'ON_ERROR_STOP=1', '-d', db, '-f', '-']

    def sql(self, db, query, *, role=None, fail=None, port=None):
        if role is not None:
            query = f'SET SESSION AUTHORIZATION {self.roles[role]};\n' + query
        args = ['psql', *self.connection(db, port), *self.psql_options(db)]
        run = subprocess.run(args, env=self.env, input=query, capture_output=True, text=True, timeout=20)
        if fail is None:
            assert run.returncode == 0, run.stderr
        else:
            assert run.returncode == 3 and fail in run.stderr, run.stderr
        return run.stdout.strip()

    def verify_servers(self):
        for port in set(self.ports.values()):
            identity = self.sql('saures_demo', """
                SELECT current_user,current_database(),rolsuper
                FROM pg_catalog.pg_roles WHERE rolname=current_user;
            """, port=port)
            assert identity == 'saures_demo|saures_demo|t', 'Requires disposable synthetic PostgreSQL'
            assert self.sql('saures_demo', "SELECT value FROM saures_pilot.meta WHERE key='mode';",
                            port=port) == 'demo'

    def provision(self):
        owner = self.roles['owner']
        for port in set(self.ports.values()):
            for role in self.roles.values():
                self.sql('saures_demo', f'CREATE ROLE {role} NOLOGIN NOINHERIT;', port=port)
                self.created_roles.append((port, role))
            self.sql('saures_demo', f"GRANT {owner} TO {self.roles['migrator']};", port=port)
        for db, port in self.ports.items():
            self.sql('saures_demo', f"CREATE DATABASE {db} OWNER {owner} TEMPLATE template0;", port=port)
            self.created_databases.append(db)
            self.sql(db, 'ALTER DEFAULT PRIVILEGES REVOKE EXECUTE ON FUNCTIONS FROM PUBLIC;', role='owner')
            self.sql(db, f"""
                REVOKE ALL ON DATABASE {db} FROM PUBLIC;
                GRANT CONNECT ON DATABASE {db} TO {self.roles['runtime']}, {self.roles['backup']},
                    {self.roles['migrator']};
                CREATE SCHEMA saures_pilot;
                CREATE TABLE saures_pilot.meta (key text PRIMARY KEY, value text NOT NULL);
                INSERT INTO saures_pilot.meta VALUES ('mode','demo');
                GRANT USAGE ON SCHEMA saures_pilot TO {owner};
                GRANT SELECT ON saures_pilot.meta TO {owner};
            """)

    def cleanup(self):
        for db in reversed(self.created_databases):
            self.sql('saures_demo', f'DROP DATABASE {db} WITH (FORCE);', port=self.ports[db])
        for port, role in reversed(self.created_roles):
            self.sql('saures_demo', f'DROP ROLE {role};', port=port)

    def migration(self, series=SERIES):
        return f"SET ROLE {self.roles['owner']};\n" + render(series, role_rehearsal=True)

    def configure_backup(self, db):
        backup = self.roles['backup']
        self.sql(db, f"""
            REVOKE ALL ON SCHEMA {SCHEMA} FROM PUBLIC;
            REVOKE ALL ON ALL TABLES IN SCHEMA {SCHEMA} FROM PUBLIC;
            REVOKE ALL ON ALL FUNCTIONS IN SCHEMA {SCHEMA} FROM PUBLIC;
            GRANT USAGE ON SCHEMA {SCHEMA} TO {backup};
            GRANT SELECT ON ALL TABLES IN SCHEMA {SCHEMA} TO {backup};
            GRANT SELECT ON ALL SEQUENCES IN SCHEMA {SCHEMA} TO {backup};
        """, role='owner')

    def grant_runtime(self, db):
        runtime = self.roles['runtime']
        self.sql(db, f"""
            GRANT USAGE ON SCHEMA {SCHEMA} TO {runtime};
            GRANT SELECT ON {SCHEMA}.runtime_projection TO {runtime};
            GRANT EXECUTE ON FUNCTION {SCHEMA}.require_runtime_version(integer),
              {SCHEMA}.claim_internal(uuid,integer),
              {SCHEMA}.receive_internal(uuid,uuid,bigint,text,integer),
              {SCHEMA}.finish_internal(uuid,uuid,bigint,text,integer),
              {SCHEMA}.write_runtime_projection(uuid,uuid,bigint,integer) TO {runtime};
        """, role='owner')

    def interrupted_migration(self, db, series, wait_event):
        application = 'saures-rehearsal-' + db
        args = ['psql', *self.connection(db), *self.psql_options(db)]
        with subprocess.Popen(args, env={**self.env, 'PGAPPNAME': application}, stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) as process:
            migration = f"SET SESSION AUTHORIZATION {self.roles['migrator']};\n" + self.migration(series)
            with ThreadPoolExecutor(max_workers=1) as pool:
                result = pool.submit(process.communicate, migration, 22)
                try:
                    pid = self.wait_for_activity(db, application, wait_event)
                    assert self.sql(db, f'SELECT pg_terminate_backend({pid});') == 't'
                    result.result(timeout=5)
                    assert process.returncode not in (0, None)
                finally:
                    if process.poll() is None:
                        process.kill()

    def wait_for_activity(self, db, application, event):
        for _ in range(100):
            result = self.sql(db, f"""
                SELECT pid FROM pg_stat_activity WHERE datname=current_database()
                  AND application_name='{application}' AND wait_event='{event}';
            """)
            if result:
                return int(result)
            time.sleep(.02)
        raise AssertionError(f'Backend did not reach {event} checkpoint')

    def insert(self, db, event, delivery):
        self.sql(db, f"""
            INSERT INTO {SCHEMA}.outbox
              (event_id,event_type,schema_version,aggregate_id,aggregate_version,correlation_id,payload,delivery)
            VALUES ('{event}','core.synthetic.projection',1,'synthetic',1,'{event}','{{}}','{delivery}');
        """, role='owner')

    def checksums(self, db):
        sums = {}
        for table in ('migration_history', 'outbox', 'consumer_receipt', 'runtime_projection',
                      'module_flag_state', 'module_flags', 'module_flag_dependencies', 'module_flag_audit'):
            rows = self.sql(db, f'SELECT to_jsonb(row) FROM {SCHEMA}.{table} row ORDER BY 1;', role='backup')
            count = int(self.sql(db, f'SELECT count(*) FROM {SCHEMA}.{table};', role='backup'))
            sums[table] = (count, sha256(rows.encode()).hexdigest())
        sequence = self.sql(db,
                            f"SELECT last_value || '|' || is_called FROM {SCHEMA}.module_flag_audit_id_seq;",
                            role='backup')
        sums['module_flag_audit_id_seq'] = (1, sha256(sequence.encode()).hexdigest())
        return sums

    def backup(self, db, path):
        self.command('pg_dump', db, ['--role', self.roles['backup'], '--format=custom',
                                 '--no-owner', '--no-acl', '--schema', SCHEMA, '--file', str(path)])
        return sha256(path.read_bytes()).hexdigest()

    def restore(self, db, path, expected):
        assert sha256(path.read_bytes()).hexdigest() == expected, 'Backup bytes changed before restore'
        assert self.sql(db, f"SELECT to_regnamespace('{SCHEMA}') IS NULL;") == 't', 'Expected empty restore target'
        self.command('pg_restore', db, ['--role', self.roles['owner'], '--no-owner',
                                    '--no-acl', '--single-transaction', '--exit-on-error', str(path)])
        self.configure_backup(db)


def test_acl(rehearsal, db):
    sql = rehearsal.sql
    for denied in (
        f'CREATE TABLE {SCHEMA}.unowned (id int);',
        f'ALTER TABLE {SCHEMA}.runtime_projection ADD COLUMN unowned integer;',
        f'SELECT * FROM {SCHEMA}.migration_history;',
        f'SELECT * FROM {SCHEMA}.module_flags;',
        f'SELECT * FROM {SCHEMA}.module_flag_audit;',
        f'SELECT last_value FROM {SCHEMA}.module_flag_audit_id_seq;',
        f'DELETE FROM {SCHEMA}.migration_history;',
        f"UPDATE {SCHEMA}.outbox SET state = 'done';",
        f'DELETE FROM {SCHEMA}.consumer_receipt;',
        f"INSERT INTO {SCHEMA}.runtime_projection VALUES ('{DONE}');",
        f"SELECT * FROM {SCHEMA}.claim_unfenced('{WORKER}',false);",
        f"SELECT {SCHEMA}.finish('{DONE}','{WORKER}',1,'done');",
        f"SELECT {SCHEMA}.receive('{DONE}','{WORKER}',1,'core-runtime-projection');",
        f"SELECT {SCHEMA}.replay('{DONE}');",
    ):
        sql(db, denied, role='runtime', fail='permission denied' if 'ALTER TABLE' not in denied else 'must be owner')
    for denied in (
        f"SELECT nextval('{SCHEMA}.module_flag_audit_id_seq'::regclass);",
        f"SELECT setval('{SCHEMA}.module_flag_audit_id_seq'::regclass, 99, true);",
    ):
        sql(db, denied, role='backup', fail='permission denied')
    for denied in (
        f'DELETE FROM {SCHEMA}.outbox;',
        f"SELECT event_id FROM {SCHEMA}.claim_internal('{WORKER}',{VERSION});",
        f"SELECT {SCHEMA}.finish_internal('{ACTIVE}','{WORKER}',1,'done',{VERSION});",
        f"SELECT {SCHEMA}.write_runtime_projection('{DONE}','{WORKER}',1,{VERSION});",
        f"SELECT {SCHEMA}.receive_internal('{DONE}','{WORKER}',1,'core-runtime-projection',{VERSION});",
    ):
        sql(db, denied, role='backup', fail='permission denied')
    sql(db, f'SELECT * FROM {SCHEMA}.outbox;', role='migrator', fail='permission denied')
    sql(db, f'SELECT 1 FROM {SCHEMA}.require_runtime_version({VERSION});', role='runtime')
    print('Runtime DDL, history, direct queue/receipt administration, unfenced claim and replay denied.')


def test_projection_upgrade_preflight(rehearsal, db, work):
    # Apply precisely the immutable v7 prefix, reproduce the two old bypasses,
    # and verify that v8 refuses bad history without a partial migration.
    legacy = work / 'legacy'
    legacy.mkdir()
    for path in sorted(SERIES.glob('*.sql'))[:VERSION - 1]:
        shutil.copyfile(path, legacy / path.name)
    sql = rehearsal.sql
    sql(db, rehearsal.migration(legacy), role='migrator')
    rehearsal.configure_backup(db)
    rehearsal.grant_runtime(db)
    sql(db, 'CREATE SCHEMA saures_inbox_dev;', role='owner')
    before = rehearsal.checksums(db)
    sql(db, rehearsal.migration(), role='migrator', fail='Installed Inbox requires a separate Core 8 upgrade')
    assert rehearsal.checksums(db) == before
    assert sql(db, "SELECT to_regnamespace('saures_inbox_dev') IS NOT NULL;") == 't'
    sql(db, 'DROP SCHEMA saures_inbox_dev;', role='owner')
    for poison in ('done-only', 'receipt-only'):
        rehearsal.insert(db, DONE, 'internal')
        assert sql(db, f"SELECT event_id FROM {SCHEMA}.claim_internal('{WORKER}',{VERSION - 1});",
                   role='runtime') == DONE
        if poison == 'receipt-only':
            assert sql(db, f"SELECT {SCHEMA}.receive_internal('{DONE}','{WORKER}',1,'core-runtime-projection',{VERSION - 1});",
                       role='runtime') == 't'
        outcome = 'done' if poison == 'done-only' else 'retry'
        assert sql(db, f"SELECT {SCHEMA}.finish_internal('{DONE}','{WORKER}',1,'{outcome}',{VERSION - 1});",
                   role='runtime') == 't'
        before = rehearsal.checksums(db)
        sql(db, rehearsal.migration(), role='migrator', fail='Inconsistent synthetic projection history')
        assert rehearsal.checksums(db) == before
        assert sql(db, f"SELECT to_regprocedure('{SCHEMA}.require_projection_for_receipt()') IS NULL;") == 't'
        # Remove deliberately generated poisons only from this disposable source.
        sql(db, f"DELETE FROM {SCHEMA}.consumer_receipt WHERE event_id='{DONE}';"
                f"DELETE FROM {SCHEMA}.outbox WHERE event_id='{DONE}';", role='owner')
    print('v7 direct finish and receipt-only bypass reproduced; v8 rejects both without changing history or data.')


def test_lock_and_backup(rehearsal, work):
    source, target = rehearsal.databases
    sql = rehearsal.sql
    test_projection_upgrade_preflight(rehearsal, source, work)
    sql(source, rehearsal.migration(), role='migrator')
    rehearsal.configure_backup(source)
    rehearsal.grant_runtime(source)
    test_acl(rehearsal, source)
    rehearsal.insert(source, DONE, 'internal')
    assert sql(source, f"SELECT event_id FROM {SCHEMA}.claim_internal('{WORKER}', {VERSION});",
               role='runtime') == DONE
    assert sql(source, f"SELECT {SCHEMA}.finish_internal('{DONE}','{WORKER}',1,'done',{VERSION});",
               role='runtime') == 'f'
    assert sql(source, f"SELECT {SCHEMA}.finish('{DONE}','{WORKER}',1,'done');", role='owner') == 'f'
    sql(source, f"SELECT {SCHEMA}.receive_internal('{DONE}','{WORKER}',1,'wrong-consumer',{VERSION});",
        role='runtime', fail='Invalid synthetic projection consumer or contract')
    receipt = f"SELECT {SCHEMA}.receive_internal('{DONE}','{WORKER}',1,'core-runtime-projection',{VERSION});"
    sql(source, receipt, role='runtime', fail='Synthetic projection receipt requires its projection')
    sql(source, f"BEGIN; {receipt} SET CONSTRAINTS ALL IMMEDIATE; COMMIT;",
        role='runtime', fail='Synthetic projection receipt requires its projection')
    sql(source, f"BEGIN; {receipt} SELECT {SCHEMA}.finish_internal('{DONE}','{WORKER}',1,'done',{VERSION}); COMMIT;",
        role='runtime', fail='Synthetic projection receipt requires its projection')
    assert sql(source, f"SELECT count(*) FROM {SCHEMA}.consumer_receipt;", role='backup') == '0'
    assert sql(source, f"SELECT state FROM {SCHEMA}.outbox WHERE event_id='{DONE}';", role='backup') == 'leased'
    sql(source, f"SELECT {SCHEMA}.write_runtime_projection('{DONE}','{WORKER}',1,{VERSION});",
        role='runtime', fail='projection consumer receipt')
    sql(source, f"SELECT {SCHEMA}.write_runtime_projection('{DONE}','{SUCCESSOR}',1,{VERSION});",
        role='runtime', fail='active projection lease')
    assert sql(source, f"""
        BEGIN;
        SELECT {SCHEMA}.receive_internal('{DONE}','{WORKER}',1,'core-runtime-projection',{VERSION});
        SELECT 1 FROM {SCHEMA}.write_runtime_projection('{DONE}','{WORKER}',1,{VERSION});
        SELECT {SCHEMA}.finish_internal('{DONE}','{WORKER}',1,'done',{VERSION});
        COMMIT;
    """, role='runtime').splitlines() == ['t', '1', 't']
    rehearsal.insert(source, ACTIVE, 'internal')
    assert sql(source, f"SELECT event_id FROM {SCHEMA}.claim_internal('{WORKER}', {VERSION});",
               role='runtime') == ACTIVE
    rehearsal.insert(source, EXTERNAL, 'external')
    assert sql(source, f"""
        SELECT {SCHEMA}.finish_internal('{EXTERNAL}','{WORKER}',1,'done',{VERSION});
    """, role='runtime') == 'f'
    # Preserve a non-default identity state across pg_dump and pg_restore.
    assert sql(source, f"SELECT setval('{SCHEMA}.module_flag_audit_id_seq'::regclass, 47, true);",
               role='owner') == '47'
    sql(source, rehearsal.migration(), role='migrator', fail='live outbox lease')

    expected = rehearsal.checksums(source)
    assert {key: value[0] for key, value in expected.items()} == {
        'migration_history': VERSION, 'outbox': 3, 'consumer_receipt': 1, 'runtime_projection': 1,
        'module_flag_state': 1, 'module_flags': 5, 'module_flag_dependencies': 6, 'module_flag_audit': 0,
        'module_flag_audit_id_seq': 1,
    }
    archive = work / 'core.pgdump'
    digest = rehearsal.backup(source, archive)

    # Model an independently committed provider receipt outside the restored schema.
    sql(source, "CREATE TABLE saures_pilot.synthetic_provider_receipt (event_id uuid PRIMARY KEY);")
    assert sql(source, f"SELECT event_id FROM {SCHEMA}.claim('{SUCCESSOR}');", role='owner') == EXTERNAL
    sql(source, f"INSERT INTO saures_pilot.synthetic_provider_receipt VALUES ('{EXTERNAL}');")
    assert sql(source, f"SELECT {SCHEMA}.finish('{EXTERNAL}','{SUCCESSOR}',1,'done');", role='owner') == 't'
    assert sql(source, f"SELECT {SCHEMA}.finish_internal('{ACTIVE}','{WORKER}',1,'done',{VERSION});",
               role='runtime') == 'f'
    assert sql(source, f"""
        BEGIN;
        SELECT {SCHEMA}.receive_internal('{ACTIVE}','{WORKER}',1,'core-runtime-projection',{VERSION});
        SELECT 1 FROM {SCHEMA}.write_runtime_projection('{ACTIVE}','{WORKER}',1,{VERSION});
        SELECT {SCHEMA}.finish_internal('{ACTIVE}','{WORKER}',1,'done',{VERSION});
        COMMIT;
    """, role='runtime').splitlines() == ['t', '1', 't']

    series = work / 'upgrade'
    shutil.copytree(SERIES, series)
    change = series / '009_incompatible.sql'
    change.write_text(f'SELECT pg_sleep(5); CREATE TABLE {SCHEMA}.generation_six (id integer);',
                      encoding='utf-8')
    rehearsal.interrupted_migration(source, series, 'PgSleep')
    assert sql(source, f"SELECT to_regclass('{SCHEMA}.generation_six') IS NULL;") == 't'
    assert sql(source, f'SELECT max(version) FROM {SCHEMA}.migration_history;') == str(VERSION)

    args = ['psql', *rehearsal.connection(source), *rehearsal.psql_options(source)]
    session = f"SET SESSION AUTHORIZATION {rehearsal.roles['runtime']};"
    lock = 'BEGIN; SELECT pg_advisory_xact_lock_shared(1533124402, 222); SELECT pg_sleep(22); COMMIT;'
    app = 'saures-role-lock-' + source
    with subprocess.Popen(args, env={**rehearsal.env, 'PGAPPNAME': app}, stdin=subprocess.PIPE,
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, text=True) as holder:
        try:
            holder.stdin.write(session + lock)
            holder.stdin.close()
            rehearsal.wait_for_activity(source, app, 'PgSleep')
            rehearsal.interrupted_migration(source, series, 'advisory')
        finally:
            if holder.poll() is None:
                sql(source, f"SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE application_name='{app}';")
    change.write_text(f'ALTER TABLE {SCHEMA}.runtime_projection ADD COLUMN contract_tag boolean;',
                      encoding='utf-8')
    sql(source, rehearsal.migration(series), role='migrator')
    sql(source, rehearsal.migration(series), role='migrator')
    sql(source, f'SELECT 1 FROM {SCHEMA}.require_runtime_version({VERSION});',
        role='runtime', fail='Incompatible Core schema version')
    sql(source, f"SELECT event_id FROM {SCHEMA}.claim_internal('{WORKER}', {VERSION});",
        role='runtime', fail='Incompatible Core schema version')
    sql(source, f'SELECT 1 FROM {SCHEMA}.require_runtime_version({VERSION + 1});', role='runtime')
    sql(source, rehearsal.migration(), role='migrator', fail='Core migration history differs')
    print('Cross-role advisory lock, termination while blocked and before commit, incompatible upgrade and old worker refusal passed.')

    rehearsal.restore(target, archive, digest)
    assert rehearsal.checksums(target) == expected
    sql(target, f"SELECT event_id FROM {SCHEMA}.claim_internal('{WORKER}',{VERSION});",
        role='runtime', fail='permission denied')
    fence = SERIES.parent / 'core-dev-ops/fence_restore.sql'
    sql(source, fence.read_text(encoding='utf-8'), role='owner', fail='dedicated synthetic restore')
    sql(target, fence.read_text(encoding='utf-8'), role='owner')
    rehearsal.grant_runtime(target)
    test_acl(rehearsal, target)
    assert sql(target, f"SELECT {SCHEMA}.finish_internal('{ACTIVE}','{WORKER}',1,'done',{VERSION});",
               role='runtime') == 'f'
    assert sql(target, f"SELECT state FROM {SCHEMA}.outbox WHERE event_id='{EXTERNAL}';") == 'unknown'
    assert sql(target, f"SELECT {SCHEMA}.replay('{EXTERNAL}');", role='owner') == 'f'
    assert sql(target, f"SELECT event_id,lease_generation FROM {SCHEMA}.claim('{SUCCESSOR}');",
               role='owner') == f'{ACTIVE}|3'
    assert sql(target, f"SELECT event_id FROM {SCHEMA}.claim('{SUCCESSOR}');", role='owner') == ''
    assert sql(source, f"SELECT event_id FROM saures_pilot.synthetic_provider_receipt;") == EXTERNAL
    assert sql(target, f"SELECT {SCHEMA}.replay('{DONE}');", role='owner') == 't'
    assert sql(target, f"SELECT event_id FROM {SCHEMA}.claim_internal('{SUCCESSOR}',{VERSION});",
               role='runtime') == DONE
    assert sql(target, f"SELECT {SCHEMA}.receive_internal('{DONE}','{SUCCESSOR}',2,'core-runtime-projection',{VERSION});",
               role='runtime') == 'f'
    assert sql(target, f"SELECT {SCHEMA}.finish_internal('{DONE}','{SUCCESSOR}',2,'done',{VERSION});",
               role='runtime') == 't'
    assert sql(target, f"SELECT count(*) FROM {SCHEMA}.consumer_receipt;", role='backup') == '1'
    assert sql(target, f"SELECT count(*) FROM {SCHEMA}.runtime_projection;", role='backup') == '1'
    target_kind = 'separate PostgreSQL instance' if len(set(rehearsal.ports.values())) == 2 else 'separate database'
    print(f'Restore to {target_kind}, table and audit sequence state checksums, receipt deduplication, stale fencing and external quarantine passed.')


def main():
    rehearsal = Rehearsal()
    rehearsal.verify_servers()
    try:
        rehearsal.provision()
        with tempfile.TemporaryDirectory(prefix='saures-core-role-') as tmp:
            test_lock_and_backup(rehearsal, Path(tmp))
    finally:
        rehearsal.cleanup()


if __name__ == '__main__':
    main()
