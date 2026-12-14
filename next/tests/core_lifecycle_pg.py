"""Process-level lifecycle acceptance on the disposable full-gate PostgreSQL."""
import contextlib
import json
import os
import select
import signal
import sqlite3
import subprocess
import sys
import tempfile
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.error import URLError, HTTPError
from urllib.request import Request, urlopen

from core_dev_pg import CMD, ENV, SCHEMA, check, insert, psql, render

PORT = 8790
READY = '/api/v1/ready'
HANDLER = 'core.synthetic.projection'
WORKER = '10000000-0000-4000-8000-000000000033'
SENTINEL = 'SYNTHETIC_PAYLOAD_MUST_NOT_BE_LOGGED'


def until(predicate, seconds=12, interval=.05):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(interval)
    raise AssertionError('Condition did not become true before deadline')


def http(port, route, data=None, token=None):
    headers = {'Content-Type': 'application/json'}
    if token:
        headers['Authorization'] = f'Bearer {token}'
    request = Request(f'http://127.0.0.1:{port}{route}', headers=headers,
                      data=None if data is None else json.dumps(data).encode())
    try:
        with urlopen(request, timeout=.5) as response:
            return response.status, json.load(response)
    except HTTPError as error:
        return error.code, json.load(error)
    except (TimeoutError, URLError, ConnectionError):
        return 0, None


@contextlib.contextmanager
def app(port=PORT, grace_ms=3500):
    env = {**os.environ, 'SAURES_SYNTHETIC_OUTBOX': '1', 'SAURES_PILOT_PORT': str(port),
           'SAURES_PILOT_HTTP_LOG': '1', 'SAURES_SYNTHETIC_GRACE_MS': str(grace_ms)}
    with tempfile.TemporaryFile() as logs:
        with subprocess.Popen(['node', 'dist/api/apps/api/src/main.js'], env=env, stdout=logs,
                              stderr=subprocess.STDOUT) as proc:
            try:
                until(lambda: http(port, READY)[0] == 200)
                yield proc
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait(timeout=5)
                logs.seek(0)
                output = logs.read().decode(errors='replace')
                assert SENTINEL not in output, 'Payload leaked to runtime logs'


@contextlib.contextmanager
def sql_lock(lock):
    with subprocess.Popen(CMD, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, text=True, env=ENV) as proc:
        proc.stdin.write(f"BEGIN; {lock}; SELECT 'locked';\n")
        proc.stdin.flush()
        try:
            assert select.select([proc.stdout], [], [], 5)[0]
            assert proc.stdout.readline().strip() == 'locked'
            yield
        finally:
            proc.stdin.write('COMMIT;\n')
            proc.stdin.close()
            assert proc.wait(timeout=5) == 0, proc.stderr.read()


def enqueue(kind=HANDLER):
    event = str(uuid.uuid4())
    statement = insert(event).replace('test.changed', kind).replace("'{}'", f"""'{{"marker":"{SENTINEL}"}}'""")
    psql(statement)
    return event


def state(event, expected):
    return psql(f"SELECT state FROM {SCHEMA}.outbox WHERE event_id='{event}';") == expected


def effect(event, expected):
    check(f"SELECT count(*) FROM {SCHEMA}.runtime_projection WHERE event_id='{event}';", str(expected))


def receipt(event, expected):
    check(f"SELECT count(*) FROM {SCHEMA}.consumer_receipt WHERE event_id='{event}';", str(expected))


def active_write():
    return psql("""SELECT EXISTS (SELECT 1 FROM pg_stat_activity
        WHERE wait_event_type='Lock' AND query LIKE '%FROM saures_core_dev.write_runtime_projection%'
          AND pid <> pg_backend_pid());""") == 't'


def expedite(event, status='retry'):
    column = 'lease_until' if status == 'leased' else 'available_at'
    psql(f"UPDATE {SCHEMA}.outbox SET {column}=clock_timestamp()-interval '1 second'"
         f" WHERE event_id='{event}' AND state='{status}';")


def test_deployment_fence():
    initialization = Path('migration/initialize_guard.sql').read_text(encoding='utf-8')
    migration = render()
    with ThreadPoolExecutor(max_workers=2) as pool:
        with sql_lock('DO $$ BEGIN PERFORM pg_advisory_xact_lock(1533124402, 222); END $$'):
            initial = pool.submit(psql, initialization, 'The synthetic schema has already been initialized')
            upgrade = pool.submit(psql, migration)
            until(lambda: psql(
                "SELECT count(*) >= 2 FROM pg_locks WHERE locktype='advisory'"
                " AND classid=1533124402 AND objid=222 AND NOT granted;") == 't')
        initial.result(timeout=15)
        upgrade.result(timeout=15)
    print('Import and Core migration wait on the same deployment fence.')


