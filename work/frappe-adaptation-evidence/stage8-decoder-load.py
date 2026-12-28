"""Run only inside the disposable Linux decoder image with network disabled."""
from base64 import b64decode
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import select
import signal
import subprocess
from time import monotonic

import frappe
from saures_crm import attachment_decoder as decoder, messenger_files as files


def prepare():
    start = monotonic()
    decoder.prepare()
    assert select.select([decoder._control], [], [], 185)[0]
    print("Startup seconds", round(monotonic() - start, 3), flush=True)


def check(ext, valid):
    raw = samples[ext] if valid else samples[ext][:10]
    start = monotonic()
    try:
        assert files.validate("test." + ext, raw)[1] == raw
    except frappe.ValidationError as exc:
        cause = exc.__context__
        assert not valid and isinstance(cause, subprocess.CalledProcessError) and cause.returncode == 1, cause
    else:
        assert valid
    elapsed = monotonic() - start
    assert elapsed < 10
    return elapsed


print("CPU quota", Path("/sys/fs/cgroup/cpu.max").read_text().strip(), flush=True)
samples = {ext: b64decode(value, validate=True)
           for ext, value in json.loads(Path("/tmp/personal-samples.json").read_text()).items()}
assert set(samples) == {ext[1:] for ext in files.MIME}
prepare()
pid = decoder._server.pid
for ext in samples:
    print(ext, round(check(ext, True), 3), flush=True)
work = [(ext, valid) for _ in range(5) for ext in ("png", "pdf") for valid in (True, False)]
with ThreadPoolExecutor(max_workers=2) as pool:
    results = list(pool.map(lambda pair: check(*pair), work))
for ext in ("png", "pdf"):
    times = [round(t, 3) for (name, _), t in zip(work, results) if name == ext]
    print(ext, "10 checks on two threads, max seconds", max(times), flush=True)
assert decoder._server.pid == pid
# Freeze only this test's own isolated helper, after readiness. No file may pass on timeout.
decoder._server.send_signal(signal.SIGSTOP)
start = monotonic()
try:
    files.validate("timeout.pdf", samples["pdf"])
except frappe.ValidationError as exc:
    assert isinstance(exc.__context__, TimeoutError) and "недоступна" in str(exc)
    assert decoder._server is None and decoder._control is None
    print("Blocked on timeout after", round(monotonic() - start, 3), flush=True)
else:
    raise AssertionError("frozen decoder accepted data")
prepare()
assert decoder._server.pid != pid
check("png", False)
check("pdf", True)
print("Recovery passed", flush=True)
