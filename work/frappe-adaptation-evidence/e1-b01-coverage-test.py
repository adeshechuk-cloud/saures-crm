"""Rebuild the local B01 planning matrix. No CI, trial results or gate approval."""
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import sys
import unittest

from openpyxl import load_workbook

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "SAURES-CRM-frappe/gates"))
import check
import e1
import e1_review
import spec_trace

REVIEWED = "86acf21bed60b7c3b0a35c08e62fd79e655787da"
REPORT = "work/frappe-adaptation-evidence/e1-b01-18811-20261230.json"
VOLUME = "docs/spec/2.2.2-tech/01_Описание_архитектура_испытания_E0.md"
REGISTER = "docs/spec/2.2.2-tech/04_Реестры.xlsx"
MAPPING = ["docs/spec/trace-222.tsv", "docs/spec/dependency-222.json",
           *["SAURES-CRM-frappe/gates/" + name for name in ("check.py", "e1.py", "e1_review.py")]]


def read(path):
    return json.loads(path.read_bytes(), object_pairs_hook=e1_review.unique_keys)


class Coverage(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        check.baseline()
        cls.matrix = read(HERE / "e1-b01-coverage.json")
        cls.report = read(check.ROOT / REPORT)
        revision = cls.report["source"]
        scope, tests = check.required_gate_evidence(check.E1)
        graph = read(check.SPEC / "dependency-222.json")
        cls.gate = dict(w1=check.trace(graph, scope, tests), test_ids=tests + ["RES-02", "SEC-01", "OBS-01"],
                        early_contracts=sorted(e1.EARLY), blockers=read(check.GATES / "blockers.json")[check.E1])
        cls.plan = e1.plan({"revision": revision, "tree": check.git("rev-parse", revision + "^{tree}"),
                            "baseline_sha256": check.PINNED_BASELINE_HASH, check.E1: cls.gate})
        cls.related = {key for row in cls.plan["cases"] for key in row["related"]}

    def test_pinned_sources(self):
        plan = self.plan
        digest = sha256((json.dumps(plan, indent=2, ensure_ascii=False) + "\n").encode()).hexdigest()
        self.assertEqual(self.report["plan"]["revision"], plan["revision"])
        self.assertEqual(self.report["plan"]["source"], digest)
        self.assertEqual(check.git("diff", "--name-only", REVIEWED, "--", REPORT), "")
        self.assertEqual(check.git("diff", "--name-only", plan["revision"], "--", *MAPPING, VOLUME, REGISTER), "")
        self.assertEqual(self.matrix["source"], dict(
            plan_revision=plan["revision"], plan_tree=plan["tree"], plan_sha256=digest,
            plan_reference=REPORT + "#/plan/source", image=self.report["image"], reviewed_revision=REVIEWED,
            reviewed_tree=check.git("rev-parse", REVIEWED + "^{tree}"), baseline_sha256=plan["baseline_sha256"],
            volume=VOLUME, register=REGISTER, mapping_sha256={k: check.digest(check.ROOT/k) for k in MAPPING}))
        for path, content in spec_trace.generate().items():
            self.assertEqual(path.read_bytes(), content.encode(), path.name)

    def test_every_case_and_link(self):
        book = load_workbook(check.ROOT / REGISTER, read_only=True, data_only=True)
        try:
            requirements = {r["ID"]: r for r in spec_trace.registry(book["FR_SUP"])}
            related = {r["Тест"]: r for r in spec_trace.registry(book["DD_OWN"])}
        finally:
            book.close()
        expected = {}
        for case in self.plan["cases"]:
            item = requirements[case["id"]]
            self.assertEqual(item["AT"], case["test"])
            expected[case["test"]] = dict(category="fr_at", fr=case["id"], title=item["Название"],
                                          package=case["package"], requires=case["requires"], related=case["related"])
        for key in e1.EARLY:
            expected[key] = dict(category="early_contract", title=requirements[key]["Название"],
                                 full_acceptance=requirements[key]["Этап"])
        for key in self.related:
            expected[key] = dict(category="additional" if key in e1.SPECIAL else "related_regression",
                                 expected=related[key]["Ожидаемый результат"],
                                 full_acceptance=related[key]["Этап полной приёмки"])
        for line_no, line in enumerate((check.ROOT / VOLUME).read_text().splitlines(), 1):
            if line.startswith("| "):
                cells = [c.strip() for c in line.strip("|").split("|")]
                key = cells[0].split(" ")[0]
                if key in e1.SPECIAL and key not in expected:
                    expected[key] = dict(category="additional", title=cells[1], source_line=line_no)
        self.assertEqual(self.matrix["cases"].keys(), expected.keys())
        for key, row in expected.items():
            with self.subTest(key=key):
                self.assertEqual(self.matrix["cases"][key], dict(row, status="EVIDENCE_REQUIRED"))

    def test_unique_scope(self):
        rows = self.plan["cases"]
        counts = Counter(case["category"] for case in self.matrix["cases"].values())
        self.assertEqual(counts, dict(fr_at=85, additional=10, early_contract=5, related_regression=33))
        self.assertEqual(sum(len(row["related"]) for row in rows), 448)
        self.assertEqual(self.matrix["categories"].keys(), counts.keys())
        self.assertEqual(self.matrix["counts"], dict(
            unique_ids=len(self.matrix["cases"]), by_category=counts,
            w1_dependencies=sum(len(row["requires"]) for row in rows), related_ids=len(self.related),
            also_additional=sorted(e1.SPECIAL & self.related)))
        self.assertEqual((self.matrix["counts"]["unique_ids"], self.matrix["counts"]["w1_dependencies"],
                          len(self.related), self.related & e1.SPECIAL), (133, 151, 34, {"OWN-11"}))

    def test_plan_cannot_grant_pass(self):
        m = self.matrix
        self.assertEqual((m["stage"], m["port"], m["scope"]), ("5.1", 18811, check.E1))
        self.assertEqual((m["status"], m["review"]), ("OPEN", "REVIEW_PENDING"))
        for key in ("outstanding", "foundation"):
            self.assertEqual(m[key], self.plan[key])
        for key in ("promotion_allowed", "deployment_allowed", "import_allowed"):
            self.assertIs(m[key], False)
        false_pass = {key: dict(row, status="PASS") for key, row in m["cases"].items()}
        for cases in (m["cases"], false_pass):
            with self.assertRaisesRegex(ValueError, "Missing postcondition"):
                e1_review.coverage({check.E1: self.gate}, cases, {})


if __name__ == "__main__":
    unittest.main()
