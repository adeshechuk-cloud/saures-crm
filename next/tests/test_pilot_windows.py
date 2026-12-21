"""Local Windows launcher contract; no actual database or network access in author tests."""
import json,os,sys,tempfile,unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
import pilot_windows as p

@unittest.skipUnless(os.name=='nt','Windows process identity')
class TestPilotWindows(unittest.TestCase):
    def test_environment_fails_closed(self):
        with patch.dict(os.environ,{'SAURES_SMTP_ENABLED':'1','SAURES_INTEGRATION_KEYRING':'not-a-real-secret','DATABASE_URL':'postgresql://unexpected','HTTP_PROXY':'http://invalid.example.invalid'},clear=False):
            env=p.clean_env('synthetic-only');self.assertEqual(env['SAURES_PILOT_DEMO'],'1');self.assertEqual(env['SAURES_SYNTHETIC_AUTH_REQUIRE_FENCE'],'1');self.assertEqual(env['SAURES_SYNTHETIC_OUTBOX'],'0');self.assertEqual(env['SAURES_PILOT_WEB'],'1');self.assertEqual(env['SAURES_PILOT_PORT'],'8790');self.assertEqual(env['SAURES_OLLAMA_ENABLED'],'0')
            self.assertNotIn('SAURES_SMTP_ENABLED',env);self.assertNotIn('SAURES_INTEGRATION_KEYRING',env);self.assertNotIn('HTTP_PROXY',env);self.assertEqual(env['DATABASE_URL'],'postgresql://saures_demo:synthetic-only@127.0.0.1:55432/saures_demo?schema=saures_pilot')
    def test_actual_process_identity_no_kill(self):
        marker=p.process_identity(os.getpid());self.assertEqual(marker['pid'],os.getpid());self.assertGreater(marker['start_ticks'],0);self.assertTrue(Path(marker['exe']).is_absolute());self.assertTrue(p.same_process(marker));self.assertFalse(p.same_process({**marker,'start_ticks':marker['start_ticks']+1}))
    def test_stop_request_is_only_nonce_marker(self):
        with tempfile.TemporaryDirectory() as d:
            d=Path(d);marker={**p.process_identity(os.getpid()),'owner_nonce':'1'*64,'project':str(p.NEXT.resolve())};p.atomic_marker(d,'owner.json',marker)
            self.assertEqual(p.request_stop(d),os.getpid());self.assertEqual(json.loads((d/'stop.json').read_text(encoding='utf8')),{'owner_nonce':'1'*64});self.assertTrue(p.same_process(marker))
    def test_foreign_or_reused_pid_denied(self):
        with tempfile.TemporaryDirectory() as d:
            d=Path(d);marker={**p.process_identity(os.getpid()),'owner_nonce':'1'*64,'project':str(p.NEXT.resolve())};marker['start_ticks']+=1;p.atomic_marker(d,'owner.json',marker)
            with self.assertRaises(p.GateError):p.request_stop(d)
            self.assertFalse((d/'stop.json').exists())
    def test_separate_occupied_listener_never_launches_child(self):
        with tempfile.TemporaryDirectory() as d,patch.object(p,'listeners',return_value=[('127.0.0.1:8790',99999)]),patch.object(p.subprocess,'Popen') as launch:
            with self.assertRaisesRegex(p.GateError,'occupied'):p.ManagedPilot('synthetic-only',Path(d),False).__enter__()
            launch.assert_not_called()
    def test_exact_database_identity_and_fence(self):
        with patch.object(p.shutil,'which',return_value='psql.exe'),patch.object(p.subprocess,'run',return_value=SimpleNamespace(returncode=0,stdout=b't\n')) as call:
            p.verify_db('synthetic-only',p.clean_env('synthetic-only'));args=call.call_args.args[0];kwargs=call.call_args.kwargs
            self.assertIn('127.0.0.1',args);self.assertIn('55432',args);self.assertIn('--no-password',args);self.assertIn('auth_restore_ready',args[-1]);self.assertNotIn('synthetic-only',' '.join(args));self.assertNotIn('DATABASE_URL',kwargs['env']);self.assertEqual(kwargs['env']['PGPASSWORD'],'synthetic-only')
            call.return_value=SimpleNamespace(returncode=0,stdout=b'f\n')
            with self.assertRaises(p.GateError):p.verify_db('synthetic-only',p.clean_env('synthetic-only'))
if __name__=='__main__':unittest.main()
