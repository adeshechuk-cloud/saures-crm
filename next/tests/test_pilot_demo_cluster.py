"""R28 launcher author tests; no PG process or real profile opened."""
import json,os,pathlib,sys,tempfile,unittest
from unittest.mock import patch
from types import SimpleNamespace
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]/'tools'))
import pilot_demo_cluster as d
import pilot_windows as w

@unittest.skipUnless(os.name=='nt','Windows local pilot')
class OwnedDemo(unittest.TestCase):
 def test_protected_marker_binding_and_exclusive_write(self):
  with tempfile.TemporaryDirectory() as raw:
   p=pathlib.Path(raw);cfg={'directory':str(p.resolve()),'project':str(d.NEXT.resolve()),'schema':d.fingerprint(),**{k:'a'*64 for k in ('bootstrap_password','demo_password','rate_key','cluster_token')}}
   d.save_secrets(p,cfg);packet=d.secret_path(p).read_bytes();self.assertNotIn(b'a'*64,packet);self.assertEqual(d.load_secrets(p),cfg)
   with self.assertRaises(FileExistsError):d.save_secrets(p,cfg)
   with patch.object(d,'fingerprint',return_value='b'*64):
    with self.assertRaises(w.GateError):d.load_secrets(p)
 def test_occupied_port_rejected_before_bind(self):
  with patch.object(w,'listeners',return_value=[('0.0.0.0:55432',123)]):
   with self.assertRaisesRegex(w.GateError,'occupied'):d.exclusive_port(55432)
 def test_nonempty_or_partial_never_adopted(self):
  with tempfile.TemporaryDirectory() as raw,patch.object(d,'tool',side_effect=lambda n:str(pathlib.Path(raw)/(n+'.exe'))),patch.object(d,'exclusive_port'),patch.object(w,'command'),patch.object(d.OwnedCluster,'start_postgres') as start:
   p=pathlib.Path(raw);(p/'foreign-data').write_text('must stay');cluster=d.OwnedCluster(p,'synthetic-only-password')
   with self.assertRaisesRegex(w.GateError,'nonempty'):cluster.__enter__()
   self.assertEqual((p/'foreign-data').read_text(),'must stay');start.assert_not_called()
 def test_invalid_fresh_password_refused_before_any_marker_or_directory(self):
  with tempfile.TemporaryDirectory() as raw,patch.object(d,'tool',side_effect=lambda n:str(pathlib.Path(raw)/(n+'.exe'))),patch.object(d.OwnedCluster,'start_postgres') as start:
   p=pathlib.Path(raw)/'new'
   for password in ('short','x'*129,'\ud800'+'x'*12):
    with self.assertRaises(w.PasswordEntryError):d.OwnedCluster(p,password).__enter__()
    self.assertFalse(p.exists())
   start.assert_not_called()
 def test_scram_verifier_no_plain_password(self):
  import base64,hashlib,hmac
  pw='a'*64
  with patch.object(d.secrets,'token_bytes',return_value=b'0123456789abcdef'):
   verifier=d.scram_verifier(pw)
  mechanism,challenge,keys=verifier.split('$');rounds,salt=challenge.split(':');stored,server=keys.split(':')
  self.assertEqual(mechanism,'SCRAM-SHA-256');self.assertEqual(rounds,'4096');self.assertNotIn(pw,verifier)
  salted=hashlib.pbkdf2_hmac('sha256',pw.encode(),base64.b64decode(salt),4096)
  self.assertEqual(base64.b64decode(stored),hashlib.sha256(hmac.digest(salted,b'Client Key','sha256')).digest())
  self.assertEqual(base64.b64decode(server),hmac.digest(salted,b'Server Key','sha256'))
 def test_verifier_file_removed_on_failure_without_plain_password(self):
  with tempfile.TemporaryDirectory() as raw,patch.object(d,'tool',side_effect=lambda n:str(pathlib.Path(raw)/(n+'.exe'))):
   p=pathlib.Path(raw);cluster=d.OwnedCluster(p,'synthetic-only-password')
   def fail(stage,args,**kw):
    path=pathlib.Path(next(x.removeprefix('--pwfile=') for x in args if x.startswith('--pwfile=')))
    self.assertEqual(path.parent,p);self.assertTrue(path.read_text().startswith('SCRAM-SHA-256$'))
    self.assertNotIn(cluster.cfg['bootstrap_password'],path.read_text());self.assertNotIn(cluster.cfg['bootstrap_password'],' '.join(args))
    raise w.GateError('test synthetic failure')
   with patch.object(cluster,'cmd',side_effect=fail):
    with self.assertRaises(w.GateError):cluster.initialize()
   self.assertEqual(list(p.glob('bootstrap-verifier-*.tmp')),[]);self.assertTrue(d.secret_path(p).is_file())
 def test_exact_bare_schema_wrapper_and_combiner_no_database(self):
  with tempfile.TemporaryDirectory() as raw,patch.object(d,'tool',side_effect=lambda n:str(pathlib.Path(raw)/(n+'.exe'))):
   p=pathlib.Path(raw);cluster=d.OwnedCluster(p,None);cluster.cfg={'cluster_token':'a'*64}
   def observe(text,*,file,atomic,**kw):
    self.assertTrue(atomic);combined=file.read_text(encoding='utf8')
    self.assertEqual(combined.count('CREATE SCHEMA saures_pilot;'),1)
    self.assertIn("('mode','demo')",combined);self.assertIn('auth_restore_ready',combined)
    self.assertIn("SET LOCAL saures.local_demo_schema_token='"+'a'*64+"'",combined)
    self.assertEqual(combined.count('CREATE TABLE saures_pilot.pilot_client_timeline_comments ('),1)
    self.assertFalse(any(line.strip() in ('BEGIN;','COMMIT;') for line in combined.splitlines()))
   with patch.object(cluster,'sql',side_effect=observe) as sql:cluster.atomic_schema_import();sql.assert_called_once()
   self.assertEqual(list(p.glob('bootstrap-*.sql')),[])
   with patch.object(d,'BARE_SCHEMA_SHA256','0'*64):
    with self.assertRaisesRegex(w.GateError,'schema SQL differs'):cluster.atomic_schema_import()
   with patch.object(d,'UPDATE_019_SHA256','0'*64):
    with self.assertRaisesRegex(w.GateError,'019 differs'):cluster.atomic_schema_import()
    with self.assertRaisesRegex(w.GateError,'019 differs'):d.fingerprint()
   self.assertEqual(list(p.glob('bootstrap-*.sql')),[])
 def test_atomic_wrapper_cleanup_on_sql_failure(self):
  with tempfile.TemporaryDirectory() as raw,patch.object(d,'tool',side_effect=lambda n:str(pathlib.Path(raw)/(n+'.exe'))):
   p=pathlib.Path(raw);cluster=d.OwnedCluster(p,None);cluster.cfg={'cluster_token':'a'*64}
   with patch.object(cluster,'sql',side_effect=w.GateError('fixture failure')):
    with self.assertRaises(w.GateError):cluster.atomic_schema_import()
   self.assertEqual(list(p.glob('bootstrap-*.sql')),[])
 def test_r29_fixture_requires_pinned_file_and_owned_token(self):
  import hashlib
  raw=(d.NEXT/'tools/demo-business-seed.sql').read_bytes()
  self.assertEqual(hashlib.sha256(raw).hexdigest(),d.BUSINESS_SEED_SHA256)
  text=d.business_seed_sql('a'*64)
  self.assertTrue(text.startswith('BEGIN ISOLATION LEVEL SERIALIZABLE;'))
  self.assertTrue(text.endswith('COMMIT;\n'))
  self.assertIn("saures.local_demo_seed_token='"+'a'*64+"'",text)
  with self.assertRaises(w.GateError):d.business_seed_sql("x'; DROP SCHEMA saures_pilot; --")
  with patch.object(d,'BUSINESS_SEED_SHA256','0'*64):
   with self.assertRaisesRegex(w.GateError,'fixture differs'):d.business_seed_sql('a'*64)
 def test_existing_ready_owned_demo_does_not_invoke_bootstrap(self):
  with tempfile.TemporaryDirectory() as raw,patch.object(d,'tool',side_effect=lambda n:str(pathlib.Path(raw)/(n+'.exe'))),patch.object(d,'exclusive_port'),patch.object(w,'command'),patch.object(d,'ready_identity',return_value={'ready':True}):
   p=pathlib.Path(raw);d.secret_path(p).touch();d.ready_path(p).write_text(json.dumps({'ready':True}));c=d.OwnedCluster(p,None)
   with patch.object(d,'load_secrets',return_value={}),patch.object(c,'start_postgres'),patch.object(c,'verify_sql') as verify,patch.object(c,'bootstrap') as bootstrap:
    with c: pass
    verify.assert_called_once();bootstrap.assert_not_called()
 def test_pre019_marker_refused_before_postgres(self):
  import hashlib
  prior=hashlib.sha256()
  for n in d.SCRIPT_NAMES[:-1]:prior.update(n.encode()+b'\0'+(d.NEXT/'migration'/n).read_bytes()+b'\0')
  with tempfile.TemporaryDirectory() as raw,patch.object(d,'tool',side_effect=lambda n:str(pathlib.Path(raw)/(n+'.exe'))),patch.object(d,'exclusive_port'),patch.object(w,'command'):
   p=pathlib.Path(raw);(p/'data').mkdir()
   for n in ('postgresql.conf','postgresql.auto.conf','pg_hba.conf','pg_ident.conf'):(p/'data'/n).write_text('synthetic')
   old=d.ready_identity(p);old['schema']=prior.hexdigest();d.ready_path(p).write_text(json.dumps(old));d.secret_path(p).touch()
   c=d.OwnedCluster(p,None)
   with patch.object(c,'start_postgres') as start,patch.object(c,'bootstrap') as bootstrap:
    with self.assertRaisesRegex(w.GateError,'incomplete or incompatible'):c.__enter__()
    start.assert_not_called();bootstrap.assert_not_called()
 def test_config_pins_detect_changed_file(self):
  with tempfile.TemporaryDirectory() as raw:
   p=pathlib.Path(raw);(p/'data').mkdir()
   for n in ('postgresql.conf','postgresql.auto.conf','pg_hba.conf','pg_ident.conf'):(p/'data'/n).write_text('synthetic')
   prior=d.ready_identity(p);(p/'data/pg_hba.conf').write_text('changed')
   self.assertNotEqual(prior,d.ready_identity(p))
 def test_graceful_stop_never_uses_foreign_pid(self):
  with tempfile.TemporaryDirectory() as raw,patch.object(d,'tool',side_effect=lambda n:str(pathlib.Path(raw)/(n+'.exe'))):
   cluster=d.OwnedCluster(pathlib.Path(raw),None);cluster.proc=SimpleNamespace(poll=lambda:None,terminate=lambda:None,wait=lambda timeout:0)
   with patch.object(cluster,'verify_process',side_effect=w.GateError('identity')),patch.object(cluster,'cmd') as command:
    with self.assertRaisesRegex(w.GateError,'graceful stop failed'):cluster.close()
    command.assert_not_called()
if __name__=='__main__':unittest.main()
