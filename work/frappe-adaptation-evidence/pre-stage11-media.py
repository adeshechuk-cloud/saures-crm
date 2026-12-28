"""Independent protocol and decoding checks. No Frappe site or network needed."""
import json
import select
import socket
import subprocess
from unittest.mock import patch
from time import monotonic

import frappe
from saures_crm import attachment_decoder as decoder, client_import, messenger_files

if not __debug__:
    raise RuntimeError("Assertions required")
fixture = dict(mode="synthetic-demo", clients=[dict(id="DEMO-QA11")])
assert client_import.load(json.dumps(fixture)) == fixture["clients"]
for invalid in [dict(fixture, mode="other"), dict(fixture, clients=[]),
                dict(fixture, clients=fixture["clients"] * 101)]:
    try:
        # No local site means no message queue for frappe.throw.
        with patch.object(frappe, "throw", side_effect=frappe.ValidationError):
            client_import.load(json.dumps(invalid))
    except frappe.ValidationError:
        continue
    raise AssertionError("Invalid batch accepted")
print("PASS import envelope 1 allowed and 3 rejected")

decoder.prepare()
assert select.select([decoder._control], [], [], 185)[0]
assert decoder._control.recv(1, socket.MSG_PEEK) == b"R"
# 128 kbit/s MPEG-1 Layer III, 32 kHz, 576 bytes per frame, silent.
raw = (b"\xff\xfb\x98\x00" + bytes(572)) * 6
times = []
for data in [raw, raw[:-4], raw[:-7], raw[:-300], raw]:
    start = monotonic()
    try:
        assert messenger_files.validate("independent.mp3", data)[1] == raw
        assert data == raw
    except frappe.ValidationError as exc:
        cause = exc.__context__
        assert data != raw and isinstance(cause, subprocess.CalledProcessError) and cause.returncode == 1
    times.append(round(monotonic() - start, 3))
print("MP3, times in seconds", times)
assert max(times) < 10
