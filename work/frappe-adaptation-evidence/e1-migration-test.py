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
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
site = runpy.run_path(str(HERE / "e1-migration-site.py"))
batch = runpy.run_path(str(HERE / "e1-res-batch-4fd3321-test.py"))
host = runpy.run_path(str(HERE / "e1-migration.py"))


class Migration(unittest.TestCase):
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
        with patch.dict(sys.modules, modules), patch.dict(migrate.__globals__, checked_site=lambda _: (ops, "")):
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
