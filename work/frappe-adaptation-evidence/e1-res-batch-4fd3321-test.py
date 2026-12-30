"""Compare per-object and per-kind inspections with no Docker, site or network."""
import json
from pathlib import Path
import runpy
import unittest
from unittest.mock import patch


fixture = runpy.run_path(str(Path(__file__).with_name("e1-res-fresh-test.py")))
backup = fixture["backup"]
Docker = fixture["recovery"]["BackupDocker"]
local, b01 = fixture["local"], fixture["b01"]
PROJECT = fixture["PROJECT"]


class Batch(unittest.TestCase):
    def setUp(self):
        self.site = fixture["Fresh"]()
        self.addCleanup(self.site.doCleanups)
        self.site.setUp()
        self.commands = self.site.engine()
        self.record = self.site.record
        self.record.update(subnet="172.16.1.0/24", ingress_subnet="172.16.2.0/24")
        labels = {local.LABEL: self.record["token"], "com.docker.compose.project": PROJECT}
        # The old CLI lists 12 hex digits. Give the comparison case unique prefixes.
        for name, cid in list(self.site.ids.items()):
            ident = cid[-12:] + cid[:-12]
            self.site.ids[name] = ident
            row = self.site.rows[ident] = self.site.rows.pop(cid)
            row.update(Id=ident, Name=f"/{PROJECT}-{name}-1")
            row["Config"]["Labels"].update(labels)
        self.record["storage_ids"] = {k: self.site.ids[k] for k in b01.STORAGE}
        self.resources = {
            "container": list(self.site.rows.values()),
            "volume": [dict(Name=PROJECT+"_"+name, Labels=labels.copy())
                       for name in ("sites", "logs", "db-data", "db-secret", "redis-queue")],
            "network": [dict(Name=PROJECT+"_"+role, Id=str(i)*64, Internal=role == "local",
                             Labels=labels | {"com.docker.compose.network": role},
                             IPAM={"Config": [{"Subnet": f"172.16.{i}.0/24"}]})
                        for i, role in enumerate(("local", "ingress"), 1)],
        }
        self.engine = Docker.__new__(Docker)
        self.engine.directory = self.site.folder
        self.tick = self.now = 0
        self.collision = None
        self.cli = self.enterContext(patch.object(local.Docker, "call", side_effect=self.command))
        self.enterContext(patch.object(local, "safe_env", return_value={}))
        self.enterContext(patch.dict(backup.__globals__, monotonic=lambda: self.now))

    def command(self, *args, **kw):
        self.now += self.tick
        if args[0] == "compose":
            return self.commands.compose(self.record, fixture["LOCK"], *args[args.index("run"):], **kw)
        if args[0] in ("exec", "start", "stop"):
            return self.commands.call(*args, **kw)
        kind = "container" if args[0] == "ps" else args[0]
        rows = self.resources[kind]
        if args[1] == "inspect":
            found = [row for row in rows for key in args[2:]
                     if (row["Name"] == key if kind == "volume" else row["Id"].startswith(key))]
            return json.dumps(found[::-1])  # Order is not identity.
        if "label=com.docker.compose.project="+PROJECT not in args:
            names = [row["Name"].lstrip("/") for row in rows]
            if self.collision == kind:
                names.append(PROJECT+"_foreign")
            return "\n".join(names)
        if kind == "volume":
            self.assertEqual(args[-1], "{{.Name}}")
            return "\n".join(row["Name"] for row in rows)
        self.assertEqual(args[-1], "{{.ID}}")
        width = 64 if "--no-trunc" in args else 12
        return "\n".join(row["Id"][:width] for row in rows)

    def test_same_inventory_and_fewer_calls(self):
        with patch.object(Docker, "resource_list", local.Docker.resource_list):
            old = local.Docker.ownership(self.engine, self.record)
        self.assertEqual(self.cli.call_count, 21)
        self.cli.reset_mock()
        current = self.engine.ownership(self.record)
        self.assertEqual(current, old)
        self.assertEqual(b01.verify_inventory(current, self.record), self.site.ids)
        self.assertEqual(self.cli.call_count, 9)
        self.assertEqual([len(c.args)-2 for c in self.cli.call_args_list if c.args[1] == "inspect"], [8, 5, 2])

    def test_guardrails_remain_active(self):
        with self.assertRaises(local.Blocked):
            self.engine.ownership(self.record, fresh=True)
        for kind, rows in self.resources.items():
            with self.subTest(kind=kind):
                self.collision = kind
                with self.assertRaisesRegex(local.Blocked, "name collision"):
                    self.engine.ownership(self.record)
                self.collision = None
                owner = rows[0]["Config"] if kind == "container" else rows[0]
                with patch.dict(owner["Labels"], {local.LABEL: "b"*64}), self.assertRaisesRegex(local.Blocked, "foreign"):
                    self.engine.ownership(self.record)
        with patch.dict(self.resources["network"][0], Internal=False), self.assertRaisesRegex(local.Blocked, "network"):
            self.engine.ownership(self.record)

    def test_require_complete_compose_inventory_before_stop(self):
        volumes, networks = self.resources["volume"], self.resources["network"]
        extra = dict(volumes[0], Name=PROJECT + "_extra")
        duplicate = dict(networks[0], Id="e"*64)
        invalid = [
            ("volume", []), ("volume", volumes + [extra]), ("volume", [extra] + volumes[1:]),
            ("network", []), ("network", networks + [duplicate]), ("network", [networks[0], duplicate]),
            ("network", [dict(networks[0], Name=networks[1]["Name"]), dict(networks[1], Name=networks[0]["Name"])]),
        ]
        for kind in ("volume", "network"):
            rows = self.resources[kind]
            invalid.extend((kind, rows[:i] + rows[i+1:]) for i in range(len(rows)))
        for i, flag in ((0, "false"), (0, 1), (1, 0), (1, None)):
            rows = networks.copy()
            rows[i] = dict(rows[i], Internal=flag)
            invalid.append(("network", rows))
        with patch.object(fixture["archive"], "publish_backup") as publish:
            for n, (kind, rows) in enumerate(invalid):
                with self.subTest(case=n, kind=kind), patch.dict(self.resources, {kind: rows}):
                    with self.assertRaises(local.Blocked):
                        backup(self.engine, self.record, fixture["LOCK"])
                    self.assertNotIn("stop", self.site.events)
                    publish.assert_not_called()
        with patch.dict(self.resources, {kind: [] for kind in self.resources}):
            self.assertEqual(self.engine.ownership(self.record, fresh=True), self.resources)

    def test_equal_prefixes_always_use_full_ids(self):
        for kind in ("container", "network"):
            rows = self.resources[kind]
            rows[1]["Id"] = rows[0]["Id"][:12] + "e"*52
            self.assertEqual(self.engine.resource_list(kind, PROJECT), rows)
            self.assertIn("--no-trunc", self.cli.call_args_list[-2].args)
            self.assertEqual(list(self.cli.call_args.args[2:]), [row["Id"] for row in rows])

    def test_untrusted_selectors_never_reach_inspect(self):
        for kind in self.resources:
            with patch.object(self.engine, "call", return_value="") as call:
                self.assertEqual(self.engine.resource_list(kind, PROJECT), [])
                self.assertEqual(call.call_count, 1)
            key = PROJECT+"_sites" if kind == "volume" else "a"*64
            invalid = ["--help", "../other", key+"\n"+key, key+"\n\n"+key+"b"]
            if kind != "volume":
                invalid.extend([key[:12], key[:12]+"\n"+key, "z"*64])
            for listed in invalid:
                with self.subTest(kind=kind, listed=listed), patch.object(self.engine, "call", return_value=listed) as call:
                    with self.assertRaises(local.Blocked):
                        self.engine.resource_list(kind, PROJECT)
                    self.assertEqual(call.call_count, 1)

    def test_inspection_must_be_an_exact_bijection(self):
        for kind in self.resources:
            field = "Name" if kind == "volume" else "Id"
            a, b = (row[field] for row in self.resources[kind][:2])
            left, right = {field:a}, {field:b}
            bad = [None, {}, [], [left], [left, right, left], [left, left], [left, None],
                   [left, {field:[]}], [left, {field:b[:-1]}], [left, {field:"f"*64}]]
            duplicate = '[{"%s":"other","%s":"%s"},%s]' % (field, field, a, json.dumps(right))
            for reply in [*(json.dumps(v) for v in bad), duplicate, "{", local.Blocked("timeout")]:
                with self.subTest(kind=kind, reply=reply), patch.object(self.engine, "call", side_effect=[a+"\n"+b, reply]):
                    with self.assertRaises(local.Blocked):
                        self.engine.resource_list(kind, PROJECT)

    def test_same_budget_for_preflight_and_complete_return(self):
        # One simulated second per CLI invocation. Only the batched run fits.
        self.tick = 1
        with patch.object(Docker, "resource_list", local.Docker.resource_list), self.assertRaisesRegex(
                local.Blocked, "budget expired"):
            backup(self.engine, self.record, fixture["LOCK"])
        self.assertEqual(self.now, 45)
        self.assertNotIn("stop", self.site.events)
        self.now = 0
        self.cli.reset_mock()
        with patch.object(fixture["archive"], "publish_backup", return_value="synthetic") as publish:
            result = backup(self.engine, self.record, fixture["LOCK"])
        self.assertTrue(result["read_back"])
        self.assertLess(result["source_return_s"], 180)
        self.assertTrue(all(row["State"]["Running"] for row in self.site.rows.values()))
        self.site.ping.assert_called_once()
        publish.assert_called_once()
        self.assertEqual(sum(c.args[1] == "inspect" for c in self.cli.call_args_list), 30)


if __name__ == "__main__":
    unittest.main(verbosity=2)
