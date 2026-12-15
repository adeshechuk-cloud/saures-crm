"""Synthetic observations exercise monitor alert transitions without contacts."""
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import mock_open, patch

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
        self.assertEqual(held, {
            'active': {**previous, 'OBSERVATION_UNAVAILABLE': 'unavailable'},
            'events': [{'id': 'OBSERVATION_UNAVAILABLE', 'status': 'OPEN'}],
        })
        resolved = monitor.reconcile(self.healthy(), previous, 'recovered', worker_required=True)
        self.assertEqual(resolved['active'], {})
        self.assertEqual({event['id'] for event in resolved['events']}, set(previous))
        self.assertEqual({event['status'] for event in resolved['events']}, {'RESOLVED'})

    def test_wal_rejects_bad_json_and_invalid_gauges(self):
        valid = self.healthy()['wal']
        for payload in ('', 'truncated{', '[]', '{}',
                        json.dumps({**valid, 'pending': True}),
                        json.dumps({**valid, 'failure': 'false'}),
                        json.dumps({**valid, 'uptime': -1}),
                        json.dumps({**valid, 'archiveAge': float('nan')})):
            with self.subTest(payload=payload):
                self.assertIsNone(monitor.wal_observation(payload))
        self.assertEqual(monitor.wal_observation(json.dumps(valid)), valid)

    def test_queue_rejects_duplicate_states_and_preserves_known_empty(self):
        row = {'state': 'dead', 'events': 1}
        for counts in (None, {}, [None], [row, row], [{'state': 'pending', 'events': True}],
                       [{'state': 'retry', 'events': -1}], [{'state': 'other', 'events': 0}]):
            self.assertEqual(monitor.queue_observation({'queue': {'state': 'polling', 'counts': counts}}),
                             ('polling', None))
        self.assertEqual(monitor.queue_observation({'queue': {'state': 'polling', 'counts': []}}),
                         ('polling', {}))
        self.assertEqual(monitor.queue_observation({'queue': None}), (None, None))

    def test_resource_sampling_failures_are_unavailable(self):
        with patch.object(monitor.os, 'statvfs', side_effect=OSError):
            self.assertIsNone(monitor.disk_fraction(Path('/unused')))
        with patch.object(monitor.os, 'statvfs', return_value=SimpleNamespace(f_blocks=0, f_bavail=0)):
            self.assertIsNone(monitor.disk_fraction(Path('/unused')))
        with patch.object(monitor.os, 'getloadavg', side_effect=OSError):
            self.assertIsNone(monitor.cpu_load_per_core())
        self.assertIsNone(monitor.tls_remaining('notAfter=invalid'))
        with patch.object(monitor.time, 'time', return_value=0):
            self.assertEqual(monitor.tls_remaining('notAfter=Jan  1 00:01:00 1970 GMT'), 60)

    def test_readiness_requires_a_literal_json_boolean(self):
        self.assertTrue(monitor.health_ok({'ok': True}))
        for invalid in ({'ok': 1}, {'ok': 1.0}, {'ok': 'true'}, {'ok': True, 'extra': 1}, None):
            self.assertFalse(monitor.health_ok(invalid))

    def test_corrupt_command_and_memory_sources_are_unavailable(self):
        invalid_text = UnicodeDecodeError('utf-8', b'\xff', 0, 1, 'invalid byte')
        with patch.object(monitor.subprocess, 'check_output', side_effect=invalid_text):
            self.assertIsNone(monitor.command(['synthetic']))
        with patch('builtins.open', mock_open(read_data='MemTotal:\nMemAvailable: 100 kB\n')):
            self.assertIsNone(monitor.memory_fraction())

    def test_faulty_observations_do_not_break_sample_or_claim_recovery(self):
        args = SimpleNamespace(certificate=Path('unused.pem'), token_file=Path('token'),
                               port=18443, disk_path=Path('/unused'))
        with (patch.object(monitor, 'private_file', return_value='aa'),
              patch.object(monitor, 'command', side_effect=['bad certificate date', '{bad wal', '']),
              patch.object(monitor, 'probe', side_effect=[{'ok': True}, {'ok': True}, {'queue': None}]),
              patch.object(monitor, 'disk_fraction', return_value=None),
              patch.object(monitor, 'cpu_load_per_core', return_value=None),
              patch.object(monitor, 'memory_fraction', return_value=None)):
            metrics = monitor.sample(args)
        for key in ('postgres', 'wal', 'queue', 'pendingQueue', 'deadLetters', 'diskUsedFraction',
                    'cpuLoadPerCore', 'memoryUsedFraction', 'tlsRemainingSeconds'):
            self.assertIsNone(metrics[key])
        self.assertTrue(metrics['live'])
        previous = {key: 'first' for key in ('CPU_PRESSURE', 'MEMORY_PRESSURE', 'DISK_PRESSURE', 'POSTGRES_DOWN')}
        held = monitor.reconcile(metrics, previous, 'later', worker_required=True)
        self.assertTrue(set(previous) <= held['active'].keys())
        self.assertIn('OBSERVATION_UNAVAILABLE', held['active'])
        self.assertNotIn('RESOLVED', {event['status'] for event in held['events']})
        resolved = monitor.reconcile(self.healthy(), held['active'], 'recovered', worker_required=True)
        self.assertEqual(resolved['active'], {})
        self.assertEqual({event['status'] for event in resolved['events']}, {'RESOLVED'})
        self.assertIn('OBSERVATION_UNAVAILABLE', {event['id'] for event in resolved['events']})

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
