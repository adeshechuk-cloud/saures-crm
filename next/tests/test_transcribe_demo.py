import sys, tempfile, unittest, wave, shutil, subprocess
from pathlib import Path
from types import SimpleNamespace
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from transcribe_demo import inspect_audio,format_segments,local_pcm
class Speech(unittest.TestCase):
    def test_wav_validation(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'demo.wav'
            with wave.open(str(p),'wb') as w:
                w.setnchannels(1);w.setsampwidth(2);w.setframerate(16000);w.writeframes(b'\0\0'*16000)
            self.assertEqual(inspect_audio(p),1)
            with self.assertRaises(ValueError):inspect_audio(p.with_suffix('.mp3'))
    @unittest.skipUnless(shutil.which('ffmpeg'),'ffmpeg not installed')
    def test_mp3_local_decode(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'synthetic.mp3'
            subprocess.run(['ffmpeg','-nostdin','-v','error','-f','lavfi','-i','sine=frequency=440:duration=1','-ar','16000','-ac','1',str(p)],check=True,timeout=30)
            with local_pcm(p) as (out,duration):
                self.assertTrue(out.is_file());self.assertAlmostEqual(duration,1,delta=.1);self.assertNotEqual(p,out)
            self.assertFalse(out.exists());self.assertTrue(p.exists())
            bad=Path(d)/'bad.mp3';bad.write_bytes(b'not audio')
            with self.assertRaises(ValueError):
                with local_pcm(bad):pass
    def test_segments(self):
        s=SimpleNamespace(start=0,end=1,text=' Тест ')
        r=format_segments([s],1);self.assertEqual(r['transcript'],'Тест');self.assertIsNone(r['segments'][0]['speaker']);self.assertTrue(r['needs_review'])
        with self.assertRaises(ValueError):format_segments([s,s],1)
if __name__=='__main__':unittest.main(verbosity=2)
