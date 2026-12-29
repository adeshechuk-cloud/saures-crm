"""Offline B01 overlay regression checks, without a running Docker engine."""
import json
import os
import subprocess
import tempfile
import unittest
from unittest.mock import Mock

import b01
import local


class B01(unittest.TestCase):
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
            if name in b01.SERVICES or name == "ops":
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
