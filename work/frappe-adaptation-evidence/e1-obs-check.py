"""Independent OBS-01 probes for the isolated 1d50f4a B01. Only a pinned GET reaches the site."""
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import http.client
import json
import socket
import ssl
import struct
import sys
import time

HERE = Path(__file__).resolve().parent
PROFILE = HERE.parents[1] / "SAURES-CRM-frappe"
DATA = HERE / "e1-1d50f4a"
REVISION = "1d50f4abd8b5e764dbc1a6fc37c34aead21402c5"
sys.path[:0] = [str(PROFILE / "gates"), str(PROFILE / "infra")]
import b01_archive
import monitoring

if not __debug__:
    raise SystemExit("Assertions required")


def local_failure():
    # Only the two ends of this unnamed Unix socket can communicate.
    request = b"GET /test HTTP/1.1\r\nHost: localhost\r\n\r\n"
    client, server = socket.socketpair()
    with client, server, ThreadPoolExecutor(1) as pool:
        client.settimeout(5)
        server.settimeout(5)

        def fixture():
            assert server.makefile("rb").read(len(request)) == request
            time.sleep(1.05)
            server.sendall(b"HTTP/1.1 503 Service Unavailable\r\nContent-Length: 0\r\n\r\n")

        task = pool.submit(fixture)
        start = time.monotonic()
        client.sendall(request)
        with http.client.HTTPResponse(client) as reply:
            reply.begin()
            assert reply.status == 503 and reply.read() == b""
        task.result()
        return round(1000 * (time.monotonic() - start))


def error_window():
    # One controlled request per complete minute. p95 equals the only sample.
    start = int(time.time()) // 60 * 60 + 60
    minutes = []
    for end in range(start + 60, start + 301, 60):
        time.sleep(max(0, end - 60 - time.time()))
        assert end - 60 <= time.time() < end
        duration = local_failure()
        assert time.time() < end
        minutes.append(monitoring.Minute(end, 1, 1, duration))
    time.sleep(max(0, minutes[-1].end - time.time()))
    return minutes


if __name__ == "__main__" and sys.argv[1:] == ["--window"]:
    print(json.dumps([vars(m) for m in error_window()]))
    sys.exit(0)


def read_protocol(folder, name):
    sums = {name: digest for digest, name in
            (line.split() for line in (folder / "checksums.sha256").read_text().splitlines() if line)}
    data = (folder / name).read_bytes()
    assert sha256(data).hexdigest() == sums[name], name
    return json.loads(data)


def archived_inputs():
    build, obs, services, age = (read_protocol(DATA, name)
                                 for name in ("build.json", "obs.json", "services.json", "age.json"))
    assert build["revision"] == REVISION
    key = "SAURES-CRM-frappe/gates/monitoring.py"
    image = build["local_build"]["image"]
    assert image == obs["image"] == services["image"] == age["image"]
    assert obs["project"] == services["project"] == "saures-frappe-bbc8aea754d5"
    return obs, services, age, build["controls_sha256"][key]


def evidence():
    obs, services, age, digest = archived_inputs()
    assert sha256(Path(monitoring.__file__).read_bytes()).hexdigest() == digest
    return obs, services, age


def check_archive_metadata(image):
    """Missing binlog stops selection. A full set still needs authenticated contents."""
    with TemporaryDirectory(dir=PROFILE / "infra", prefix=".test-obs-") as tmp, \
            patch.object(b01_archive, "read_parts", side_effect=ValueError("content read disabled")) as reader:
        root = Path(tmp)
        fixture = root / "restore-0123456789"
        fixture.mkdir()
        now = int(time.time())
        (fixture / "capture.bin").write_bytes(struct.pack(">QQ", now - 1, now))
        for part in b01_archive.PARTS:
            if part != "binlog":
                (fixture / (part + ".sfrappe")).touch()
        missing = b01_archive.deadlines(root, image)
        assert missing == (0, 0)
        reader.assert_not_called()
        (fixture / "binlog.sfrappe").touch()
        assert b01_archive.deadlines(root, image) == (0, 0)
        reader.assert_called_once_with(fixture, dict(app_id=image, app_tag=image), owner=None)
        return missing


