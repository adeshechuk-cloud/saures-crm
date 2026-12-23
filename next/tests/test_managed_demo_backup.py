"""Pure local checks; managed PostgreSQL rehearsal has separate live evidence."""
import pathlib,sys,tempfile,unittest
from unittest.mock import patch
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]/'tools'))
import managed_demo_backup as b
import pilot_backup as enc

class ManagedBackupTests(unittest.TestCase):
    def test_revision_includes_auth_scripts_and_legacy_refuses(self):
        self.assertNotEqual(b.revision(),enc.schema_id())
        payload=b'PGDMP synthetic';phrase='fixture-passphrase-only'
        archive=enc.seal(payload,phrase,revision=b.revision())
        self.assertEqual(payload,enc.unseal(archive,phrase,revision=b.revision()))
        with self.assertRaises(enc.BackupError):enc.unseal(archive,phrase)
        with self.assertRaises(enc.BackupError):enc.unseal(archive,'wrong-fixture-passphrase',revision=b.revision())
        with self.assertRaises(enc.BackupError):enc.unseal(archive[:-1]+bytes([archive[-1]^1]),phrase,revision=b.revision())
    def test_full_schema_and_transient_inventory(self):
        tables=set(b.expected_tables().split(','));self.assertTrue(set(b.TRANSIENT).issubset(tables))
        self.assertTrue({'pilot_auth_fence','pilot_first_admin','pilot_auth_factors','pilot_auth_recovery'}.issubset(tables))
        self.assertIn('pilot_client_timeline_comments',tables)
        sql=enc.validation_sql(inventory=b.expected_tables(),session_tables=b.TRANSIENT)
        for item in b.TRANSIENT:self.assertIn('saures_pilot.'+item,sql)
    def test_absent_owner_state_refuses_before_subprocess(self):
        with tempfile.TemporaryDirectory() as raw:
            path=pathlib.Path(raw)/'missing'
            with self.assertRaises(enc.BackupError):b.preflight_owner(path)
            self.assertFalse(path.exists())
    def test_rehearsal_refuses_ordinary_target(self):
        with self.assertRaises(enc.BackupError):b.restore_rehearsal(object(),None,None)
        with tempfile.TemporaryDirectory() as raw:
            with self.assertRaises(enc.BackupError):b.RehearsalCluster(pathlib.Path(raw)/'owned-db')
    def test_parent_traversal_refused_before_containment(self):
        with tempfile.TemporaryDirectory() as raw:
            base=pathlib.Path(raw).resolve(); existing=base/'existing';existing.mkdir()
            owned=base/'owned-db';owned.mkdir()
            # Existing intermediate directory: the lexical path looks outside,
            # but resolves into the protected owned directory.
            output=existing/'..'/'owned-db'/'new.enc'
            self.assertEqual(output.resolve(),owned/'new.enc')
            with self.assertRaises(enc.BackupError):b.checked_file(output)
            self.assertFalse((owned/'new.enc').exists())
            self.assertEqual(b.checked_file(base/'new.enc'),base/'new.enc')
    def test_legacy_and_managed_archive_are_distinct(self):
        blob=enc.seal(b'PGDMP old','fixture-passphrase-only')
        with self.assertRaises(enc.BackupError):enc.unseal(blob,'fixture-passphrase-only',revision=b.revision())
    def test_pre019_managed_archive_rejected(self):
        import hashlib,pilot_demo_cluster as m
        old=hashlib.sha256()
        for n in m.SCRIPT_NAMES[:-1]:old.update(n.encode()+b'\0'+(m.NEXT/'migration'/n).read_bytes()+b'\0')
        self.assertNotEqual(old.digest(),b.revision())
        blob=enc.seal(b'PGDMP pre019 synthetic','fixture-passphrase-only',revision=old.digest())
        with self.assertRaises(enc.BackupError):enc.unseal(blob,'fixture-passphrase-only',revision=b.revision())
if __name__=='__main__':unittest.main()
