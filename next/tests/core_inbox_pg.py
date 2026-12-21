"""Exercise disposable W1.5 Inbox and cursor transitions on synthetic PostgreSQL."""
from concurrent.futures import ThreadPoolExecutor
import select
import subprocess
import time
from hashlib import sha256
from pathlib import Path

from core_dev_pg import CMD, ENV, check, psql

SCHEMA = 'saures_inbox_dev'
FIXTURE = Path(__file__).with_name('fixtures_core_inbox.sql')
# Fresh Core 8 only. Do not silently rewrite an installed Core 7 Inbox.
MIGRATION = FIXTURE.parent.parent / 'migration/integration-dev/001_inbox_foundation_core_v8.sql'
PAYLOAD = '{"synthetic":1,"ordering":true}'
ALTERED = '{"synthetic":2,"ordering":true}'
CONFLICT = sha256(b'{"synthetic":2}').hexdigest()


def event(delivery, expected, checkpoint, *, connection='a', scope='scope-a',
          generation=1, stream='orders', payload=PAYLOAD, actor=None, command=None,
          external=None, external_version=1):
    """Render constants controlled by the test, never external inputs."""
    actor = actor or connection
    return (f"SET SESSION AUTHORIZATION saures_inbox_fixture_{actor}; "
            f"SELECT {SCHEMA}.apply('{connection}','{scope}',{generation},'{stream}',"
            f"'{delivery}','{payload}'::jsonb,{expected},'{checkpoint}',"
            f"'{command or delivery}','{external or delivery}',{external_version});")


def change(connection, version, operation, reference=None, evidence=None, identity=None):
    ref = f"'{reference}'" if reference else 'NULL'
    proof = f"'{evidence}'" if evidence else 'NULL'
    role = f"'saures_inbox_fixture_{identity}'" if identity else 'NULL'
    return f"SELECT {SCHEMA}.change_connection('{connection}',{version},'{operation}',{ref},{role},{proof});"


def batch_state(connection, expected):
    check(f"""SELECT c.checkpoint, c.version,
        (SELECT count(*) FROM {SCHEMA}.inbox WHERE connection_id = c.connection_id),
        (SELECT count(*) FROM {SCHEMA}.inbox i JOIN saures_core_dev.outbox o USING (event_id)
          WHERE i.connection_id = c.connection_id AND o.delivery='internal' AND o.payload='{{}}'::jsonb)
      FROM {SCHEMA}.cursor_state c WHERE c.connection_id='{connection}';""", expected)


def test_replay_and_scope():
    delivery = event('first', 1, 'page-a')
    check(delivery, 'applied')
    check(event('first', 1, 'retry-must-not-advance'), 'duplicate')
    check(event('first', 2, 'conflict', payload=ALTERED), 'hash_conflict')
    check(event('first', 2, 'wrong-scope', scope='scope-b'), 'denied')
    check(event('first', 2, 'wrong-actor', actor='b'), 'denied')
    check(event('other', 2, 'same-command', command='first', external='first'), 'command_duplicate')
    check(event('other', 2, 'changed-command', command='first', external='first', payload=ALTERED), 'idempotency_conflict')
    check(event('other', 2, 'same-object-version', external='first'), 'external_duplicate')
    check(event('other', 2, 'changed-object-version', external='first', payload=ALTERED), 'external_conflict')
    psql(f"SET SESSION AUTHORIZATION saures_inbox_fixture_a; SELECT credential_ref FROM {SCHEMA}.connection;",
         fail='permission denied')
    psql(f"SET SESSION AUTHORIZATION saures_inbox_fixture_a; {change('a', 1, 'revoke')}",
         fail='permission denied')
    check(event('first', 2, 'wrong-stream', stream='clients'), 'denied')
    check(event('first', 2, 'invalid-shape', payload='"not-an-object"'), 'invalid')
    check(event('first', 2, 'same-json-different-order', payload='{"ordering": true, "synthetic": 1}'),
          'duplicate')
    check(event('other', 1, 'stale-must-not-advance'), 'stale_cursor')
    check(event('first', 1, 'page-b', connection='b', scope='scope-b'), 'applied')
    batch_state('a', 'page-a|2|1|1')
    batch_state('b', 'page-b|2|1|1')


def test_atomicity():
    delivery = event('after-fault', 2, 'page-next')
    psql(f'BEGIN; {delivery} SELECT 1/0; COMMIT;', fail='division by zero')
    batch_state('a', 'page-a|2|1|1')
    check(delivery, 'applied')
    batch_state('a', 'page-next|3|2|2')


def race(deliveries, before_commit=''):
    with subprocess.Popen(CMD, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, text=True, env=ENV) as blocker:
        with ThreadPoolExecutor(max_workers=2) as pool:
            try:
                blocker.stdin.write(f"""BEGIN;
                    SELECT id FROM {SCHEMA}.connection WHERE id='a' FOR UPDATE;
                    """)
                blocker.stdin.flush()
                assert select.select([blocker.stdout], [], [], 5)[0], 'Connection lock did not start'
                assert blocker.stdout.readline().strip() == 'a'
                outcomes = [pool.submit(psql, delivery) for delivery in deliveries]
                deadline = time.monotonic() + 5
                while psql(f"""SELECT count(*) FROM pg_stat_activity
                    WHERE pid <> pg_backend_pid() AND wait_event_type='Lock'
                      AND query LIKE 'SELECT {SCHEMA}.apply(%';""") != '2':
                    assert time.monotonic() < deadline, 'Both sessions must wait on the connection fence'
                    time.sleep(.025)
                blocker.stdin.write(before_commit + '\nCOMMIT;\n')
                blocker.stdin.close()
                assert blocker.wait(timeout=5) == 0
                return [outcome.result(timeout=5) for outcome in outcomes]
            finally:
                if blocker.poll() is None:
                    blocker.kill()


