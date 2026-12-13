"""PostgreSQL persistence, optimistic concurrency and live-session tests for W1.3."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from core_dev_pg import check, psql

SCHEMA = 'saures_administration_dev'
FIXTURE = Path(__file__).with_name('fixtures_synthetic_administration.sql')
ADMIN = 9223372036854775791
OTHER_ADMIN = ADMIN + 1
VIEWER = ADMIN + 2


def command(version, setting, marker, *, actor=ADMIN, digest='synthetic-admin-a', scope='synthetic'):
    # These arguments are fixture literals, never external requests.
    return f"""SELECT {SCHEMA}.change_setting(
        '{scope}',{actor},'{digest}',{version},'{setting}',true,'{marker}');"""


def expect_state(version, history, audits):
    check(f"""SELECT s.version, (SELECT count(*) FROM {SCHEMA}.history),
        (SELECT count(*) FROM {SCHEMA}.audit) FROM {SCHEMA}.settings s;""",
          f'{version}|{history}|{audits}')


def run():
    check("""SELECT current_user, current_database(), value FROM saures_pilot.meta WHERE key='mode';""",
          'saures_demo|saures_demo|demo')
    check(f"SELECT to_regnamespace('{SCHEMA}') IS NULL;", 't')
    psql(f'''BEGIN;
        INSERT INTO saures_pilot.users(id,name,role,active) VALUES
          ({ADMIN},'Synthetic administration test A','admin',1),
          ({OTHER_ADMIN},'Synthetic administration test B','admin',1),
          ({VIEWER},'Synthetic administration test viewer','viewer',1);
        INSERT INTO saures_pilot.pilot_sessions(digest,user_id,expires_at) VALUES
          ('synthetic-admin-a',{ADMIN},now()+interval '1 hour'),
          ('synthetic-admin-b',{OTHER_ADMIN},now()+interval '1 hour'),
          ('synthetic-viewer',{VIEWER},now()+interval '1 hour'),
          ('synthetic-expired',{ADMIN},now()-interval '1 second');
        {FIXTURE.read_text(encoding='utf-8')}
        COMMIT;''')
    try:
        for query in [
            command(1, 'maintenance', 'foreign', scope='foreign'),
            command(1, 'maintenance', 'viewer', actor=VIEWER, digest='synthetic-viewer'),
            command(1, 'maintenance', 'wrong-session', digest='synthetic-admin-b'),
            command(1, 'maintenance', 'expired', digest='synthetic-expired'),
        ]:
            check(query, 'denied')
        check(command(1, 'externalDispatch', 'unknown-setting'), 'invalid')
        expect_state(1, 1, 0)

        first = command(1, 'maintenance', 'race-a')
        second = command(1, 'syntheticAuditDashboard', 'race-b', actor=OTHER_ADMIN, digest='synthetic-admin-b')
        with ThreadPoolExecutor(max_workers=2) as pool:
            assert sorted(pool.map(psql, [first, second])) == ['applied', 'conflict']
        expect_state(2, 2, 1)
        check(f"SELECT maintenance OR synthetic_audit_dashboard FROM {SCHEMA}.settings;", 't')
        check(f"""SELECT NOT h.maintenance AND NOT h.synthetic_audit_dashboard
          FROM {SCHEMA}.history h WHERE version=1;""", 't')
        check(f"""SELECT count(*) FROM {SCHEMA}.audit
          WHERE previous_version=1 AND version=2 AND correlation_id IN ('race-a','race-b');""", '1')

        interrupted = command(2, 'maintenance', 'fault')
        psql(f'BEGIN; {interrupted} SELECT 1/0; COMMIT;', fail='division by zero')
        expect_state(2, 2, 1)

        psql("DELETE FROM saures_pilot.pilot_sessions WHERE digest='synthetic-admin-a';")
        check(command(2, 'maintenance', 'revoked'), 'denied')
        psql(f"UPDATE saures_pilot.users SET role='manager' WHERE id={OTHER_ADMIN};")
        check(command(2, 'maintenance', 'demoted', actor=OTHER_ADMIN, digest='synthetic-admin-b'), 'denied')
        expect_state(2, 2, 1)
    finally:
        psql(f'''BEGIN;
            DROP SCHEMA {SCHEMA} CASCADE;
            DELETE FROM saures_pilot.pilot_sessions WHERE user_id IN ({ADMIN},{OTHER_ADMIN},{VIEWER});
            DELETE FROM saures_pilot.users WHERE id IN ({ADMIN},{OTHER_ADMIN},{VIEWER});
            COMMIT;''')
    print('Synthetic settings CAS, history, audit, current authorization and rollback passed')


if __name__ == '__main__':
    run()
