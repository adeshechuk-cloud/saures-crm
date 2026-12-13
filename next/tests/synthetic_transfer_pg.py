"""PostgreSQL owner transaction and completion outbox checks for synthetic FR-04-09."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import select
import subprocess
import time

from core_dev_pg import CMD, ENV, check, psql

SCHEMA = 'saures_transfer_dev'
OUTBOX = 'saures_core_dev.outbox'
FIXTURE = Path(__file__).with_name('fixtures_synthetic_transfer.sql')
AGGREGATES = "'c2010000-0000-4000-8000-000000000001','c2010000-0000-4000-8000-000000000002','c2010000-0000-4000-8000-000000000003'"


def item(number, composition, key, event=None):
    event = event or number
    return f"""SELECT {SCHEMA}.apply_transfer('c2010000-0000-4000-8000-{number:012d}',
        'hr','synthetic-a','{composition}','{key}','c2020000-0000-4000-8000-{event:012d}');"""


def race(commands):
    with subprocess.Popen(CMD, env=ENV, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, text=True) as lock:
        with ThreadPoolExecutor(max_workers=2) as pool:
            try:
                lock.stdin.write(f"BEGIN; SELECT id FROM {SCHEMA}.task WHERE id='task-a' FOR UPDATE;\n")
                lock.stdin.flush()
                assert select.select([lock.stdout], [], [], 5)[0]
                assert lock.stdout.readline().strip() == 'task-a'
                contenders = [pool.submit(psql, query) for query in commands]
                deadline = time.monotonic() + 5
                while psql(f"""SELECT count(*) FROM pg_stat_activity
                   WHERE pid<>pg_backend_pid() AND wait_event_type='Lock'
                     AND query LIKE 'SELECT {SCHEMA}.apply_transfer(%';""") != '2':
                    assert time.monotonic() < deadline, 'Both contender transactions must wait'
                    time.sleep(.025)
                lock.stdin.write('COMMIT;\n')
                lock.stdin.close()
                assert lock.wait(timeout=5) == 0
                return [contender.result(timeout=5) for contender in contenders]
            finally:
                if lock.poll() is None:
                    lock.kill()


def state(expected):
    check(f"""SELECT (SELECT count(*) FROM {SCHEMA}.receipt),
      (SELECT count(*) FROM {SCHEMA}.audit),
      (SELECT count(*) FROM {OUTBOX} WHERE aggregate_id IN ({AGGREGATES}));""", expected)


def run():
    check("""SELECT current_user, current_database(), value FROM saures_pilot.meta WHERE key='mode';""",
          'saures_demo|saures_demo|demo')
    check(f"SELECT to_regnamespace('{SCHEMA}') IS NULL;", 't')
    check(f"SELECT count(*) FROM {OUTBOX} WHERE aggregate_id IN ({AGGREGATES});", '0')
    psql(f"""BEGIN;
      {FIXTURE.read_text(encoding='utf-8')}
      INSERT INTO {SCHEMA}.employee VALUES
        ('source','synthetic-a',true),('recipient','synthetic-a',true),('outside','synthetic-b',true);
      INSERT INTO {SCHEMA}.authority VALUES ('hr','synthetic-a',true);
      INSERT INTO {SCHEMA}.task VALUES
        ('task-a','synthetic-a',1,'source','original',false),
        ('task-b','synthetic-a',4,'source','original',false),
        ('task-c','synthetic-b',1,'outside','original',false);
      INSERT INTO {SCHEMA}.preview VALUES
        ('c2010000-0000-4000-8000-000000000001','synthetic-a','hr','source','recipient','{{"task-a":1,"task-b":4}}'),
        ('c2010000-0000-4000-8000-000000000002','synthetic-a','hr','source','recipient','{{"task-a":1,"task-b":4}}'),
        ('c2010000-0000-4000-8000-000000000003','synthetic-a','hr','source','outside','{{"task-a":1}}');
      COMMIT;""")
    try:
        composition = '{"task-a":1,"task-b":4}'
        first, second = item(1, composition, 'first'), item(2, composition, 'second')
        check(item(1, '{"task-a":1}', 'tampered'), 'preview_mismatch')
        check(item(3, '{"task-a":1}', 'other-scope'), 'denied')
        psql(f"UPDATE {SCHEMA}.employee SET active=false WHERE id='recipient';")
        check(first, 'denied')
        psql(f"UPDATE {SCHEMA}.employee SET active=true WHERE id='recipient';")

        psql(f'BEGIN; {first} SELECT 1/0; COMMIT;', fail='division by zero')
        state('0|0|0')
        check(f"""SELECT string_agg(version::text,',' ORDER BY id)
          FROM {SCHEMA}.task WHERE scope='synthetic-a' AND owner_id='source';""", '1,4')

        outcomes = race([first, second])
        assert sorted(outcomes) == ['applied:2', 'version_conflict']
        winner = first if outcomes[0] == 'applied:2' else second
        loser = 2 if winner == first else 1
        check(winner, 'applied:2')
        check(item(loser, composition, 'first' if winner == first else 'second'), 'key_conflict')
        state('1|1|1')
        check(f"""SELECT string_agg(owner_id||':'||author||':'||version,',' ORDER BY id)
          FROM {SCHEMA}.task;""", 'recipient:original:2,recipient:original:5,outside:original:1')
        check(f"""SELECT event_type, delivery, payload->>'domain', payload->>'count'
          FROM {OUTBOX} WHERE aggregate_id IN ({AGGREGATES});""",
              'organization.transfer.completed|internal|tasks|2')
        psql(f"UPDATE {SCHEMA}.authority SET active=false WHERE actor='hr';")
        check(winner, 'denied')
        state('1|1|1')
    finally:
        psql(f"""BEGIN; DROP SCHEMA {SCHEMA} CASCADE;
            DELETE FROM {OUTBOX} WHERE event_type='organization.transfer.completed'
              AND aggregate_id IN ({AGGREGATES}); COMMIT;""")
    print('PostgreSQL transfer owner transaction, race, rollback, ACL and completion outbox passed')


if __name__ == '__main__':
    run()
