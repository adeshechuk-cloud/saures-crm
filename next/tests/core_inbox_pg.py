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
HASH = sha256(b'{"synthetic":1}').hexdigest()
CONFLICT = sha256(b'{"synthetic":2}').hexdigest()


def event(delivery, expected, checkpoint, *, connection='a', scope='scope-a',
          generation=1, stream='orders', digest=HASH):
    """Render constants controlled by the test, never external inputs."""
    return (f"SELECT {SCHEMA}.apply('{connection}','{scope}',{generation},'{stream}',"
            f"'{delivery}','{digest}',{expected},'{checkpoint}');")


def batch_state(connection, expected):
    check(f"""SELECT c.checkpoint, c.version,
        (SELECT count(*) FROM {SCHEMA}.inbox WHERE connection_id = c.connection_id),
        (SELECT count(*) FROM {SCHEMA}.synthetic_effect WHERE connection_id = c.connection_id)
      FROM {SCHEMA}.cursor_state c WHERE c.connection_id='{connection}';""", expected)


def test_replay_and_scope():
    delivery = event('first', 1, 'page-a')
    check(delivery, 'applied')
    check(event('first', 1, 'retry-must-not-advance'), 'duplicate')
    check(event('first', 2, 'conflict', digest=CONFLICT), 'hash_conflict')
    check(event('first', 2, 'wrong-scope', scope='scope-b'), 'denied')
    check(event('first', 2, 'wrong-stream', stream='clients'), 'denied')
    check(event('first', 2, 'invalid-hash', digest='not-a-hash'), 'invalid')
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


def test_revocation():
    check(f"UPDATE {SCHEMA}.connection SET active=false,generation=2 WHERE id='b';", '')
    check(event('first', 2, 'revoked-replay', connection='b', scope='scope-b'), 'denied')
    check(f"UPDATE {SCHEMA}.connection SET active=true WHERE id='b';", '')
    check(event('next', 2, 'stale-scope-epoch', connection='b', scope='scope-b'), 'denied')
    check(event('next', 2, 'page-b-next', connection='b', scope='scope-b', generation=2), 'applied')
    batch_state('b', 'page-b-next|3|2|2')
    pending = event('revocation-wins', 5, 'must-not-advance')
    assert race([pending, pending],
                f"UPDATE {SCHEMA}.connection SET active=false,generation=2 WHERE id='a';") == ['denied', 'denied']
    check(f"SELECT version FROM {SCHEMA}.cursor_state WHERE connection_id='a';", '5')


if __name__ == '__main__':
    check("""SELECT current_user, current_database(), value FROM saures_pilot.meta WHERE key='mode';""",
          'saures_demo|saures_demo|demo')
    check(f"SELECT to_regnamespace('{SCHEMA}') IS NULL;", 't')
    psql('BEGIN;\n' + FIXTURE.read_text(encoding='utf-8') + '\nCOMMIT;')
    try:
        test_replay_and_scope()
        test_atomicity()
        test_races()
        test_revocation()
    finally:
        psql(f'DROP SCHEMA {SCHEMA} CASCADE;')
    print('Synthetic Inbox deduplication, cursor fencing, scope revocation and rollback passed')
