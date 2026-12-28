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
