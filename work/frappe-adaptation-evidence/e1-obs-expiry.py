"""Read-only B01 expiry measurement and local delivery QA. Run from SAURES-CRM-frappe."""
from contextlib import redirect_stdout
from hashlib import sha256
from io import StringIO
import argparse
import json
from pathlib import Path
import runpy
import socket
import sys
from tempfile import TemporaryDirectory
import time
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
IMAGE = "sha256:fb6277d5f1256428d90da95003a5417d40424fefc9177a05e4b50ab4accc56d0"
PROJECT = "saures-frappe-c86254e74dc9"
REVISION = "bb8bfdead20c1606b5a89d7da7b83ab4e96a36c7"
if not __debug__ or Path.cwd() != HERE.parents[1] / "SAURES-CRM-frappe":
    raise SystemExit("Require assertions and Frappe root")
probe = runpy.run_path(str(HERE / "pre-stage11-obs.py"))
local, b01, archive = (probe[name] for name in ("local", "b01", "b01_archive"))


def measure(read_timeout):
    archive_digest = sha256(Path(archive.__file__).read_bytes()).hexdigest()
    folder = local.STATE / ("b01-" + IMAGE[7:19])
    owner = local.read_json(folder / "owner.json")
    assert owner["image_id"] == IMAGE and owner["project"] == PROJECT
    assert owner["kind"] == "b01" and owner["stage"] == "ready" and owner["restricted"] and b01.PORT == 18811
    prior = json.loads((HERE / "e1-bb8bfde/age.json").read_bytes())
    assert prior["image"] == IMAGE and prior["project"] == PROJECT
    now = int(time.time())
    assert prior["now"] < min(prior["backup_due"], prior["binlog_due"]) <= max(prior["backup_due"], prior["binlog_due"]) < now
    generation, = folder.glob("restore-*")
    assert not generation.is_symlink()
    parts = [generation / (name + ".sfrappe") for name in archive.PARTS]
    assert all(p.is_file() and not p.is_symlink() for p in parts)
    mtimes = [p.stat().st_mtime_ns for p in parts]
    newest = max(mtimes) // 10**9
    assert newest + 900 < now
    engine = b01.Docker(folder)
    call = engine.call
    outbox = (HERE / "e1-outbox.py").read_bytes()
    timings = []

    def timed_call(*args, **options):
        if args[0] != "exec" or options.get("payload") != outbox:
            return call(*args, **options)
        assert options["timeout"] == 45 and args[-1] == "-"
        options["timeout"] = read_timeout
        start = time.monotonic()
        try:
            return call(*args, **options)
        finally:
            timings.append(round(1000*(time.monotonic()-start)))

    # Move only the probe's local report outside the B01 runtime, preserving the real write/read check.
    capture = StringIO()
    with TemporaryDirectory(dir=local.STATE, prefix="qa-obs-") as scratch, patch.object(archive, "read_parts", side_effect=AssertionError("Fresh set")):
        save, read = local.save_new, local.read_json
        def report_path(p):
            assert p.parent == folder and p.match("obs-*.json")
            return Path(scratch) / p.name
        assert archive.deadlines(folder, IMAGE) == (0, 0)
        try:
            with patch.object(local, "save_new", lambda p, value: save(report_path(p), value)), \
                 patch.object(local, "read_json", lambda p: read(report_path(p)) if Path(p).match("obs-*.json") else read(p)), \
                 patch.object(engine, "call", timed_call), redirect_stdout(capture):
                probe["measure"](engine, owner, 5)
        except Exception:
            print(json.dumps(dict(incomplete=True, outbox_ms=timings, records=capture.getvalue().splitlines())))
            raise
        assert archive.deadlines(folder, IMAGE) == (0, 0)
        assert mtimes == [p.stat().st_mtime_ns for p in parts]
    data = [json.loads(line) for line in capture.getvalue().splitlines()]
    duration, = timings
    assert archive_digest == sha256(Path(archive.__file__).read_bytes()).hexdigest()
    print(json.dumps(dict(revision=REVISION, prior=prior, started=now, newest_part_epoch=newest,
                          archive_sha256=archive_digest,
                          outbox_read_ms=duration, outbox_read_timeout_s=read_timeout,
                          outbox_sha256=sha256(outbox).hexdigest(), records=data)))


def delivery(assessment):
    """Exercise the actual QA adapter. Disconnect only its private receiving endpoint."""
    deliver = runpy.run_path(str(HERE / "e1-obs-check.py"))["deliver"]
    event = {"expired": assessment}
    pair = socket.socketpair

    def disconnected(**options):
        sender, receiver = pair(**options)
        receiver.shutdown(socket.SHUT_RDWR)
        return sender, receiver

    first = deliver(event)
    start = time.monotonic()
    try:
        with patch.object(socket, "socketpair", disconnected):
            deliver(event)
    except (TimeoutError, BrokenPipeError, ConnectionRefusedError, ConnectionResetError) as exc:
        failure = dict(detected=type(exc).__name__, elapsed_ms=round(1000*(time.monotonic()-start)))
    else:
        raise AssertionError("No acknowledgement possible with disconnected receiver")
    restored = deliver(event)
    assert first == restored and restored["acknowledged"] == restored["alert_frames"] == 1
    assert restored["received"]["expired"] == assessment["alerts"]
    return dict(replay=True, first=first, disconnected=failure, new_pair=restored)


