"""Offline contract tests. Real rollback and identity tests require disposable PG."""
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
import inbox_core8_upgrade as upgrade
from core_migrate import GateError, render as ordinary_render


class InboxCore8Upgrade(unittest.TestCase):
    def test_exact_paired_scripts_one_transaction(self):
        sql = upgrade.render()
        core = (upgrade.SERIES / upgrade.CORE_008).read_bytes().decode('utf-8')
        inbox = (upgrade.INBOX / upgrade.UPGRADE).read_bytes().decode('utf-8')
        self.assertEqual(sql.count(core), 1)
        self.assertEqual(sql.count(inbox), 1)
        self.assertEqual([x for x in sql.splitlines() if x in ('BEGIN;', 'COMMIT;')], ['BEGIN;', 'COMMIT;'])
        positions = [sql.index(marker) for marker in (
            'pg_advisory_xact_lock(1533124402, 222)',
            'IN ACCESS EXCLUSIVE MODE;', 'Inbox upgrade Core migration history mismatch',
            'CREATE TEMP TABLE inbox_upgrade_identity',
            'ALTER SCHEMA saures_inbox_dev RENAME TO saures_inbox_dev_core8_transition;',
            core, "VALUES (8,'008_projection_invariant.sql'",
            'ALTER SCHEMA saures_inbox_dev_core8_transition RENAME TO saures_inbox_dev;',
            inbox, 'INSERT INTO saures_inbox_dev.core8_upgrade_history',
            'Inbox upgrade changed original object identity or ACL', 'COMMIT;')]
        self.assertEqual(positions, sorted(positions))
        self.assertIn(upgrade.CORE_008_SHA, sql)
        self.assertIn(upgrade.sha((upgrade.INBOX / upgrade.UPGRADE).read_bytes()), sql)

    def test_ordinary_runner_still_refuses_legacy_namespace(self):
        sql = ordinary_render()
        self.assertIn('Installed Inbox requires a separate Core 8 upgrade', sql)
        self.assertNotIn('RENAME TO saures_inbox_dev_core8_transition', sql)

    def test_pg16_canonical_metadata_deparse(self):
        # Observed in a disposable PG 16.16 fixture of the original Inbox 001.
        canonical_hash = "c:CHECK ((canonical_hash ~ '^[0-9a-f]{64}$'::text))"
        for table in ('command_receipt', 'inbox'):
            self.assertIn(canonical_hash, upgrade.CONSTRAINTS[table])
        self.assertIn('admitted_timeline:"left"(pg_walfile_name(pg_current_wal_lsn()), 8)',
                      upgrade.DEFAULTS['connection'])

    def test_modified_historical_bytes_and_changed_handler_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            series, inbox = Path(tmp)/'core', Path(tmp)/'inbox'
            shutil.copytree(upgrade.SERIES, series)
            shutil.copytree(upgrade.INBOX, inbox)
            with patch.object(upgrade, 'SERIES', series), patch.object(upgrade, 'INBOX', inbox):
                for path, replacement in (
                    (series/upgrade.CORE_008, lambda raw: raw+b'\n-- changed\n'),
                    (inbox/upgrade.LEGACY, lambda raw: raw+b'\n-- changed\n'),
                    (inbox/upgrade.UPGRADE, lambda raw: raw.replace(b"RETURN 'applied'", b"RETURN 'different'")),
                ):
                    before = path.read_bytes()
                    path.write_bytes(replacement(before))
                    try:
                        with self.assertRaises(GateError):
                            upgrade.render()
                    finally:
                        path.write_bytes(before)
                self.assertIn(upgrade.CORE_008_SHA, upgrade.render())

    def test_non_demo_url_never_launches_psql(self):
        with patch.object(upgrade.subprocess, 'run') as command:
            with self.assertRaises(GateError):
                upgrade.apply('postgresql://saures_demo:synthetic@192.0.2.1:55432/saures_demo')
            command.assert_not_called()


if __name__ == '__main__':
    unittest.main(verbosity=2)
