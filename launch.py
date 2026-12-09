"""Start local alpha and open the default browser. Close terminal to stop."""
import argparse, subprocess, sys, time, urllib.request, webbrowser
from pathlib import Path
ROOT=Path(__file__).resolve().parent
p=argparse.ArgumentParser();p.add_argument('--local',action='store_true');p.add_argument('--port',type=int,default=8765);a=p.parse_args()
url=f'http://127.0.0.1:{a.port}'
cmd=[sys.executable,str(ROOT/'server.py'),'--port',str(a.port)]
if not a.local:cmd.append('--demo')
try:
    urllib.request.urlopen(url+'/api/v1/health',timeout=.4).close()
except OSError:pass
else:sys.exit('Port is already in use. Stop the previous server or specify --port.')
proc=subprocess.Popen(cmd,cwd=ROOT)
try:
    for _ in range(80):
        if proc.poll() is not None:sys.exit(proc.returncode or 1)
        try:
            urllib.request.urlopen(url+'/api/v1/health',timeout=.5).close();break
        except OSError:time.sleep(.15)
    else:sys.exit('Server did not start.')
    webbrowser.open(url);proc.wait()
except KeyboardInterrupt:pass
finally:
    if proc.poll() is None:proc.terminate();proc.wait()