def expected_alerts(minutes):
    assert len(minutes) == 5
    expected = ["BACKUP_MISSING", "BINLOG_MISSING"]
    if all(m["p95_ms"] > 1000 for m in minutes):
        expected.append("LATENCY")
    return expected


def redeliver(saved, reference):
    """Check delivery only. No current archive scan or freshness claim."""
    assert saved["revision"] == REVISION and saved["image"] == IMAGE and saved["project"] == PROJECT
    checks = saved["probes_sha256"]
    assert checks["b01_archive.py"] in (
        reference["probes_sha256"]["b01_archive.py"], sha256((HERE / "b01_archive.py").read_bytes()).hexdigest(),
        "1af48e76baf302c0140cf1d03d3960c5187fc7f6d03ee396ad4171e71cc3604a")  # 40e9473, quiet window
    assert checks["e1-obs-check.py"] == sha256((HERE / "e1-obs-check.py").read_bytes()).hexdigest()
    event = saved["report"]["assessment"]
    assert event == dict(live=True, readiness="READY", alerts=expected_alerts(saved["minutes"]), operation="read")
    result = delivery(event)
    assert result["first"] == saved["receiver"]["first"]
    return dict(revision=REVISION, image=IMAGE, project=PROJECT, window_epoch=saved["report"]["window_epoch"],
                archive_sha256=checks["b01_archive.py"], remeasured=False, receiver=result)


def receipt(raw):
    directory = HERE / "e1-bb8bfde"
    build = json.loads((directory / "build.json").read_bytes())
    recorded = json.loads((directory / "receiver.json").read_bytes())
    if "receiver" in raw and "probes_sha256" in raw:
        return redeliver(raw, recorded)
    assert build["revision"] == raw["revision"] == REVISION and build["local_build"]["image"] == IMAGE
    assert raw["prior"] == json.loads((directory / "age.json").read_bytes())
    assert recorded["image"] == raw["prior"]["image"] == IMAGE
    assert recorded["project"] == raw["prior"]["project"] == PROJECT
    checks = {}
    measured = {"e1-outbox.py": raw["outbox_sha256"], "b01_archive.py": raw["archive_sha256"]}
    for name in ("pre-stage11-obs.py", "b01_archive.py", "e1-outbox.py", "e1-obs-check.py"):
        checks[name] = sha256((HERE / name).read_bytes()).hexdigest()
        expected = measured.get(name, recorded["probes_sha256"][name])
        assert checks[name] == expected
    assert raw["outbox_read_timeout_s"] in (45, 90)
    checks["monitoring.py"] = sha256(Path(probe["monitoring"].__file__).read_bytes()).hexdigest()
    assert checks["monitoring.py"] == build["controls_sha256"]["SAURES-CRM-frappe/gates/monitoring.py"]
    checks["e1-obs-expiry.py"] = sha256(Path(__file__).read_bytes()).hexdigest()

    tls, identity, *rows, report = raw["records"]
    assert identity["project"] == PROJECT and identity["image"] == IMAGE and identity["ping_status"] == 200
    health, = [r for r in rows if "mysql" in r]
    minutes = [r for r in rows if "end" in r]
    assert len(rows) == 6 and len(minutes) == 5
    assert raw["newest_part_epoch"] + 900 < raw["started"] <= minutes[0]["end"] - 60
    assert report["window_epoch"] // 60 * 60 == minutes[-1]["end"]
    assert minutes[-2]["end"] <= report["health_epoch"] <= report["window_epoch"]
    assert probe["db_ready"](health["mysql"]) and health["cache"] == health["queue"] == "PONG"
    assert health["worker_running"] and health["scheduler_running"]
    assert health["worker_jobs_ok"] > 0 and health["scheduled_log_entries"] > 0
    assert all(m["requests"] and not m["errors_5xx"] for m in minutes)
    assert report["messenger_outbox_age_s"] == report["transport_errors"] == 0
    assessment = report["assessment"]
    assert assessment["live"] and assessment["readiness"] == "READY"
    assert assessment["alerts"] == expected_alerts(minutes)
    report.pop("docker_stats_snapshot")
    return dict(revision=REVISION, **identity, prior=raw["prior"], started=raw["started"],
                outbox_read_timeout_s=raw["outbox_read_timeout_s"], outbox_read_ms=raw["outbox_read_ms"],
                outbox_matches_543df1a=checks["e1-outbox.py"] == recorded["probes_sha256"]["e1-outbox.py"],
                archive_matches_543df1a=checks["b01_archive.py"] == recorded["probes_sha256"]["b01_archive.py"],
                newest_part_epoch=raw["newest_part_epoch"], deadlines_before_and_after=[0, 0],
                expiry_threshold_s=900, tls=tls, minutes=minutes, health=health, report=report,
                receiver=delivery(assessment), probes_sha256=checks)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--measure", action="store_true")
    mode.add_argument("--receipt", action="store_true")
    parser.add_argument("--read-timeout", type=int, choices=(45, 90))
    args = parser.parse_args()
    if args.measure:
        measure(args.read_timeout or 45)
    elif args.read_timeout is not None:
        parser.error("--read-timeout applies only to --measure")
    else:
        print(json.dumps(receipt(json.load(sys.stdin)), indent=2))
