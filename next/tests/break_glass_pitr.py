"""Exercise the compiled operator CLI against the restored physical cluster."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, contextmanager
from hashlib import sha256
from pathlib import Path
from urllib.parse import quote, urlencode
import base64
import hmac
import json
import os
import secrets
import stat
import subprocess
import time

TARGET = 91001
REVIEWER = 'saures_pitr_reviewer'
OPERATOR = 'saures_pitr_operator_one'
OTHER_OPERATOR = 'saures_pitr_operator_two'
EXECUTOR = 'saures_pitr_executor_one'
OTHER_EXECUTOR = 'saures_pitr_executor_two'
RUNTIME = 'saures_pitr_runtime'
LOGIN = 'synthetic-restore-admin'
SCRIPT = Path(__file__).absolute().parents[1] / 'dist/api/apps/api/src/auth-break-glass.js'


class BreakGlassChecks:
    def __init__(self, auth):
        self.auth = auth
        self.root = auth.rehearsal.work / 'break-glass'
        self.root.mkdir(mode=0o700)
        self.identity_passwords = {actor: secrets.token_hex(32) for actor in (
            REVIEWER, OPERATOR, OTHER_OPERATOR, EXECUTOR, OTHER_EXECUTOR, RUNTIME,
        )}
        self.secret_values = list(self.identity_passwords.values())
        self.cli_responses = []

    def configure(self):
        groups = {
            REVIEWER: 'saures_auth_recovery_reviewer',
            OPERATOR: 'saures_auth_recovery_operator',
            OTHER_OPERATOR: 'saures_auth_recovery_operator',
            EXECUTOR: 'saures_auth_recovery_executor',
            OTHER_EXECUTOR: 'saures_auth_recovery_executor',
        }
        for actor, password in self.identity_passwords.items():
            self.auth.sql(f"CREATE ROLE {actor} LOGIN PASSWORD '{password}';")
            if actor in groups:
                self.auth.sql(f'GRANT {groups[actor]} TO {actor};')
        self.auth.sql(f'GRANT USAGE ON SCHEMA saures_pilot TO {RUNTIME};')
        pg_hba = self.auth.rehearsal.source_data / 'pg_hba.conf'
        private_roles = ','.join(self.identity_passwords)
        pg_hba.write_text(f'local saures_demo {private_roles} scram-sha-256\n' + pg_hba.read_text())
        self.auth.rehearsal.tool('pg_ctl', '-D', self.auth.rehearsal.source_data, 'reload')

    def env(self, actor, *, restore=False, password=None):
        socket = self.auth.rehearsal.target_socket
        password = self.identity_passwords[actor] if password is None else password
        params = urlencode({'host': str(socket), 'schema': 'saures_pilot'})
        url = f'postgresql://{actor}:{quote(password)}@localhost/saures_demo?{params}'
        key = 'SAURES_AUTH_RECOVERY_EXECUTOR_DSN' if restore else 'SAURES_AUTH_RECOVERY_DSN'
        return {
            **self.auth.app_test_env(), key: url, 'SAURES_PILOT_DEMO': '1', 'SAURES_AUTH_BREAK_GLASS': '1',
            'SAURES_SYNTHETIC_AUTH_KEY_VERSION': 'pitr-fixture',
            'SAURES_SYNTHETIC_AUTH_KEYS': json.dumps({'pitr-fixture': self.auth.key}),
        }

    def process(self, actor, command, *arguments, password=None):
        env = self.env(actor, restore=command == 'restore', password=password)
        return subprocess.Popen(['node', SCRIPT, command, *map(str, arguments)], env=env,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)

    def result(self, job, label, *, expected=0):
        stdout, stderr = job.communicate(timeout=15)
        self.cli_responses.extend((stdout, stderr))
        # Never include subprocess stderr in assertion diagnostics.
        assert job.returncode == expected, f'Unexpected CLI result in {label}: {job.returncode}'

    def cli(self, actor, command, *arguments, expected=0, password=None):
        with self.process(actor, command, *arguments, password=password) as job:
            self.result(job, command, expected=expected)

    def query(self, sql, *, actor=None, fail=None):
        return self.auth.sql(sql, restored=True, actor=actor, fail=fail)

    def lock_waiters(self, *actors):
        names = ','.join(f"'{actor}'" for actor in actors)
        rows = self.query(f"""SELECT pid FROM pg_stat_activity
             WHERE datname=current_database() AND usename IN ({names}) AND wait_event='advisory'
             ORDER BY pid;""")
        return [int(pid) for pid in rows.splitlines()]

    def await_waiters(self, *actors):
        deadline = time.monotonic() + 8
        while True:
            waiting = self.lock_waiters(*actors)
            if len(waiting) == len(actors):
                return waiting
            assert time.monotonic() < deadline, 'Expected restore lock acquisition checkpoint missing'
            time.sleep(.04)

    @contextmanager
    def hold_lock(self):
        rehearsal = self.auth.rehearsal
        socket = rehearsal.target_socket
        args = ['psql', *rehearsal.connection('saures_demo', socket), *rehearsal.psql_options('saures_demo')]
        env = {**rehearsal.env, 'PGAPPNAME': 'synthetic-break-glass-test-lock'}
        holder = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                  stderr=subprocess.DEVNULL, env=env, text=True)
        def holder_pid():
            return self.query("""SELECT pid FROM pg_stat_activity
                    WHERE application_name='synthetic-break-glass-test-lock' AND wait_event='PgSleep';""")
        try:
            holder.stdin.write('SELECT pg_advisory_lock(1533124402,305); SELECT pg_sleep(20);\n')
            holder.stdin.close()
            deadline = time.monotonic() + 8
            while not holder_pid():
                assert time.monotonic() < deadline, 'Expected operation lock missing'
                time.sleep(.04)
            yield
        finally:
            pid = holder_pid()
            if pid:
                self.query(f'SELECT pg_terminate_backend({int(pid)});')
            holder.wait(timeout=5)

    @staticmethod
    def read_private(path):
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
        return json.loads(path.read_text(encoding='utf-8'))

    def make_permit(self, name, actor):
        permit = self.root / f'{name}-permit.json'
        enrollment = self.root / f'{name}-enroll.json'
        self.cli(actor, 'issue', TARGET, permit)
        self.cli(actor, 'prepare', permit, enrollment)
        data = self.read_private(permit)
        factor = self.read_private(enrollment)['totpSecret']
        self.secret_values += [data['token'], base64.b32decode(factor).hex()]
        return permit, enrollment, data['grantId'], factor

    def restore_args(self, name, permit):
        grant, enrollment, _, factor = permit
        confirmation = self.root / f'{name}-confirm'
        output = self.root / f'{name}-handoff'
        step = int(time.time()) // 30
        mac = hmac.digest(base64.b32decode(factor), step.to_bytes(8, 'big'), 'sha1')
        offset = mac[-1] & 15
        pin = (int.from_bytes(mac[offset:offset+4], 'big') & 0x7fffffff) % 1000000
        with os.fdopen(os.open(confirmation, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), 'w') as file:
            file.write(f'{pin:06d}')
        return (grant, enrollment, LOGIN, confirmation, output), output

    def incomplete(self, permit, *, kill_cli):
        name = 'cli-crash' if kill_cli else 'lost-connection'
        args, handoff = self.restore_args(name, permit)
        with self.hold_lock():
            with self.process(EXECUTOR, 'restore', *args) as job:
                [pid] = self.await_waiters(EXECUTOR)
                self.secret_values += self.handoff_secrets(handoff)
                if kill_cli:
                    job.kill()
                    self.result(job, name, expected=-9)
                    # The local database thread may still be waiting on the lock.
                    # Close it while the lock remains held, before any retry.
                    self.query(f'SELECT pg_terminate_backend({pid});')
                    self.query(f"""DO $$ BEGIN
                        RAISE LOG 'Break Glass CLI crash observed before commit';
                    END $$;""")
                else:
                    self.query(f'SELECT pg_terminate_backend({pid});')
                    self.result(job, name, expected=1)
        assert self.query('SELECT count(*) FROM saures_pilot.users WHERE active=1;') == '0'
        assert self.query(f"""SELECT consumed_at IS NULL FROM saures_pilot.pilot_break_glass_grants
                            WHERE id='{permit[2]}';""") == 't'

    def handoff_secrets(self, path):
        data = self.read_private(path)
        return [data['password'], *data['recoveryCodes']]

    def race(self, one, two):
        first_args, first_handoff = self.restore_args('race-one', one)
        second_args, second_handoff = self.restore_args('race-two', two)
        with ExitStack() as jobs:
            with self.hold_lock():
                first = jobs.enter_context(self.process(EXECUTOR, 'restore', *first_args))
                second = jobs.enter_context(self.process(OTHER_EXECUTOR, 'restore', *second_args))
                self.await_waiters(EXECUTOR, OTHER_EXECUTOR)
            with ThreadPoolExecutor(max_workers=2) as pool:
                outcomes = list(pool.map(lambda job: job.communicate(timeout=15), (first, second)))
            for stdout, stderr in outcomes:
                self.cli_responses.extend((stdout, stderr))
            assert sorted([first.returncode, second.returncode]) == [0, 1]
            self.secret_values += self.handoff_secrets(first_handoff) + self.handoff_secrets(second_handoff)
            if first.returncode == 0:
                return one, first_handoff, EXECUTOR
            return two, second_handoff, OTHER_EXECUTOR

    def assert_acl(self):
        protected = 'saures_pilot.pilot_break_glass_audit'
        for role in (RUNTIME, OPERATOR, REVIEWER, EXECUTOR):
            for statement in (f'DELETE FROM {protected}', f"UPDATE {protected} SET action='issue'",
                              f'TRUNCATE {protected}'):
                self.query(statement + ';', actor=role, fail='permission denied')
        for role in (RUNTIME, OPERATOR, REVIEWER):
            self.query("""SELECT saures_pilot.consume_break_glass(NULL::uuid,NULL,
                        NULL,NULL,NULL,NULL,NULL::bigint,NULL::text[]);""", actor=role, fail='permission denied')

    def run(self):
        self.assert_acl()
        self.cli(OPERATOR, 'issue', TARGET, self.root / 'unreviewed', expected=1)
        proof = self.root / 'authorization-evidence.json'
        proof.write_text(json.dumps({'userId': TARGET, 'role': 'admin', 'synthetic': True,
                                     'reviewedBy': REVIEWER, 'action': 'authorize-single-recovery'}))
        proof.chmod(0o600)
        self.cli(REVIEWER, 'reconcile', TARGET, sha256(proof.read_bytes()).hexdigest())
        expired = self.make_permit('expired', OPERATOR)
        self.query(f"""UPDATE saures_pilot.pilot_break_glass_grants SET expires_at=clock_timestamp()-interval '1 second'
                      WHERE id='{expired[2]}';""")
        args, expired_handoff = self.restore_args('expired', expired)
        self.cli(EXECUTOR, 'restore', *args, expected=1)
        self.secret_values += self.handoff_secrets(expired_handoff)
        one = self.make_permit('one', OPERATOR)
        two = self.make_permit('two', OTHER_OPERATOR)
        grant_doc, factor_doc = self.read_private(one[0]), self.read_private(one[1])
        permit_digest = sha256(grant_doc['token'].encode()).hexdigest()
        self.query(f"""
          SELECT saures_pilot.consume_break_glass(
            '{one[2]}','{permit_digest}','{LOGIN}',repeat('a',32)||':'||repeat('b',128),'pitr-fixture',
            '{factor_doc['encryptedFactor']}',floor(extract(epoch FROM clock_timestamp())/30)::bigint,
            ARRAY(SELECT repeat('a',63)||seq::text FROM generate_series(1,8) seq)
          );""", actor=OPERATOR, fail='permission denied')
        args, rejected_handoff = self.restore_args('wrong-authentication', one)
        self.cli(EXECUTOR, 'restore', *args, password=self.identity_passwords[OPERATOR], expected=1)
        self.secret_values += self.handoff_secrets(rejected_handoff)
        self.query(f'REVOKE saures_auth_recovery_reviewer FROM {REVIEWER};')
        args, revoked_handoff = self.restore_args('revoked-reviewer', one)
        self.cli(EXECUTOR, 'restore', *args, expected=1)
        self.secret_values += self.handoff_secrets(revoked_handoff)
        assert self.query(f"SELECT count(*) FROM saures_pilot.users WHERE active=1 AND id={TARGET};") == '0'
        assert self.query(f"SELECT consumed_at IS NULL FROM saures_pilot.pilot_break_glass_grants WHERE id='{one[2]}';") == 't'
        self.query(f'GRANT saures_auth_recovery_reviewer TO {REVIEWER};')
        self.incomplete(one, kill_cli=True)
        self.incomplete(one, kill_cli=False)
        winner, handoff, executor = self.race(one, two)
        args, duplicate_handoff = self.restore_args('duplicate', winner)
        self.cli(executor, 'restore', *args, expected=1)
        self.secret_values += self.handoff_secrets(duplicate_handoff)
        self.query(f"""
          BEGIN;
          UPDATE saures_pilot.users SET active=0 WHERE id={TARGET};
          SET LOCAL SESSION AUTHORIZATION {OPERATOR};
          SELECT saures_pilot.issue_break_glass({TARGET},repeat('a',64));
        """, fail='Break Glass is closed')
        return winner, self.read_private(handoff), executor

    def audit(self, executor):
        assert self.query("""
            SELECT count(*) FROM saures_pilot.users WHERE active=1;
            SELECT count(*) FROM saures_pilot.pilot_credentials;
            SELECT count(*) FROM saures_pilot.pilot_auth_factors;
            SELECT count(*) FROM saures_pilot.pilot_auth_recovery;
            SELECT count(*) FROM saures_pilot.pilot_break_glass_grants WHERE consumed_at IS NOT NULL;
            SELECT action || ':' || count(*) FROM saures_pilot.pilot_break_glass_audit GROUP BY action ORDER BY action;
        """).splitlines() == ['1', '1', '1', '8', '1', 'consume:1', 'issue:3', 'reconcile:1']
        assert self.query("SELECT actor FROM saures_pilot.pilot_break_glass_audit WHERE action='consume';") == executor
        sql = (self.auth.migration / 'auth-dev-ops/export_break_glass_audit.sql').read_text()
        accepted = [json.loads(row) for row in self.query(sql).splitlines()]
        runtime_log = (self.auth.rehearsal.work / 'restore.log').read_text()
        rejected = [
            reason for reason, message in (
                ('unreconciled', 'Break Glass issuance rejected'),
                ('reviewer-revoked', 'Break Glass reviewer admission rejected'),
                ('expired', 'Break Glass permit rejected'),
                ('late-or-repeat', 'Break Glass already closed'),
                ('direct-sql', 'permission denied for function consume_break_glass'),
                ('connection-lost', 'terminating connection due to administrator command'),
                ('cli-crash', 'Break Glass CLI crash observed before commit'),
            ) if message in runtime_log
        ]
        assert len(rejected) == 7
        export = self.root / 'audit-export.json'
        record = {'accepted': accepted, 'rejected_observed_categories': rejected,
                  'cli_records': [json.loads(line) for chunk in self.cli_responses for line in chunk.splitlines()]}
        with os.fdopen(os.open(export, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), 'w') as file:
            json.dump(record, file)
            file.flush()
            os.fsync(file.fileno())
        assert stat.S_IMODE(export.stat().st_mode) == 0o600
        return {
            'compiled_cli_executed': True,
            'one_authorized_recovery_after_executor_race': True,
            'other_accounts_remain_disabled': True,
            'operator_cannot_call_consume_sql': True,
            'audit_mutation_denied_for_runtime_and_recovery_roles': True,
            'preserved_outside_restored_database_sha256': sha256(export.read_bytes()).hexdigest(),
            'observed_rejections': rejected,
        }

    def retain_audit(self, directory):
        directory = directory.absolute()
        assert directory.resolve() == directory and directory.is_dir()
        record = directory.stat()
        assert record.st_uid == os.getuid() and stat.S_IMODE(record.st_mode) == 0o700
        source = (self.root / 'audit-export.json').read_bytes()
        path = directory / 'break-glass-audit.json'
        with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600), 'wb') as file:
            file.write(source)
            file.flush()
            os.fsync(file.fileno())
        fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
        assert sha256(path.read_bytes()).digest() == sha256(source).digest()
