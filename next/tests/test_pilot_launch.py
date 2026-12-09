import sys,unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
import pilot_launch as l

class LaunchTests(unittest.TestCase):
    def test_password_encoding(self):
        password='x!@:/#% space and русский'
        self.assertEqual(l.demo_database(l.make_url(password)),password)
        for bad in ['', 'x\nxx','x\0x']:
            with self.assertRaises(l.GateError):l.make_url(bad)
    def test_environment_forces_safe_demo_mode(self):
        with patch.dict('os.environ',{'SAURES_OLLAMA_ENABLED':'1','SAURES_PILOT_DEMO':'0','DATABASE_URL':'postgresql://outside.invalid/prod'}):
            env=l.launch_env('only-local-test-password');self.assertEqual(env['SAURES_OLLAMA_ENABLED'],'0');self.assertEqual(env['SAURES_PILOT_DEMO'],'1');self.assertEqual(l.demo_database(env['DATABASE_URL']),'only-local-test-password')
    def test_prepare_no_shell_or_password_args(self):
        self.assertEqual(l.command('prepare',True)[-2:],['--prepare','--install'])
        self.assertEqual(l.command('prepare')[-1],'--prepare')
        with self.assertRaises(l.GateError):l.command('start',True)
    def test_missing_build_blocks_start(self):
        with patch.object(l.shutil,'which',return_value='/mock/node'),patch.object(Path,'is_file',return_value=False),patch.object(l,'ensure_free_port') as port:
            with self.assertRaises(l.GateError):l.command('start')
            port.assert_not_called()
if __name__=='__main__':unittest.main(verbosity=2)
