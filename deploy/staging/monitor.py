#!/usr/bin/env python3
"""Sample the closed synthetic staging and maintain a local alert inventory."""

import argparse
import datetime as dt
import email.utils
import http.client
import json
import os
from pathlib import Path
import socket
import ssl
import stat
import subprocess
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


def command(args):
    try:
        return subprocess.check_output(args, stderr=subprocess.DEVNULL, text=True, timeout=8).strip()
    except (OSError, subprocess.SubprocessError):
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
                return json.loads(reply.read(131072))
        finally:
            connection.close()
    except (OSError, ValueError, http.client.HTTPException):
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
        return 1 - fields['MemAvailable'] / fields['MemTotal']
    except (OSError, KeyError, ValueError, ZeroDivisionError):
        return None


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
    expiry = (email.utils.parsedate_to_datetime(tls.split('=', 1)[1]).timestamp() - time.time()) if tls else None
    disk = os.statvfs(args.disk_path)
    archive = command(COMPOSE + ['exec', '-T', 'db', 'psql', '-XqAt', '-v', 'ON_ERROR_STOP=1',
                                '-U', 'saures_stage_admin', '-d', 'saures_demo', '-c', WAL_QUERY])
    backup = command(COMPOSE + ['exec', '-T', 'db', 'sh', '-c',
        'for p in /archive/base/*/backup_manifest; do [ -f "$p" ] || continue; '
        'case "$p" in /archive/base/incoming.*) continue;; esac; stat -c %Y "$p"; done'])
    backups = [int(line) for line in (backup or '').splitlines() if line.isdecimal()]
    ready = probe(args.port, certificate, '/api/v1/ready') == {'ok': True}
    live = probe(args.port, certificate, '/api/v1/health/live') == {'ok': True}
    diagnostics = probe(args.port, certificate, '/api/v1/admin/core', token) if token else None
    queue = diagnostics.get('queue', {}) if isinstance(diagnostics, dict) else {}
    counts = queue.get('counts')
    states = {item['state']: item['events'] for item in counts} if counts is not None else None
    telemetry = diagnostics.get('monitoring') if isinstance(diagnostics, dict) else None
    return {
        'live': live, 'ready': ready, 'postgres': bool(archive),
        'wal': json.loads(archive) if archive else None,
        'queue': queue.get('state'),
        'pendingQueue': sum(states.get(key, 0) for key in ('pending', 'retry')) if states is not None else None,
        'deadLetters': states.get('dead', 0) if states is not None else None,
        'backupAgeSeconds': max(0, time.time() - max(backups)) if backups else None,
        'tlsRemainingSeconds': expiry, 'cpuLoadPerCore': os.getloadavg()[0] / (os.cpu_count() or 1),
        'memoryUsedFraction': memory_fraction(),
        'diskUsedFraction': 1 - disk.f_bavail / disk.f_blocks,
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
        'DISK_PRESSURE': metrics['diskUsedFraction'] >= .85,
        'MEMORY_PRESSURE': (metrics['memoryUsedFraction'] or 0) >= .9,
        'CPU_PRESSURE': metrics['cpuLoadPerCore'] >= 1,
    }
    active.update(key for key, status in checks.items() if status)
    return active


def reconcile(metrics, previous, now, *, worker_required):
    active = alerts(metrics, worker_required=worker_required)
    before = set(previous)
    observations = {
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
    previous = json.loads(private_file(args.state)) if args.state.exists() else {}
    metrics = sample(args)
    now = dt.datetime.now(dt.timezone.utc).isoformat()
    report = reconcile(metrics, previous, now, worker_required=args.worker_required)
    write_state(args.state, report['active'])
    print(json.dumps({'timestamp': now, 'metrics': metrics, **report}, ensure_ascii=False))
    return 2 if report['active'] else 0


if __name__ == '__main__':
    raise SystemExit(main())
