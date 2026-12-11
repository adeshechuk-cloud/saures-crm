"""Prove atomic import and duplicate rejection on the gate's disposable database."""
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

ALREADY_INITIALIZED = 'The synthetic schema has already been initialized'


def run_pair(command):
    ready = Barrier(2)

    def invoke():
        ready.wait(timeout=10)
        return subprocess.run(command, capture_output=True, text=True, timeout=60, check=False)

    with ThreadPoolExecutor(max_workers=2) as workers:
        first = workers.submit(invoke)
        second = workers.submit(invoke)
        results = sorted((first.result(), second.result()), key=lambda result: result.returncode)

    success, conflict = results
    if success.returncode != 0 or conflict.returncode != 3 or ALREADY_INITIALIZED not in conflict.stderr:
        for result in results:
            print(f'psql exit status {result.returncode}', file=sys.stderr)
            print(result.stderr, file=sys.stderr)
        raise SystemExit('Expected one successful import and one rejection by the advisory-lock guard')
    print('Two concurrent imports: one commit, one rejection after locking.')


if __name__ == '__main__':
    run_pair(sys.argv[1:])
