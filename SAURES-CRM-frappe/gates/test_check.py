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


class FoundationTests(unittest.TestCase):
    def setUp(self):
        self.graph = json.loads((check.SPEC / "dependency-222.json").read_text())
        self.docs = [(check.GATES / name).read_text(encoding="utf-8") for name in
                     ("foundation.md", "design.md", "access.md", "owner.md")]
        wbs = check.inventory(self.graph)
        self.scopes = set(wbs["packages"]) | set(wbs["support"])

    def test_inventory(self):
        self.assertEqual(set(check.SOURCES), set(check.required_gate_evidence(check.E0)[0]))
        self.assertEqual(len(check.decisions(*self.docs, self.scopes)), 33)
        self.graph["package_membership"]["W1.1"].pop()
        with self.assertRaises(ValueError):
            check.inventory(self.graph)

    def test_no_missing_duplicate_reclassified_or_promoted_controls(self):
        for i, original, replacement in [
            (0, "| E0-01 |", "| E0-02 |"), (0, "| E0-06 |", "| removed |"),
            (0, "E0-19 | Ф", "E0-19 | Т"), (0, "BLOCKED_EXTERNAL", "VERIFIED_EXTERNAL"),
            (0, "PROPOSED", "ACCEPTED_OWNER"), (0, "ACCEPTED_OWNER", "OPEN"),
            (0, "W1.1", "W9.9"), (1, "## ADR-03", "## ADR-02"),
            (2, "## Поля", "## missing"), (3, "E0-17", "missing"),
        ]:
            docs = self.docs.copy()
            docs[i] = docs[i].replace(original, replacement)
            with self.subTest(original=original), self.assertRaises(ValueError):
                check.decisions(*docs, self.scopes)

    def test_limited_owner_approval(self):
        register = check.decisions(*self.docs, self.scopes)
        self.assertEqual({k for k, v in register.items() if v["status"] == "ACCEPTED_OWNER"},
                         {"E0-01", "E0-25", "E0-33"})
        self.assertEqual(register["E0-17"]["status"], "PROPOSED")
        self.assertIn("локальный", register["E0-17"]["owner_record"]["scope"])
        for i, old, new in [
            (0, "E0-25 | В | ACCEPTED_OWNER", "E0-25 | В | OPEN"),
            (0, "E0-17 | В | PROPOSED", "E0-17 | В | ACCEPTED_OWNER"),
            (0, "E0-10 | Т | PROPOSED", "E0-10 | Т | ACCEPTED_OWNER"),
            (3, "Только текущий локальный контур", "Все контуры"),
            (3, "RPO ≤ 15", "RPO ≤ 30"), (3, "MariaDB", "PostgreSQL"),
        ]:
            docs = self.docs.copy()
            docs[i] = docs[i].replace(old, new)
            with self.subTest(old=old), self.assertRaises(ValueError):
                check.decisions(*docs, self.scopes)
        with self.assertRaises(ValueError):
            check.owner_limits(self.docs[-1] * 2)

    def test_dd53_design(self):
        import dd53
        for size in dd53.PROFILES:
            plan = dd53.plan(size)
            self.assertEqual(plan, dd53.plan(size))
            self.assertLess(plan["zero_error_upper_95"], 0.005)
            for kind in dd53.CLASSES:
                self.assertEqual(plan["counts"]["holdout"][kind], {"true": 300, "hard": size})
            seen = set()
            tokens, outcomes = {}, {}
            for split, kind, family, label, a, b in dd53.pairs(size):
                signal = next(k for k in a if k != "title")
                self.assertEqual(a[signal], b[signal])
                self.assertNotIn(a[signal], seen)
                seen.add(a[signal])
                match = a["title"].casefold() == b["title"].casefold()
                outcomes.setdefault((split, kind, label), set()).add(match)
                for side, item in enumerate((a, b)):
                    tokens.setdefault((split, kind, side, label), set()).add(item["title"].split()[-1].upper())
            self.assertTrue(all(values == {False, True} for values in outcomes.values()))
            self.assertTrue(all(values == set(dd53.SUFFIXES) for values in tokens.values()))
            self.assertEqual(len(seen), 10000 + 4 * (300 + size))
        with self.assertRaises(ValueError):
            dd53.plan(1)
