"""Offline rehearsal contracts. Synthetic settings, reports and hook lists only."""
from contextlib import nullcontext, redirect_stdout
from hashlib import sha256
import io
import json
from pathlib import Path
import runpy
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

HERE = Path(__file__).resolve().parent
site = runpy.run_path(str(HERE / "e1-migration-site.py"))
batch = runpy.run_path(str(HERE / "e1-res-batch-4fd3321-test.py"))
host = runpy.run_path(str(HERE / "e1-migration.py"))


class Migration(unittest.TestCase):
    def test_diagnostic_only_for_workspace_metadata(self):
        check = host["workspace_only"]
        left = dict(count=2, assignments="a", protected="p", by_type={"User":1,"Workspace":1},
                    columns=dict(name=1, creation=1, modified=1, role=1))
        right = dict(left, by_type={"User":1,"Workspace":2}, columns=dict(name=2,creation=2,modified=2,role=1))
        before = dict(contract=1, rows={"Has Role":1, "User":1})
        after = dict(contract=1, rows={"Has Role":2, "User":1})
        self.assertTrue(check(left, right, before, after))
        for bad in (dict(count=1), dict(assignments="x"), dict(protected="x"),
                    dict(by_type={"User":2,"Workspace":2}), dict(columns=dict(right["columns"], role=2))):
            self.assertFalse(check(left, dict(right, **bad), before, after))
        self.assertFalse(check(left, right, before, dict(after, contract=2)))
        self.assertFalse(check(left, right, before, dict(after, rows={"User":2,"Has Role":2})))
        with self.assertRaises(ValueError):
            host["compare"](before, after, "strict")

    def test_flow_comparison(self):
        diff = site["flow_difference"]
        doc = dict(roles=[dict(role="Flow User"), dict(role="System Manager")], for_user="", standard=1)
        self.assertIsNone(diff(doc, dict(doc, for_user=None, modified="date")))
        for roles in ([], doc["roles"][::-1], doc["roles"] * 2, [dict(role="changed"), doc["roles"][1]]):
            self.assertTrue(diff(doc, dict(doc, roles=roles)))
        self.assertTrue(diff(doc, dict(doc, standard=0)))
        self.assertTrue(diff(doc, {}))

    def test_flow_content_is_exact(self):
        diff = site["flow_difference"]
        block = dict(id="a", data=dict(text="hello", col=12))
        original = dict(content=[block])
        self.assertIsNone(diff(original, dict(content=[dict(data=block["data"], id="a")])))
        for extra in (dict(block, hidden=True), dict(block, data=dict(block["data"], extra=1))):
            self.assertEqual(diff(original, dict(content=[extra])), "Flow.content")

    def test_stable_flow_scoped(self):
        import tempfile
        fn = site["stable_flow"]
        doc = dict(name="Flow", doctype="Workspace", content="[]", roles=[dict(role="Flow User")])
        raw = json.dumps(doc).encode()
        saved = dict(doc, modified="2026-01-01")
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "flow/workspace/flow/flow.json"
            target.parent.mkdir(parents=True)
            target.write_bytes(raw)
            app = SimpleNamespace(__file__=str(Path(tmp)/"__init__.py"),
                                  get_doc=lambda *a: SimpleNamespace(as_dict=lambda: saved))
            original = lambda path: doc
            importer = SimpleNamespace(read_doc_from_file=original)
            modules = {"frappe.modules": SimpleNamespace(import_file=importer),
                       "frappe.desk.doctype.workspace.workspace": SimpleNamespace(sanitize_content=lambda x:x)}
            with patch.dict(sys.modules, modules), patch.dict(fn.__globals__, FLOW_SHA256=sha256(raw).hexdigest()):
                with self.assertRaises(RuntimeError), fn(app, {}):
                    self.assertIs(importer.read_doc_from_file(target.parent / "other.json"), doc)
                    self.assertEqual(importer.read_doc_from_file(target), saved)
                    self.assertNotIn("modified", doc)
                    saved["roles"] = []
                    importer.read_doc_from_file(target)
                self.assertIs(importer.read_doc_from_file, original)
                target.write_bytes(raw+b" ")
                with self.assertRaises(RuntimeError), fn(app, {}):
                    importer.read_doc_from_file(target)
                self.assertIs(importer.read_doc_from_file, original)

    def test_candidate_scope(self):
        old, new = ("sha256:" + c * 64 for c in "ab")
        select = host["candidate_lock"]
        self.assertIsNone(select(None, old, None))
        self.assertEqual(select(new, old, "seed"), dict(app_id=new, app_tag=new))
        self.assertEqual(select(new, old, None, copy=("copy", "project")), dict(app_id=new, app_tag=new))
        with self.assertRaises(ValueError):
            select(new, old, "seed", copy=("copy", "project"))
        with self.assertRaises(ValueError):
            host["exercise_fixture"]({}, "project", outbox="seed", candidate={"app_id":new})
        for digest, seed in ((new, None), (old, "seed"), ("app:latest", "seed"), ("", "seed")):
            with self.assertRaises(ValueError):
                select(digest, old, seed)
        for mode in ("stage", "replay"):
            with self.assertRaises(ValueError):
                host["rehearse"]("seed", {}, "project", candidate={"app_id": new}, **{mode: True})

    def test_candidate_projection(self):
        original = host["recovery"]["INVENTORY"]
        for migrated in (True, False):
            program = host["candidate_inventory"](migrated)
            compile(program, "<candidate>", "exec")
            self.assertIn(f"legacy_calls(db, values, {migrated})", program)
            self.assertEqual("api.interactions" in program, migrated)
        self.assertEqual(original, host["recovery"]["INVENTORY"])
        with patch.dict(host["recovery"], INVENTORY=""), self.assertRaises(ValueError):
            host["candidate_inventory"](True)

    def test_candidate_legacy_calls(self):
        project = site["legacy_calls"]
        db = Mock()
        name = ("name", "varchar", "NO")
        utc = ("saures_start_utc", "datetime(6)", "YES")
        db.sql.return_value = [name]
        self.assertEqual(project(db, (("one",),), False), (("one",),))
        with self.assertRaises(RuntimeError):
            project(db, (("one",),), True)
        db.sql.return_value = [name, utc, ("other",)]
        db.get_value.return_value = ("Datetime", 1, 1, 1)
        rows = (("one", None, "kept"),)
        self.assertEqual(project(db, rows, True), (("one", "kept"),))
        for values, migrated in ((rows, False), ((), True), ((("one", "changed", "kept"),), True)):
            with self.assertRaises(RuntimeError):
                project(db, values, migrated)
        db.get_value.return_value = ("Datetime", 0, 1, 1)
        with self.assertRaises(RuntimeError):
            project(db, rows, True)
        db.get_value.return_value = ("Datetime", 1, 1, 1)
        db.sql.return_value = [name, (*utc[:2], "NO")]
        with self.assertRaises(RuntimeError):
            project(db, rows, True)


    def test_seed_and_copy(self):
        owner = "a" * 64
        cfg = dict(saures_b01=1, saures_catalog_test_mode=1, saures_local_owner=owner,
                   disable_scheduler=1, pause_scheduler=1, saures_telephony_network=0,
                   saures_messenger_network=0, saures_migration_tag="qa11deadbeef",
                   saures_migration_seed=sha256(owner.encode()).hexdigest())
        validate = site["validate_profile"]
        name = "saures-test.localhost"
        for clone, who in ((False, owner), (True, "b" * 64)):
            profile = cfg | dict(saures_local_owner=who)
            validate(name, profile, who, clone)
            live = {k: v for k, v in profile.items() if not k.startswith("saures_migration_")}
            for args in ((name, profile, who, not clone), ("other.invalid", profile, who, clone),
                         (name, profile, "c" * 64, clone), (name, live, who, clone)):
                with self.assertRaises(RuntimeError):
                    validate(*args)
            for key, bad in dict(saures_b01=0, saures_catalog_test_mode=0, saures_qualification=1,
                                 pause_scheduler=0, disable_scheduler=0, saures_telephony_network=1,
                                 saures_messenger_network=1, mcp_gateway_url="", saures_migration_tag="",
                                 saures_migration_seed="").items():
                with self.subTest(clone=clone, key=key), self.assertRaises(RuntimeError):
                    validate(name, profile | {key: bad}, who, clone)

    def test_hooks_restored(self):
        original = list(site["CRM_HOOKS"])
        hooks = SimpleNamespace(after_migrate=original)
        expected = original.copy()
        expected.remove(site["REGISTER"])
        for fail in (False, True):
            outcome = self.assertRaises(LookupError) if fail else nullcontext()
            with outcome, site["local_migration_hooks"](hooks):
                self.assertEqual(hooks.after_migrate, expected)
                self.assertEqual(tuple(original), site["CRM_HOOKS"])
                if fail:
                    raise LookupError
            self.assertIs(hooks.after_migrate, original)
            self.assertEqual(tuple(original), site["CRM_HOOKS"])

    def test_unexpected_hooks(self):
        for changed in (site["CRM_HOOKS"], list(reversed(site["CRM_HOOKS"])), []):
            hooks = SimpleNamespace(after_migrate=changed)
            with self.assertRaises(RuntimeError), site["local_migration_hooks"](hooks):
                self.fail("Unexpected hook list accepted")
            self.assertIs(hooks.after_migrate, changed)

    def test_only_complete_migration_order_passes(self):
        # Use the real PY_START callbacks with synthetic hook modules.
        funcs = {}
        for path in [*site["ORDER"], site["REGISTER"]]:
            package, func = path.rsplit(".", 1)
            scope = {"__name__": package}
            exec(f"def {func}(): pass", scope)
            funcs[path] = scope[func]

        original = list(site["CRM_HOOKS"])
        hooks = SimpleNamespace(after_migrate=original)
        frappe = SimpleNamespace(__version__="16.67.1+saures.2", clear_cache=lambda: None, destroy=lambda: None)
        ops = SimpleNamespace(SITE="mock", connect=lambda: frappe, require_no_gateway=lambda _: None)
        migrate = site["migrate_copy"]
        expected = site["ORDER"]

        def run(_):
            self.assertNotIn(site["REGISTER"], hooks.after_migrate)
            for path in order:
                funcs[path]()

        modules = {"frappe": frappe, "crm": SimpleNamespace(__version__="16.10.0", hooks=hooks),
                   "frappe.migrate": SimpleNamespace(SiteMigration=lambda: SimpleNamespace(run=run))}
        with patch.dict(sys.modules, modules), patch.dict(migrate.__globals__, checked_site=lambda _: (ops, ""),
                stable_flow=lambda app, audit: nullcontext(audit.update(matched=True))):
            for order in (expected[:-1], expected[::-1], [site["REGISTER"]], expected + expected[:1], expected):
                output = io.StringIO()
                with redirect_stdout(output):
                    migrate()
                result = json.loads(output.getvalue())
                self.assertEqual(result["hooks"], order)
                self.assertEqual(result["completed"], order == expected)
                self.assertIs(hooks.after_migrate, original)
                self.assertIsNone(sys.monitoring.get_tool(sys.monitoring.PROFILER_ID))

    def test_connector_contract(self):
        check = site["check_hooks"]
        hooks = dict(denial_overrides=dict.fromkeys(range(8), True), guards=dict.fromkeys(range(3), True),
                     after_install=dict(ordered=True), after_migrate=dict(ordered=True))
        result = dict(hooks=hooks, gateway_observed=False, gateway_configured=False, counts=dict(total=0))
        check(result)
        for change in (dict(gateway_observed=True), dict(gateway_configured=True), dict(counts=dict(total=1))):
            with self.assertRaises(RuntimeError):
                check(result | change)
        for key, values in hooks.items():
            first = next(iter(values))
            invalid = [values | {first: False}]
            if key in ("denial_overrides", "guards"):
                invalid.append(values | {"extra": True})
            for bad in invalid:
                with self.subTest(key=key, bad=bad), self.assertRaises(RuntimeError):
                    check(result | dict(hooks=hooks | {key: bad}))