def test_races():
    delivery = event('racing-identical', 3, 'one-effect')
    assert sorted(race([delivery, delivery])) == ['applied', 'duplicate']
    batch_state('a', 'one-effect|4|3|3')
    races = race([event('stale-a', 4, 'page-x'), event('stale-b', 4, 'page-y')])
    assert sorted(races) == ['applied', 'stale_cursor']
    batch_state('a', ('page-x' if races[0] == 'applied' else 'page-y') + '|5|4|4')


def test_rotation_and_revocation():
    check(change('b', 1, 'rotate', 'mock-ref:b2', identity='b'), 'denied')
    check(change('b', 1, 'rotate', 'mock-ref:b2', identity='b2'), 'changed')
    check(change('b', 1, 'rotate', 'mock-ref:b3', identity='b3'), 'denied')
    check(event('first', 2, 'rotated-replay', connection='b', scope='scope-b'), 'denied')
    check(event('next', 2, 'old-role-new-generation', connection='b', scope='scope-b', generation=2), 'denied')
    check(event('first', 2, 'duplicate-on-new-credential', connection='b', scope='scope-b', generation=2, actor='b2'),
          'duplicate')
    check(event('next', 2, 'page-b-next', connection='b', scope='scope-b', generation=2, actor='b2'), 'applied')
    batch_state('b', 'page-b-next|3|2|2')
    pending = event('revocation-wins', 5, 'must-not-advance')
    assert race([pending, pending], change('a', 1, 'revoke')) == ['denied', 'denied']
    check(f"SELECT version FROM {SCHEMA}.cursor_state WHERE connection_id='a';", '5')


def test_restore_gate_and_reconciliation():
    # Inject the saved pre-promotion fence value on a disposable primary.
    # Physical PostgreSQL PITR remains a separate Core test.
    check(f"UPDATE {SCHEMA}.connection SET admitted_timeline='FFFFFFFF' WHERE id='b';", '')
    check(event('next', 3, 'restored-replay', connection='b', scope='scope-b', generation=2, actor='b2'), 'denied')
    check(change('b', 2, 'rotate', 'mock-ref:b3', identity='b3'), 'denied')
    check(change('b', 2, 'reconcile', 'mock-ref:b3', 'not-an-attested-hash', 'b3'), 'denied')
    check(change('b', 2, 'quarantine'), 'changed')
    check(event('uncertain', 3, 'no-effect', connection='b', scope='scope-b', generation=3, actor='b2'), 'denied')
    batch_state('b', 'page-b-next|3|2|2')
    check(change('b', 3, 'reconcile', 'mock-ref:b3', CONFLICT, 'b3'), 'changed')
    check(event('next', 3, 'stale-restored-replay', connection='b', scope='scope-b', generation=2), 'denied')
    check(event('next', 3, 'restored-duplicate', connection='b', scope='scope-b', generation=4, actor='b3'), 'duplicate')
    batch_state('b', 'page-b-next|3|2|2')
    check(f"SELECT generation,evidence_sha256 FROM {SCHEMA}.reconciliation WHERE connection_id='b';",
          f'4|{CONFLICT}')


def test_outbox_policy_reused():
    core = 'saures_core_dev'
    event_id = psql(f"SELECT event_id FROM {SCHEMA}.inbox WHERE connection_id='a' AND delivery_id='first';")
    worker = '10000000-0000-4000-8000-000000000051'
    for attempt in range(1, 6):
        check(f"""UPDATE {core}.outbox SET available_at='epoch' WHERE event_id='{event_id}';
          SELECT event_id,lease_generation FROM {core}.claim_internal('{worker}',8);""",
              f'{event_id}|{attempt}')
        check(f"SELECT {core}.finish_internal('{event_id}','{worker}',{attempt},'retry',8);", 't')
        state = 'retry' if attempt < 5 else 'dead'
        check(f"SELECT state,attempts FROM {core}.outbox WHERE event_id='{event_id}';", f'{state}|{attempt}')
    batch_state('a', psql(f"""SELECT checkpoint||'|5|4|4' FROM {SCHEMA}.cursor_state
      WHERE connection_id='a';"""))


if __name__ == '__main__':
    check("""SELECT current_user, current_database(), value FROM saures_pilot.meta WHERE key='mode';""",
          'saures_demo|saures_demo|demo')
    check(f"SELECT to_regnamespace('{SCHEMA}') IS NULL;", 't')
    check("""SELECT count(*) FROM pg_roles WHERE rolname IN ('saures_inbox_fixture_a','saures_inbox_fixture_b','saures_inbox_fixture_b2','saures_inbox_fixture_b3');""", '0')
    psql(MIGRATION.read_text(encoding='utf-8'))
    try:
        psql('BEGIN;\n' + FIXTURE.read_text(encoding='utf-8') + '\nCOMMIT;')
        test_replay_and_scope()
        test_atomicity()
        test_races()
        test_rotation_and_revocation()
        test_restore_gate_and_reconciliation()
        test_outbox_policy_reused()
    finally:
        psql(f"""BEGIN;
          CREATE TEMP TABLE fixture_events AS SELECT event_id FROM {SCHEMA}.inbox;
          DROP SCHEMA {SCHEMA} CASCADE;
          DELETE FROM saures_core_dev.outbox WHERE event_id IN (SELECT event_id FROM fixture_events);
          DROP ROLE IF EXISTS saures_inbox_fixture_a,saures_inbox_fixture_b,saures_inbox_fixture_b2,saures_inbox_fixture_b3;
          COMMIT;""")
    print('Synthetic Inbox identity, rotation, idempotency, outbox, cursor and reconciliation tests passed')
