"""Verify local util-linux inputs. --run repeats only colcrt in a disposable, offline container."""
import argparse
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import re
import subprocess
import tarfile


IMAGE = "sha256:adec5519565d0e0fbc51fc07ef647ec72c297bd8df77b071092c02e6df1e17cd"
SOURCE = "fbd62a100ab7bb8746ba0661255c3c48185b1e9021507c624da01fbc696330ec"
BINARY = "994dc677e86290af2c5c0bc4812b4fb5b48caabca4c7774f6f881d4712714d83"
SCRIPTS = ("tests/run.sh", "tests/functions.sh", "tests/commands.sh")
CASES = ("no-options", "no-underlining", "half-lines", "short-options", "crash1", "crash2", "hang1")
COLCRT = {"colcrt/functional": CASES[:4], "colcrt/regressions": CASES[4:]}
TCG = {**COLCRT, "script/options": (
    "append", "force", "quiet", "return", "dashdash-separator", "dashdash-optarg-long",
    "dashdash-optarg-short", "dashdash-optarg-chain", "dashdash-optarg-odd",
    "dashdash-optarg-chain-even", "dashdash-optarg-bundle", "size")}
GUEST_FILES = ("tests/run.sh", "tests/ts/colcrt/regressions", "tests/ts/colcrt/hang1",
               "tests/ts/script/options", "tests/expected/script/options-size")
KERNEL = "6.1.0-59-cloud-amd64 x86_64"
IDENTITY = "uid=65534(nobody) gid=65534(nogroup) groups=65534(nogroup)"


def checked(path, digest):
    data = path.read_bytes()
    if sha256(data).hexdigest() != digest:
        raise ValueError("Input hash mismatch")
    return data


def inputs(source, binary):
    data = checked(source, SOURCE)
    files = {"colcrt": checked(binary, BINARY)}
    # The original init prints the first three checksums before dropping privileges.
    guest = {".libs/lsfd": "9724db7f924f452c5f3558dfbf75c245c92383046a364aff398942e7bda50d86",
             "test_mkfds": "b1c9670fa680e65796df964a4e1f146288384bfafe190caee167cfbb62831b5d",
             ".libs/libsmartcols.so.1": "645ee103851fe44a8190c3cc1770a144c3731bc531d42262ef4c345c04225411",
             "colcrt": BINARY, "test_script": "6d21a4852d935b6837741d29c050e41bf7b4c9ecd2e18c78115769905b8d0a15"}
    with tarfile.open(fileobj=BytesIO(data), mode="r|xz") as src:
        for member in src:
            name = member.name.removeprefix("util-linux-2.42.4/")
            if member.isfile() and (name in SCRIPTS or name in GUEST_FILES or re.fullmatch(
                    r"tests/(ts|expected)/colcrt/[a-z0-9-]+(?:\.err)?", name)):
                content = src.extractfile(member).read()
                if name in GUEST_FILES:
                    guest[name] = sha256(content).hexdigest()
                if "/script/" not in name:
                    files[name] = content
    if not set(GUEST_FILES) <= guest.keys():
        raise ValueError("Missing TCG fixtures")
    if len(files) != 21 or b"timeout 2 env LC_ALL=C.UTF-8 $TS_CMD_COLCRT" not in files["tests/ts/colcrt/regressions"]:
        raise ValueError("Unexpected test suite")
    payload = BytesIO()
    with tarfile.open(fileobj=payload, mode="w") as dst:
        for name, content in sorted(files.items()):
            entry = tarfile.TarInfo(name)
            entry.size = len(content)
            entry.mode = 0o700 if name in ("colcrt", "tests/run.sh", "tests/ts/colcrt/functional",
                                          "tests/ts/colcrt/regressions") else 0o600
            dst.addfile(entry, BytesIO(content))
    return payload.getvalue(), guest


def passed(output, jobs, groups=COLCRT):
    scripts = re.findall(r"(?m)^ *script: /tmp/testonly/tests/ts/(\S+)$", output)
    totals = re.findall(r"(?m)^ *All (\d+) tests PASSED$", output)
    if (re.search(r"FAILED|SKIPPED|IGNORE|not found|Permission denied", output, re.I)
            or totals != [str(len(groups))] or sorted(scripts) != sorted(groups)
            or re.findall(r"in parallel \((\d+) jobs\)", output) != (["2"] if jobs == 2 else [])):
        return False
    # run.sh prints a heading followed by unnumbered subtests in serial mode.
    lines = [" ".join(line.split()) for line in output.splitlines()
             if line.lstrip().startswith(("colcrt:", "script: options", ":", "... OK"))]
    expected = []
    for path, cases in groups.items():
        title = path.replace("/", ": ")
        if jobs == 1:
            expected.append(title + " ...")
        for index, case in enumerate(cases, 1):
            prefix = ":" if jobs == 1 else f"{title}: [{index:02}]"
            expected.append(f"{prefix} {case} ... OK")
        summary = f"... OK (all {len(cases)} sub-tests PASSED)"
        expected.append(summary if jobs == 1 else title + " " + summary)
    return lines == expected if jobs == 1 else sorted(lines) == sorted(expected)


def guest_header_ok(lines, guest):
    expected = [KERNEL, IDENTITY, *(f"{digest}  {name}" for name, digest in guest.items())]
    return sorted(lines) == sorted(expected)


