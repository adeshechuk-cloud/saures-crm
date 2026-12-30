"""Synthetic full backup and failure paths. No daemon, live state, network or external keys."""
from contextlib import ExitStack, redirect_stderr, redirect_stdout
import gzip
import io
from pathlib import Path
import runpy
import struct
import sys
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import Mock, patch
import zlib

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parents[1] / "SAURES-CRM-frappe/infra")]
import b01
import b01_archive as archive
import local
from test_b01_archive import DUMP, REPLAY, fixture, tail

SCRIPT = str(HERE / "pre-stage11-recovery.py")
recovery = runpy.run_path(SCRIPT)
backup = recovery["backup_only"]
IMAGE = "sha256:" + "1"*64
LOCK = dict(app_id=IMAGE, app_tag=IMAGE)
PROJECT = "saures-frappe-0123456789ab"
SERVICE = "com.docker.compose.service"


class Fresh(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        root = Path(stack.enter_context(TemporaryDirectory())).resolve()
        self.folder = root / ("b01-" + IMAGE[7:19])
        self.folder.mkdir()
        stack.enter_context(patch.object(Path, "home", return_value=root))
        stack.enter_context(patch.object(local, "INFRA", root))
        stack.enter_context(patch.object(local, "STATE", root))
        stack.enter_context(patch.object(sys, "path", sys.path.copy()))
        stack.enter_context(redirect_stdout(io.StringIO()))
        self.ping = Mock()
        self.sleep = Mock()
        stack.enter_context(patch.dict(backup.__globals__, wait_ping=self.ping, sleep=self.sleep))
        self.parts = fixture()
        self.ids = {name: f"{i:064x}" for i, name in enumerate([*b01.SERVICES, *b01.STORAGE], 1)}
        self.record = dict(kind="b01", stage="ready", restricted=True, project=PROJECT, token="a"*64,
                           image_id=IMAGE, storage_ids={k: self.ids[k] for k in b01.STORAGE})
        local.save_new(self.folder / "owner.json", self.record)

    def engine(self, fault=None, *, rq_replies=None):
        rows = {}
        for name, cid in self.ids.items():
            image, user = b01.STORAGE.get(name, (IMAGE, "frappe"))
            front = name == "frontend"
            nets = {PROJECT+"_local": {}}
            if front:
                nets[PROJECT+"_ingress"] = {}
            rows[cid] = dict(Id=cid, Image=image, NetworkSettings=dict(Networks=nets),
                Config=dict(User=user, Entrypoint=["docker-entrypoint.sh"], Labels={SERVICE: name}),
                HostConfig=dict(Init=True, CapDrop=["ALL"], SecurityOpt=["no-new-privileges"],
                    RestartPolicy=dict(Name="no"), PortBindings={
                        "8080/tcp": [dict(HostIp="127.0.0.1", HostPort=str(b01.PORT))]} if front else {}),
                State=dict(Status="running", Running=True, Restarting=False, Paused=False,
                           StartedAt="2026-12-29T10:00:00Z", ExitCode=0))
        self.rows = rows
        self.events = []
        source = Mock(spec=b01.Docker)
        source.directory = self.folder
        source.ownership.side_effect = lambda record: {"container": list(rows.values())}

        def compose(record, lock, *args, **kw):
            self.assertEqual(args[:-1], ("run", "--rm", "-T", "--no-deps", "--entrypoint", recovery["PYTHON"], "ops", "-c"))
            if args[-1] == b01.CHECK:
                return b""
            self.assertEqual(args[-1], recovery["SNAPSHOT"])
            self.events.append("snapshot")
            if fault in ("timeout", "foreign"):
                labels = {SERVICE: "ops", local.LABEL: record["token"],
                          "com.docker.compose.project": PROJECT, "com.docker.compose.oneoff": "True"}
                command = ["-c", args[-1] if fault == "timeout" else "other"]
                rows["ops"] = dict(Id="ops", Image=IMAGE, Config=dict(
                    Labels=labels, Entrypoint=[recovery["PYTHON"]], Cmd=command))
                raise local.Blocked("Compose timeout")
            if fault == "interrupt":
                raise KeyboardInterrupt
            return self.parts["files"]

        def call(action, *args, **kw):
            self.events.append(action)
            if action == "stop":
                for cid in args[2:]:
                    self.assertNotIn(cid, self.record["storage_ids"].values())
                    code = 137 if fault == "killed" and cid == self.ids["worker"] else 143
                    rows[cid]["State"].update(Status="exited", Running=False, ExitCode=code)
                    if fault == "partial":
                        raise local.Blocked("Interrupted stop")
                    if fault == "late":
                        def delayed(seconds):
                            self.assertGreaterEqual(seconds, 1)
                            rows[self.ids["backend"]]["State"].update(Status="exited", Running=False, ExitCode=143)
                        self.sleep.side_effect = delayed
                        raise local.Blocked("Stop pending")
                return ""
            if action == "start":
                for cid in args:
                    self.assertFalse(rows[cid]["State"]["Running"])
                    rows[cid]["State"].update(Status="running", Running=True, Paused=fault == "paused",
                                              StartedAt="2026-12-29T10:01:00Z")
                    if fault == "retry" and self.events.count("start") == 1:
                        raise local.Blocked("Interrupted start")
                return ""
            self.assertEqual(action, "exec")
            if args[0] == "-i":
                self.assertEqual(args[1], self.ids["db"])
                if kw["payload"]:
                    self.assertEqual(kw["payload"], b"SHOW MASTER STATUS;")
                    return b"b01-bin.000012\t401\n" if fault == "drift" else b"b01-bin.000012\t400\n"
                self.assertIn("--single-transaction --master-data=2 --hex-blob --databases saures_test_aaaaaaaaaaaa", args[-1])
                return gzip.decompress(self.parts["dump"])
            self.assertEqual(args[0], self.ids["redis-queue"])
            if "EVAL_RO" in args:
                self.assertEqual(args[1:], ("redis-cli", "--raw", "EVAL_RO", recovery["RQ_PROBE"], "0", ""))
                self.assertTrue(kw["raw"])
                self.assertTrue(0 < kw["timeout"] <= 10)
                self.events.append("rq")
                if rq_replies is not None:
                    reply = next(rq_replies)
                    if isinstance(reply, Exception):
                        raise reply
                    return reply
                return b"BUSY\n" if fault == "busy" else b"IDLE\n"
            if args[-1] == "SAVE":
                self.events.append("save")
                return "ERR" if fault == "save" else "OK"
            if args[1] == "redis-check-rdb":
                if fault == "rdb":
                    raise local.Blocked("Invalid RDB")
                self.events.append("checked")
                return ""
            self.assertEqual(args[1:], ("cat", "/data/dump.rdb"))
            self.assertIn("checked", self.events)
            return self.parts["rdb"]

        source.compose.side_effect = compose
        source.call.side_effect = call
        return source

    def test_full_round_trip_and_deadlines(self):
        result = backup(self.engine("retry"), self.record, LOCK)
        self.ping.assert_called_once()
        self.assertEqual(self.events.count("start"), 3)
        self.assertEqual([e for e in self.events if e != "exec"],
                         ["rq", "stop", "rq", "stop", "rq", "save", "checked", "rq", "snapshot", "rq",
                          "start", "start", "start"])
        now = result["snapshot"]
        self.assertFalse(result["binlog_archived"])
        folder, parts, start, cutoff = archive.read_snapshot(self.folder, IMAGE, now, backup_only=True)
        self.assertEqual((folder.name, start, cutoff), (result["archive"], now, now))
        self.assertEqual(archive.unpack(parts["dump"]), archive.unpack(self.parts["dump"]))
        for part in ("files", "rdb"):
            self.assertEqual(parts[part], self.parts[part])
        with self.assertRaisesRegex(ValueError, "No valid"):
            archive.read_snapshot(self.folder, IMAGE, now)
        self.assertEqual(archive.deadlines(self.folder, IMAGE), (now+900, 0))
        old = self.folder / "restore-0123456789"
        old.mkdir()
        archive.write_parts(old, LOCK, dict(parts, binlog=gzip.compress(REPLAY)), now-60, now-50)
        self.assertEqual(archive.deadlines(self.folder, IMAGE), (now+900, now+850))
        with patch.object(time, "time", return_value=now+900):
            self.assertEqual(archive.deadlines(self.folder, IMAGE), (0, 0))
        (folder / "rdb.sfrappe").write_bytes(b"damaged")
        self.assertEqual(archive.deadlines(self.folder, IMAGE), (now+840, now+850))

    def test_rq_failure_at_each_backup_boundary(self):
        for step in range(5):
            for failure in (b"BUSY\n", b"LIMIT\n", b"", b"ERR unavailable\n", local.Blocked("timeout")):
                with self.subTest(step=step, failure=failure):
                    source = self.engine(rq_replies=iter([b"IDLE\n"] * step + [failure]))
                    with self.assertRaises((ValueError, local.Blocked)):
                        backup(source, self.record, LOCK)
                    self.assertEqual(self.events.count("rq"), step + 1)
                    self.assertEqual(self.events.count("stop"), min(step, 2))
                    self.assertEqual("save" in self.events, step >= 3)
                    self.assertEqual("snapshot" in self.events, step == 4)
                    self.assertTrue(all(r["State"]["Running"] for r in self.rows.values()))
                    self.assertEqual(list(self.folder.iterdir()), [self.folder / "owner.json"])

    def test_rq_drill_requires_exact_probe(self):
        check = recovery["pending_probe"]
        job = b01.SITE + "||restore-" + "a"*20
        queue = self.ids["redis-queue"]
        engine = Mock(spec=b01.Docker)
        engine.call.return_value = b"PROBE\n"
        self.assertTrue(check(engine, queue, job))
        engine.call.assert_called_once_with("exec", queue, "redis-cli", "--raw", "EVAL_RO",
                                            recovery["RQ_PROBE"], "0", job, raw=True, timeout=10)
        for reply in (b"IDLE\n", b"BUSY\n", b"MISSING\n", b"PROBE\nPROBE\n", b"NOAUTH\n", b""):
            engine.call.return_value = reply
            with self.subTest(reply=reply), self.assertRaises(ValueError):
                check(engine, queue, job)
        engine.call.return_value = b"BUSY\n"
        self.assertFalse(check(engine, queue, draining=True))
        engine.call.return_value = b""
        with self.assertRaises(ValueError):
            check(engine, queue, draining=True)
        for reply in (b"PROBE\n", b"BUSY\n", b"ERR\n"):
            source = self.engine(rq_replies=iter([reply]))
            with self.assertRaises(ValueError):
                recovery["drill"](source, self.record, LOCK)
            self.assertNotIn("stop", self.events)
            self.assertEqual(list(self.folder.iterdir()), [self.folder / "owner.json"])

    def test_failures_return_originals(self):
        for fault in ("busy", "partial", "late", "save", "rdb", "drift", "killed", "timeout", "interrupt"):
            with self.subTest(fault=fault):
                self.sleep.reset_mock(side_effect=True)
                source = self.engine(fault)
                with self.assertRaises(KeyboardInterrupt if fault == "interrupt" else (local.Blocked, ValueError)):
                    backup(source, self.record, LOCK)
                self.assertTrue(all(self.rows[cid]["State"]["Running"] for cid in self.ids.values()))
                self.assertEqual("stop" in self.events, fault != "busy")
                if fault == "late":
                    self.sleep.assert_called_once()
                self.assertEqual(list(self.folder.iterdir()), [self.folder / "owner.json"])

    def test_foreign_ops_block_and_paused_return_fails(self):
        with self.assertRaisesRegex(ValueError, "inventory changed"):
            backup(self.engine("foreign"), self.record, LOCK)
        self.assertNotIn("start", self.events)
        with self.assertRaisesRegex(ValueError, "service changed"):
            backup(self.engine("paused"), self.record, LOCK)
        self.ping.side_effect = ValueError("No ping")
        with self.assertRaisesRegex(ValueError, "No ping"):
            backup(self.engine(), self.record, LOCK)
        self.assertEqual(list(self.folder.iterdir()), [self.folder / "owner.json"])

    def test_loss_during_ping(self):
        def fail_worker(*args, **kw):
            self.rows[self.ids["worker"]]["State"].update(Status="exited", Running=False, ExitCode=137)
        self.ping.side_effect = fail_worker
        with self.assertRaisesRegex(ValueError, "service changed"):
            backup(self.engine(), self.record, LOCK)
        self.assertEqual(list(self.folder.iterdir()), [self.folder / "owner.json"])

    def test_return_checks_one_final_inventory(self):
        source = self.engine()
        snapshots = []

        def inspect(record):
            current = {"container": list(self.rows.values())}
            if self.ping.called:
                snapshots.append(current)
            return current

        source.ownership.side_effect = inspect
        with patch.object(b01, "verify_inventory", wraps=b01.verify_inventory) as verify, \
                patch.object(archive, "publish_backup", return_value="synthetic"):
            backup(source, self.record, LOCK)
        self.assertEqual(len(snapshots), 1)
        self.assertIs(verify.call_args.args[0], snapshots[0])

    def test_return_rejects_service_change_after_start(self):
        for service, change in (
                ("worker", dict(Paused=True, Status="paused")),
                ("worker", dict(Restarting=True)),
                ("worker", dict(Paused=None)),
                ("worker", dict(policy="always")),
                ("worker", dict(StartedAt="2026-12-29T10:02:00Z")),
                ("db", dict(StartedAt="2026-12-29T10:02:00Z")),
                ("frontend", dict(replacement=True))):
            with self.subTest(service=service, change=change), patch.object(archive, "publish_backup") as publish:
                source = self.engine()
                row = self.rows[self.ids[service]]

                def alter(*args, **kwargs):
                    if "policy" in change:
                        row["HostConfig"]["RestartPolicy"]["Name"] = change["policy"]
                    elif "replacement" in change:
                        row["Id"] = "f"*64
                    else:
                        row["State"].update(change)

                self.ping.side_effect = alter
                with self.assertRaises((ValueError, local.Blocked)):
                    backup(source, self.record, LOCK)
                publish.assert_not_called()
                self.assertEqual(list(self.folder.iterdir()), [self.folder / "owner.json"])

    def test_strict_tls_response(self):
        good = b'{"message":"pong"}'
        with patch.object(local, "run") as run:
            for bad in [good+b"\n302", b'{"message":"down","message":"pong"}\n200',
                        b" "*1024+good+b"\n200", b"not JSON\n200", b"[]\n200"]:
                run.return_value = bad
                with self.assertRaisesRegex(ValueError, "HTTPS not ready"):
                    recovery["wait_ping"](self.folder, attempts=1)
            run.return_value = good + b"\n200"
            query = recovery["wait_ping"](self.folder, attempts=1)
            self.assertNotIn("--write-out", query)

    def test_bounded_docker_calls(self):
        cls = recovery["BackupDocker"]
        engine = cls.__new__(cls)
        engine.deadline = 45
        with patch.object(local.Docker, "call") as call, \
                patch.dict(backup.__globals__, monotonic=Mock(side_effect=[30, 34, 45])):
            engine.call("ps")
            call.assert_called_with("ps", timeout=15)
            engine.call("exec", timeout=10)
            call.assert_called_with("exec", timeout=10)
            with self.assertRaisesRegex(local.Blocked, "budget expired"):
                engine.call("start")
            self.assertEqual(call.call_count, 2)

    def test_preflight_failure_before_stop(self):
        for fault in ("CHECK", "slow_check", "slow_probe"):
            with self.subTest(fault=fault):
                source = self.engine()
                if fault == "CHECK":
                    source.compose.side_effect = local.Blocked("CHECK failed")

                def clock():
                    if fault == "slow_check" and source.compose.called:
                        return 45
                    return 15 if "rq" in self.events else 0

                with patch.dict(backup.__globals__, monotonic=clock), self.assertRaises((ValueError, local.Blocked)):
                    backup(source, self.record, LOCK)
                self.assertFalse({"stop", "start", "save"} & set(self.events))
                self.assertTrue(all(row["State"]["Running"] for row in self.rows.values()))
                self.assertEqual(list(self.folder.iterdir()), [self.folder / "owner.json"])

    def test_budget(self):
        for when in ("stop", "ping"):
            with self.subTest(when=when):
                self.ping.reset_mock()
                def clock():
                    expired = "stop" in self.events if when == "stop" else self.ping.called
                    return 180 if expired else 0
                with patch.dict(backup.__globals__, monotonic=clock), self.assertRaisesRegex(ValueError, "budget expired"):
                    backup(self.engine(), self.record, LOCK)
                self.assertIn("start", self.events)
                self.assertTrue(all(row["State"]["Running"] for row in self.rows.values()))
                self.assertEqual(list(self.folder.iterdir()), [self.folder / "owner.json"])

    def test_start_timeouts_are_independent(self):
        for group, front in (("before", "before"), ("after", "before"), ("before", "after"), ("after", "after")):
            with self.subTest(group=group, front=front), patch.object(archive, "publish_backup") as publish:
                source = self.engine()
                call = source.call.side_effect
                attempts = [0, 0]

                def timeout(action, *args, **kwargs):
                    if action != "start":
                        return call(action, *args, **kwargs)
                    i = int(args == (self.ids["frontend"],))
                    attempts[i] += 1
                    if i:
                        self.assertTrue(all(self.rows[cid]["State"]["Running"]
                                            for name, cid in self.ids.items() if name != "frontend"))
                    if attempts[i] == 1:
                        if (group, front)[i] == "after":
                            call(action, *args, **kwargs)
                        raise local.Blocked("Start timed out")
                    return call(action, *args, **kwargs)

                source.call.side_effect = timeout
                backup(source, self.record, LOCK)
                self.assertEqual(attempts, [1 + (x == "before") for x in (group, front)])
                self.assertTrue(all(row["State"]["Running"] for row in self.rows.values()))
                publish.assert_called_once()

    def test_unconfirmed_start_has_no_receipt(self):
        for front in (False, True):
            with self.subTest(front=front), patch.object(archive, "publish_backup") as publish:
                source = self.engine()
                call = source.call.side_effect

                def unavailable(action, *args, **kwargs):
                    if action == "start" and front == (args == (self.ids["frontend"],)):
                        return ""  # Even exit zero is not a confirmed start.
                    return call(action, *args, **kwargs)

                source.call.side_effect = unavailable
                with self.assertRaisesRegex(ValueError, "still stopped"):
                    backup(source, self.record, LOCK)
                self.assertEqual(sum(c.args[0] == "start" for c in source.call.call_args_list), 2 + front)
                self.ping.assert_not_called()
                publish.assert_not_called()

    def test_late_stop_and_unavailable_return_inspections(self):
        source = self.engine("late")
        inspect = source.ownership.side_effect
        failures = []

        def delayed(record):
            if "stop" in self.events and len(failures) < 2:
                self.sleep.assert_called_once()
                failures.append(True)
                raise local.Blocked("Docker timed out")
            return inspect(record)

        source.ownership.side_effect = delayed
        with self.assertRaisesRegex(local.Blocked, "Stop pending"):
            backup(source, self.record, LOCK)
        self.assertEqual(len(failures), 2)
        self.assertTrue(all(row["State"]["Running"] for row in self.rows.values()))
        self.assertEqual(list(self.folder.iterdir()), [self.folder / "owner.json"])

    def test_malformed_parts(self):
        path = self.folder / "backup-0000000001"
        for part, data in [("dump", gzip.compress(DUMP)), ("rdb", b"REDIS"), ("files", gzip.compress(b"not tar")),
                           ("dump", gzip.compress(archive.unpack(self.parts["dump"]).replace(b"tabUser", b"other")))]:
            with self.subTest(part=part), self.assertRaises(ValueError):
                archive.verify_parts(path, self.parts | {part: data})

    def test_no_publish_on_bad_readback_or_expiration(self):
        now = int(time.time())
        with patch.object(archive, "read_parts", return_value=({}, now, now)), \
             self.assertRaisesRegex(ValueError, "read-back"):
            archive.publish_backup(self.folder, LOCK, self.parts, now)
        with self.assertRaisesRegex(ValueError, "expired"):
            archive.publish_backup(self.folder, LOCK, self.parts, now-900)
        self.assertEqual(list(self.folder.iterdir()), [self.folder / "owner.json"])

    def test_different_owner_same_image(self):
        now = int(time.time())
        archive.publish_backup(self.folder, LOCK, self.parts, now)
        drill = self.folder / "restore-0000000001"
        drill.mkdir()
        archive.write_parts(drill, LOCK, dict(self.parts, binlog=gzip.compress(REPLAY)), now-1, now)
        self.assertEqual(archive.deadlines(self.folder, IMAGE), (now+900, now+900))
        owner = self.folder / "owner.json"
        owner.unlink()
        local.save_new(owner, dict(self.record, token="b"*64))
        self.assertEqual(archive.deadlines(self.folder, IMAGE), (0, 0))
        self.assertEqual(archive.deadlines(self.folder, IMAGE, owner="b"*64), (0, 0))
        for full in (True, False):
            with self.assertRaisesRegex(ValueError, "No valid"):
                archive.read_snapshot(self.folder, IMAGE, now if full else now-1, backup_only=full)

    def test_malformed_owner_during_read(self):
        for invalid in ("null", "[]", '"wrong"'):
            (self.folder / "owner.json").write_text(invalid)
            with self.assertRaisesRegex(ValueError, "Wrong archive owner"):
                archive.deadlines(self.folder, IMAGE, owner=self.record["token"])

    def test_legacy_content_before_live_credit(self):
        now = int(time.time())
        path = self.folder / "restore-0000000001"
        path.mkdir()
        parts = dict(self.parts, binlog=gzip.compress(REPLAY))
        archive.write_parts(path, LOCK, parts, now, now)
        self.assertEqual(archive.read_snapshot(self.folder, IMAGE, now), (path, parts, now, now))
        for part, damage in [("rdb", b"removed"), ("dump", gzip.compress(DUMP))]:
            payload = path / (part + ".sfrappe")
            original = payload.read_bytes()
            meta = dict(LOCK, archive=path.name, part=part, snapshot=now, cutoff=now)
            payload.write_bytes(local.seal(damage, archive.key_file(path).read_text(), meta))
            self.assertEqual(archive.deadlines(self.folder, IMAGE), (0, 0))
            with self.assertRaisesRegex(ValueError, "No valid"):
                archive.read_snapshot(self.folder, IMAGE, now)
            payload.write_bytes(original)
        self.assertEqual(archive.deadlines(self.folder, IMAGE), (now+900, now+900))

    def test_duplicate(self):
        now = int(time.time())
        for _ in range(2):
            archive.publish_backup(self.folder, LOCK, self.parts, now)
        self.assertEqual(archive.deadlines(self.folder, IMAGE), (0, 0))
        with self.assertRaisesRegex(ValueError, "Ambiguous"):
            archive.read_snapshot(self.folder, IMAGE, now, backup_only=True)

    def test_cli_exclusive(self):
        with patch.object(sys, "argv", [SCRIPT, "--image", IMAGE, "--backup-only"]), \
             patch.object(b01, "Docker", side_effect=AssertionError("Unexpected engine")), local.operation_lock():
            with self.assertRaisesRegex(local.Blocked, "another local operation"):
                runpy.run_path(SCRIPT, run_name="__main__")
            sys.argv.append("--qa")
            with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as result:
                runpy.run_path(SCRIPT, run_name="__main__")
            self.assertEqual(result.exception.code, 2)

    def test_binlog_read_only(self):
        now = int(time.time())
        name = archive.publish_backup(self.folder, LOCK, self.parts, now-60)
        path = self.folder / name
        capture = recovery["archive_binlog"]
        source = self.engine()

        def sql(engine, cid, query, command=None, **options):
            self.assertIs(engine, source)
            self.assertEqual(cid, self.ids["db"])
            if query == "SHOW MASTER STATUS;":
                return b"b01-bin.000012\t800\n"
            if query == "SHOW BINARY LOGS;":
                return b"b01-bin.000012\t810\n"
            if query == ("SELECT BINLOG_GTID_POS('b01-bin.000012',400), BINLOG_GTID_POS('b01-bin.000012',800),"
                         " @@global.server_id, @@global.binlog_checksum, @@global.binlog_format;"):
                return b"0-11-98\t0-11-99\t11\tCRC32\tROW\n"
            self.assertEqual(query, b"")
            self.assertEqual(command, "cd /var/lib/mysql; mariadb-binlog --no-defaults --verify-binlog-checksum "
                                      "--start-position=400 --stop-position=800 b01-bin.000012")
            return tail()

        with patch.dict(capture.__globals__, sql=sql):
            report = capture(source, self.record, LOCK, now-60)
        self.assertEqual(report["transactions"], 1)
        source.call.assert_not_called()
        source.compose.assert_not_called()
        self.assertEqual(archive.deadlines(self.folder, IMAGE), (now+840, report["cutoff"]+900))
        deadline = archive.tail_deadline
        with patch.object(time, "time", return_value=now+839) as clock:
            def expire_during_read(*args):
                due = deadline(*args)
                self.assertGreater(due, now+840)
                clock.return_value = now+840
                return due
            with patch.object(archive, "tail_deadline", side_effect=expire_during_read):
                self.assertEqual(archive.deadlines(self.folder, IMAGE), (0, 0))
        payload = archive.read_tail(path, LOCK, self.parts, now-60, report["cutoff"])
        self.assertTrue(archive.unpack(payload).endswith(tail()))
        with self.assertRaises(FileExistsError):
            archive.publish_tail(path, LOCK, self.parts, now-60, report["cutoff"], payload)
        with self.assertRaises(local.Blocked):
            archive.read_tail(path, LOCK, dict(self.parts, rdb=b"other"), now-60, report["cutoff"])

    def test_binlog_gaps(self):
        good = b"-- B01 cutoff b01-bin.000012 800 0-11-99\n" + tail()
        self.assertEqual(archive.verify_tail(self.parts, gzip.compress(good)), 1)
        for old, new in [(b"# at 400", b"# at 405"), (b"end_log_pos 620", b"end_log_pos 615"),
                         (b"000012 800", b"000013 800"), (b"800 0-11-99", b"801 0-11-99"),
                         (b"GTID 0-11-99", b"GTID 0-11-100"), (b"trans ", b"ddl "),
                         (b"server id 11", b"server id 12"), (b"Table_map:", b"Removed:"),
                         (b"STMT_END_F", b""), (b"COMMIT", b"ROLLBACK"), (b"Xid =", b"missing"),
                         (b"BINLOG 'rows'", b""), (b"BINLOG 'rows'", b"BINLOG ''"),
                         (b"BINLOG 'rows'", b"BINLOG '"), (b"START TRANSACTION", b""),
                         (b"table id 1", b"table id 2"), (b"seq_no=99", b"seq_no=9"), (b"# End of log file", b"")]:
            with self.subTest(old=old), self.assertRaises(ValueError):
                archive.verify_tail(self.parts, gzip.compress(good.replace(old, new)))

    def test_rotation(self):
        header = b"-- B01 cutoff b01-bin.000013 800 0-11-100\n"
        event = b"#261229 20:46:50 server id 11  end_log_pos %d CRC32 0x1bffb380 \t%s\n"
        first = tail().split(b"# End of log file")[0] + b"# at 800\n" + event % (850, b"Rotate to b01-bin.000013  pos: 4")
        second = tail().replace(b"0-11-99 trans", b"0-11-100 trans").replace(b"seq_no=99", b"seq_no=100")
        second = second.replace(b"# at 400\n", b"# at 256\n" + event % (400, b"Gtid list [0-11-99]") + b"# at 400\n")
        good = header + first + second
        self.assertEqual(archive.verify_tail(self.parts, gzip.compress(good)), 2)
        for bad in [header + first, header + second, good.replace(b"[0-11-99]", b"[0-11-98]"),
                    good.replace(b"000013  pos:", b"000014  pos:")]:
            with self.assertRaises(ValueError):
                archive.verify_tail(self.parts, gzip.compress(bad))

    def test_physical_row_offsets(self):
        name = "b01-bin.000012"
        rows = raw = b""
        text = tail()
        for begin, kind, code, end, actual in (
                (400, "Gtid", 162, 442, 442), (442, "Annotate_rows", 160, 0, 571),
                (571, "Table_map", 19, 0, 620), (620, "Update_rows_v1", 24, 0, 769), (769, "Xid", 16, 800, 800)):
            rows += f"{name}\t{begin}\t{kind}\t11\t{end}\tprivate\n".encode()
            length = actual-begin
            event = struct.pack("<IBIII", 1, code, 11, length, end) + bytes(length-21)
            crc = zlib.crc32(event)
            raw += event + struct.pack("<I", crc)
            text = text.replace(b"end_log_pos %d CRC32 0x1bffb380" % actual,
                                b"end_log_pos %d CRC32 0x%08x" % (end, crc))
        proof = archive.event_index(name, 400, 800, rows, raw)
        self.assertNotIn(b"private", proof)
        header = b"-- B01 cutoff b01-bin.000012 800 0-11-99\n"
        self.assertEqual(archive.verify_tail(self.parts, gzip.compress(header+proof+text)), 1)
        for bad in [b"", proof.replace(b"620 769", b"620 768"), proof.replace(b"Table_map", b"Gtid")]:
            with self.assertRaises(ValueError):
                archive.verify_tail(self.parts, gzip.compress(header+bad+text))
        for invalid, wrong in [(rows, raw[:-1]), (rows, raw[:170]+b"x"+raw[171:]),
                               (rows.replace(b"\t620\t", b"\t621\t"), raw),
                               (rows.replace(b"\t442\tprivate", b"\t0\tprivate"), raw)]:
            with self.assertRaises(ValueError):
                archive.event_index(name, 400, 800, invalid, wrong)

    def test_savepoint_before_first_row(self):
        name = "b01-bin.000012"
        db = b"saures_test_aaaaaaaaaaaa"
        savepoint = b"SAVEPOINT `abcdefghij`"

        def verify(*, sql=savepoint, rendered=savepoint, code=2, xid=True, database=db,
                   status_len=0, error=0, error_field=b"0", settings=b"", include_proof=True):
            # A Query_event has a 19-byte header, 13-byte post-header and a NUL-terminated database.
            query = struct.pack("<IIBHH", 1, 0, len(database), error, status_len) + database + b"\0" + sql
            finish = 442 + 19 + len(query) + 4
            insert = (b"#261229 20:46:50 server id 11  end_log_pos %d CRC32 0x1bffb380 \t"
                      b"Query thread_id=1 exec_time=0 error_code=%s\nSET TIMESTAMP=1798585700/*!*/;\n"
                      b"%s%s\n/*!*/;\n# at %d\n" % (finish, error_field, settings, rendered, finish))
            text = tail().replace(b"# at 442\n", b"# at 442\n" + insert)
            rows = raw = b""
            for begin, kind, event_code, end, actual in (
                    (400, "Gtid", 162, 442, 442), (442, "Query", code, 0, finish),
                    (finish, "Annotate_rows", 160, 0, 571), (571, "Table_map", 19, 0, 620),
                    (620, "Update_rows_v1", 24, 0, 769), (769, "Xid", 16, 800, 800)):
                if not include_proof:
                    # Even with nonzero positions, a Query needs independent physical proof.
                    end = actual
                info = sql if kind == "Query" else b"private"
                rows += f"{name}\t{begin}\t{kind}\t11\t{end}\t".encode() + info + b"\n"
                size = actual - begin
                event = struct.pack("<IBIIIH", 1798585700, event_code, 11, size, end, 0)
                event += query if kind == "Query" else bytes(size - 23)
                crc = zlib.crc32(event)
                raw += event + struct.pack("<I", crc)
                text = text.replace(b"end_log_pos %d CRC32 0x1bffb380" % actual,
                                    b"end_log_pos %d CRC32 0x%08x" % (end, crc))
            proof = archive.event_index(name, 400, 800, rows, raw, database=db)
            self.assertNotIn(b"private", proof)
            if not include_proof:
                proof = b""
            if not xid:
                text = text.split(b"# at 769\n")[0] + b"# End of log file\n"
            header = b"-- B01 cutoff b01-bin.000012 800 0-11-99\n"
            return archive.verify_tail(self.parts, gzip.compress(header + proof + text))

        self.assertEqual(verify(), 1)
        pseudo = b"SET @@session.pseudo_thread_id=1/*!*/;\n"
        self.assertEqual(verify(settings=pseudo), 1)
        other = b"SAVEPOINT `klmnopqrst`"
        extra = savepoint + b"; SELECT 1"
        for change in (dict(sql=b"SELECT 1"), dict(rendered=b"SELECT 1"), dict(code=3),
                       dict(rendered=other), dict(sql=other), dict(sql=extra), dict(rendered=extra),
                       dict(sql=extra, rendered=extra), dict(xid=False),
                       dict(database=b"saures_test_bbbbbbbbbbbb"), dict(status_len=1), dict(error=1),
                       dict(error_field=b"1"), dict(error_field=b"0 error_code=0"),
                       dict(error_field=b"0 error_code=1"), dict(include_proof=False),
                       dict(settings=b"SET @@session.wait_timeout=10/*!*/;\n"), dict(settings=pseudo * 2),
                       dict(settings=b"/*!\\C latin1 *//*!*/;\n"),
                       dict(settings=b"SET @@session.character_set_client=latin1/*!*/;\n")):
            with self.subTest(change=change), self.assertRaises(ValueError):
                verify(**change)

    def test_binlog_provider_errors(self):
        capture = recovery["archive_binlog"]
        snapshot = int(time.time())-60
        folder = self.folder / archive.publish_backup(self.folder, LOCK, self.parts, snapshot)
        inputs = [b"b01-bin.000012\t800", b"b01-bin.000012\t800", b"0-11-98 0-11-99 11 CRC32 ROW",
                  tail(), b"0-11-98 0-11-99 11 CRC32 ROW"]
        for index, bad in [(0, b"b01-bin.000012\t400"), (0, b"b01-bin.000012;invalid\t800"),
                           (1, b"b01-bin.000012\t799"), (2, b"0-11-97 0-11-99 11 CRC32 ROW"),
                           (2, b"0-11-98 0-11-99 11 NONE ROW"), (3, local.Blocked("CRC32 mismatch")),
                           (4, b"0-11-98 0-11-100 11 CRC32 ROW")]:
            response = inputs[:]
            response[index] = bad
            with self.subTest(index=index), patch.dict(capture.__globals__, sql=Mock(side_effect=response)), \
                 self.assertRaises((local.Blocked, ValueError)):
                capture(self.engine(), self.record, LOCK, snapshot)
            self.assertFalse(list(folder.glob("binlog-*.sfrappe")))


if __name__ == "__main__":
    unittest.main(verbosity=2)
