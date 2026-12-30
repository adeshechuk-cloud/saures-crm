"""Coverage is a working index. No independent verdict can originate here."""
import json
from pathlib import Path
import runpy
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
module = runpy.run_path(str(HERE / "e1-b01-matrix.py"))


class Matrix(unittest.TestCase):
    def setUp(self):
        self.catalog = json.loads((HERE / "e1-b01-coverage.json").read_bytes())["cases"]
        pairs = [dict(id=r["fr"], test=k, related=r["related"]) for k, r in self.catalog.items() if "fr" in r]
        tests = [k for k, r in self.catalog.items() if r["category"] in {"fr_at", "additional"}]
        early = [k for k, r in self.catalog.items() if r["category"] == "early_contract"]
        gate = dict(w1=pairs, test_ids=tests, early_contracts=early)
        self.candidate = {"revision": "a"*40, "tree": "b"*40, "G-E1": gate}
        self.plan = dict(revision="a"*40, tree="b"*40, cases=[dict(x, status="EVIDENCE_REQUIRED") for x in pairs],
                         early_contracts=early, additional=sorted(set(tests)-{r["test"] for r in pairs}))
        self.rows = [["a"*40, "E1", self.catalog[k].get("fr", k), "title", k, "", "code", "want", "got",
                      "NOT_TESTED", "file", "needs review", "REVIEW_PENDING"] for k in tests + early]

    def render(self):
        return module["coverage"](self.plan, self.candidate, self.rows, self.catalog)

    def test_exact_set_and_no_pass(self):
        result = self.render()
        self.assertEqual(len(result), 133)
        self.assertEqual(set(result), set(self.catalog))
        self.assertTrue(all(r["status"] == "NOT_TESTED" and r["independent"] == "REVIEW_PENDING"
                            for r in result.values()))
        self.assertIn("FR-11-10", result)
        self.assertIn("AT-01-02", result)

    def test_no_missing_or_duplicate_trace(self):
        last = self.rows.pop()
        with self.assertRaises(ValueError):
            self.render()
        self.rows.extend([last, last])
        with self.assertRaises(ValueError):
            self.render()

    def test_no_status_injection_or_changed_revision(self):
        for index, value in ((0, "f"*40), (9, "PASS"), (12, "PASS"), (4, "AT-00-00")):
            saved = self.rows[0][index]
            self.rows[0][index] = value
            with self.assertRaises(ValueError):
                self.render()
            self.rows[0][index] = saved

    def test_regression_cannot_be_swapped(self):
        self.catalog["DD-99"] = self.catalog.pop("DD-05")
        with self.assertRaises(ValueError):
            self.render()

    def test_offsite_binds_historical_cutoff_and_both_stops(self):
        old = json.loads((HERE / "e1-b01-closure-20261230.json").read_bytes())
        out = {k:old["offsite"][k] for k in ("sha256", "bytes", "snapshot", "cutoff")}
        events = old["backup"]["restore"]["events"]
        out.update(event="returned_verified", trial=True, promoted=False, parts=5, groups=24,
                   backend_http=200, queue_idle=True, copy_stopped=True, reference_stopped=True,
                   final_sequence=events[1]["final_sequence"], transactions=events[0]["transactions"],
                   live_differences=1)
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name)
            (folder/"revision").write_text("a"*40)
            (folder/"exit-status.txt").write_text("0")
            def check(**updates):
                (folder/"history.jsonl").write_text(json.dumps({**out, **updates}))
                return module["returned_check"](folder, "a"*40, old)
            self.assertEqual(check(), out)
            for updates in (dict(sha256="0"*64), dict(groups=23), dict(reference_stopped=False),
                            dict(copy_stopped=False), dict(cutoff=3), dict(final_sequence=0),
                            dict(live_differences=-1), dict(transactions=0)):
                with self.assertRaises(ValueError):
                    check(**updates)

    def test_failed_or_changed_rehearsal(self):
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name)
            (folder/"revision").write_text("a"*40)
            r = dict(event="trial_verified", trial=True, promoted=False, starts_unchanged=True, copy_stopped=True,
                     queue_idle=True, https=True, groups=24, services=8, backend_http=200, seconds=100,
                     snapshot=1000, cutoff=1080, transactions=3, final_sequence=12, journal_sha256="b"*64,
                     backup_sha256={k:"c"*64 for k in ("files", "rdb", "dump")})
            for code, updates in [(1, {}), (0, {"services":7}), (0, {"starts_unchanged":False}),
                                  (0, {"promoted":True}), (0, {"groups":23}), (0, {"cutoff":1900}),
                                  (0, {"copy_stopped":False}), (0, {"journal_sha256":"bad"}), (0, {"https":False})]:
                (folder/"exit-status.txt").write_text(str(code))
                (folder/"history.jsonl").write_text(json.dumps({**r, **updates}))
                with self.assertRaises(ValueError):
                    module["rehearsal"](folder, "a"*40)
            (folder/"history.jsonl").write_text(json.dumps(r))
            self.assertEqual(module["rehearsal"](folder,"a"*40)["groups"], 24)


if __name__ == "__main__":
    unittest.main()
