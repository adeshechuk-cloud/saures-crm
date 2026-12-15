"""Measure a fixed mixed workload against a disposable loopback pilot."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection, HTTPException
import json
from math import ceil
import os
from threading import Barrier
from time import monotonic
from uuid import uuid4

USERS = 25
WARMUP = 2
ROUNDS = 4
OPERATIONS = ('summary.read', 'task.create', 'tasks.read')


def request(connection, method, path, status, token=None, data=None):
    headers = {'Content-Type': 'application/json'}
    if token:
        headers['Authorization'] = f'Bearer {token}'
    connection.request(method, path, None if data is None else json.dumps(data), headers)
    response = connection.getresponse()
    body = response.read()
    if response.status != status:
        raise ValueError(f'HTTP {response.status}, expected {status}')
    return json.loads(body)


def summary(connection, token):
    if request(connection, 'GET', '/api/pilot/summary', 200, token)['mode'] != 'demo':
        raise ValueError('Synthetic database required')


def worker(token, user_id, prefix, barrier):
    connection = HTTPConnection('127.0.0.1', 8790, timeout=5)
    results = []
    writes = []
    try:
        for _ in range(WARMUP):
            summary(connection, token)
        barrier.wait(timeout=20)
        for i in range(ROUNDS):
            task = None
            for operation in OPERATIONS:
                started = monotonic()
                success = False
                try:
                    if operation == 'summary.read':
                        summary(connection, token)
                    elif operation == 'task.create':
                        title = f'{prefix}-{user_id}-{i}'
                        task = request(connection, 'POST', '/api/pilot/tasks', 201, token, {
                            'title': title, 'client_id': None, 'due': '2028-02-29', 'status': 'Открыта',
                        })
                        if task['owner_id'] != user_id or task['title'] != title:
                            raise ValueError('Unexpected task identity')
                        writes.append(task['id'])
                    else:
                        rows = request(connection, 'GET', '/api/pilot/tasks', 200, token)
                        if any(row['owner_id'] != user_id for row in rows):
                            raise ValueError('Unexpected task owner')
                        if task is None or not any(row['id'] == task['id'] for row in rows):
                            raise ValueError('Own write missing')
                    success = True
                except (HTTPException, OSError, KeyError, TypeError, ValueError):
                    connection.close()
                results.append((operation, (monotonic() - started) * 1000, success))
    except BaseException:
        barrier.abort()
        raise
    finally:
        connection.close()
    return results, writes


def metrics(values):
    ordered = sorted(values)
    return {
        f'p{p}_ms': round(ordered[ceil(len(ordered) * p / 100) - 1], 2) if ordered else None
        for p in (50, 95, 99)
    }


def main():
    if os.environ.get('SAURES_PILOT_DEMO') != '1' or os.environ.get('SAURES_MIXED_LOAD') != '1':
        raise SystemExit('Explicit opt-in for a disposable synthetic pilot is required')
    prefix = f'load-{uuid4().hex[:12]}'
    accounts = []
    connection = HTTPConnection('127.0.0.1', 8790, timeout=5)
    try:
        request(connection, 'GET', '/api/v1/ready', 200)
        for i in range(1, USERS + 1):
            session = request(connection, 'POST', '/api/pilot/auth/login', 200, data={
                'login': f'load-manager-{i:02}', 'password': os.environ['PILOT_LOAD_PASSWORD'],
            })
            if session['user']['role'] != 'manager':
                raise ValueError('Synthetic manager account required')
            accounts.append((session['token'], session['user']['id']))
            summary(connection, session['token'])
    finally:
        connection.close()
    if len({user for _, user in accounts}) != USERS:
        raise ValueError('Distinct synthetic manager accounts required')

    start_times = []
    barrier = Barrier(USERS + 1, action=lambda: start_times.append(monotonic()))
    with ThreadPoolExecutor(max_workers=USERS) as pool:
        futures = [pool.submit(worker, *account, prefix, barrier) for account in accounts]
        barrier.wait(timeout=20)
        outcomes = [future.result() for future in futures]
        elapsed = monotonic() - start_times[0]
    records = [row for rows, _ in outcomes for row in rows]
    writes = [task_id for _, ids in outcomes for task_id in ids]
    errors = Counter(operation for operation, _, success in records if not success)
    print(json.dumps({
        'profile': 'local-synthetic-mixed', 'task_prefix': prefix, 'users': USERS,
        'warmup_reads_per_user': WARMUP, 'requests': len(records),
        'errors': sum(errors.values()), 'created_tasks': len(set(writes)),
        'duration_seconds': round(elapsed, 3),
        'operations': {operation: {
            'errors': errors[operation],
            **metrics([duration for name, duration, ok in records if name == operation and ok]),
        } for operation in OPERATIONS},
    }, sort_keys=True))
    return int(bool(errors) or len(records) != USERS * ROUNDS * len(OPERATIONS)
               or len(set(writes)) != USERS * ROUNDS)


if __name__ == '__main__':
    raise SystemExit(main())