def test_signals():
    for sig in (signal.SIGTERM, signal.SIGINT):
        with app() as proc:
            with sql_lock(f'LOCK TABLE {SCHEMA}.runtime_projection IN ACCESS EXCLUSIVE MODE'):
                event = enqueue()
                until(active_write)
                proc.send_signal(sig)
                until(lambda: http(PORT, READY)[0] == 503)
                assert http(PORT, '/api/pilot/auth/login', {})[0] == 503
                pending = enqueue()
            assert proc.wait(timeout=5) == 0
            assert state(event, 'done') and state(pending, 'pending')
            effect(event, 1)
            receipt(event, 1)
        with app():
            until(lambda: state(pending, 'done'))

    for sig in (signal.SIGTERM, signal.SIGKILL):
        with app(grace_ms=900) as proc:
            with sql_lock(f'LOCK TABLE {SCHEMA}.runtime_projection IN ACCESS EXCLUSIVE MODE'):
                event = enqueue()
                until(active_write)
                started = time.monotonic()
                proc.send_signal(sig)
                assert proc.wait(timeout=6) == (1 if sig == signal.SIGTERM else -signal.SIGKILL)
                if sig == signal.SIGTERM:
                    assert .65 <= time.monotonic() - started < 3, 'Configured grace was not applied'
            effect(event, 0)
            receipt(event, 0)
        expedite(event, 'leased')
        with app():
            until(lambda: state(event, 'retry'))
            expedite(event)
            until(lambda: state(event, 'done'))
        effect(event, 1)
        receipt(event, 1)

    with app() as proc:
        event = enqueue()
        until(lambda: state(event, 'done'))
        proc.kill()
        assert proc.wait(timeout=5) == -signal.SIGKILL
    with app():
        until(lambda: http(PORT, READY)[0] == 200)
        effect(event, 1)
        receipt(event, 1)
        check(f"SELECT {SCHEMA}.replay('{event}');", 't')
        until(lambda: state(event, 'done'))
        effect(event, 1)
        receipt(event, 1)
    print('SIGTERM, SIGINT, SIGKILL before/after commit, readiness, drain, deadline and replay passed.')


def test_signal_during_claim():
    first = enqueue()
    with contextlib.ExitStack() as app_context:
        with sql_lock(f'LOCK TABLE {SCHEMA}.outbox IN SHARE MODE'):
            proc = app_context.enter_context(app())
            until(lambda: psql("""SELECT EXISTS (SELECT 1 FROM pg_stat_activity
                WHERE wait_event_type='Lock' AND query LIKE '%FROM saures_core_dev.claim_internal(%'
                  AND pid <> pg_backend_pid());""") == 't')
            proc.send_signal(signal.SIGTERM)
            until(lambda: http(PORT, READY)[0] == 503)
        assert proc.wait(timeout=5) == 0
    assert state(first, 'done'), 'An in-flight claim was abandoned during graceful shutdown'
    effect(first, 1)
    receipt(first, 1)
    print('SIGTERM while the claim waits completes exactly one effect and receipt.')


