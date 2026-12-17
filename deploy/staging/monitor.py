#!/usr/bin/env python3
"""Sample the closed synthetic staging and maintain a local alert inventory."""

import argparse
from contextlib import contextmanager
import datetime as dt
import email.utils
import fcntl
import http.client
import json
import math
import os
from pathlib import Path
import socket
import ssl
import stat
import subprocess
import sys
import tempfile
import time


HOST = 'stage.saures.invalid'
MINUTE = 60
HOUR = 60 * MINUTE
DAY = 24 * HOUR
COMPOSE = ['docker', 'compose', '-f', str(Path(__file__).with_name('compose.yaml'))]
WAL_QUERY = """
SELECT json_build_object(
 'pending', (SELECT count(*) FROM pg_ls_dir('pg_wal/archive_status') AS item
             WHERE item LIKE '%.ready'),
 'failure', CASE WHEN last_failed_time IS NOT NULL
              THEN last_archived_time IS NULL OR last_failed_time > last_archived_time
              ELSE false END,
 'archiveAge', extract(epoch from clock_timestamp() - last_archived_time),
 'uptime', extract(epoch from clock_timestamp() - pg_postmaster_start_time())
) FROM pg_stat_archiver;
"""

ALERT_IDS = frozenset({
    'API_DOWN', 'NOT_READY', 'POSTGRES_DOWN', 'WAL_ARCHIVE_FAILED', 'WAL_ARCHIVE_DELAY',
    'WORKER_UNAVAILABLE', 'QUEUE_BACKLOG', 'DLQ_NONEMPTY', 'BACKUP_MISSING_OR_STALE',
    'TLS_EXPIRING_OR_UNAVAILABLE', 'OBSERVATION_UNAVAILABLE', 'DISK_PRESSURE',
    'MEMORY_PRESSURE', 'CPU_PRESSURE',
})


def command(args):
    try:
        return subprocess.check_output(args, stderr=subprocess.DEVNULL, text=True, timeout=8).strip()
    except (OSError, UnicodeError, subprocess.SubprocessError):
        return None


def private_file(path):
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(descriptor, encoding='utf-8') as handle:
        meta = os.fstat(handle.fileno())
        if not stat.S_ISREG(meta.st_mode) or meta.st_uid != os.getuid() or meta.st_mode & 0o077:
            raise ValueError('Monitoring state and token must be private regular files')
        payload = handle.read(131073)
        if len(payload) > 131072:
            raise ValueError('Monitoring input is too large')
        return payload


