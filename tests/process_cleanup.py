"""Terminate only the test-owned subprocess tree, then verify cleanup."""
import gc
import os
import subprocess
import time

def stop_test_process(proc, temp):
    if proc.poll() is None:
        if os.name == 'nt':
            # Windows venv python.exe can be a redirector with a child
            # interpreter. Killing the parent alone can leave the child alive.
            result = subprocess.run(
                ['taskkill', '/PID', str(proc.pid), '/T', '/F'],
                capture_output=True, timeout=15
            )
            if result.returncode and proc.poll() is None:
                raise RuntimeError(f'test process tree shutdown failed: {result.returncode}')
        else:
            proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=10)
    # File handles can be released asynchronously after tree termination.
    # Do not suppress a persistent lock or skip the cleanup assertion.
    deadline = time.monotonic() + 10
    while True:
        try:
            temp.cleanup()
            return
        except PermissionError:
            if os.name != 'nt' or time.monotonic() >= deadline:
                raise
            gc.collect()
            time.sleep(.25)
