"""Synthetic temporary fixture only: never touches user's normal provisioned key."""
import base64,json,os,sys,tempfile,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
import integration_keyring as k

@unittest.skipUnless(os.name=='nt','Windows CurrentUser DPAPI only')
class ProtectedIntegrationKey(unittest.TestCase):
    def test_roundtrip_no_plaintext_overwrite_or_inherited_override(self):
        with tempfile.TemporaryDirectory(prefix='saures-r24-dpapi-test-') as name:
            path=Path(name)/'synthetic.dpapi';env={};self.assertFalse(k.inject_local_key(env,path));self.assertEqual(env,{})
            k.provision(path);first=path.read_bytes();self.assertTrue(k.inject_local_key(env,path));self.assertEqual(k.load(path),env)
            key=base64.b64decode(json.loads(env[k.KEYRING_ENV])[env[k.ACTIVE_ENV]],validate=True)
            self.assertEqual(len(key),32);self.assertNotIn(key,first);self.assertNotIn(base64.b64encode(key),first)
            with self.assertRaises(k.KeyringError):k.provision(path)
            self.assertEqual(path.read_bytes(),first)
            with self.assertRaises(k.KeyringError):k.inject_local_key({k.KEYRING_ENV:'conflict'},path)
            path.write_bytes(b'corrupt synthetic packet')
            with self.assertRaises(k.KeyringError):k.load(path)
            with self.assertRaises(k.KeyringError):k.provision(path)
            self.assertEqual(path.read_bytes(),b'corrupt synthetic packet')
    def test_missing_key_reprovision_has_distinct_id(self):
        with tempfile.TemporaryDirectory(prefix='saures-r24-dpapi-test-') as name:
            a=Path(name)/'a.dpapi';b=Path(name)/'b.dpapi';k.provision(a);k.provision(b);self.assertNotEqual(k.load(a)[k.ACTIVE_ENV],k.load(b)[k.ACTIVE_ENV])

if __name__=='__main__':unittest.main(verbosity=2)
