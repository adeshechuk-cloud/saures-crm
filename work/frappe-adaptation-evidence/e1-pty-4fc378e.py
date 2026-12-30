"""Prepare the exact script/options fixtures offline. Only --run invokes Docker."""
import argparse
import gzip
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import re
import runpy
import stat
import subprocess
import tarfile


HERE = Path(__file__).resolve().parent
COLCRT = runpy.run_path(str(HERE / "e1-colcrt-4fc378e.py"))
GROUP = {"script/options": COLCRT["TCG"]["script/options"]}
ARCHIVE = "181e504368ee2480dcdb09ac5fe56e3d23a91a7b3e2c6c05cc853a63e658fded"
# PTY debug also writes setup messages into the slave after dup2. Keep only
# SCRIPT_DEBUG_IO and compare the two quiet stdout streams against exact bytes.
TRACE = "aa41c324c113c54142dc40457e0deef231cf67c831185aa7fe3bd42e4b72f0ef"
PINNED = {
    "test_script": "6d21a4852d935b6837741d29c050e41bf7b4c9ecd2e18c78115769905b8d0a15",
    "tests/ts/script/options": "634d61cf4493ab35b0f248f6289825c4f9dc57e4bff3d6a74f412ae0af793035",
    "tests/expected/script/options-size": "004d03c1a45581087dffbacd513672702d301ec1c10431649d8fbc8ba4c23ee0",
}


def payload(archive):
    # Read only the first newc member set, never unpack paths on the host.
    wanted = {"test_script", "tests/ts/script/options", *COLCRT["SCRIPTS"]}
    wanted.update("tests/expected/script/options-" + case for case in GROUP["script/options"])
    files = {}
    with gzip.GzipFile(fileobj=BytesIO(COLCRT["checked"](archive, ARCHIVE))) as src:
        while True:
            header = src.read(110)
            if len(header) != 110 or header[:6] != b"070701":
                raise ValueError("Expected newc archive")
            mode, size, length = (int(header[pos:pos + 8], 16) for pos in (14, 54, 94))
            name = src.read(length).rstrip(b"\0").decode().removeprefix("./")
            src.read(-(110 + length) % 4)
            if name == "TRAILER!!!":
                break
            short = name.removeprefix("tmp/testonly/")
            if name.startswith("tmp/testonly/") and short in wanted:
                if short in files or not stat.S_ISREG(mode) or not 0 < size <= 512 * 1024:
                    raise ValueError("Unexpected fixture")
                raw = src.read(size)
                if short in PINNED and sha256(raw).hexdigest() != PINNED[short]:
                    raise ValueError("Changed fixture")
                files[short] = (mode, raw)
            else:
                src.seek(size, 1)
            src.read(-size % 4)
    if files.keys() != wanted or len(files) != 17:
        raise ValueError("Incomplete script/options suite")
    out = BytesIO()
    with tarfile.open(fileobj=out, mode="w") as tar:
        for name, (mode, data) in sorted(files.items()):
            entry = tarfile.TarInfo(name)
            entry.size = len(data)
            entry.mode = 0o700 if mode & 0o111 else 0o600
            tar.addfile(entry, BytesIO(data))
    return out.getvalue()


def command():
    # Reuse the exact PTY probe from the VM launcher, without any guest setup.
    source = (HERE / "e1-colcrt-4fc378e.sh").read_text()
    trace = source[source.index("    export SCRIPT_TEST_SECOND_SINCE_EPOCH="):source.index(') || echo "DIAG differs"')]
    if sha256(trace.encode()).hexdigest() != TRACE:
        raise ValueError("Changed diagnostic")
    return r"""
set -euo pipefail
test "$(id -u)" = 65534
test -c /dev/ptmx && test -d /dev/pts || exit 3
export LC_ALL=C SHELL=/bin/sh TZ=UTC HOME=/tmp/testonly/home
umask 077
mkdir -p "$HOME"
cd /tmp/testonly
tar xf - --no-same-owner
echo "kernel $(uname -rm)"
libs=$(ldd ./test_script)
[[ $libs == *libc.so.6* && $libs != *"not found"* ]]
./test_script --version
ret=0
for n in 2 1; do
    echo "BEGIN-OPTIONS jobs=$n"
    rc=0
    ./tests/run.sh --srcdir="$PWD" --builddir="$PWD" --nonroot --show-diff --verbose \
        --parallel="$n" script/options </dev/null || rc=$?
    echo "END-OPTIONS jobs=$n rc=$rc"
    if [ "$rc" != 0 ]; then ret=1; fi
done
d=$(mktemp -d tests/output/diag.XXXXXXXX)
echo BEGIN-PTY
set +e
""" + trace + r"""
rc=$?
echo "END-PTY cmp=$rc"
exit "$ret"
"""


