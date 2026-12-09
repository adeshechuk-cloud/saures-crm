"""Concurrent read smoke against the local synthetic PostgreSQL pilot."""
import http.client
import json
import os
import time
from concurrent.futures import ThreadPoolExecutor

WORKERS = 16
REQUESTS_PER_WORKER = 40


def run_worker(token):
    timings = []
    connection = http.client.HTTPConnection('127.0.0.1', 8790, timeout=10)
    try:
        for _ in range(REQUESTS_PER_WORKER):
            started = time.monotonic()
            connection.request('GET', '/api/pilot/summary', headers={'Authorization': f'Bearer {token}'})
            response = connection.getresponse()
            body = response.read()
            if response.status != 200 or json.loads(body).get('mode') != 'demo':
                raise RuntimeError(f'Unexpected summary response (HTTP {response.status})')
            timings.append((time.monotonic() - started) * 1000)
        return timings
    finally:
        connection.close()


def main():
    if os.environ.get('SAURES_PILOT_DEMO') != '1':
        raise RuntimeError('Synthetic pilot only')
    connection = http.client.HTTPConnection('127.0.0.1', 8790, timeout=10)
    try:
        connection.request('POST', '/api/pilot/auth/login', json.dumps({
            'login': 'viewer', 'password': os.environ['PILOT_VIEWER_PASSWORD'],
        }), {'Content-Type': 'application/json'})
        response = connection.getresponse()
        body = response.read()
        if response.status != 200:
            raise RuntimeError(f'Login failed (HTTP {response.status})')
        token = json.loads(body)['token']
        started = time.monotonic()
        with ThreadPoolExecutor(max_workers=WORKERS) as pool:
            timings = sorted(t for batch in pool.map(run_worker, [token] * WORKERS) for t in batch)
        elapsed = time.monotonic() - started
        print(json.dumps({
            'workers': WORKERS, 'successful_requests': len(timings),
            'requests_per_second': round(len(timings) / elapsed, 1),
            'p95_ms': round(timings[(95 * len(timings) - 1) // 100], 1),
            'max_ms': round(timings[-1], 1),
        }))
    finally:
        connection.close()


if __name__ == '__main__':
    main()
