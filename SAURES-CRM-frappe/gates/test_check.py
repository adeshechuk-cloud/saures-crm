import json
import unittest
from unittest.mock import patch

import check


class EvidenceTests(unittest.TestCase):
    def test_exact_checkout_only(self):
        rev = "a" * 40
        valid = [rev, check.BRANCH, f"https://github.com/{check.REPO}.git", "", "t"]
        for index, wrong in enumerate(["b"*40, "release-candidate", "https://example.org/repo", " M app"]):
            observed = valid.copy()
            observed[index] = wrong
            with self.subTest(index=index), patch.object(check, "git", side_effect=observed):
                with self.assertRaises(ValueError):
                    check.checkout(rev)

    def test_graph(self):
        check.baseline()
        graph = json.loads((check.SPEC / "dependency-222.json").read_text())
        scope, tests = check.required_gate_evidence(check.E1)
        self.assertEqual(len(check.trace(graph, scope, tests)), 85)
        with self.assertRaises(ValueError):
            check.trace(graph, scope, [])
        for dependencies in [[scope[0]], ["unknown"]]:
            graph["individual_w1_contract_edges"][scope[0]] = dependencies
            with self.assertRaises(ValueError):
                check.trace(graph, scope, tests)

    def test_no_local_authorization(self):
        for gate in (check.E0, check.E1):
            with patch.object(check, "collect", return_value={"promotion_allowed": True}), \
                    patch("sys.argv", ["check", "--revision", "a"*40, "--require-gate", gate]), \
                    patch("builtins.print"):
                self.assertEqual(check.main(), 2)


class BuildBoundaryTests(unittest.TestCase):
    def test_external_builders_rejected(self):
        import build
        for key in ("BUILDX_BUILDER", "BUILDKIT_HOST", "BUILDX_CONFIG"):
            with patch.dict("os.environ", {key: "remote"}, clear=True), patch.object(build.local, "Docker") as docker:
                with self.assertRaises(ValueError):
                    build.local_builder()
                docker.assert_not_called()
        with patch.dict("os.environ", {}, clear=True), patch.object(build.local, "Docker") as docker:
            engine = docker.return_value
            engine.context = "desktop-linux"
            for driver, endpoint in (("remote", "desktop-linux"), ("docker", "external")):
                engine.call.return_value = f"Driver: {driver}\nEndpoint: {endpoint}"
                with self.assertRaises(ValueError):
                    build.local_builder()
            engine.call.return_value = "Driver: docker\nEndpoint: desktop-linux"
            self.assertIs(build.local_builder(), engine)

    def test_verify_copied_bytes(self):
        import build
        import hashlib
        import tempfile
        with tempfile.TemporaryDirectory() as work:
            folder = check.Path(work) / "stage"
            source = check.Path(work) / "input"
            source.write_bytes(b"synthetic")
            expected = hashlib.sha256(json.dumps({"infra/file": build.local.digest(source)}).encode()).hexdigest()
            with patch.object(build.local, "input_files", return_value={"infra/file": source}), \
                    patch.object(build, "git", return_value=""):
                build.stage(folder, expected)
                with patch.object(build.shutil, "copyfile", side_effect=lambda src, dest: dest.write_bytes(b"wrong")):
                    with self.assertRaisesRegex(ValueError, "Staged build input mismatch"):
                        build.stage(folder, expected)
