"""Physical point-in-time recovery on disposable PostgreSQL 16 clusters."""
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import tempfile
import time

from auth_restore_pitr import AuthRestoreChecks
from core_role_upgrade_pg import ACTIVE, DONE, EXTERNAL, SCHEMA, SERIES, SUCCESSOR, VERSION, WORKER
from core_role_upgrade_pg import Rehearsal, test_acl

CHECKPOINT = 'saures_core_restore_point'
AFTER = '20000000-0000-4000-8000-000000000004'
SESSIONS = ('pilot_sessions', 'pilot_partner_sessions', 'pilot_customer_sessions')


class PhysicalRehearsal(Rehearsal):
    def __init__(self, work, binary):
        super().__init__(connection_password='')
        self.work, self.binary = work, binary
        self.source, self.target = self.databases
        self.source_data, self.target_data = work / 'source', work / 'restore'
        self.archive = work / 'wal'
        self.source_socket, self.target_socket = work / 'src', work / 'dst'
        for folder in (self.archive, self.source_socket, self.target_socket):
            folder.mkdir(mode=0o700)
        self.ports = {self.source: self.source_socket}
        self.env['PATH'] = f"{binary}{os.pathsep}{self.env.get('PATH', '')}"

    def connection(self, db, port=None):
        return ['-h', str(port or self.ports[db]), '-U', 'saures_demo', '--no-password']

    def tool(self, name, *args):
        proc = subprocess.run([self.binary / name, *args], env=self.env, text=True,
                              capture_output=True, timeout=60)
        if proc.returncode:
            raise AssertionError(f'{name} failed: {proc.stderr.strip()}')
        return proc.stdout.strip()

    @staticmethod
    def config(data, settings):
        with (data / 'postgresql.conf').open('a', encoding='utf-8') as config:
            for key, value in settings.items():
                escaped = value.replace("'", "''")
                config.write(f"\n{key} = '{escaped}'\n")

    def start(self, data, socket, label):
        options = shlex.join(['-c', 'listen_addresses=', '-k', str(socket), '-c', 'unix_socket_permissions=0700'])
        logfile = self.work / f'{label}.log'
        try:
            self.tool('pg_ctl', '-D', data, '-o', options, '-l', logfile, '-t', '35', '-w', 'start')
        except AssertionError as err:
            detail = logfile.read_text(encoding='utf-8', errors='replace') if logfile.is_file() else ''
            raise AssertionError(f'{err}\n{detail}') from err

    def stop(self, data):
        if (data / 'postmaster.pid').exists():
            self.tool('pg_ctl', '-D', data, '-m', 'fast', '-t', '20', '-w', 'stop')

    def create_source(self):
        self.tool('initdb', '-D', self.source_data, '--username=saures_demo', '--auth-local=trust',
                  '--auth-host=reject', '--encoding=UTF8', '--no-locale', '--wal-segsize=1')
        wal = shlex.quote(str(self.archive))
        self.config(self.source_data, {
            'wal_level': 'replica', 'archive_mode': 'on',
            'archive_command': f'test ! -f {wal}/%f && cp "%p" {wal}/%f.tmp && mv {wal}/%f.tmp {wal}/%f',
        })
        self.start(self.source_data, self.source_socket, 'source')
        self.sql('postgres', 'CREATE DATABASE saures_demo;', port=self.source_socket)
        self.provision()
        self.sql(self.source, self.migration(), role='migrator')
        self.configure_backup(self.source)
        self.grant_runtime(self.source)
        for table in SESSIONS:
            self.sql(self.source, f"""CREATE TABLE saures_pilot.{table} (id text PRIMARY KEY);
                INSERT INTO saures_pilot.{table} VALUES ('before-target-session');""")
        self.sql(self.source, 'CREATE ROLE saures_pitr_backup LOGIN REPLICATION NOSUPERUSER NOINHERIT;')

    def snapshot(self, base):
        self.tool('pg_basebackup', '-h', self.source_socket, '-U', 'saures_pitr_backup',
                  '--no-password', '--checkpoint=fast', '--wal-method=stream', '-D', base)
        self.tool('pg_verifybackup', base)

    def restore_cluster(self, base):
        shutil.copytree(base, self.target_data)
        wal = shlex.quote(str(self.archive))
        self.config(self.target_data, {
            'archive_mode': 'off', 'restore_command': f'cp {wal}/%f "%p"',
            'recovery_target_name': CHECKPOINT, 'recovery_target_action': 'promote',
        })
        (self.target_data / 'recovery.signal').touch()
        self.start(self.target_data, self.target_socket, 'restore')
        self.ports[self.target] = self.target_socket
        deadline = time.monotonic() + 10
        while self.sql('postgres', 'SELECT pg_is_in_recovery();', port=self.target_socket) != 'f':
            assert time.monotonic() < deadline, 'Target did not reach the named restore point'
            time.sleep(.05)
        self.sql('postgres', f'ALTER DATABASE {self.source} RENAME TO {self.target};', port=self.target_socket)

    def block_runtime(self):
        role = self.roles['runtime']
        self.sql(self.target, f"""
            ALTER ROLE {role} NOLOGIN;
            ALTER ROLE saures_pitr_backup NOLOGIN;
            REVOKE CONNECT ON DATABASE {self.target} FROM {role};
            SELECT pg_terminate_backend(pid) FROM pg_stat_activity
             WHERE datname=current_database() AND usename='{role}' AND pid<>pg_backend_pid();
            REVOKE ALL ON SCHEMA {SCHEMA} FROM {role};
            REVOKE ALL ON ALL TABLES IN SCHEMA {SCHEMA} FROM {role};
            REVOKE ALL ON ALL FUNCTIONS IN SCHEMA {SCHEMA} FROM {role};
        """)
        self.configure_backup(self.target)
        self.sql(self.target, f'SELECT 1 FROM {SCHEMA}.require_runtime_version({VERSION});',
                 role='runtime', fail='permission denied')

    def verify_restored_security(self):
        owner = self.roles['owner']
        assert self.sql(self.target, f"""
            SELECT count(*) FROM pg_namespace n
            WHERE n.nspname='{SCHEMA}' AND n.nspowner<>'{owner}'::regrole;
            SELECT count(*) FROM pg_class c JOIN pg_namespace n ON c.relnamespace=n.oid
            WHERE n.nspname='{SCHEMA}' AND c.relowner<>'{owner}'::regrole;
            SELECT count(*) FROM pg_proc p JOIN pg_namespace n ON p.pronamespace=n.oid
            WHERE n.nspname='{SCHEMA}' AND
              (p.proowner<>'{owner}'::regrole OR
               (p.prosecdef AND NOT ('search_path=pg_catalog'=ANY(coalesce(p.proconfig, ARRAY[]::text[])))) OR
               EXISTS (SELECT 1 FROM aclexplode(coalesce(p.proacl, acldefault('f', p.proowner))) a WHERE a.grantee=0));
            SELECT count(*) FROM pg_proc p JOIN pg_namespace n ON p.pronamespace=n.oid
            WHERE n.nspname='{SCHEMA}' AND p.prosecdef;
        """).splitlines() == ['0', '0', '0', '7']
        assert self.sql(self.target, f"""
            BEGIN;
            CREATE FUNCTION {SCHEMA}.pitr_acl_probe() RETURNS int LANGUAGE sql AS 'SELECT 1';
            SELECT has_function_privilege('{self.roles['backup']}', '{SCHEMA}.pitr_acl_probe()', 'EXECUTE');
            ROLLBACK;
        """, role='owner') == 'f'

    def prepare_restore_point(self):
        source = self.source
        self.insert(source, DONE, 'internal')
        assert self.sql(source, f"SELECT event_id FROM {SCHEMA}.claim_internal('{WORKER}',{VERSION});",
                        role='runtime') == DONE
        assert self.sql(source, f"""
            BEGIN;
            SELECT {SCHEMA}.receive_internal('{DONE}','{WORKER}',1,'core-runtime-projection',{VERSION});
            SELECT 1 FROM {SCHEMA}.write_runtime_projection('{DONE}','{WORKER}',1,{VERSION});
            SELECT {SCHEMA}.finish_internal('{DONE}','{WORKER}',1,'done',{VERSION});
            COMMIT;
        """, role='runtime').splitlines() == ['t', '1', 't']
        self.insert(source, ACTIVE, 'internal')
        assert self.sql(source, f"SELECT event_id FROM {SCHEMA}.claim_internal('{WORKER}',{VERSION});",
                        role='runtime') == ACTIVE
        self.insert(source, EXTERNAL, 'external')
        hashes = self.checksums(source)
        point = self.sql(source, f"SELECT clock_timestamp(), pg_create_restore_point('{CHECKPOINT}');")
        saved_at, lsn = point.split('|')
        return hashes, datetime.fromisoformat(saved_at).astimezone(timezone.utc), lsn

    def record_after_target(self, provider_file):
        self.insert(self.source, AFTER, 'internal')
        assert self.sql(self.source, f"SELECT event_id FROM {SCHEMA}.claim('{SUCCESSOR}');", role='owner') == EXTERNAL
        # The provider ledger is outside both clusters and survives recovery.
        with provider_file.open('x', encoding='ascii') as ledger:
            ledger.write(EXTERNAL + '\n')
            ledger.flush()
            os.fsync(ledger.fileno())
        assert self.sql(self.source, f"SELECT {SCHEMA}.finish('{EXTERNAL}','{SUCCESSOR}',1,'done');",
                        role='owner') == 't'
        self.sql(self.source, "INSERT INTO saures_pilot.pilot_sessions VALUES ('after-target-session');")
        cutoff = datetime.fromisoformat(self.sql(self.source, 'SELECT clock_timestamp();')).astimezone(timezone.utc)
        segment = self.sql(self.source, 'SELECT pg_walfile_name(pg_current_wal_insert_lsn());')
        self.sql(self.source, 'SELECT pg_switch_wal();')
        deadline = time.monotonic() + 15
        while not (self.archive / segment).is_file():
            assert time.monotonic() < deadline, 'Required WAL segment did not archive'
            time.sleep(.05)
        self.stop(self.source_data)
        return cutoff, segment

    def validate_data(self, hashes):
        target = self.target
        assert self.checksums(target) == hashes
        assert self.sql(target, f"SELECT count(*) FROM {SCHEMA}.outbox WHERE event_id='{AFTER}';") == '0'
        assert self.sql(target, f"SELECT event_id FROM {SCHEMA}.consumer_receipt;") == DONE
        history = self.sql(target, f"SELECT filename, sha256 FROM {SCHEMA}.migration_history ORDER BY version;")
        assert history.splitlines() == [f'{file.name}|{sha256(file.read_bytes()).hexdigest()}'
                                        for file in sorted(SERIES.glob('*.sql'))]
        assert self.sql(target, 'SELECT id FROM saures_pilot.pilot_sessions;') == 'before-target-session'

    def fence_and_admit(self, provider_file):
        target = self.target
        self.sql(target, 'BEGIN; ' + ' '.join(f'DELETE FROM saures_pilot.{table};' for table in SESSIONS) + ' COMMIT;')
        for table in SESSIONS:
            assert self.sql(target, f'SELECT count(*) FROM saures_pilot.{table};') == '0'
        fence = SERIES.parent / 'core-dev-ops/fence_restore.sql'
        self.sql(target, fence.read_text(encoding='utf-8'), role='owner')
        assert self.sql(target, f"SELECT state FROM {SCHEMA}.outbox WHERE event_id='{EXTERNAL}';") == 'unknown'
        assert provider_file.read_text(encoding='ascii').splitlines() == [EXTERNAL]
        assert self.sql(target, f"SELECT {SCHEMA}.replay('{EXTERNAL}');", role='owner') == 'f'
        self.grant_runtime(target)
        test_acl(self, target)
        assert self.sql(target, f"SELECT {SCHEMA}.finish_internal('{ACTIVE}','{WORKER}',1,'done',{VERSION});",
                        role='runtime') == 'f'
        self.sql(target, f"SELECT {SCHEMA}.write_runtime_projection('{ACTIVE}','{WORKER}',1,{VERSION});",
                 role='runtime', fail='active projection lease')
        assert self.sql(target, f"SELECT event_id,lease_generation FROM {SCHEMA}.claim('{SUCCESSOR}');",
                        role='owner') == f'{ACTIVE}|3'
        assert self.sql(target, f"SELECT event_id FROM {SCHEMA}.claim('{SUCCESSOR}');", role='owner') == ''


