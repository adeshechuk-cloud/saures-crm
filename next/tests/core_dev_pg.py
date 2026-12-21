"""Live PostgreSQL fault and concurrency checks for the isolated Core prototype."""
import os
import shutil
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from core_migrate import SERIES, apply, demo_database, render

URL = os.environ['DATABASE_URL']
ENV = {key: value for key, value in os.environ.items() if not key.upper().startswith('PG')}
ENV.update(PGPASSWORD=demo_database(URL), PGCLIENTENCODING='UTF8')
CMD = ['psql', '-X', '-qAt', '-h', '127.0.0.1', '-p', '55432', '-d', 'saures_demo',
       '-U', 'saures_demo', '--no-password', '-v', 'ON_ERROR_STOP=1', '-f', '-']
WORKER = '10000000-0000-4000-8000-000000000001'
OTHER = '10000000-0000-4000-8000-000000000002'
EVENT = '20000000-0000-4000-8000-000000000001'
EXTERNAL = '20000000-0000-4000-8000-000000000002'
RETRY = '20000000-0000-4000-8000-000000000003'
SCHEMA = 'saures_core_dev'


def psql(sql, fail=None, *, timeout=30):
    run = subprocess.run(CMD, input=sql, encoding='utf-8', env=ENV, capture_output=True, timeout=timeout)
    if fail:
        assert run.returncode == 3 and fail in run.stderr, run.stderr
    else:
        assert run.returncode == 0, run.stderr
    return run.stdout.strip()


def check(sql, expected):
    actual = psql(sql)
    assert actual == expected, (actual, expected)


def insert(event, delivery='internal'):
    return f"""INSERT INTO {SCHEMA}.outbox
      (event_id,event_type,schema_version,aggregate_id,aggregate_version,correlation_id,payload,delivery)
      VALUES ('{event}','test.changed',1,'synthetic',1,'{event}','{{}}','{delivery}');"""


def interrupt_following_migration(series):
    sixth = series / '010_resume.sql'
    sixth.write_text(f'SELECT pg_sleep(2); CREATE TABLE {SCHEMA}.resume_marker (id integer);')
    env = {**ENV, 'PGAPPNAME': 'saures-migration-fault-test'}
    with subprocess.Popen(CMD, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, encoding='utf-8', env=env) as process:
        with ThreadPoolExecutor(max_workers=1) as pool:
            result = pool.submit(process.communicate, render(series), 20)
            try:
                for _ in range(50):
                    if psql("SELECT EXISTS (SELECT 1 FROM pg_stat_activity WHERE "
                            "application_name='saures-migration-fault-test' "
                            "AND wait_event='PgSleep');") == 't':
                        break
                    time.sleep(.025)
                else:
                    raise AssertionError('Migration did not reach the crash checkpoint')
                check(f'SELECT max(version) FROM {SCHEMA}.migration_history;', '9')
                check("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE "
                      "application_name='saures-migration-fault-test';", 't')
                result.result(timeout=5)
                assert process.returncode not in (0, None)
            finally:
                if process.poll() is None:
                    process.kill()
    check(f"SELECT to_regclass('{SCHEMA}.resume_marker') IS NULL;", 't')
    psql(render(series))
    check(f'SELECT max(version) FROM {SCHEMA}.migration_history;', '10')
    check(f"SELECT to_regclass('{SCHEMA}.resume_marker') IS NOT NULL;", 't')


