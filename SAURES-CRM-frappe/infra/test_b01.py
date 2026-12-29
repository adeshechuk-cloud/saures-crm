"""Offline B01 overlay regression checks, without a running Docker engine."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

import b01
import local


class B01(unittest.TestCase):
    def test_restart_rejects_registered_gateway_before_enabling_services(self):
        # CHECK also runs on a restored database and when SETUP is skipped.
        ops = Mock()
        ops.require_no_gateway.side_effect = RuntimeError("forbidden CRM gateway registration")
        with patch.dict(sys.modules, {"ops": ops}), patch.object(sys, "path", list(sys.path)):
            with self.assertRaisesRegex(RuntimeError, "forbidden CRM gateway registration"):
                exec(b01.CHECK, {})
        ops.require_no_gateway.assert_called_once_with(ops.connect.return_value)

    @patch("builtins.print")
    def test_provision_stops_only_after_ownership_and_preserves_partial_site(self, _print):
        for step in ("new_record", "bootstrap_db", "ops", "after_init", "success"):
            with self.subTest(step=step), tempfile.TemporaryDirectory() as tmp:
                _print.side_effect = (None, None, BrokenPipeError("interrupted")) if step == "after_init" else None
                engine = Mock(directory=Path(tmp) / "fresh")
                record = dict(project="saures-frappe-0123456789ab", stage="provisioning", kind="b01")
                lock = {"app_id": "sha256:" + "a" * 64}
                with patch.object(b01, "certificate"), patch.object(b01, "local", autospec=True) as api:
                    api.new_record.return_value = record
                    if step == "success":
                        self.assertIs(b01.provision(engine, lock), record)
                    else:
                        error = {"bootstrap_db": KeyboardInterrupt, "after_init": BrokenPipeError}.get(step, local.Blocked)
                        if step != "after_init":
                            getattr(api, step).side_effect = error("interrupted")
                        with self.assertRaisesRegex(error, "interrupted"):
                            b01.provision(engine, lock)
                    if step in ("bootstrap_db", "ops", "after_init"):
                        api.stop.assert_called_once_with(engine, record)
                        api.stopped.assert_called_once_with(engine, record)
                        self.assertEqual(record["stage"], "provisioning")
                        self.assertTrue((engine.directory / "admin").is_file())
                    else:
                        api.stop.assert_not_called()
                        api.stopped.assert_not_called()
                    api.mark_ready.assert_not_called()

    @unittest.skipUnless(os.name == "posix", "POSIX cache preparation")
    def test_patch_cache_rejects_non_regular_files_before_download(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp) / "os-patches.sh"
            script.write_bytes((local.INFRA / script.name).read_bytes())
            for group in ("x11-patches", "os-patches", "debian-libs"):
                folder = Path(tmp) / ".runtime" / group
                folder.mkdir(parents=True, exist_ok=True)
                for kind in ("symlink", "fifo"):
                    with self.subTest(group=group, kind=kind):
                        path = folder / "unexpected.deb"
                        if kind == "fifo":
                            os.mkfifo(path)
                        else:
                            path.symlink_to(script)
                        result = subprocess.run(["sh", str(script)], capture_output=True, timeout=5)
                        self.assertNotEqual(result.returncode, 0)
                        self.assertIn(b"Non-regular file in DEB cache", result.stderr)
                        path.unlink()

    def test_container_name_collision_without_compose_labels(self):
        project = "saures-frappe-0123456789ab"
        record = dict(project=project, token="a" * 64, subnet="172.16.0.0/24",
                      ingress_subnet="172.16.1.0/24")
        engine = Mock(spec=local.Docker)
        engine.resource_list.return_value = []
        query = ("ps", "-a", "--filter", "name=" + project, "--format", "{{.Names}}")
        for suffix in ("-db-1", "_worker_1", "x-test"):
            with self.subTest(suffix=suffix):
                engine.call.reset_mock()
                engine.call.side_effect = lambda *args: project + suffix if args == query else ""
                if suffix.startswith(("-", "_")):
                    with self.assertRaisesRegex(local.Blocked, "foreign name collision"):
                        local.Docker.ownership(engine, record, fresh=True)
                else:
                    local.Docker.ownership(engine, record, fresh=True)
                engine.call.assert_any_call(*query)
        engine.call.side_effect = local.Blocked("timeout")
        with self.assertRaisesRegex(local.Blocked, "timeout"):
            local.Docker.ownership(engine, record)

    def test_debian_libraries(self):
        lock = "debian-libs.lock"
        self.assertIn(lock, local.FILES)
        rows = (local.INFRA / lock).read_text().splitlines()
        names = []
        for row in rows:
            self.assertRegex(row, r"^[a-f0-9]{64}  [a-z0-9.-]+_[0-9.-]+_amd64[.]deb$")
            names.append(row.split()[1])
        self.assertEqual(names, [
            "libacl1_2.4.0-2_amd64.deb", "libnss3_3.134-1_amd64.deb",
            "libsqlite3-0_3.55.0-1_amd64.deb", "libsystemd0_262.2-1_amd64.deb",
            "libudev1_262.2-1_amd64.deb",
        ])

    def test_x11_packages_match_trial(self):
        lock = "x11-patches.lock"
        self.assertIn(lock, local.FILES)
        evidence = local.INFRA.parents[1] / "work/frappe-adaptation-evidence/e1-x11/trial.json"
        packages = json.loads(evidence.read_text())["packages"]
        self.assertEqual(set(packages), {"libfontenc1", "libx11-6", "libx11-data", "libx11-xcb1",
                                         "libxi6", "libxrender1", "libxtst6"})
        expected = []
        for name, info in packages.items():
            arch = "all" if name == "libx11-data" else "amd64"
            version = info["Version"].split(":")[-1]
            filename = f"{name}_{version}_{arch}.deb"
            self.assertEqual(info["Filename"].split("/")[-1], filename)
            self.assertRegex(info["SHA256"], r"^[0-9a-f]{64}$")
            expected.append(f"{info['SHA256']}  {filename}")
        self.assertEqual((local.INFRA / lock).read_text().splitlines(), sorted(expected, key=lambda x: x[66:]))

    def test_util_linux_packages_match_b01(self):
        self.assertIn("util-patches.lock", local.FILES)
        rows = (local.INFRA / "util-patches.lock").read_text().splitlines()
        packages = {"bsdutils", "libblkid1", "liblastlog2-2", "libmount1",
                    "libsmartcols1", "libuuid1", "login", "util-linux"}
        self.assertEqual(len(rows), len(packages))
        for row in rows:
            checksum, filename = row.split()
            self.assertRegex(checksum, r"^[a-f0-9]{64}$")
            name, version, arch = filename.split("_")
            packages.remove(name)
            prefix = "4.16.0-2+really" if name == "login" else ""
            self.assertEqual(version, prefix + "2.42.4-1~bpo13+saures1")
            self.assertEqual(arch, "amd64.deb")
        self.assertFalse(packages)

    def test_expat_package_matches_b01(self):
        self.assertIn("expat-patches.lock", local.FILES)
        [entry] = (local.INFRA / "expat-patches.lock").read_text().splitlines()
        checksum, name = entry.split()
        self.assertRegex(checksum, r"^[a-f0-9]{64}$")
        self.assertEqual(name, "libexpat1_2.11.0-2~bpo13+saures2_amd64.deb")
        evidence = local.INFRA.parents[1] / "work/frappe-adaptation-evidence/e1-55dd8d5/expat-package.json"
        self.assertEqual(checksum, json.loads(evidence.read_text())["candidate_deb"])

    def test_render(self):
        with tempfile.TemporaryDirectory() as tmp:
            settings = dict(PATH=os.environ["PATH"], HOME=os.environ["HOME"],
                            DOCKER_HOST="unix://" + tmp + "/absent.sock",
                            B01_DIRECTORY=tmp, SAURES_APP_IMAGE="offline:app",
                            SAURES_DB_IMAGE=b01.DB, SAURES_REDIS_IMAGE=b01.REDIS,
                            SAURES_OWNER="offline", SAURES_SUBNET="192.0.2.0/26",
                            SAURES_INGRESS_SUBNET="192.0.2.64/26", SAURES_SITE=b01.SITE)
            data = subprocess.check_output(
                ["docker", "compose", "--env-file", "empty.env", "-p", "localb01",
                 "-f", "compose.yaml", "-f", "b01.yaml", "--profile", "ops", "config", "--format", "json"],
                env=settings, cwd=local.INFRA, timeout=30)
        project = json.loads(data)
        self.assertTrue(project["networks"]["local"]["internal"])
        for name, item in project["services"].items():
            front = name == "frontend"
            self.assertEqual(set(item["networks"]), {"local", "ingress"} if front else {"local"})
            self.assertEqual(item["pull_policy"], "never")
            self.assertFalse(item.get("privileged") or item.get("build"))
            if name in b01.STORAGE:
                self.assertEqual((item["image"], item["user"]), b01.STORAGE[name])
                self.assertIsNone(item.get("entrypoint"))
            if name in b01.SERVICES or name == "ops" or name in b01.STORAGE:
                self.assertEqual(item["cap_drop"], ["ALL"])
                self.assertEqual(item["security_opt"], ["no-new-privileges:true"])
                self.assertFalse(item.get("cap_add"))
            self.assertTrue(all(m["type"] == "volume" for m in item.get("volumes", [])))
            ports = item.get("ports", [])
            self.assertEqual(len(ports), int(front))
            if front:
                self.assertEqual(ports[0]["host_ip"], "127.0.0.1")
                self.assertEqual(ports[0]["published"], "18811")
                self.assertEqual(item["environment"]["NGINX_LISTEN_PORT"], "8080 ssl")
            elif name in ("worker", "scheduler"):
                self.assertEqual(item["environment"]["SAURES_SITE"], b01.SITE)
                self.assertTrue(item["init"])
                self.assertEqual(item["command"][:2], ["bench", "worker" if name == "worker" else "schedule"])

    def test_storage_pins_match_qualified_pair(self):
        evidence = local.INFRA.parents[1] / "work/frappe-adaptation-evidence"
        pair = json.loads((evidence/"e1-af77e5c/service-images.json").read_bytes())
        for name, digest in pair["files"].items():
            self.assertEqual(local.digest(evidence/"e1-service-images"/name), digest)
        for name, ref in (("db", b01.DB), ("cache", b01.REDIS)):
            self.assertEqual(ref, pair[name]["derived"]["ref"])
            self.assertEqual(pair[name]["derived"]["counts"], {})
            self.assertEqual(ref, "sha256:" + local.digest(evidence/"e1-af77e5c"/(name+"-derived.json")))

    def test_reject_storage_drift_before_compose(self):
        rows = []
        for name, (image, user) in b01.STORAGE.items():
            config = dict(Labels={"com.docker.compose.service": name}, User=user,
                          Entrypoint=["docker-entrypoint.sh"])
            sample = dict(Id=name+"-id", Image=image, Config=config, HostConfig=dict(CapDrop=["ALL"],
                          SecurityOpt=["no-new-privileges:true"]))
            rows.append(sample)
            b01.verify_storage({"container": [sample]}, {"stage":"provisioning"})
            for change in (dict(Image="sha256:"+"0"*64), dict(Config=dict(config, User="root")),
                           dict(Config=dict(config, Entrypoint=["sh"])),
                           dict(HostConfig=dict(sample["HostConfig"], CapDrop=[]))):
                engine = Mock()
                engine.ownership.return_value = {"container": [{**sample, **change}]}
                with self.subTest(name=name, change=change), self.assertRaises(local.Blocked):
                    b01.Docker.compose(engine, dict(kind="b01", image_id="x"), dict(app_id="x"), "up")
                engine.call.assert_not_called()
        record = dict(kind="b01", stage="ready", image_id="x")
        pinned = dict(record, storage_ids={name:name+"-id" for name in b01.STORAGE})
        b01.verify_storage({"container": rows}, pinned)
        for owner, containers in ((record, rows), (record, []), (pinned, rows[:-1]),
                                  (pinned, [dict(rows[0], Id="other"), *rows[1:]])):
            engine = Mock()
            engine.ownership.return_value = {"container": containers}
            with self.assertRaises(local.Blocked):
                b01.Docker.compose(engine, owner, dict(app_id="x"), "up")
            engine.call.assert_not_called()

    def test_live_privileges(self):
        host = dict(CapDrop=["ALL"], SecurityOpt=["no-new-privileges:true"])
        sample = dict(HostConfig=host, Config={"User": "frappe"})
        b01.verify_restrictions(sample)
        for change in (dict(Privileged=True), dict(CapAdd=["SYS_ADMIN"]), dict(CapDrop=[]),
                       dict(SecurityOpt=["no-new-privileges:false"])):
            with self.subTest(change=change), self.assertRaises(local.Blocked):
                b01.verify_restrictions(dict(sample, HostConfig={**host, **change}))
        with self.assertRaises(local.Blocked):
            b01.verify_restrictions(dict(sample, Config={"User": "0:0"}))

    def test_stop_drains_worker_before_database(self):
        engine = Mock()
        names = ["frontend", "scheduler", "worker", "db", "redis-queue"]
        ids = [f"{i:064x}" for i in range(1, len(names)+1)]
        items = [dict(Id=key, State=dict(Running=True),
                      Config=dict(Labels={"com.docker.compose.service": name}))
                 for name, key in zip(names, ids)]
        engine.ownership.return_value = {"container": items}

        def stop(*args, timeout):
            self.assertEqual(args[:4], ("container", "stop", "-t", "180"))
            self.assertGreater(timeout, 180)
            for item in items:
                if item["Id"] in args[4:]:
                    item["State"]["Running"] = False

        engine.call.side_effect = stop
        local.stop(engine, {"kind": "b01"})
        self.assertEqual([list(c.args[4:]) for c in engine.call.call_args_list],
                         [ids[:2], ids[2:3], ids[3:]])
        self.assertTrue(all(not item["State"]["Running"] for item in items))

    def test_foreign_profile_refused_before_compose(self):
        for kind in ("owner", "qualification", "rehearsal"):
            engine = Mock()
            with self.assertRaises(local.Blocked):
                b01.Docker.compose(engine, dict(kind=kind, image_id="foo"), dict(app_id="foo"), "up")
            engine.call.assert_not_called()
