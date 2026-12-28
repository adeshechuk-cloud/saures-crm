"""One clean interpreter per CRM process. Only disposable children see file contents."""
import atexit
import fcntl
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys
import sysconfig
from threading import Lock
from time import monotonic

SCRIPT = str(Path(__file__).with_name("attachment_validation.py"))
_lock = Lock()
_server = None
_control = None
_ready = False


def _reset():
    global _server, _control, _ready
    if _control is not None:
        _control.close()
    _server = _control = None
    _ready = False


def _after_fork():
    global _lock
    _lock = Lock()
    _reset()  # Never signal a different worker's process group.


os.register_at_fork(after_in_child=_after_fork)


@atexit.register
def _stop():
    try:
        if _server is not None and _server.poll() is None:
            os.killpg(_server.pid, signal.SIGKILL)
            _server.wait(timeout=0.1)
    except (ProcessLookupError, subprocess.TimeoutExpired):
        pass  # Popen reaps outstanding children on subsequent launches.
    finally:
        _reset()


def _start():
    global _server, _control
    if _server is not None and _server.poll() is None:
        return
    _reset()
    parent, child = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
    try:
        with child:
            _server = subprocess.Popen(
                [sys.executable, "-I", "-S", SCRIPT, "--prepare", sysconfig.get_path("purelib")],
                stdin=child, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                env={}, cwd="/", start_new_session=True,
            )
        _control = parent
    except BaseException:
        parent.close()
        raise


def prepare():
    # Begin imports while the user opens the inbox. Never wait for them here.
    if _lock.acquire(blocking=False):
        try:
            _start()
        except OSError:
            pass  # Opening a dialog does not require a working decoder.
        finally:
            _lock.release()


def validate(raw, mime):
    global _ready
    deadline = monotonic() + 10

    def remaining():
        left = deadline - monotonic()
        if left <= 0:
            raise TimeoutError
        return left

    if not _lock.acquire(timeout=remaining()):
        raise TimeoutError
    try:
        _start()
        if not _ready:
            _control.settimeout(remaining())
            # On a cold-start timeout there is no file to discard. Let imports finish.
            if _control.recv(1) != b"R":
                _stop()
                raise OSError
            _ready = True
        flags = os.MFD_ALLOW_SEALING | os.MFD_CLOEXEC
        with os.fdopen(os.memfd_create("attachment", flags), "wb") as data:
            data.write(raw)
            data.flush()
            fcntl.fcntl(data, fcntl.F_ADD_SEALS, fcntl.F_SEAL_WRITE | fcntl.F_SEAL_GROW |
                        fcntl.F_SEAL_SHRINK | fcntl.F_SEAL_SEAL)
            data.seek(0)
            try:
                _control.settimeout(remaining())
                socket.send_fds(_control, [mime.encode("ascii")], [data.fileno()])
                _control.settimeout(remaining())
                result = _control.recv(1)
                remaining()
                if result not in (b"Y", b"N"):
                    raise OSError
            except BaseException:
                _stop()
                raise
        if result == b"N":
            raise subprocess.CalledProcessError(1, [SCRIPT, mime])
    finally:
        _lock.release()
