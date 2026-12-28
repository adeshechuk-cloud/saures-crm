"""Run only inside the disposable Linux decoder image with network disabled."""
from base64 import b64decode
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
from pathlib import Path
import select
import signal
import socket
import subprocess
import sys
from time import monotonic

import frappe
from saures_crm import attachment_decoder as decoder, messenger_files as files


def prepare():
    start = monotonic()
    decoder.prepare()
    assert select.select([decoder._control], [], [], 185)[0]
    assert decoder._control.recv(1, socket.MSG_PEEK) == b"R", "Decoder did not finish preparation"
    print("Startup seconds", round(monotonic() - start, 3), flush=True)


def check(ext, valid):
    raw = samples[ext]
    if not valid:
        raw = raw[:-1] if ext == "mp3" else raw[:10]
    start = monotonic()
    try:
        assert files.validate("test." + ext, raw)[1] == raw
    except frappe.ValidationError as exc:
        cause = exc.__context__
        assert not valid and isinstance(cause, subprocess.CalledProcessError) and cause.returncode == 1, cause
    else:
        assert valid
    elapsed = monotonic() - start
    assert elapsed < 10, (ext, valid, elapsed)
    return elapsed


print("CPU quota", Path("/sys/fs/cgroup/cpu.max").read_text().strip(), flush=True)
samples = {ext: b64decode(value, validate=True)
           for ext, value in json.loads(Path("/tmp/personal-samples.json").read_text()).items()}
assert set(samples) == {ext[1:] for ext in files.MIME}
prepare()
pid = decoder._server.pid
if "--db-start" in sys.argv:
    # The host starts only the verified synthetic DB. There is no Docker socket here.
    print("WAIT_DB", flush=True)
    if not select.select([sys.stdin], [], [], 120)[0] or input() != "START":
        raise RuntimeError("No database start signal")
    begin = datetime.now(timezone.utc).isoformat()
    print("MP3_BEGIN", begin, flush=True)
    elapsed = check("mp3", True)
    print("MP3_START", begin, datetime.now(timezone.utc).isoformat(), round(elapsed, 4), flush=True)
    check("mp3", False)
for ext in samples:
    print(ext, round(check(ext, True), 3), flush=True)
formats = ("mp3", "png", "pdf")
work = [(ext, valid) for _ in range(5) for ext in formats for valid in (True, False)]
with ThreadPoolExecutor(max_workers=2) as pool:
    results = list(pool.map(lambda pair: check(*pair), work))
for ext in formats:
    times = [round(t, 3) for (name, _), t in zip(work, results) if name == ext]
    print(ext, "10 checks on two threads, max seconds", max(times), flush=True)
assert decoder._server.pid == pid
# Freeze only this test's own isolated helper, after readiness. No file may pass on timeout.
decoder._server.send_signal(signal.SIGSTOP)
start = monotonic()
try:
    files.validate("timeout.mp3", samples["mp3"])
except frappe.ValidationError as exc:
    assert isinstance(exc.__context__, TimeoutError) and "недоступна" in str(exc)
    assert decoder._server is None and decoder._control is None
    print("Blocked on timeout after", round(monotonic() - start, 3), flush=True)
else:
    raise AssertionError("frozen decoder accepted data")
prepare()
assert decoder._server.pid != pid
check("mp3", False)
check("mp3", True)
check("png", False)
check("pdf", True)
print("Recovery passed", flush=True)
