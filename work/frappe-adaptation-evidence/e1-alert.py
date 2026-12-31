"""Local B01 monitor for a user's GUI LaunchAgent. No state or delivery without --notify."""
import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import shutil
import subprocess
import tempfile
import time

ROOT = Path.home() / "Library/Application Support/SAURES CRM/B01"
RESULTS = ROOT / "results/stage-5.1"
DISK_WARNING = 8 * 1024**3
MESSAGES = {
    "DISK": ("Свободно меньше 8 ГиБ либо диск для копий недоступен.", "Место для копий снова доступно."),
    "SITE": ("Стенд недоступен или проверка не прошла.", "Стенд снова доступен."),
    "BACKUP": ("Свежая пара снимка и журнала не подтверждена.", "Снимок и журнал снова свежие."),
    "TLS": ("Проверьте сертификат или срок до истечения менее 14 дней.", "Срок сертификата в норме."),
}


def private_file(path):
    if path.resolve() != path:
        raise ValueError("Unexpected path")
    st = path.stat()
    if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid() or st.st_mode & 0o077 or st.st_size > 65536:
        raise ValueError("Unexpected file")
    return path.read_bytes()


def fresh(path, project, image, now):
    try:
        record = json.loads(private_file(path))
        snapshot, last, expires = (record[k] for k in ("snapshot", "last_success", "expires"))
        return (record["project"] == project and record["image"] == image and record["ok"] is True
                and record["trial"] is False and record["error"] is None
                and all(type(v) is int for v in (snapshot, last, expires))
                and 0 < snapshot <= last <= now < expires <= snapshot + 900)
    except (OSError, TypeError, KeyError, ValueError, RecursionError, RuntimeError):
        return False


def site(args):
    try:
        raw = private_file(args.launcher)
        if (hashlib.sha256(raw).hexdigest() != args.launcher_sha256
                or f"app = '{args.image}'".encode() not in raw.splitlines()
                or f"project = '{args.project}'".encode() not in raw.splitlines()
                or b"host, port = '127.0.0.1', 18811" not in raw.splitlines()):
            return False
        for attempt in range(5):
            # Feed the exact verified bytes to sh, never execute a subsequently replaced shortcut.
            result = subprocess.run(["/bin/sh", "-s", "--", "--check"], input=raw, timeout=60,
                                    stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                                    env={"HOME": str(Path.home()), "PATH": "/usr/bin:/bin:/usr/sbin:/sbin"})
            if result.returncode == 0:
                return True
            if b"another local operation is active" not in result.stderr or attempt == 4:
                return False
            time.sleep(8)
    except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired):
        return False


def certificate(image):
    cert = ROOT / "stand-18811/SAURES-CRM-frappe/infra/.runtime" / ("b01-" + image[7:19]) / "server.crt"
    try:
        result = subprocess.run(["/usr/bin/openssl", "x509", "-noout", "-checkend", str(14 * 86400)],
                                input=private_file(cert), timeout=5, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL)
        return result.returncode == 0
    except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired):
        return False


def notify(message):
    script = 'on run argv\n display notification (item 1 of argv) with title "SAURES CRM · 18811"\nend run'
    try:
        return subprocess.run(["/usr/bin/osascript", "-e", script, message], stdin=subprocess.DEVNULL,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def transition(previous, failures):
    return " ".join(pair[int(key in previous)] for key, pair in MESSAGES.items()
                    if (key in previous) != (key in failures))


def check(args):
    failed = []
    if not site(args):
        failed.append("SITE")
    if not certificate(args.image):
        failed.append("TLS")
    now = int(time.time())
    if not fresh(RESULTS / "scheduled/status.json", args.project, args.image, now):
        failed.append("BACKUP")
    try:
        available = shutil.disk_usage(RESULTS).free
    except OSError:
        available = 0
    if available < DISK_WARNING:
        failed.append("DISK")
    return dict(project=args.project, image=args.image, checked=now, failures=failed,
                notification="disabled", operator_acknowledged=False)


def update(args):
    directory = RESULTS / "alerts"
    directory.mkdir(mode=0o700, exist_ok=True)
    if directory.resolve() != directory or directory.stat().st_uid != os.getuid() or directory.stat().st_mode & 0o077:
        raise ValueError("Unexpected alert directory")
    path = directory / "status.json"
    with os.fdopen(os.open(directory / "lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600), "r+b") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        report = check(args)
        previous = []
        try:
            state = json.loads(private_file(path))
            if (state["project"] == args.project and state["image"] == args.image
                    and isinstance(state["announced"], list) and set(state["announced"]) <= MESSAGES.keys()):
                previous = state["announced"]
        except (FileNotFoundError, TypeError, KeyError, ValueError, RecursionError):
            pass
        message = transition(previous, report["failures"])
        report.update(notification="unchanged", announced=previous)
        if message:
            if notify(message):
                report.update(notification="submitted", announced=report["failures"])
            else:
                report["notification"] = "retry"
        with tempfile.NamedTemporaryFile("w", dir=directory, delete=False) as temp:
            json.dump(report, temp)
            temp.flush()
            os.fsync(temp.fileno())
        os.replace(temp.name, path)
        return report


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--launcher", type=Path, required=True)
    parser.add_argument("--launcher-sha256", required=True)
    parser.add_argument("--project", required=True)
    parser.add_argument("--image", required=True)
    parser.add_argument("--notify", action="store_true")
    args = parser.parse_args()
    if (not re.fullmatch("saures-frappe-[a-f0-9]{12}", args.project)
            or not re.fullmatch("sha256:[a-f0-9]{64}", args.image)
            or not re.fullmatch("[a-f0-9]{64}", args.launcher_sha256)):
        parser.error("Expected pinned B01 identity")
    try:
        report = update(args) if args.notify else check(args)
    except BlockingIOError:
        print('{"monitor":"busy"}')
        return 3
    except (OSError, ValueError, RuntimeError):
        print('{"monitor":"state_error"}')
        return 2
    print(json.dumps(report))
    if report["notification"] == "retry":
        return 2
    return int(bool(report["failures"]))


if __name__ == "__main__":
    raise SystemExit(main())