def run(data, script):
    cmd = ["docker", "--context", "desktop-linux", "run", "--rm", "--network", "none", "--pull", "never",
           "--platform", "linux/amd64", "--user", "65534:65534", "--cap-drop", "ALL", "--read-only",
           "--security-opt", "no-new-privileges", "--pids-limit", "96", "--memory", "192m", "--cpus", "2",
           "--tmpfs", "/tmp:rw,nosuid,nodev,exec,size=12m,mode=1777", "--entrypoint", "/usr/bin/timeout",
           "-i", COLCRT["IMAGE"], "-k", "5", "240", "/bin/bash", "-c", script]
    # The in-container timer cannot protect a blocked Docker create/start.
    try:
        return subprocess.run(cmd, input=data, stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT, timeout=600)
    except subprocess.TimeoutExpired:
        raise SystemExit("Docker did not return a complete PTY run within 600 seconds") from None


def analyze(raw, code):
    text = raw.decode(errors="replace")
    sections = re.split(r"(?m)^((?:BEGIN|END)-(?:OPTIONS|PTY).*)$", text)
    if (len(sections) != 13 or sections[1] != "BEGIN-OPTIONS jobs=2" or sections[5] != "BEGIN-OPTIONS jobs=1"
            or sections[9] != "BEGIN-PTY" or not re.fullmatch(r"END-PTY cmp=\d+", sections[11])):
        raise ValueError("Incomplete or duplicated run")
    runs = []
    for n, body, end in ((2, sections[2], sections[3]), (1, sections[6], sections[7])):
        ok = end == f"END-OPTIONS jobs={n} rc=0" and COLCRT["passed"](body, n, GROUP)
        runs.append(dict(jobs=n, passed=ok, failures=re.findall(r"FAILED \(([\w/-]+)\)", body)))
    diag = sections[10]
    outputs = re.findall(r"(?m)^stdout(\d+) +(\d+) bytes$", diag)
    logged = [int(v) for v in re.findall(r"(?m)^append (\d+) bytes$", diag)]
    sizes = [int(v) for v in re.findall(r"(?m)^ *(\d+) tests/output/diag\.\w+/log$", diag)]
    rc = re.findall(r"(?m)^pty(\d+) rc=(\d+)$", diag)
    matched = sections[11] == "END-PTY cmp=0"
    return dict(exit=code, sha256=sha256(raw).hexdigest(), runs=runs, stdout_bytes=[int(v) for _, v in outputs], written_bytes=logged,
                log_size=sizes, matches_fixture=matched,
                trace_ok=matched and rc == [("1", "1"), ("2", "1")] and outputs == [("1", "14"), ("2", "14")]
                and logged == [14, 14] and sizes == [374])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--run", action="store_true")
    modes.add_argument("--check-log", type=Path)
    args = parser.parse_args()
    data, script = payload(args.archive), command()
    report = dict(image=COLCRT["IMAGE"], archive=ARCHIVE, helper=PINNED["test_script"], trace=TRACE,
                  payload=sha256(data).hexdigest(), size=len(data))
    if args.run:
        result = run(data, script)
        raw, code = result.stdout, result.returncode
        print(raw.decode(errors="replace"), end="", flush=True)
        report.update(analyze(raw, code))
    elif args.check_log:
        body, metadata = args.check_log.read_bytes().rstrip(b"\n").rsplit(b"\n", 1)
        old = json.loads(metadata)
        report.update(analyze(body + b"\n", old["exit"]))
        if report != old:
            raise ValueError("Log checksum or result mismatch")
    print(json.dumps(report))
    if args.run or args.check_log:
        raise SystemExit(int(report["exit"] != 0 or not report["trace_ok"] or not all(r["passed"] for r in report["runs"])))