def test_migrations():
    assert psql(f"SELECT to_regnamespace('{SCHEMA}') IS NULL;") == 't', 'Fresh synthetic database required'
    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(lambda _: apply(URL), range(2)))
    check(f'SELECT count(*) FROM {SCHEMA}.migration_history;', '8')
    history = psql(f'SELECT version,filename,sha256,applied_at FROM {SCHEMA}.migration_history ORDER BY version;')
    apply(URL)
    check(f'SELECT version,filename,sha256,applied_at FROM {SCHEMA}.migration_history ORDER BY version;', history)
    with tempfile.TemporaryDirectory() as temp:
        series = Path(temp)
        for migration in SERIES.glob('*.sql'):
            shutil.copyfile(migration, series / migration.name)
        first = series / '001_outbox.sql'
        first.write_text(first.read_text() + '\n-- changed after apply\n')
        psql(render(series), fail='Core migration history differs')
        shutil.copyfile(SERIES / first.name, first)
        third = series / '009_fault.sql'
        third.write_text(f'CREATE TABLE {SCHEMA}.fault_marker (id integer); SELECT 1 / 0;')
        psql(render(series), fail='division by zero')
        check(f"SELECT to_regclass('{SCHEMA}.fault_marker') IS NULL;", 't')
        check(f'SELECT count(*) FROM {SCHEMA}.migration_history;', '8')
        third.write_text(f'CREATE TABLE {SCHEMA}.fault_marker (id integer);')
        psql(render(series))
        check(f'SELECT max(version) FROM {SCHEMA}.migration_history;', '9')
        interrupt_following_migration(series)
        psql(render(), fail='Core migration history differs')
        psql(f'DROP TABLE {SCHEMA}.fault_marker, {SCHEMA}.resume_marker;'
             f' DELETE FROM {SCHEMA}.migration_history WHERE version IN (9,10);')
    print('Migration concurrency, stable rerun, changed hash, rollback, crash after commit, resume and older manifest rejected.')


def claim(worker):
    return psql(f"SELECT event_id,lease_generation FROM {SCHEMA}.claim('{worker}');")


def finish(event, worker, generation, outcome):
    return psql(f"SELECT {SCHEMA}.finish('{event}','{worker}',{generation},'{outcome}');")


def test_outbox():
    psql(f'CREATE TABLE {SCHEMA}.synthetic_effect (event_id uuid PRIMARY KEY);')
    psql(f"BEGIN; INSERT INTO {SCHEMA}.synthetic_effect VALUES ('{EVENT}'); {insert(EVENT)} COMMIT;")
    psql(f"BEGIN; INSERT INTO {SCHEMA}.synthetic_effect VALUES ('{OTHER}'); {insert(EVENT)} COMMIT;",
         fail='duplicate key')
    check(f"SELECT count(*) FROM {SCHEMA}.synthetic_effect WHERE event_id='{OTHER}';", '0')
    psql(f"UPDATE {SCHEMA}.outbox SET schema_version=2 WHERE event_id='{EVENT}';", fail='immutable')

    with ThreadPoolExecutor(max_workers=2) as pool:
        claims = list(pool.map(claim, (WORKER, OTHER)))
    assert sorted(claims) == ['', f'{EVENT}|1'], claims
    previous = WORKER if claims[0] else OTHER
    successor = OTHER if previous == WORKER else WORKER
    psql(render(), fail='Core migration blocked by a live outbox lease')
    psql(f"UPDATE {SCHEMA}.outbox SET lease_until=clock_timestamp()-interval '1 second' WHERE event_id='{EVENT}';")
    assert finish(EVENT, previous, 1, 'done') == 'f'
    assert claim(successor) == ''
    psql(f"UPDATE {SCHEMA}.outbox SET available_at=clock_timestamp() WHERE event_id='{EVENT}';")
    assert claim(successor) == f'{EVENT}|2'
    assert finish(EVENT, previous, 1, 'done') == 'f'
    psql(f"SELECT {SCHEMA}.receive('{EVENT}','{previous}',1,'projector');", fail='active internal lease')
    psql(f"""
      BEGIN;
      WITH receipt AS (SELECT {SCHEMA}.receive('{EVENT}','{successor}',2,'projector') AS accepted)
      INSERT INTO {SCHEMA}.synthetic_effect SELECT '{EXTERNAL}' FROM receipt WHERE accepted;
      SELECT 1/0;
      COMMIT;
    """, fail='division by zero')
    check(f'SELECT count(*) FROM {SCHEMA}.consumer_receipt;', '0')
    check(f"SELECT count(*) FROM {SCHEMA}.synthetic_effect WHERE event_id='{EXTERNAL}';", '0')
    psql(f"""
      BEGIN;
      WITH receipt AS (SELECT {SCHEMA}.receive('{EVENT}','{successor}',2,'projector') AS accepted)
      INSERT INTO {SCHEMA}.synthetic_effect SELECT '{EXTERNAL}' FROM receipt WHERE accepted;
      SELECT {SCHEMA}.finish('{EVENT}','{successor}',2,'done');
      COMMIT;
    """)
    check(f"SELECT {SCHEMA}.replay('{EVENT}');", 't')
    assert claim(successor) == f'{EVENT}|3'
    check(f"SELECT {SCHEMA}.receive('{EVENT}','{successor}',3,'projector');", 'f')
    assert finish(EVENT, successor, 3, 'done') == 't'
    check(f"SELECT count(*) FROM {SCHEMA}.synthetic_effect WHERE event_id='{EXTERNAL}';", '1')

    psql(insert(EXTERNAL, 'external'))
    assert claim(OTHER) == f'{EXTERNAL}|1'
    psql(f"UPDATE {SCHEMA}.outbox SET lease_until=clock_timestamp()-interval '1 second' WHERE event_id='{EXTERNAL}';")
    assert claim(WORKER) == ''
    check(f"SELECT state FROM {SCHEMA}.outbox WHERE event_id='{EXTERNAL}';", 'unknown')
    check(f"SELECT {SCHEMA}.replay('{EXTERNAL}');", 'f')

    psql(insert(RETRY))
    for generation in range(1, 6):
        assert claim(WORKER) == f'{RETRY}|{generation}'
        assert finish(RETRY, WORKER, generation, 'retry') == 't'
        assert claim(OTHER) == ''
        psql(f"UPDATE {SCHEMA}.outbox SET available_at=clock_timestamp() WHERE event_id='{RETRY}';")
    check(f"SELECT state FROM {SCHEMA}.outbox WHERE event_id='{RETRY}';", 'dead')
    check(f"SELECT events FROM {SCHEMA}.queue_metrics WHERE state='dead';", '1')
    psql(f"SET ROLE pg_monitor; SELECT * FROM {SCHEMA}.outbox;", fail='permission denied')
    print('Outbox atomicity, consumer rollback, lease expiry, fencing, concurrent claim, retry/DLQ, replay and UNKNOWN passed.')