@contextmanager
def state_lock(path):
    # Lock a persistent sibling, not the state inode replaced by write_state().
    parent = path.parent.stat()
    if not stat.S_ISDIR(parent.st_mode) or parent.st_uid != os.getuid() or parent.st_mode & 0o077:
        raise ValueError('Monitoring state directory must be private and operator-owned')
    lock = path.with_name(path.name + '.lock')
    fd = os.open(lock, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    try:
        meta = os.fstat(fd)
        if not stat.S_ISREG(meta.st_mode) or meta.st_uid != os.getuid() or meta.st_mode & 0o077:
            raise ValueError('Monitoring lock must be a private regular file')
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield
    finally:
        os.close(fd)


def load_state(path):
    try:
        payload = private_file(path)
    except FileNotFoundError:
        return {}

    def unique_pairs(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError('Duplicate monitoring state key')
            result[key] = value
        return result

    state = json.loads(payload, object_pairs_hook=unique_pairs)
    if not isinstance(state, dict) or not state.keys() <= ALERT_IDS:
        raise ValueError('Invalid monitoring state')
    for opened in state.values():
        if not isinstance(opened, str):
            raise ValueError('Invalid monitoring state timestamp')
        timestamp = dt.datetime.fromisoformat(opened)
        if timestamp.utcoffset() != dt.timedelta(0):
            raise ValueError('Monitoring state timestamp must be UTC')
    return state


class ClosedHTTPS(http.client.HTTPSConnection):
    def __init__(self, port, certificate):
        self.context = ssl.create_default_context(cafile=str(certificate))
        super().__init__(HOST, port, timeout=4, context=self.context)

    def connect(self):
        connection = socket.create_connection(('127.0.0.1', self.port), timeout=self.timeout)
        try:
            self.sock = self.context.wrap_socket(connection, server_hostname=HOST)
        except OSError:
            connection.close()
            raise


def probe(port, certificate, route, token=None):
    try:
        connection = ClosedHTTPS(port, certificate)
        try:
            headers = {'Authorization': 'Bearer ' + token} if token else {}
            connection.request('GET', route, headers=headers)
            reply = connection.getresponse()
            if reply.status == 200:
                payload = reply.read(131073)
                if len(payload) <= 131072:
                    return json.loads(payload)
        finally:
            connection.close()
    except (OSError, ValueError, RecursionError, http.client.HTTPException):
        return None
    return None


def memory_fraction():
    try:
        fields = {}
        with open('/proc/meminfo', encoding='ascii') as source:
            for line in source:
                key, value = line.split(':', 1)
                if key in {'MemTotal', 'MemAvailable'}:
                    fields[key] = int(value.split()[0])
        available, total = fields['MemAvailable'], fields['MemTotal']
        if 0 <= available <= total and total > 0:
            return 1 - available / total
        return None
    except (OSError, KeyError, IndexError, ValueError):
        return None


def tls_remaining(payload):
    if not payload or not payload.startswith('notAfter='):
        return None
    try:
        expiry = email.utils.parsedate_to_datetime(payload.removeprefix('notAfter='))
        if expiry.tzinfo is not None:
            return expiry.timestamp() - time.time()
    except (ValueError, OverflowError, OSError):
        pass
    return None


def nonnegative_number(value):
    return ((type(value) is int or (type(value) is float and math.isfinite(value)))
            and value >= 0)


def wal_observation(payload):
    try:
        row = json.loads(payload) if payload else None
    except (ValueError, RecursionError):
        return None
    if not isinstance(row, dict) or set(row) != {'pending', 'failure', 'archiveAge', 'uptime'}:
        return None
    if (type(row['pending']) is not int or row['pending'] < 0 or type(row['failure']) is not bool
            or not nonnegative_number(row['uptime'])
            or (row['archiveAge'] is not None and not nonnegative_number(row['archiveAge']))):
        return None
    return row


def queue_observation(diagnostics):
    queue = diagnostics.get('queue') if isinstance(diagnostics, dict) else None
    if not isinstance(queue, dict):
        return None, None
    state = queue.get('state')
    if state not in ('polling', 'draining', 'backoff', 'disabled'):
        return None, None
    counts = queue.get('counts')
    if not isinstance(counts, list):
        return state, None
    states = {}
    for item in counts:
        if not isinstance(item, dict):
            return state, None
        name, events = item.get('state'), item.get('events')
        if (name not in ('pending', 'retry', 'leased', 'done', 'dead', 'unknown')
                or name in states or type(events) is not int or events < 0):
            return state, None
        states[name] = events
    return state, states


def disk_fraction(path):
    try:
        disk = os.statvfs(path)
        if 0 <= disk.f_bavail <= disk.f_blocks and disk.f_blocks > 0:
            return 1 - disk.f_bavail / disk.f_blocks
    except OSError:
        pass
    return None


def cpu_load_per_core():
    try:
        load = os.getloadavg()[0] / (os.cpu_count() or 1)
        return load if nonnegative_number(load) else None
    except OSError:
        return None


def health_ok(payload):
    return isinstance(payload, dict) and set(payload) == {'ok'} and payload['ok'] is True


def backup_age_seconds(payload, now):
    # Empty output means no observed backup. A mixed or implausible response is
    # not proof of a fresh verified copy, even if it contains one valid line.
    if not payload:
        return None
    backups = []
    for line in payload.splitlines():
        if not line.isascii() or not line.isdecimal() or len(line) > 12:
            return None
        timestamp = int(line)
        if timestamp > now:
            return None
        backups.append(timestamp)
    return now - max(backups) if backups else None


def sample(args):
    certificate = args.certificate
    try:
        token = private_file(args.token_file).strip() if args.token_file else None
        if token and not all(char in '0123456789abcdef' for char in token):
            raise ValueError('Invalid monitoring token format')
    except (OSError, ValueError):
        # A stale or inaccessible token leaves privileged gauges unavailable.
        token = None
    tls = command(['openssl', 'x509', '-in', str(certificate), '-noout', '-enddate'])
    archive = command(COMPOSE + ['exec', '-T', 'db', 'psql', '-XqAt', '-v', 'ON_ERROR_STOP=1',
                                '-U', 'saures_stage_admin', '-d', 'saures_demo', '-c', WAL_QUERY])
    backup = command(COMPOSE + ['exec', '-T', 'db', 'sh', '-c',
        'set -e; for p in /archive/base/*/backup_manifest; do [ -f "$p" ] || continue; '
        'case "$p" in /archive/base/incoming.*) continue;; esac; stat -c %Y "$p"; done'])
    ready = health_ok(probe(args.port, certificate, '/api/v1/ready'))
    live = health_ok(probe(args.port, certificate, '/api/v1/health/live'))
    diagnostics = probe(args.port, certificate, '/api/v1/admin/core', token) if token else None
    queue, states = queue_observation(diagnostics)
    wal = wal_observation(archive)
    telemetry = diagnostics.get('monitoring') if isinstance(diagnostics, dict) else None
    return {
        'live': live, 'ready': ready, 'postgres': False if archive is None else True if wal is not None else None,
        'wal': wal,
        'queue': queue,
        'pendingQueue': sum(states.get(key, 0) for key in ('pending', 'retry')) if states is not None else None,
        'deadLetters': states.get('dead', 0) if states is not None else None,
        'backupAgeSeconds': backup_age_seconds(backup, time.time()),
        'tlsRemainingSeconds': tls_remaining(tls), 'cpuLoadPerCore': cpu_load_per_core(),
        'memoryUsedFraction': memory_fraction(),
        'diskUsedFraction': disk_fraction(args.disk_path),
        'apiMonitoring': telemetry,
    }


def alerts(metrics, *, worker_required):
    active = set()
    checks = {
        'API_DOWN': metrics['live'] is False,
        'NOT_READY': metrics['ready'] is False,
        'POSTGRES_DOWN': metrics['postgres'] is False,
        'WAL_ARCHIVE_FAILED': metrics['wal'] is not None and metrics['wal']['failure'],
        'WAL_ARCHIVE_DELAY': metrics['wal'] is not None and metrics['wal']['pending'] > 0
            and (metrics['wal']['archiveAge'] if metrics['wal']['archiveAge'] is not None
                 else metrics['wal']['uptime']) > 15 * MINUTE,
        'WORKER_UNAVAILABLE': worker_required and metrics['queue'] != 'polling',
        'QUEUE_BACKLOG': (metrics['pendingQueue'] or 0) >= 100,
        'DLQ_NONEMPTY': (metrics['deadLetters'] or 0) > 0,
        'BACKUP_MISSING_OR_STALE': metrics['backupAgeSeconds'] is None or metrics['backupAgeSeconds'] > DAY,
        'TLS_EXPIRING_OR_UNAVAILABLE': metrics['tlsRemainingSeconds'] is None or metrics['tlsRemainingSeconds'] < 2 * DAY,
        'OBSERVATION_UNAVAILABLE': any(metrics[key] is None for key in
                                       ('postgres', 'diskUsedFraction', 'cpuLoadPerCore', 'memoryUsedFraction'))
            or (metrics['postgres'] is True and metrics['wal'] is None)
            or (worker_required and metrics['queue'] == 'polling' and
                (metrics['pendingQueue'] is None or metrics['deadLetters'] is None)),
        'DISK_PRESSURE': (metrics['diskUsedFraction'] or 0) >= .85,
        'MEMORY_PRESSURE': (metrics['memoryUsedFraction'] or 0) >= .9,
        'CPU_PRESSURE': (metrics['cpuLoadPerCore'] or 0) >= 1,
    }
    active.update(key for key, status in checks.items() if status)
    return active


def reconcile(metrics, previous, now, *, worker_required):
    active = alerts(metrics, worker_required=worker_required)
    before = set(previous)
    observations = {
        'POSTGRES_DOWN': metrics['postgres'],
        'DISK_PRESSURE': metrics['diskUsedFraction'],
        'CPU_PRESSURE': metrics['cpuLoadPerCore'],
        'WAL_ARCHIVE_FAILED': metrics['wal'],
        'WAL_ARCHIVE_DELAY': metrics['wal'],
        'QUEUE_BACKLOG': metrics['pendingQueue'],
        'DLQ_NONEMPTY': metrics['deadLetters'],
        'MEMORY_PRESSURE': metrics['memoryUsedFraction'],
    }
    active.update(name for name in before if name in observations and observations[name] is None)
    events = (
        [{'id': name, 'status': 'OPEN'} for name in sorted(active - before)] +
        [{'id': name, 'status': 'RESOLVED'} for name in sorted(before - active)]
    )
    return {'active': {name: previous.get(name, now) for name in sorted(active)}, 'events': events}


def write_state(path, state):
    # TemporaryFile is mode 0600 by default. Keep old state if the write fails.
    fd, temporary = tempfile.mkstemp(dir=path.parent, prefix='.monitor-')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as handle:
            json.dump(state, handle)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--certificate', type=Path, required=True)
    parser.add_argument('--state', type=Path, required=True)
    parser.add_argument('--token-file', type=Path)
    parser.add_argument('--port', type=int, default=18443)
    parser.add_argument('--disk-path', type=Path, default=Path('/'))
    parser.add_argument('--worker-required', action='store_true')
    args = parser.parse_args()
    try:
        with state_lock(args.state):
            previous = load_state(args.state)
            metrics = sample(args)
            now = dt.datetime.now(dt.timezone.utc).isoformat()
            report = reconcile(metrics, previous, now, worker_required=args.worker_required)
            output = json.dumps({'timestamp': now, 'metrics': metrics, **report}, ensure_ascii=False)
            write_state(args.state, report['active'])
            print(output)
            return 2 if report['active'] else 0
    except (OSError, ValueError, RecursionError):
        # Do not silently reset alert history or emit a successful observation.
        print('Monitoring state/lock or observation unavailable; inspect locally.', file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