def live_observations(obs):
    image = obs["image"]
    folder = PROFILE / "infra/.runtime" / ("b01-" + image[7:19])
    owner = json.loads((folder / "owner.json").read_text())
    assert owner["project"] == obs["project"] and owner["image_id"] == image
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.load_verify_locations(cafile=str(folder / "server.crt"))
    conn = http.client.HTTPSConnection("127.0.0.1", 18811, context=ctx, timeout=15)
    try:
        conn.connect()
        assert conn.sock.getpeercert(binary_form=True) == ssl.PEM_cert_to_DER_cert((folder / "server.crt").read_text())
        expires = int(ssl.cert_time_to_seconds(conn.sock.getpeercert()["notAfter"]))
        assert expires == obs["tls"]["expires"]
        conn.request("GET", "/api/method/ping")
        response = conn.getresponse()
        assert response.status == 200 and json.loads(response.read(1024)) == {"message": "pong"}
    finally:
        conn.close()
    now = int(time.time())
    generations = [p for p in folder.glob("restore-*") if not p.is_symlink()]
    assert len(generations) == 1
    files = [generations[0] / (part + ".sfrappe") for part in b01_archive.PARTS]
    assert all(p.is_file() and not p.is_symlink() for p in files)
    newest = max(int(p.stat().st_mtime) for p in files)
    assert newest + 900 < now
    # Stop before any opening/decryption of archive contents, including in case of rotation.
    with patch.object(b01_archive, "read_parts", side_effect=AssertionError("fresh set")) as reader:
        stale = b01_archive.deadlines(folder, image)
        assert stale == (0, 0)
        reader.assert_not_called()
    missing = check_archive_metadata(image)
    return dict(epoch=now, ping=200, tls_expires=expires, newest_part_age_s=now-newest,
                stale_deadlines=stale, fixture_without_binlog_deadlines=missing)


def cases(obs, services, age, real, measured):
    events = {}
    for probe in services["probes"]:
        result = monitoring.service_health(live=probe["live"], db=probe["db"], queue=probe["queue"],
                                           optional=probe["worker"] and probe["scheduler"])
        assert all(probe[k] == v for k, v in result.items())
        events["replay_" + probe["step"]] = result
    assert services["rq"]["finished"] and services["rq"]["queued_seconds_min"] >= 5
    now = obs["report"]["window_epoch"]
    health = obs["health"]
    version, *flags = health["mysql"].strip().split("\t")
    db_ready = version.startswith("11.8.10-MariaDB-") and flags == ["1", "1", "0"]
    baseline = dict(now=now, live=obs["ping_status"] == 200, db=db_ready,
                    queue=health["cache"] == health["queue"] == "PONG",
                    optional=bool(health["worker_jobs_ok"] and health["scheduled_log_entries"]),
                    outbox_seconds=obs["report"]["messenger_outbox_age_s"], backup_due=age["backup_due"],
                    binlog_due=age["binlog_due"], tls_expires=real["tls_expires"], operation="read",
                    minutes=[monitoring.Minute(**m) for m in obs["minutes"]])

    def check(label, *alerts, **changes):
        event = monitoring.evaluate(**(baseline | changes))
        assert event["alerts"] == list(alerts), label
        events[label] = event

    check("replay_baseline")
    assert events["replay_baseline"] == obs["report"]["assessment"]
    check("model_age_equal", "BACKUP_MISSING", "BINLOG_MISSING",
          outbox_seconds=300, backup_due=now, binlog_due=now)
    check("model_lag", "OUTBOX_LAG", outbox_seconds=301)
    check("model_backup", "BACKUP_MISSING", backup_due=now-1)
    check("model_binlog", "BINLOG_MISSING", binlog_due=now-1)
    check("model_no_binlog_set", "BACKUP_MISSING", "BINLOG_MISSING",
          backup_due=real["fixture_without_binlog_deadlines"][0], binlog_due=real["fixture_without_binlog_deadlines"][1])

    # Virtual clock only. Keep the real peer certificate unchanged.
    def shifted(epoch):
        return dict(now=epoch, minutes=[monitoring.Minute(epoch-epoch%60-i*60, 100, 0, 50)
                                        for i in range(4, -1, -1)])

    limit = real["tls_expires"] - 14 * 86400
    check("model_tls_equal", **shifted(limit), backup_due=limit+2, binlog_due=limit+2)
    check("model_tls_short", "TLS_EXPIRING", **shifted(limit+1), backup_due=limit+2, binlog_due=limit+2)
    check("mixed_stale", "BACKUP_MISSING", "BINLOG_MISSING", **shifted(real["epoch"]),
          backup_due=real["stale_deadlines"][0], binlog_due=real["stale_deadlines"][1])
    for op, slo in {"read": 500, "write": 800, "dedup": 800, "search": 1000}.items():
        edge = [monitoring.Minute(m.end, 100, 2, 2*slo) for m in baseline["minutes"]]
        above = [monitoring.Minute(m.end, 100, 3, 2*slo+1) for m in edge]
        check("model_equal_" + op, minutes=edge, operation=op)
        check("model_four_" + op, minutes=edge[:1]+above[1:], operation=op)
        check("model_five_" + op, "HTTP_5XX", "LATENCY", minutes=above, operation=op)
        check("model_slow_" + op, "LATENCY", operation=op,
              minutes=[monitoring.Minute(m.end, 100, 2, 2*slo+1) for m in edge])
    check("model_5xx", "HTTP_5XX",
          minutes=[monitoring.Minute(m.end, 100, 3, 1000) for m in baseline["minutes"]])
    if measured:
        end = measured[-1].end
        assert all(m.requests == m.errors_5xx == 1 and m.p95_ms >= 1050 for m in measured)
        assert now < end <= real["epoch"]
        check("fixture_503", "HTTP_5XX", "LATENCY", minutes=measured, now=end,
              backup_due=end+1, binlog_due=end+1)
    check("model_recovered")
    return events