def test_replica_and_backoff():
    with app(), app(8791):
        with sql_lock('DO $$ BEGIN PERFORM pg_advisory_xact_lock(1533124402, 222); END $$'):
            event = enqueue()
            time.sleep(.6)
            assert state(event, 'pending')
        until(lambda: state(event, 'done'))
        effect(event, 1)
        check(f"SELECT attempts FROM {SCHEMA}.outbox WHERE event_id='{event}';", '1')
        poison = enqueue('core.synthetic.poison')
        for _ in range(4):
            until(lambda: state(poison, 'retry'))
            expedite(poison)
            until(lambda: state(poison, 'dead') or psql(
                f"SELECT available_at > clock_timestamp() FROM {SCHEMA}.outbox WHERE event_id='{poison}';") == 't')
        until(lambda: state(poison, 'dead'))
        effect(poison, 0)
        admin_route = '/api/v1/admin/core'
        assert http(PORT, admin_route)[0] == 401
        for role in ('manager', 'admin'):
            status, body = http(PORT, '/api/pilot/auth/login',
                                {'login': role, 'password': os.environ['PILOT_'+role.upper()+'_PASSWORD']})
            assert status == 200
            status, diagnostics = http(PORT, admin_route, token=body['token'])
            assert status == (200 if role == 'admin' else 403)
            if role == 'admin':
                assert diagnostics['queue']['state'] == 'polling'
                assert any(row['state'] == 'dead' for row in diagnostics['queue']['counts'])
                assert SENTINEL not in json.dumps(diagnostics)
                # The worker can run on either replica. Protected traces are
                # process-local and must contain only the immutable envelope.
                traced = str(uuid.uuid4())
                correlation = str(uuid.uuid4())
                causation = str(uuid.uuid4())
                psql(f"""INSERT INTO {SCHEMA}.outbox
                    (event_id,event_type,schema_version,aggregate_id,aggregate_version,
                     correlation_id,causation_id,payload,delivery)
                    VALUES ('{traced}','{HANDLER}',1,'synthetic',1,
                            '{correlation}','{causation}','{{"marker":"{SENTINEL}"}}','internal');""")
                until(lambda: state(traced, 'done'))
                def collected():
                    result = []
                    for port in (PORT, 8791):
                        code, reply = http(port, admin_route, token=body['token'])
                        if code != 200:
                            return []
                        traces = reply['monitoring']['coreEvents']
                        assert traces['scope'] == 'process-local'
                        assert len(traces['recent']) <= traces['limit'] == 64
                        assert SENTINEL not in json.dumps(traces)
                        result.extend(row for row in traces['recent'] if row['eventId'] == traced)
                    return result
                assert until(collected) == [{
                    'eventId': traced, 'correlationId': correlation, 'causationId': causation,
                    'leaseGeneration': '1', 'outcome': 'committed',
                }]

        control = list(CMD)
        control[control.index('saures_demo')] = 'postgres'
        def admin(sql):
            return subprocess.run(control, input=sql, text=True, env=ENV, check=True,
                                  stdout=subprocess.DEVNULL, timeout=8)
        admin("ALTER DATABASE saures_demo ALLOW_CONNECTIONS false;")
        try:
            admin("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname='saures_demo';")
            until(lambda: http(PORT, READY)[0] == 503)
        finally:
            admin("ALTER DATABASE saures_demo ALLOW_CONNECTIONS true;")
        check('SELECT 1;', '1')
        # Avoid a backlog of health requests on both Prisma pools while they
        # reconnect to the reopened database. Keep the same recovery deadline.
        last_ready = {'status': None, 'body': None}
        def ready_again():
            last_ready['status'], last_ready['body'] = http(PORT, READY)
            return last_ready['status'] == 200
        try:
            until(ready_again, interval=.25)
        except AssertionError:
            raise AssertionError(
                'API readiness did not recover after PostgreSQL reopened; '
                f"last status={last_ready['status']}, body={last_ready['body']!r}"
            ) from None
        recovered = enqueue()
        until(lambda: state(recovered, 'done'))
        effect(recovered, 1)
    print('Two NestJS processes, exclusive fence, poison/DLQ, queue ACL, database outage and recovery passed.')


def test_external_uncertainty():
    event = str(uuid.uuid4())
    psql(insert(event, 'external'))
    psql(f"UPDATE {SCHEMA}.outbox SET available_at=clock_timestamp()-interval '1 day' WHERE event_id='{event}';")
    with tempfile.TemporaryDirectory() as work:
        path = work + '/external.sqlite3'
        provider = """
import sqlite3,sys
with sqlite3.connect(sys.argv[1]) as db:
    db.execute('CREATE TABLE accepted (id text PRIMARY KEY)')
    db.execute('INSERT INTO accepted VALUES (?)', (sys.argv[2],))
"""
        dispatch = """
import subprocess,sys,time
sys.path.insert(0,'tests')
from core_dev_pg import psql,SCHEMA
worker,event,path,provider=sys.argv[1:]
claimed=psql(f"SELECT event_id FROM {SCHEMA}.claim('{worker}');")
assert claimed == event
subprocess.run([sys.executable,'-c',provider,path,event],check=True)
print('accepted', flush=True)
time.sleep(60)
"""
        args = [sys.executable, '-c', dispatch, WORKER, event, path, provider]
        with subprocess.Popen(args, stdout=subprocess.PIPE, text=True) as worker:
            try:
                assert select.select([worker.stdout], [], [], 5)[0]
                assert worker.stdout.readline().strip() == 'accepted'
            finally:
                worker.kill()
                worker.wait(timeout=5)
        expedite(event, 'leased')
        with app():
            until(lambda: state(event, 'unknown'))
            check(f"SELECT {SCHEMA}.replay('{event}');", 'f')
            check(f"SELECT attempts FROM {SCHEMA}.outbox WHERE event_id='{event}';", '1')
        with sqlite3.connect(path) as external:
            assert external.execute('SELECT id FROM accepted').fetchall() == [(event,)]
    print('Independent synthetic mock accepted once; crash leaves UNKNOWN and blocks automatic replay.')


if __name__ == '__main__':
    test_deployment_fence()
    test_signals()
    test_signal_during_claim()
    test_replica_and_backoff()
    test_external_uncertainty()
