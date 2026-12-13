"""Synthetic observations exercise monitor alert transitions without contacts."""
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

path = Path(__file__).resolve().parents[2] / 'deploy/staging/monitor.py'
spec = importlib.util.spec_from_file_location('staging_monitor', path)
monitor = importlib.util.module_from_spec(spec)
spec.loader.exec_module(monitor)


class MonitorAlerts(unittest.TestCase):
    def healthy(self):
        return {
            'live': True, 'ready': True, 'postgres': True,
            'wal': {'failure': False, 'pending': 0, 'archiveAge': 5, 'uptime': 1200},
            'queue': 'polling', 'pendingQueue': 0, 'deadLetters': 0,
            'backupAgeSeconds': 12, 'tlsRemainingSeconds': 4 * monitor.DAY,
            'diskUsedFraction': .25, 'memoryUsedFraction': .5, 'cpuLoadPerCore': .4,
        }

    def test_open_keep_and_resolve_each_fault_together(self):
        previous = self.healthy()
        failed = dict(previous, live=False, ready=False, postgres=False, queue='backoff',
                      pendingQueue=100, deadLetters=1, backupAgeSeconds=2 * monitor.DAY,
                      tlsRemainingSeconds=60, diskUsedFraction=.90, memoryUsedFraction=.95,
                      cpuLoadPerCore=1.4, wal={'failure': True, 'pending': 3,
                                             'archiveAge': None, 'uptime': 1230})
        opened = monitor.reconcile(failed, {}, 'first', worker_required=True)
        keys = {'API_DOWN', 'NOT_READY', 'POSTGRES_DOWN', 'WORKER_UNAVAILABLE', 'QUEUE_BACKLOG',
                'DLQ_NONEMPTY', 'BACKUP_MISSING_OR_STALE', 'TLS_EXPIRING_OR_UNAVAILABLE',
                'DISK_PRESSURE', 'MEMORY_PRESSURE', 'CPU_PRESSURE', 'WAL_ARCHIVE_FAILED',
                'WAL_ARCHIVE_DELAY'}
        self.assertEqual(set(opened['active']), keys)
        self.assertEqual({event['status'] for event in opened['events']}, {'OPEN'})
        with tempfile.TemporaryDirectory() as folder:
            state = Path(folder) / 'alerts.json'
            monitor.write_state(state, opened['active'])
            prior = json.loads(monitor.private_file(state))
            held = monitor.reconcile(failed, prior, 'later', worker_required=True)
            self.assertEqual(held['events'], [])
            self.assertEqual(held['active'], opened['active'])
            resolved = monitor.reconcile(previous, prior, 'recovered', worker_required=True)
            self.assertEqual(resolved['active'], {})
            self.assertEqual({event['id'] for event in resolved['events']}, keys)
            self.assertEqual({event['status'] for event in resolved['events']}, {'RESOLVED'})

    def test_idle_wal_and_optional_worker_are_not_failures(self):
        metrics = self.healthy()
        metrics['queue'] = None
        metrics['wal']['archiveAge'] = 8 * monitor.HOUR
        self.assertEqual(monitor.alerts(metrics, worker_required=False), set())
        self.assertEqual(monitor.alerts(metrics, worker_required=True), {'WORKER_UNAVAILABLE'})

    def test_unavailable_observation_preserves_alert_until_measured_recovery(self):
        previous = {name: 'first' for name in ('QUEUE_BACKLOG', 'DLQ_NONEMPTY', 'WAL_ARCHIVE_FAILED')}
        missing = dict(self.healthy(), pendingQueue=None, deadLetters=None, wal=None)
        held = monitor.reconcile(missing, previous, 'unavailable', worker_required=True)
        self.assertEqual(held, {'active': previous, 'events': []})
        resolved = monitor.reconcile(self.healthy(), previous, 'recovered', worker_required=True)
        self.assertEqual(resolved['active'], {})
        self.assertEqual({event['id'] for event in resolved['events']}, set(previous))
        self.assertEqual({event['status'] for event in resolved['events']}, {'RESOLVED'})

    def test_monitor_inputs_reject_public_or_symlink_paths(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            path = root / 'input'
            path.write_text('synthetic')
            path.chmod(0o644)
            with self.assertRaises(ValueError):
                monitor.private_file(path)
            path.chmod(0o600)
            link = root / 'link'
            link.symlink_to(path)
            with self.assertRaises(OSError):
                monitor.private_file(link)


if __name__ == '__main__':
    unittest.main(verbosity=2)