def deliver(events):
    """The QA adapter transports the results, monitoring.py only evaluates."""
    sender, receiver = socket.socketpair(type=socket.SOCK_DGRAM)
    with sender, receiver, ThreadPoolExecutor(1) as pool:
        sender.settimeout(3)
        receiver.settimeout(3)

        def receive():
            packet = receiver.recv(4096)
            message = json.loads(packet)
            assert set(message) == {"case", "assessment"}
            assert isinstance(message["assessment"]["alerts"], list)
            receiver.sendall(sha256(packet).digest())
            return message

        received = {}
        for label, result in events.items():
            packet = json.dumps(dict(case=label, assessment=result), sort_keys=True).encode()
            receipt = pool.submit(receive)
            sender.sendall(packet)
            assert sender.recv(64) == sha256(packet).digest()
            message = receipt.result()
            received[message["case"]] = message["assessment"]
        assert events == received
        return dict(transport="private Unix socketpair / datagram", acknowledged=len(received),
                    alert_frames=sum(bool(v["alerts"]) for v in received.values()),
                    operator_notified=False, received={k: v["alerts"] for k, v in received.items()})


def self_test():
    """Replay public inputs with today's rules and a private receiver. No site access."""
    obs, services, age, original_monitor = archived_inputs()
    saved = read_protocol(HERE / "e1-bb8bfde", "obs-report.json")
    assert saved["revision"] == REVISION and saved["image"] == obs["image"] and saved["project"] == obs["project"]
    assert original_monitor == "04f8623d455e8756322b096977c5ceba66a71d9e32b75a824c42c8ee443f7282"
    assert saved["script_sha256"] == "fa036e18acddbf7f3f8b5b78e06d6bbf4170fcf7b4c5fab66d71facee52952c7"
    window = [monitoring.Minute(**m) for m in saved["local_503_window"]]
    assert len(window) == 5 and saved["live"]["tls_expires"] == obs["tls"]["expires"]
    assert list(check_archive_metadata(obs["image"])) == saved["live"]["fixture_without_binlog_deadlines"]
    receipt = deliver(cases(obs, services, age, saved["live"], window))
    old = saved["qa_receiver"]
    assert old["received"]["model_age_equal"] == []
    expected = old["received"] | {"model_age_equal": ["BACKUP_MISSING", "BINLOG_MISSING"]}
    assert receipt == old | {"received": expected, "alert_frames": old["alert_frames"] + 1}
    return dict(input_revision=REVISION, remeasured=False, operator_notified=False,
                monitoring_sha256=sha256(Path(monitoring.__file__).read_bytes()).hexdigest(),
                acknowledged=receipt["acknowledged"], alert_frames=receipt["alert_frames"])


if __name__ == "__main__":
    if sys.argv[1:] == ["--self-test"]:
        print(json.dumps(self_test(), indent=2))
        sys.exit(0)
    if len(sys.argv) != 1:
        raise SystemExit("Use --self-test offline or --window to measure, then pass its JSON on stdin")
    window = [monitoring.Minute(**m) for m in json.load(sys.stdin)]
    assert len(window) == 5
    baseline, service_log, deadlines = evidence()
    fresh = live_observations(baseline)
    tests = cases(baseline, service_log, deadlines, fresh, window)
    print(json.dumps(dict(revision=REVISION, image=baseline["image"], project=baseline["project"],
                          script_sha256=sha256(Path(__file__).read_bytes()).hexdigest(),
                          live=fresh, local_503_window=[vars(m) for m in window],
                          qa_receiver=deliver(tests)), indent=2))
