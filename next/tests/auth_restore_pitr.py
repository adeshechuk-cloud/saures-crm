"""Authentication fixtures and assertions for the physical PostgreSQL PITR rehearsal."""
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256, scrypt
import base64
import json
from pathlib import Path
from threading import Barrier
import secrets
import subprocess

UID = 91001
ISSUER = 91002
MIGRATIONS = (
    'schema.sql', 'core.sql', 'auth-dev/001_security_challenges.sql',
    'auth-dev/002_rate_limits.sql', 'auth-dev/003_restore_fence.sql',
    'auth-dev/004_break_glass.sql',
)
ENCRYPT_FACTOR = """
const {createCipheriv,randomBytes}=require('node:crypto');
const {key,secret}=JSON.parse(require('node:fs').readFileSync(0));
function seal(key,aad,data) {
    const nonce=randomBytes(12);
    const cipher=createCipheriv('aes-256-gcm',key,nonce);
    cipher.setAAD(Buffer.from(aad));
    const encrypted=Buffer.concat([cipher.update(data),cipher.final()]);
    return Buffer.concat([nonce,cipher.getAuthTag(),encrypted]).toString('base64url');
}
const dek=randomBytes(32);
const wrapped=seal(Buffer.from(key,'hex'),'saures-pilot-totp:dek:91001:pitr-fixture',dek);
const body=seal(dek,'saures-pilot-totp:factor:91001',Buffer.from(secret,'hex'));
process.stdout.write('v2.'+wrapped+'.'+body);
"""


