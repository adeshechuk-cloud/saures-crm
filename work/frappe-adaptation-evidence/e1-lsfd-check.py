"""Cross-check saved lsfd, B01 binary provenance, scanner findings and OBS evidence."""
from collections import Counter
import csv
import hashlib
import json
from pathlib import Path
import subprocess
import unittest

HERE = Path(__file__).resolve().parent
PREV = HERE / "e1-e62d093"
RUN = HERE / "e1-588e22e"
EVIDENCE_REV = "192cb6d69865780c23e2a9fa694461b80839ea64"


def read(filename, directory=RUN):
    return json.loads((directory / filename).read_bytes())


def hashes(filename):
    return {name: digest for digest, name in (s.split("  ", 1) for s in filename.read_text().splitlines())}


def digest(filename):
    return hashlib.sha256(filename.read_bytes()).hexdigest()


class Evidence(unittest.TestCase):
    def test_inventory(self):
        self.assertEqual(hashes(RUN / "checksums.sha256"),
                         {p.name: digest(p) for p in RUN.iterdir()
                          if p.is_file() and not p.is_symlink() and p.name != "checksums.sha256"})
        self.assertEqual(subprocess.check_output(["git", "rev-parse", "588e22e^{commit}"], cwd=HERE,
                                                 text=True).strip(), "588e22eaee0a78806e9c327d5a5f48f229ccd435")

    def test_packages(self):
        proof = read("util-provenance.json")
        self.assertEqual(proof["archive"], hashes(HERE / "e1-continuation/util-inputs.sha256")
                         ["util-linux_2.42.4.orig.tar.xz"])
        self.assertEqual(proof["image"], read("build.json", PREV)["local_build"]["image"])
        installed = read("installed.json", PREV)
        self.assertEqual(proof["dpkg"].keys(), installed.keys())
        with (PREV / "trivy.tsv").open() as stream:
            rows = list(csv.DictReader(stream, delimiter="\t"))
        with (RUN / "review.tsv").open() as stream:
            review = list(csv.DictReader(stream, delimiter="\t"))
        self.assertEqual([{k: r[k] for k in rows[0]} for r in review], rows)
        self.assertEqual([r["Source"] for r in review if r["Before"] != r["Installed"]], ["util-linux"] * 32)
        self.assertEqual(Counter(r["Severity"] for r in rows), {"CRITICAL": 1, "HIGH": 77})
        self.assertEqual(len(set(r["ID"] for r in rows)), 39)
        self.assertEqual(len(installed), 8)
        for pkg, meta in proof["dpkg"].items():
            self.assertEqual(meta, dict(source="util-linux", source_version="2.42.4-1~bpo13+saures1",
                                        version=installed[pkg]["version"]))
            hits = [r for r in rows if r["Package"] == pkg]
            self.assertEqual(sorted(r["ID"] for r in hits),
                             ["CVE-2026-76642", "CVE-2026-78408", "CVE-2026-78409", "CVE-2026-78410"])
            for row in hits:
                self.assertEqual((row["Installed"], row["Fixed"], row["Severity"]), (meta["version"], "-", "HIGH"))
        self.assertEqual(len(proof["sources"]), 43)
        self.assertEqual(len(proof["binaries"]), 5)
        for filename, binary in proof["binaries"].items():
            self.assertEqual(binary["image_sha256"], binary["staged_sha256"], filename)
            if filename.endswith(".so.1.1.0"):
                key = "lib/" + Path(filename).name.removesuffix(".1.0")
                self.assertEqual(hashes(RUN / "lsfd-inputs.sha256")[key], binary["image_sha256"])
        self.assertEqual(read("elf.json", PREV)["libxml2_sha256"],
                         read("elf.json", HERE / "e1-bb8bfde")["libxml2_sha256"])

    def test_lsfd(self):
        baseline, adjusted = (RUN / "lsfd-control.txt").read_text().split("\narm_proc_reader\n")
        self.assertIn("syscall 72\nsyscall 72\nsyscall 73\nsyscall 73", baseline)
        self.assertIn("test scripts and expectations identical", baseline)
        self.assertEqual(adjusted.count(" OK"), 7)
        self.assertNotRegex(adjusted, "SKIP|FAIL")
        base = hashes(RUN / "lsfd-build.sha256")
        release = hashes(RUN / "lsfd-inputs.sha256")
        self.assertEqual({k: v for k, v in base.items() if k.startswith("work/")},
                         {k: v for k, v in release.items() if k.startswith("work/")})
        for run in ("lsfd-build", "lsfd-inputs"):
            lines = (RUN / (run + ".txt")).read_text().splitlines()
            self.assertIn("6.1.0-59-cloud-amd64 x86_64", lines)
            self.assertTrue(any(line.startswith("uid=65534(nobody)") for line in lines))
            for filename in hashes(RUN / (run + ".sha256")):
                self.assertIn(filename + ": OK", lines)
            for case in ("directory", "symlink", "multiplexing"):
                self.assertIn(case + " status=0", lines)
            self.assertIn("all 4 sub-tests PASSED", "\n".join(lines))
            self.assertNotRegex("\n".join(lines), "SKIP|FAIL|status=[1-9]")

    def test_expat_trial(self):
        scan = read("expat-scan.json")
        self.assertEqual(scan["image"], read("util-provenance.json")["image"])
        self.assertEqual(scan["db_updated"], read("scans.json", PREV)["db_updated"])
        for state, version in (("before", "2.9.0-1~deb13u1"), ("after", "2.11.0-2~bpo13+saures1")):
            self.assertEqual(scan[state]["counts"], {"CRITICAL": 1, "HIGH": 75})
            self.assertEqual(len(scan[state]["expat"]), 5)
            for package, _, severity, installed, fixed in scan[state]["expat"]:
                self.assertEqual((package, severity, installed, fixed), ("libexpat1", "HIGH", version, "-"))
        self.assertEqual([r[1] for r in scan["before"]["expat"]], [r[1] for r in scan["after"]["expat"]])
        self.assertIn("Checks: 5556, Failed: 0", (RUN / "expat-tests.txt").read_text())

    def test_obs(self):
        obs = read("obs.json")
        collector = subprocess.check_output(
            ["git", "show", EVIDENCE_REV + ":work/frappe-adaptation-evidence/pre-stage11-obs.py"], cwd=HERE)
        self.assertEqual(obs["collector"], hashlib.sha256(collector).hexdigest())
        self.assertEqual(obs["ping"]["image"], read("util-provenance.json")["image"])
        self.assertEqual(obs["ping"]["project"], read("end.json", PREV)["project"])
        report = obs["report"]
        end = report["window_epoch"]
        self.assertEqual([x["end"] for x in obs["minutes"]], list(range(end-240, end+1, 60)))
        self.assertEqual(sum(x["requests"] for x in obs["minutes"]), 60)
        self.assertEqual(sum(x["errors_5xx"] for x in obs["minutes"]), 0)
        self.assertEqual(report["transport_errors"], 0)
        alerts = ["BACKUP_MISSING", "BINLOG_MISSING"]
        self.assertEqual(report["assessment"], dict(alerts=alerts, live=True, operation="read", readiness="READY"))
        self.assertEqual(obs["qa"]["received"]["live_window"], alerts)
        self.assertFalse(report["operator_notified"] or obs["qa"]["operator_notified"])


if __name__ == "__main__":
    unittest.main()
