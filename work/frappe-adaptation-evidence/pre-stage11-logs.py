"""Read only the selected synthetic B01 logs. Output counts, never matches."""
from pathlib import Path
import json
import re
import subprocess
import sys

image = sys.argv[1]
assert __debug__ and re.fullmatch('sha256:[0-9a-f]{64}', image)
root = Path(__file__).resolve().parents[2] / 'SAURES-CRM-frappe/infra/.runtime'
record = json.loads((root / ('b01-' + image[7:19]) / 'owner.json').read_bytes())
project = record['project']
assert record['kind'] == 'b01' and record['image_id'] == image
assert re.fullmatch('saures-frappe-[a-f0-9]{12}', project)
patterns = {
    "bot": rb"\b[0-9]{7,15}:[A-Za-z0-9_-]{30,}\b",
    "authorization": rb"(?i)authorization[\s\x22']*[:=]\s*[\x22']?(?:basic|bearer|token)\s+[A-Za-z0-9+/._:-]{12,}",
    "session": rb"(?i)\bsid=[a-z0-9]{30,}",
    "private_key": rb"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----",
}
def scan(data):
    return dict(lines=len(data.splitlines()), **{k:len(re.findall(p,data)) for k,p in patterns.items()})

def docker(*args, **kw):
    return subprocess.check_output(['docker', *args], timeout=60, **kw)

result = {}
for service in ('frontend','worker','scheduler','websocket','backend','db','redis-cache','redis-queue'):
    container = f'{project}-{service}-1'
    info = json.loads(docker('inspect', container))[0]
    assert info['Config']['Labels']['com.docker.compose.project'] == project
    if service == 'backend':
        assert info['Image'] == image
        data = docker('exec','-i','-w','/home/frappe/frappe-bench',container,'env/bin/python','-B','-',
                      input=b"""from pathlib import Path
import sys
for base in ['logs','sites/saures-test.localhost/logs','sites/saures-test.localhost/error-snapshots']:
    root=Path(base)
    for p in root.rglob('*'):
        if p.is_file() and not p.is_symlink() and p.resolve().is_relative_to(root.resolve()) and p.suffix!='.gz':
            sys.stdout.buffer.write(p.read_bytes()+b'\\n')
""")
        result['local_files'] = scan(data)
    result[service] = scan(docker('logs',container,stderr=subprocess.STDOUT))
print(json.dumps(result, indent=2))
if any(count for row in result.values() for key,count in row.items() if key != 'lines'):
    raise SystemExit('Manual review required')