def test_module_flags():
    admin_id = psql("SELECT COALESCE(max(id),0)+1 FROM saures_pilot.users;")
    manager_id = str(int(admin_id)+1)
    psql(f"INSERT INTO saures_pilot.users(id,name,role,active) VALUES "
         f"({admin_id},'Synthetic flag admin','admin',1),"
         f"({manager_id},'Synthetic flag manager','manager',1);")
    admin_digest = 'synthetic-module-flags-admin-session'
    manager_digest = 'synthetic-module-flags-manager-session'
    psql(f"INSERT INTO saures_pilot.pilot_sessions(digest,user_id,expires_at) VALUES "
         f"('{admin_digest}',{admin_id},clock_timestamp()+interval '10 minutes'),"
         f"('{manager_digest}',{manager_id},clock_timestamp()+interval '10 minutes');")
    check(f"SELECT count(*) FROM {SCHEMA}.module_flag_snapshot();", '5')
    check(f"SELECT version FROM {SCHEMA}.module_flag_state;", '1')
    psql(f"SELECT * FROM {SCHEMA}.update_module_flag('health',false,1,'synthetic test',{admin_id},'{admin_digest}','30000000-0000-4000-8000-000000000001');")
    check(f"SELECT version::text||'|'||enabled::text FROM {SCHEMA}.module_flags f CROSS JOIN {SCHEMA}.module_flag_state s WHERE module_id='health';", '2|false')
    psql(f"SELECT * FROM {SCHEMA}.update_module_flag('health',true,2,'synthetic test',{admin_id},'{admin_digest}','30000000-0000-4000-8000-000000000002');")
    psql(f"SELECT * FROM {SCHEMA}.update_module_flag('core-diagnostics',false,3,'synthetic test',{admin_id},'{admin_digest}','30000000-0000-4000-8000-000000000003');")
    psql(f"SELECT * FROM {SCHEMA}.update_module_flag('core-diagnostics',true,4,'synthetic test',{admin_id},'{admin_digest}','30000000-0000-4000-8000-000000000004');")
    # A user without an administrator role cannot use even a valid session to mutate flags.
    psql(f"SELECT * FROM {SCHEMA}.update_module_flag('health',false,5,'synthetic test',{manager_id},'{manager_digest}','30000000-0000-4000-8000-000000000005');", fail='Active administrator session required')
    psql(f"SELECT * FROM {SCHEMA}.update_module_flag('auth',false,5,'synthetic test',{admin_id},'{admin_digest}','30000000-0000-4000-8000-000000000006');", fail='Auth cannot be disabled')
    psql(f"SELECT * FROM {SCHEMA}.update_module_flag('health',false,4,'synthetic test',{admin_id},'{admin_digest}','30000000-0000-4000-8000-000000000007');", fail='Module flag version conflict')
    psql(f"SELECT * FROM {SCHEMA}.update_module_flag('health',false,5,' ',{admin_id},'{admin_digest}','30000000-0000-4000-8000-000000000008');", fail='Invalid module flag command')
    check(f"SELECT version FROM {SCHEMA}.module_flag_state;", '5')
    check(f"SELECT count(*) FROM {SCHEMA}.module_flag_audit;", '4')
    def race(correlation):
        return subprocess.run(CMD, input=f"SELECT * FROM {SCHEMA}.update_module_flag('health',false,5,'synthetic race',{admin_id},'{admin_digest}','{correlation}');",
                              encoding='utf-8', env=ENV, capture_output=True, timeout=30)
    with ThreadPoolExecutor(max_workers=2) as pool:
        raced = list(pool.map(race, ('30000000-0000-4000-8000-000000000009','30000000-0000-4000-8000-000000000010')))
    assert sorted(result.returncode for result in raced) == [0, 3], [result.stderr for result in raced]
    check(f"SELECT version::text||'|'||enabled::text FROM {SCHEMA}.module_flags f CROSS JOIN {SCHEMA}.module_flag_state s WHERE module_id='health';", '6|false')
    psql(f"UPDATE {SCHEMA}.module_flag_audit SET reason='changed' WHERE id=1;", fail='append-only')
    check(f"SELECT version FROM {SCHEMA}.module_flag_state;", '6')
    check(f"SELECT count(*) FROM {SCHEMA}.module_flag_audit;", '5')
    # Inject a failure after the flag/version updates but before the audit insert completes.
    # The function call must roll back all three writes as one PostgreSQL transaction.
    psql(f"""CREATE FUNCTION {SCHEMA}.fail_module_flag_audit_insert()
              RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN
                RAISE EXCEPTION 'synthetic audit insert failure';
              END $$;
              CREATE TRIGGER synthetic_module_flag_audit_failure
                BEFORE INSERT ON {SCHEMA}.module_flag_audit
                FOR EACH ROW EXECUTE FUNCTION {SCHEMA}.fail_module_flag_audit_insert();""")
    psql(f"SELECT * FROM {SCHEMA}.update_module_flag('health',true,6,'synthetic rollback',{admin_id},'{admin_digest}','30000000-0000-4000-8000-000000000011');",
         fail='synthetic audit insert failure')
    check(f"SELECT version::text||'|'||enabled::text FROM {SCHEMA}.module_flags f CROSS JOIN {SCHEMA}.module_flag_state s WHERE module_id='health';", '6|false')
    check(f"SELECT count(*) FROM {SCHEMA}.module_flag_audit;", '5')
    psql(f"DROP TRIGGER synthetic_module_flag_audit_failure ON {SCHEMA}.module_flag_audit; DROP FUNCTION {SCHEMA}.fail_module_flag_audit_insert();")
    psql(f"SELECT * FROM {SCHEMA}.update_module_flag('health',true,6,'synthetic recovery',{admin_id},'{admin_digest}','30000000-0000-4000-8000-000000000012');")
    check(f"SELECT version::text||'|'||enabled::text FROM {SCHEMA}.module_flags f CROSS JOIN {SCHEMA}.module_flag_state s WHERE module_id='health';", '7|true')
    check(f"SELECT count(*) FROM {SCHEMA}.module_flag_audit;", '6')
    check(f"SELECT count(*) FROM {SCHEMA}.module_flag_audit WHERE correlation_id='30000000-0000-4000-8000-000000000011';", '0')
    psql(f"DELETE FROM saures_pilot.pilot_sessions WHERE digest IN ('{admin_digest}','{manager_digest}');")
    psql(f"DELETE FROM saures_pilot.users WHERE id IN ({admin_id},{manager_id});")
    print('Module flags: synthetic admin session, non-admin denial, stale/concurrent CAS, Auth fail-closed, append-only audit and atomic updates passed.')


if __name__ == '__main__':
    test_migrations()
    test_module_flags()
    test_outbox()
