"""Offline opt-in demo adapter. No remote model download, no CRM writes."""
import argparse, contextlib, json, math, os, shutil, subprocess, tempfile, wave
from pathlib import Path

def inspect_audio(path):
    p=Path(path)
    if not p.is_file() or p.suffix.lower()!='.wav' or p.stat().st_size>64*1024*1024:
        raise ValueError('Local WAV file, max 64 MiB required')
    with wave.open(str(p),'rb') as w:
        rate, frames, channels, width=w.getframerate(),w.getnframes(),w.getnchannels(),w.getsampwidth()
        if not (8000<=rate<=48000 and channels in (1,2) and width==2 and 0<frames<=rate*1800):
            raise ValueError('PCM 16-bit mono/stereo, 8–48 kHz, max 30 min')
        if len(w.readframes(frames))!=frames*channels*width:
            raise ValueError('Truncated WAV')
    return frames/rate

@contextlib.contextmanager
def local_pcm(path):
    p=Path(path).resolve(strict=True)
    if not p.is_file() or p.stat().st_size>64*1024*1024:
        raise ValueError('Local audio, max 64 MiB required')
    if p.suffix.lower()=='.wav':
        yield p,inspect_audio(p);return
    if p.suffix.lower()!='.mp3':raise ValueError('WAV or MP3 required')
    ffmpeg=shutil.which('ffmpeg')
    if not ffmpeg:raise ValueError('Install ffmpeg for local MP3 decoding')
    with tempfile.TemporaryDirectory(prefix='saures-audio-') as tmp:
        output=Path(tmp)/'pcm.wav'
        # Decode only a local MP3, no network protocols, one audio stream, bounded duration and time.
        cmd=[ffmpeg,'-nostdin','-v','error','-xerror','-protocol_whitelist','file,pipe','-f','mp3','-i',str(p),'-map','0:a:0','-vn','-sn','-dn','-t','1801','-ac','1','-ar','16000','-c:a','pcm_s16le','-f','wav',str(output)]
        try:subprocess.run(cmd,check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=120)
        except (OSError,subprocess.SubprocessError):raise ValueError('MP3 decode failed or timed out') from None
        yield output,inspect_audio(output)

def format_segments(segments,duration):
    result=[]; end_prev=0.; size=0
    for s in segments:
        start,end=float(s.start),float(s.end); text=s.text.strip()
        if not math.isfinite(start) or not math.isfinite(end) or start<end_prev or end<start or end>duration+0.1:
            raise ValueError('Invalid segment timing')
        if not text: continue
        size+=len(text)+1
        if len(result)>=5000 or size>30000: raise ValueError('Transcript exceeds limits; split audio')
        result.append({'start_s':round(start,3),'end_s':round(end,3),'text':text,'speaker':None});end_prev=end
    return {'engine':'faster-whisper-local','speaker_attribution':False,'segments':result,'transcript':'\n'.join(x['text'] for x in result),'needs_review':True}

def main():
    p=argparse.ArgumentParser();p.add_argument('audio',type=Path);p.add_argument('model',type=Path);p.add_argument('output',type=Path);p.add_argument('--synthetic-demo',action='store_true');a=p.parse_args()
    if not a.synthetic_demo: p.error('Synthetic recordings only: --synthetic-demo required')
    if not a.model.is_dir() or any(not (a.model/name).is_file() for name in ('model.bin','config.json','tokenizer.json')): p.error('Local converted model with tokenizer and config required')
    if a.output.exists(): p.error('Output exists')
    os.environ['HF_HUB_OFFLINE']='1'
    os.environ['TRANSFORMERS_OFFLINE']='1'
    from faster_whisper import WhisperModel
    with local_pcm(a.audio) as (audio,duration):
        model=WhisperModel(str(a.model.resolve()),device='cpu',compute_type='int8',local_files_only=True)
        segments,_=model.transcribe(str(audio),language='ru',beam_size=1)
        result=format_segments(segments,duration)
    with a.output.open('x',encoding='utf-8') as f: json.dump(result,f,ensure_ascii=False,indent=2)
if __name__=='__main__':main()