def test_guest_header(guest):
    rows = [KERNEL, IDENTITY, *(f"{guest[name]}  {name}" for name in sorted(guest))]
    alternate = {KERNEL: "other-kernel x86_64", IDENTITY: "uid=0(root) gid=0(root)"}
    if not guest_header_ok(rows, guest):
        raise ValueError("Rejected complete guest header")
    for index, line in enumerate(rows):
        conflict = alternate.get(line, "0" * 64 + line[64:])
        missing = rows[:index] + rows[index+1:]
        for changed in (missing, rows + [line], rows + [conflict], missing + [conflict]):
            if guest_header_ok(changed, guest):
                raise ValueError("Accepted conflicting or incomplete guest header")


def check_tcg(raw, guest):
    # Keep a failed schedule visible even if the other one succeeds.
    output = raw.replace(b"\r\n", b"\n").decode()
    parts = re.split(r"(?m)^((?:BEGIN|END)-(?:UTIL|REPLAY).*)$", output)
    if (len(parts) != 13 or parts[1] != "BEGIN-UTIL" or parts[3] != "BEGIN-REPLAY jobs=2"
            or parts[7] != "BEGIN-REPLAY jobs=1" or parts[11] not in ("END-UTIL rc=0", "END-UTIL rc=1")):
        raise ValueError("Missing or duplicated guest run")
    header = [line for line in parts[2].split("\n") if line]
    if "Initramfs unpacking failed:" in parts[0] or not guest_header_ok(header, guest):
        raise ValueError("Guest identity or input mismatch")
    runs = []
    for jobs, body, end in ((2, parts[4], parts[5]), (1, parts[8], parts[9])):
        match = re.fullmatch(fr"END-REPLAY jobs={jobs} rc=(\d+)", end)
        if not match:
            raise ValueError("Missing exit status")
        rc = int(match[1])
        runs.append({"jobs": jobs, "exit": rc, "pass": rc == 0 and passed(body, jobs, TCG),
                     "failures": re.findall(r"FAILED \(([\w/-]+)\)", body)})
    if parts[11] != "END-UTIL rc=0" or "colcrt and script/options replay verified" not in parts[12].splitlines():
        if all(item["pass"] for item in runs):
            raise ValueError("Missing successful runner completion")
    return runs


def run(payload, jobs):
    cmd = ["docker", "--context", "desktop-linux", "run", "--rm", "--network", "none", "--pull", "never",
           "--platform", "linux/amd64", "--user", "65534:65534", "--cap-drop", "ALL", "--read-only",
           "--security-opt", "no-new-privileges", "--pids-limit", "96", "--memory", "192m", "--cpus", "2",
           "--tmpfs", "/tmp:rw,nosuid,nodev,exec,size=12m,mode=1777", "--entrypoint", "/bin/bash", "-i", IMAGE,
           "-ceu", """
test "$(id -u)" = 65534
cd /tmp
mkdir testonly
cd testonly
tar xf - --no-same-owner
echo "kernel $(uname -rm)"
exec timeout -k 5 120 ./tests/run.sh --srcdir="$PWD" --builddir="$PWD" \
  --nonroot --show-diff --verbose --parallel="$1" colcrt
""", "colcrt", str(jobs)]
    result = subprocess.run(cmd, input=payload, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    output = result.stdout.decode(errors="replace")
    print(output, flush=True)
    return {"jobs": jobs, "exit": result.returncode, "sha256": sha256(result.stdout).hexdigest(),
            "pass": result.returncode == 0 and passed(output, jobs)}


def check_log(path, report):
    # Preserve the raw transcript, including the first parser's serial false negative.
    raw, metadata = path.read_bytes().rstrip(b"\n").rsplit(b"\n", 1)
    old = json.loads(metadata)
    if any(old[k] != report[k] for k in ("source", "binary", "payload")) or old["image"] != IMAGE:
        raise ValueError("Input mismatch")
    chunks = re.split(rb"(?m)(?=^kernel )", raw)
    if len(chunks) != 3 or chunks[0] or len(old["runs"]) != 2:
        raise ValueError("Expected two separate runs")
    results = []
    for idx, (data, jobs, result) in enumerate(zip(chunks[1:], (2, 1), old["runs"])):
        digest = sha256(data.removesuffix(b"\n") if idx == 0 else data).hexdigest()
        if digest != result["sha256"] or result["jobs"] != jobs or result["exit"] != 0:
            raise ValueError("Run hash, schedule or exit mismatch")
        text = data.decode()
        if not passed(text, jobs):
            raise ValueError("Incomplete test results")
        for changed in (text.replace("hang1", "missing-case"), text.replace("All 2", "All 1"),
                        text.replace("... OK", "... SKIPPED", 1), text + text):
            if passed(changed, jobs):
                raise ValueError("Accepted invalid transcript")
        results.append({**result, "pass": True})
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("binary", type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--run", action="store_true", help="run both schedules, no host mounts or Docker socket")
    mode.add_argument("--check-log", type=Path, help="recheck both schedules and test bad results offline")
    mode.add_argument("--check-tcg", type=Path, help="verify both schedules from the isolated QEMU transcript")
    args = parser.parse_args()
    bundle, guest = inputs(args.source, args.binary)
    if args.check_log or args.check_tcg:
        test_guest_header(guest)
    report = dict(source=SOURCE, binary=BINARY, payload=sha256(bundle).hexdigest(), runs=[])
    if args.run:
        report.update(image=IMAGE, runs=[run(bundle, n) for n in (2, 1)])
    elif args.check_log:
        report.update(image=IMAGE, runs=check_log(args.check_log, report))
    elif args.check_tcg:
        raw = args.check_tcg.read_bytes()
        report = dict(source=SOURCE, guest=guest, log=sha256(raw).hexdigest(), runs=check_tcg(raw, guest))
    print(json.dumps(report))
    raise SystemExit(int(any(not item["pass"] for item in report["runs"])))