class AuthRestoreChecks:
    def __init__(self, rehearsal, migration):
        self.rehearsal, self.migration = rehearsal, migration
        self.tokens = {name: secrets.token_hex(32) for name in (
            'invite', 'reset', 'mfa-enroll', 'mfa-login', 'recovery', 'bearer', 'partner', 'customer',
        )}
        self.password, self.replaced_password = secrets.token_hex(24), secrets.token_hex(24)
        self.factor, self.key = secrets.token_hex(20), secrets.token_hex(32)
        self.password_digest = self.hash_password(self.password)
        self.replaced_digest = self.hash_password(self.replaced_password)
        self.digests = {name: sha256(token.encode()).hexdigest() for name, token in self.tokens.items()}
        self.encrypted = subprocess.run(
            ['node', '-e', ENCRYPT_FACTOR], text=True, check=True, capture_output=True, timeout=5,
            input=json.dumps({'key': self.key, 'secret': self.factor}),
        ).stdout

    @staticmethod
    def hash_password(password):
        salt = secrets.token_bytes(16)
        hashed = scrypt(password.encode(), salt=salt, n=16384, r=8, p=1, dklen=64)
        return f'{salt.hex()}:{hashed.hex()}'

    def sql(self, query, *, restored=False, fail=None, actor=None):
        if actor:
            query = f'SET SESSION AUTHORIZATION {actor};\n' + query
        socket = self.rehearsal.target_socket if restored else self.rehearsal.source_socket
        return self.rehearsal.sql('saures_demo', query, port=socket, fail=fail)

    def before_target(self):
        self.sql((self.migration / MIGRATIONS[0]).read_text())
        self.sql("INSERT INTO saures_pilot.meta VALUES ('mode','demo');")
        for script in MIGRATIONS[1:]:
            self.sql((self.migration / script).read_text())
        self.sql('''
            CREATE ROLE saures_pitr_reviewer LOGIN;
            CREATE ROLE saures_pitr_operator_one LOGIN;
            CREATE ROLE saures_pitr_operator_two LOGIN;
            CREATE ROLE saures_pitr_unprivileged LOGIN;
            GRANT saures_auth_recovery_reviewer TO saures_pitr_reviewer;
            GRANT saures_auth_recovery_operator TO saures_pitr_operator_one,saures_pitr_operator_two;
        ''')
        d = self.digests
        self.sql(f"""
            INSERT INTO saures_pilot.users(id,name,role,active)
              VALUES ({UID},'Synthetic restore subject','admin',1),({ISSUER},'Synthetic restore issuer','admin',1);
            INSERT INTO saures_pilot.clients(id,name,kind,city,status)
              VALUES (91001,'Synthetic restore tenant','legal','','active');
        """)
        self.sql(f"""
            INSERT INTO saures_pilot.dealers(id,client_id,work,discount,on_site,status,notes,created,updated)
              VALUES (91001,91001,'','0',0,'active','','','');
            INSERT INTO saures_pilot.partner_users(id,dealer_id,name,role,active)
              VALUES (91001,91001,'Synthetic partner','owner',1);
            INSERT INTO saures_pilot.pilot_credentials VALUES ({UID},'synthetic-restore-admin','{self.password_digest}');
            INSERT INTO saures_pilot.pilot_partner_credentials VALUES ({UID},'synthetic-restore-partner','{self.password_digest}');
            INSERT INTO saures_pilot.pilot_customer_accounts(id,client_id,login,digest)
              VALUES (91001,91001,'synthetic-restore-customer','{self.password_digest}');
            INSERT INTO saures_pilot.pilot_sessions VALUES ('{d['bearer']}',{UID},now()+interval '1 hour');
            INSERT INTO saures_pilot.pilot_partner_sessions VALUES ('{d['partner']}',91001,now()+interval '1 hour');
            INSERT INTO saures_pilot.pilot_customer_sessions VALUES ('{d['customer']}',91001,now()+interval '1 hour');
            INSERT INTO saures_pilot.pilot_auth_factors VALUES ({UID},'pitr-fixture','{self.encrypted}',100);
            INSERT INTO saures_pilot.pilot_auth_recovery VALUES ({UID},'{d['recovery']}');
            INSERT INTO saures_pilot.pilot_auth_challenges
              (digest,purpose,user_id,issued_role,issuer_id,login,credential_digest,session_digest,key_version,encrypted_factor,expires_at)
            VALUES
             ('{d['invite']}','invite',{UID},'admin',{ISSUER},'synthetic-invite',NULL,NULL,NULL,NULL,now()+interval '1 hour'),
             ('{d['reset']}','reset',{UID},'admin',NULL,NULL,'{self.password_digest}',NULL,NULL,NULL,now()+interval '1 hour'),
             ('{d['mfa-login']}','mfa-login',{UID},'admin',NULL,NULL,'{self.password_digest}',NULL,NULL,NULL,now()+interval '1 hour'),
             ('{d['mfa-enroll']}','mfa-enroll',{UID},'admin',NULL,NULL,'{self.password_digest}','{d['bearer']}',
              'pitr-fixture','{self.encrypted}',now()+interval '1 hour');
        """)
        assert self.sql('SELECT saures_pilot.auth_restore_ready();') == 't'

    def after_target(self):
        self.sql(f"""
            BEGIN;
            UPDATE saures_pilot.pilot_auth_challenges SET consumed_at=now() WHERE consumed_at IS NULL;
            DELETE FROM saures_pilot.pilot_auth_recovery WHERE digest='{self.digests['recovery']}';
            UPDATE saures_pilot.pilot_auth_factors SET last_step=101 WHERE user_id={UID};
            DELETE FROM saures_pilot.pilot_sessions WHERE digest='{self.digests['bearer']}';
            UPDATE saures_pilot.users SET active=0,role='viewer' WHERE id={UID};
            UPDATE saures_pilot.pilot_credentials SET digest='{self.replaced_digest}' WHERE user_id={UID};
            COMMIT;
        """)
        assert self.sql('SELECT saures_pilot.auth_restore_ready();') == 't'
        quarantine = "SET saures.auth_restore = 'operator-confirmed';\n" + self.quarantine_sql()
        self.sql(quarantine, fail='requires a newly promoted timeline')
        # Installing 003 on an old populated primary would record the same blocked sentinel.
        self.sql("UPDATE saures_pilot.pilot_auth_fence SET admitted_timeline='00000000';")
        self.sql(quarantine, fail='requires a newly promoted timeline')
        self.sql("UPDATE saures_pilot.pilot_auth_fence SET admitted_timeline='00000001';")

    def quarantine_sql(self):
        return (self.migration / 'auth-dev-ops/quarantine_restore.sql').read_text()

    def app_test_env(self):
        return {
            key: value for key, value in self.rehearsal.env.items()
            if not key.upper().startswith(('OPENAI', 'AZURE_OPENAI', 'CHATGPT', 'N8N', 'GENERIC_HTTP', 'SAURES_'))
        }
    def assert_nest_startup_refused(self):
        test = Path(__file__).with_name('auth-restore-admission.cjs')
        subprocess.run(['node', test, self.rehearsal.target_socket], env=self.app_test_env(), check=True, timeout=15)

    def check_restored(self, assert_nest_admission):
        def readiness():
            return self.sql('SELECT saures_pilot.auth_restore_ready();', restored=True)
        with ThreadPoolExecutor(max_workers=4) as pool:
            assert list(pool.map(lambda _: readiness(), range(4))) == ['f'] * 4
        if assert_nest_admission:
            self.assert_nest_startup_refused()
        self.sql(f"SELECT saures_pilot.issue_break_glass({UID}, repeat('a',64));",
                 restored=True, actor='saures_pitr_operator_one', fail='completed current restore fencing')
        d = self.digests
        # These are restored unsafe proofs; none authorize access while the timeline is fenced.
        assert self.sql(f"""
            SELECT count(*) FROM saures_pilot.pilot_auth_challenges WHERE consumed_at IS NULL;
            SELECT count(*) FROM saures_pilot.pilot_auth_recovery WHERE digest='{d['recovery']}';
            SELECT last_step FROM saures_pilot.pilot_auth_factors WHERE user_id={UID};
            SELECT count(*) FROM saures_pilot.pilot_sessions WHERE digest='{d['bearer']}';
            SELECT active,role FROM saures_pilot.users WHERE id={UID};
            SELECT count(*) FROM saures_pilot.pilot_credentials WHERE digest='{self.password_digest}';
        """, restored=True).splitlines() == ['4', '1', '100', '1', '1|admin', '1']
        self.sql(self.quarantine_sql(), restored=True, fail='requires the isolated synthetic restored primary')
        assert readiness() == 'f'
        self.sql("SET saures.auth_restore = 'operator-confirmed';\n" + self.quarantine_sql(), restored=True)
        assert readiness() == 't'
        assert self.sql(f"""
            UPDATE saures_pilot.pilot_auth_challenges SET consumed_at=now()
             WHERE digest IN ('{d['invite']}','{d['reset']}','{d['mfa-enroll']}','{d['mfa-login']}')
               AND consumed_at IS NULL RETURNING purpose;
            DELETE FROM saures_pilot.pilot_auth_recovery WHERE digest='{d['recovery']}' RETURNING user_id;
            UPDATE saures_pilot.pilot_auth_factors SET last_step=101 WHERE user_id={UID} AND last_step<101 RETURNING user_id;
            SELECT count(*) FROM saures_pilot.pilot_sessions WHERE digest='{d['bearer']}';
            SELECT count(*) FROM saures_pilot.pilot_partner_sessions WHERE digest='{d['partner']}';
            SELECT count(*) FROM saures_pilot.pilot_customer_sessions WHERE digest='{d['customer']}';
            SELECT count(*) FROM saures_pilot.pilot_credentials WHERE digest='{self.password_digest}';
            SELECT count(*) FROM saures_pilot.pilot_partner_credentials WHERE user_id={UID};
            SELECT active,role FROM saures_pilot.users WHERE id={UID};
            SELECT active FROM saures_pilot.partner_users WHERE id=91001;
            SELECT active FROM saures_pilot.pilot_customer_accounts WHERE id=91001;
        """, restored=True).splitlines() == ['0', '0', '0', '0', '0', '0|admin', '0', '0']

        self.break_glass(assert_nest_admission)

        # A pre-fence backup must not be automatically admitted when installing the guard.
        self.sql('''DROP FUNCTION saures_pilot.auth_restore_ready();
                    DROP TABLE saures_pilot.pilot_auth_fence;
                    DROP TABLE saures_pilot.pilot_auth_challenges;''', restored=True)
        if assert_nest_admission:
            self.assert_nest_startup_refused()
        self.sql((self.migration / 'auth-dev/003_restore_fence.sql').read_text(), restored=True)
        assert readiness() == 'f'

    def break_glass(self, assert_nest_admission):
        reviewer = 'saures_pitr_reviewer'
        first = 'saures_pitr_operator_one'
        second = 'saures_pitr_operator_two'

        def issue(actor, token, fail=None):
            digest = sha256(token.encode()).hexdigest()
            permit = self.sql(f"SELECT saures_pilot.issue_break_glass({UID},'{digest}');",
                              restored=True, actor=actor, fail=fail)
            return permit, digest

        def denied(query, actor, fail):
            self.sql(query, restored=True, actor=actor, fail=fail)

        denied(f"SELECT saures_pilot.reconcile_break_glass({UID},repeat('a',64));",
               'saures_pitr_unprivileged', 'permission denied')
        denied(f"SELECT saures_pilot.reconcile_break_glass({UID},repeat('a',64));",
               first, 'permission denied')
        issue(first, secrets.token_hex(32), 'independent current reconciliation')
        self.sql(f"SELECT 1 FROM saures_pilot.reconcile_break_glass({UID},repeat('a',64));",
                 restored=True, actor=reviewer)

        new_password = secrets.token_hex(30)
        new_factor = secrets.token_hex(20)
        new_recovery = [secrets.token_hex(32) for _ in range(8)]
        recovery_hashes = [sha256(code.encode()).hexdigest() for code in new_recovery]
        digest = self.hash_password(new_password)
        encrypted = subprocess.run(
            ['node', '-e', ENCRYPT_FACTOR], text=True, check=True, capture_output=True, timeout=5,
            input=json.dumps({'key': self.key, 'secret': new_factor}),
        ).stdout

        def statement(permit, *, valid=True):
            permit_id, permit_digest = permit
            recovery = ','.join(f"'{item}'" for item in recovery_hashes) if valid else "'invalid'"
            return f"""SELECT saures_pilot.consume_break_glass(
                '{permit_id}', '{permit_digest}', 'synthetic-restore-admin', '{digest}',
                'pitr-fixture', '{encrypted}', floor(extract(epoch FROM clock_timestamp())/30)::bigint-1,
                ARRAY[{recovery}]::text[]
            );"""

        expired = issue(first, secrets.token_hex(32))
        assert self.sql(f"""SELECT expires_at>clock_timestamp() AND
            expires_at<=clock_timestamp()+interval '10 minutes'
            FROM saures_pilot.pilot_break_glass_grants WHERE id='{expired[0]}';""", restored=True) == 't'
        self.sql(f"""UPDATE saures_pilot.pilot_break_glass_grants
            SET expires_at=clock_timestamp()-interval '1 second' WHERE id='{expired[0]}';""", restored=True)
        denied(statement(expired), first, 'invalid or expired')

        first_token, second_token = secrets.token_hex(32), secrets.token_hex(32)
        first_permit, second_permit = issue(first, first_token), issue(second, second_token)
        denied(statement(first_permit), second, 'invalid or expired')
        denied(statement(first_permit, valid=False), first, 'new password, confirmed MFA and eight recovery codes')
        assert self.sql('SELECT count(*) FROM saures_pilot.users WHERE active=1;', restored=True) == '0'

        start = Barrier(2)

        def compete(actor_permit):
            actor, permit = actor_permit
            start.wait(timeout=5)
            socket = self.rehearsal.target_socket
            args = ['psql', *self.rehearsal.connection('saures_demo', socket),
                    *self.rehearsal.psql_options('saures_demo')]
            result = subprocess.run(args, env=self.rehearsal.env,
                input=f'SET SESSION AUTHORIZATION {actor};\n' + statement(permit), capture_output=True,
                text=True, timeout=15)
            if result.returncode == 0:
                assert result.stdout.strip() == str(UID)
                return actor, permit
            assert result.returncode == 3 and 'Break Glass is closed' in result.stderr
            return None

        with ThreadPoolExecutor(max_workers=2) as pool:
            successes = [winner for winner in pool.map(compete, ((first, first_permit), (second, second_permit))) if winner]
        [(winner, consumed)] = successes
        denied(statement(consumed), winner, 'Break Glass is closed')
        assert self.sql("""
            SELECT count(*) FROM saures_pilot.users WHERE active=1;
            SELECT count(*) FROM saures_pilot.pilot_credentials;
            SELECT count(*) FROM saures_pilot.pilot_auth_factors;
            SELECT count(*) FROM saures_pilot.pilot_auth_recovery;
            SELECT count(*) FROM saures_pilot.pilot_break_glass_grants WHERE consumed_at IS NOT NULL;
            SELECT action || ':' || count(*) FROM saures_pilot.pilot_break_glass_audit GROUP BY action ORDER BY action;
        """, restored=True).splitlines() == ['1', '1', '1', '8', '1', 'consume:1', 'issue:3', 'reconcile:1']
        if assert_nest_admission:
            test = Path(__file__).with_name('auth-break-glass-http.cjs')
            subprocess.run(['node', test], input=json.dumps({
                'socket': str(self.rehearsal.target_socket), 'oldPassword': self.password, 'newPassword': new_password,
                'oldFactor': self.factor, 'newFactor': new_factor, 'oldRecovery': self.tokens['recovery'],
                'oldBearer': self.tokens['bearer'], 'factorKey': self.key, 'rateKey': secrets.token_hex(32),
            }), text=True, env=self.app_test_env(), check=True, timeout=25)
        self.tokens.update({'break-glass-first': first_token, 'break-glass-second': second_token,
                            'break-glass-password': new_password, 'break-glass-factor': new_factor})
        self.tokens.update({f'break-glass-recovery-{index}': value for index, value in enumerate(new_recovery)})

    def check_no_plaintext(self, files):
        raw_values = [*self.tokens.values(), self.factor, self.key, self.password, self.replaced_password]
        patterns = [candidate for value in raw_values for candidate in (
            value.encode(), bytes.fromhex(value), base64.urlsafe_b64encode(bytes.fromhex(value)).rstrip(b'='),
        )]
        for path in files:
            blob = path.read_bytes()
            assert all(pattern not in blob for pattern in patterns), f'Plaintext Auth fixture found in {path.name}'
