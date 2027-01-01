"""Offline regression tests for the Frappe candidate builder."""
import hashlib
import json
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import build_image as builder
import canonical_image as canonical


class CandidateTest(unittest.TestCase):
    def setUp(self):
        self.engine = Mock()
        self.engine.context = "default"
        self.engine.image.return_value = {
            "Id": canonical.FLAT_ID, "Os": "linux", "Architecture": "amd64",
            "RootFS": {"Layers": ["sha256:" + canonical.LAYER]},
        }

    def test_vfs_startup_budget_only_for_container_runs(self):
        engine = object.__new__(builder.LinuxBuilder)
        with patch.object(builder.local, "run") as run:
            for driver, command, expected in (("vfs", "run", 1080), ("vfs", "info", 180),
                                               ("overlay2", "run", 180)):
                with self.subTest(driver=driver, command=command):
                    engine.driver = driver
                    engine.call(command, timeout=180)
                    run.assert_called_with(["docker", "--context", "default", command],
                                           timeout=expected)

    def test_remote_context_refused(self):
        for context, endpoint in (("default", "tcp://example.invalid"),
                                  ("other", "unix:///var/run/docker.sock")):
            with self.subTest(context=context), self.assertRaises(ValueError):
                builder.require_local(context, endpoint)

    def test_override_refused_before_docker(self):
        with patch.dict("os.environ", {"BUILDKIT_HOST": "tcp://example.invalid"}), \
                patch.object(builder.local, "run") as run, self.assertRaises(ValueError):
            builder.LinuxBuilder()
        run.assert_not_called()

    def test_flat_id_and_layers(self):
        canonical.verify_base(self.engine.image())
        for key, value in (("Id", "other"), ("RootFS", {"Layers": []}), ("Architecture", "arm64")):
            with self.subTest(key=key), self.assertRaises(ValueError):
                canonical.verify_base({**self.engine.image(), key: value})

    def test_reject_config(self):
        with self.assertRaises(ValueError):
            canonical.flat_config(b"{}")

    def test_archive_matches_content_and_preserves_runtime(self):
        data = canonical.encode({"history": [{}], "config": {"User": "frappe"}})
        with tempfile.TemporaryDirectory() as work, \
                patch.object(canonical, "CONFIG", hashlib.sha256(data).hexdigest()), \
                patch.object(canonical, "LAYER", hashlib.sha256(b"layer").hexdigest()):
            folder = Path(work)
            (folder / "config.json").write_bytes(data)
            (folder / "root.tar").write_bytes(b"bad")
            with self.assertRaises(ValueError):
                canonical.pack(folder)
            self.assertFalse((folder / "base.tar").exists())
            (folder / "root.tar").write_bytes(b"layer")
            image = canonical.pack(folder)
            with tarfile.open(folder / "base.tar") as archive:
                manifest, = json.load(archive.extractfile("manifest.json"))
                self.assertEqual(manifest["RepoTags"], [])
                config = archive.extractfile(manifest["Config"]).read()
                self.assertEqual(image, "sha256:" + hashlib.sha256(config).hexdigest())
                self.assertEqual(json.loads(config)["config"], {"User": "frappe"})
                self.assertNotIn("history", json.loads(config))
                self.assertEqual(archive.extractfile("layer.tar").read(), b"layer")

    def test_repeat_runs_twice(self):
        with patch.object(builder, "build_once", return_value=self.result_for()) as run:
            builder.repeat_build(self.engine, "rev", True, True)
            self.assertEqual(run.call_count, 2)

    @staticmethod
    def result_for(source="source", image="image"):
        return {"local_build": {"source_sha256": source, "image": image}}

    def test_drift_rejected(self):
        for result in (self.result_for(source="other"), self.result_for(image="other")):
            with self.subTest(result=result), patch.object(
                    builder, "build_once", side_effect=[self.result_for(), result]
            ), self.assertRaises(ValueError):
                builder.repeat_build(self.engine, "rev", False, True)

    def test_single_build_is_offline_and_verified(self):
        def fake_build(*args, **kwargs):
            Path(args[args.index("--iidfile") + 1]).write_text("image")

        self.engine.call.side_effect = fake_build
        with patch.object(builder.gate, "collect", return_value={}), \
                patch.object(builder.gate, "stage", return_value={}), \
                patch.object(builder.local, "source_hash", return_value="source"), \
                patch.object(builder.gate, "verify_candidate") as verify:
            builder.build_once(self.engine, "rev", "base")
        args = self.engine.call.call_args.args
        self.assertIn("--no-cache", args)
        self.assertIn("--pull=false", args)
        self.assertEqual(args[args.index("--network") + 1], "none")
        verify.assert_called_once_with(self.engine, "image", "base", "rev", "source", {"inputs_sha256": {}})

    def test_staging_drift_stops_before_build(self):
        with patch.object(builder.gate, "collect", return_value={}), \
                patch.object(builder.gate, "stage", return_value={}), \
                patch.object(builder.local, "source_hash", side_effect=["before", "after"]), \
                self.assertRaises(ValueError):
            builder.build_once(self.engine, "rev", "base")
        self.engine.call.assert_not_called()

    def test_require_exact_crm_release(self):
        for changed in ({"crm": "16.10.1"}, {"frappe": "16.67.1"}, {"verified_files": 1263}):
            meta = {"crm": "16.10.0", "frappe": "16.67.1+saures.2", "verified_files": 1264}
            self.engine.call.return_value = json.dumps({**meta, **changed})
            with self.subTest(changed=changed), self.assertRaisesRegex(ValueError, "upstream version"):
                builder.gate.verify_candidate(
                    self.engine, "sha256:" + "1" * 64, "base", "rev", "source", {}
                )

    def test_checks_run_only_in_isolated_candidate(self):
        self.engine.call.side_effect = [
            json.dumps({"crm": "16.10.0", "frappe": "16.67.1+saures.2", "verified_files": 1264}),
            "", '{"passed": 1, "skipped": 0}',
        ]
        image = "sha256:" + "1" * 64
        with patch.object(builder.gate, "checkout", return_value="tree"), \
                patch.object(builder.local, "source_hash", return_value="source"):
            result = builder.gate.verify_candidate(
                self.engine, image, "base", "rev", "source", {"tree": "tree"}
            )
        self.assertFalse(result["local_build"]["site_started"])
        self.assertEqual(self.engine.call.call_count, 3)
        for call in self.engine.call.call_args_list:
            self.assertIn(image, call.args)
            for flag, value in (("--network", "none"), ("--pull", "never"), ("--user", "frappe")):
                self.assertEqual(call.args[call.args.index(flag) + 1], value)