class Host(unittest.TestCase):
    def inventory(self):
        case = batch["Batch"]()
        self.addCleanup(case.doCleanups)
        case.setUp()
        return case

    def test_active_site_networks(self):
        case = self.inventory()
        local = host["local"]
        active = host["active_site"]
        args = case.record["image_id"], case.record["project"]
        left, right = case.resources["network"]
        duplicate = dict(left, Id="e"*64)
        with patch.object(local.Docker, "__init__", return_value=None), \
             patch.object(local.Docker, "image", lambda _, digest: {"Id": digest}), \
             patch.object(local, "read_json", return_value=case.record):
            self.assertEqual(active(*args), case.site.ids)
            for i, networks in enumerate(([], [left], [right], [left, duplicate], [left, right, duplicate])):
                with self.subTest(case=i), patch.dict(case.resources, network=networks), \
                     self.assertRaises((local.Blocked, ValueError)):
                    active(*args)

    def test_scratch_storage(self):
        case = self.inventory()
        check = host["check_storage"]
        case.record["stage"] = "provisioning"
        ids = case.record.pop("storage_ids")
        containers = [c for c in case.resources["container"] if c["Id"] in ids.values()]
        volumes = case.resources["volume"]
        network = case.resources["network"][0]
        rows = dict(container=containers, volume=volumes, network=[network])
        engine = SimpleNamespace(ownership=lambda _: rows)
        self.assertEqual(check(engine, case.record), ids)
        initial = [v for v in volumes if not v["Name"].endswith(("_sites", "_logs"))]
        with self.assertRaises(ValueError):
            check(engine, case.record, bootstrap=True)
        with patch.dict(rows, volume=initial):
            self.assertEqual(check(engine, case.record, bootstrap=True), ids)
            with self.assertRaises(ValueError):
                check(engine, case.record)
        for missing in range(len(initial)):
            with patch.dict(rows, volume=initial[:missing] + initial[missing+1:]), self.assertRaises(ValueError):
                check(engine, case.record, bootstrap=True)
        wrong = [dict(container=containers[:-1]), dict(container=case.resources["container"]),
                 dict(volume=volumes + [volumes[0]]),
                 dict(volume=volumes[1:] + [volumes[1]]), dict(network=[]),
                 dict(network=case.resources["network"]), dict(network=[dict(network, Name="other")]),
                 dict(network=[dict(network, Internal=False)]), dict(network=[dict(network, Internal=1)])]
        wrong.extend(dict(volume=volumes[:i] + volumes[i+1:]) for i in range(len(volumes)))
        for i, change in enumerate(wrong):
            with self.subTest(case=i), patch.dict(rows, change), self.assertRaises(ValueError):
                check(engine, case.record)

    def test_fixture_changes(self):
        verify = host["verify_fixture_changes"]
        fixed = ("Has Role", "File", "private/files", "public/files", "decoded_audio", "CRM Lead", "User")
        rows = {key: [1, "a"*64] for key in (*fixed, "Contact", "CRM Deal")}
        before = dict(rows=rows, contract={"guards": 3})
        after = dict(before, rows=rows | {"Contact": [3, "b"*64], "CRM Deal": [1, "b"*64]})
        verify(before, after)
        for key in fixed:
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, "Changed fixture group: " + key):
                verify(before, dict(after, rows=after["rows"] | {key: [1, "c"*64]}))

    def test_replay_copy(self):
        fixture = batch["fixture"]
        case = fixture["Fresh"]()
        self.addCleanup(case.doCleanups)
        case.setUp()
        replay = host["replay_copy"]
        archive = host["recovery"]["b01_archive"]
        source = case.record["storage_ids"]
        ids = {k: "f" + v[1:] for k, v in source.items()}
        dst = dict(project="saures-frappe-" + "c"*12)
        baseline = dict(rows={"qa_cards": [2, "a"*64]})

        def source_call(*args, **kw):
            if "SET" in args:
                self.assertNotIn("save", case.events)
                self.assertEqual(args[-4:], ("planned", "NX", "EX", "7200"))
                saved[args[-5]] = args[-4]
                return "" if fault == "set" else "OK"
            if kw.get("payload", b"").startswith(b"USE "):
                return b"b01-bin.000014 500" if fault == "gap" else b"b01-bin.000013 500"
            if "mariadb-binlog " in args[-1]:
                return fixture["REPLAY"]
            return original(*args, **kw)

        def target_call(*args, **kw):
            if "EVAL_RO" in args:
                busy = fault == "target_busy" or (fault == "late_busy" and inventory.called)
                return b"BUSY\n" if busy else b"IDLE\n"
            if args[0] == "run":
                saved["rdb"] = kw["payload"]
            if "cat" in args:
                return b"changed" if fault == "bad_rdb" else saved["rdb"]
            if "GET" in args:
                return "" if fault == "get" else saved[args[-1]]
            if b"SELECT id FROM" in kw.get("payload", b""):
                return b"1\n2\n3\n" if fault == "markers" else b"1\n2\n"

        def storage(engine, record):
            if engine is seed:
                return source
            return {} if fault == "late_storage" and inventory.called else ids

        def stop(engine, record):
            self.assertIs(engine, seed)
            for row in rows:
                row["State"].update(Status="exited", Running=False)

        def read(*args, **kw):
            _, _, parts, start, end = write.call_args.args
            if fault == "restart":
                rows[0]["State"]["StartedAt"] = "2026-12-30T00:00:00Z"
            return (parts | {"rdb": b"changed"} if fault == "archive" else parts), start, end

        cases = {"busy": "Queue or worker busy", "drift": "Changed during snapshot",
                 "set": "Redis marker not saved", "get": "Redis marker not restored", "gap": "Binlog sequence",
                 "archive": "Recovery archive mismatch", "restart": "restarted while fenced",
                 "late_busy": "Queue or worker busy", "late_storage": "Changed storage after verification",
                 "markers": "PITR marker", "bad_rdb": "RDB mismatch", "target_busy": "Queue or worker busy",
                 "data": "Changed groups: qa_cards", None: None}
        for fault, message in cases.items():
            saved = {}
            seed = case.engine(fault)
            rows = [case.rows[v] for v in source.values()]
            seed.ownership.side_effect = lambda _: dict(container=rows)
            original = seed.call.side_effect
            seed.call.side_effect = source_call
            target = Mock()
            target.inspect.return_value = {"State": {"ExitCode": 0}}
            target.ownership.return_value = dict(container=[
                dict(row, Id=ids[k], State=dict(row["State"], Status="exited", Running=False))
                for k, row in zip(source, rows)])
            target.call.side_effect = target_call
            copy = Mock(return_value=nullcontext((target, dst, ids)))
            inventory = Mock(return_value=dict(rows={"qa_cards": [2, "b"*64]}) if fault == "data" else baseline)
            emit = Mock()
            with self.subTest(fault=fault), patch.object(host["local"], "stop", stop), \
                 patch.object(archive, "write_parts") as write, patch.object(archive, "read_parts", read), \
                 patch.dict(replay.__globals__, disposable=copy, inventory=inventory, emit=emit,
                            check_storage=storage):
                outcome = self.assertRaisesRegex(ValueError, message) if message else nullcontext()
                with outcome:
                    replay(seed, case.record, fixture["LOCK"], "live", baseline, case.parts["files"],
                           "saures_test_aaaaaaaaaaaa")
                if fault in ("busy", "set", "drift", "gap", "archive", "restart"):
                    copy.assert_not_called()
                else:
                    copy.assert_called_once_with(fixture["LOCK"], "replay", {"live", case.record["project"]})
                self.assertEqual("storage_verified" in [c.args[0] for c in emit.call_args_list], fault is None)
                if not fault:
                    inventory.assert_called_once_with(target, dst, fixture["LOCK"], True)
                    readback, = (c.kwargs for c in emit.call_args_list if c.args[0] == "read_back")
                    self.assertEqual(readback["point"], dict(file="b01-bin.000013", position=500))

    def test_compare_drift(self):
        compare = host["compare"]
        before = dict(rows={"qa_cards": [2, "a"*64]}, contract={"guards": 3})
        with patch.dict(compare.__globals__, emit=lambda *a, **kw: None):
            compare(before, before.copy(), "copied")
            for change in (dict(rows={}), dict(rows={"qa_cards": [1, "a"*64]}),
                           dict(rows={"qa_cards": [2, "b"*64]}), dict(contract={"guards": 2})):
                with self.subTest(change=change), self.assertRaises(ValueError):
                    compare(before, before | change, "after_1")


if __name__ == "__main__":
    unittest.main()