def main():
    if os.geteuid() == 0:
        raise SystemExit('Run the disposable PITR under an unprivileged OS account')
    bindir = os.environ.get('SAURES_PG_BINDIR')
    assert_nest_admission = os.environ.get('SAURES_PITR_ASSERT_API') == '1'
    if not bindir:
        bindir = subprocess.check_output(['pg_config', '--bindir'], text=True, timeout=10).strip()
    with tempfile.TemporaryDirectory(prefix='saures-pitr-') as folder:
        work = Path(folder)
        rehearsal = PhysicalRehearsal(work, Path(bindir).resolve())
        version = rehearsal.tool('postgres', '--version')
        if '(PostgreSQL) 16.' not in version:
            raise SystemExit('PITR rehearsal requires PostgreSQL 16 binaries')
        try:
            rehearsal.create_source()
            base = work / 'base'
            auth = AuthRestoreChecks(rehearsal, SERIES.parent)
            auth.before_target()
            rehearsal.snapshot(base)
            hashes, saved_at, lsn = rehearsal.prepare_restore_point()
            ledger = work / 'provider-ledger'
            auth.after_target()
            cutoff, segment = rehearsal.record_after_target(ledger)
            # Simulate loss of the stopped source. The checked backup and WAL remain intact.
            shutil.rmtree(rehearsal.source_data)
            rto_start = time.monotonic()
            rehearsal.restore_cluster(base)
            rehearsal.block_runtime()
            rehearsal.verify_restored_security()
            rehearsal.validate_data(hashes)
            rehearsal.fence_and_admit(ledger)
            break_glass = auth.check_restored(assert_nest_admission)
            report = json.dumps({
                'scenario': 'synthetic Core physical PITR', 'postgres': version,
                'auth_restore': {
                    'parallel_admission_checks_denied': 4,
                    'nest_startup_refusal_checked': assert_nest_admission,
                    'break_glass': break_glass,
                    'recovered_stale_artifacts_then_revoked': [
                        'invite', 'reset', 'mfa-enrollment', 'mfa-login', 'recovery-code', 'totp-factor',
                        'staff-bearer', 'partner-bearer', 'customer-bearer', 'old-password',
                    ],
                    'restored_subjects_remain_disabled': True,
                    'plaintext_secret_checks': ['archived-wal', 'backup-manifest', 'evidence', 'postgresql-logs'],
                },
                'restore_point_lsn': lsn, 'archived_wal_segment': segment,
                'archived_wal_sha256': sha256((rehearsal.archive / segment).read_bytes()).hexdigest(),
                'base_backup_manifest_sha256': sha256((base / 'backup_manifest').read_bytes()).hexdigest(),
                'target_utc': saved_at.isoformat(), 'source_cutoff_utc': cutoff.isoformat(),
                'rto_seconds_copy_to_validated_local_runtime_acl': round(time.monotonic() - rto_start, 3),
                'rpo_seconds_checkpoint_to_source_cutoff': (cutoff - saved_at).total_seconds(),
                'known_excluded_after_target': {'outbox_insert': 1, 'outbox_transition': 1, 'session_insert': 1},
                'recovered_table_counts_and_sha256_before_fencing': hashes,
            }, indent=2, sort_keys=True)
            evidence = work / 'pitr-evidence.json'
            evidence.write_text(report, encoding='utf-8')
            auth.check_no_plaintext([base / 'backup_manifest', evidence, work / 'source.log',
                                     work / 'restore.log', *rehearsal.archive.iterdir(),
                                     *(work / 'break-glass').glob('audit*.json')])
            if assert_nest_admission and (audit_dir := os.environ.get('SAURES_PITR_AUDIT_DIR')):
                auth.break_glass_checks.retain_audit(Path(audit_dir))
            print(report)
        finally:
            try:
                rehearsal.stop(rehearsal.target_data)
            finally:
                rehearsal.stop(rehearsal.source_data)


if __name__ == '__main__':
    main()
