"""ClamAV via a private Unix socket. Only an explicit clean verdict permits use."""
import socket
import struct
from time import monotonic

import frappe


SOCKET = "/run/saures-clamav/clamd.sock"
MAX_BYTES = 5 * 1024 * 1024
TIMEOUT = 10


class Blocked(frappe.ValidationError):
    pass


class Threat(Blocked):
    pass


def scan(data):
    if type(data) is not bytes or not 0 < len(data) <= MAX_BYTES:
        raise Blocked("Недопустимый размер вложения")
    deadline = monotonic() + TIMEOUT
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
            client.settimeout(TIMEOUT)
            client.connect(SOCKET)
            client.sendall(b"zINSTREAM\0" + struct.pack(">I", len(data)) + data + b"\0" * 4)
            reply = bytearray()
            while len(reply) < 1024 and b"\0" not in reply:
                remaining = deadline - monotonic()
                if remaining <= 0:
                    raise TimeoutError
                client.settimeout(remaining)
                chunk = client.recv(1024 - len(reply))
                if not chunk:
                    break
                reply.extend(chunk)
    except OSError:
        raise Blocked("Антивирус недоступен. Вложение заблокировано") from None
    if reply == b"stream: OK\0":
        return
    if reply.startswith(b"stream: ") and reply.endswith(b" FOUND\0"):
        raise Threat("Обнаружена угроза. Вложение заблокировано")
    raise Blocked("Нет подтверждения антивируса. Вложение заблокировано")
