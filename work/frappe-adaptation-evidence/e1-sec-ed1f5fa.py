"""Offline component coverage. Reads existing reports and optionally checks cached artifacts."""
from collections import Counter
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import re
import runpy
import subprocess
import sys
import tarfile

if not __debug__:
    raise SystemExit("Assertions required")

HERE = Path(__file__).resolve().parent
INFRA = HERE.parents[1] / "SAURES-CRM-frappe/infra"
CACHE = Path.home() / ".cache/saures-bc1b"
RUN = runpy.run_path(str(HERE / "e1-lastlog-check.py"))
XML = runpy.run_path(str(HERE / "e1-xml-chain.py"))
BASE = "ed1f5faa94404c45031f4b3e9ae14031068f5559"
PACKAGES = "bsdutils libblkid1 libmount1 libsmartcols1 libuuid1 login util-linux".split()
UTIL_IDS = ("76642", "78408", "78409", "78410")
XML_IDS = ("6653", "74860", "86138", "86140", "86142", "86143", "86144")


def scope(rows):
    expected = Counter((p, "CVE-2026-" + n) for p in PACKAGES for n in UTIL_IDS)
    expected.update(("libxml2", "CVE-2026-" + n) for n in XML_IDS)
    selected = [r for r in rows if r[2] in {*PACKAGES, "libxml2", "liblastlog2-2"}]
    assert Counter((r[2], r[3]) for r in selected) == expected
    for kind, level, _, cve, _, fixed in selected:
        assert kind == "debian" and fixed == "-"
        assert level == ("CRITICAL" if cve == "CVE-2026-6653" else "HIGH")
    return selected


def archived():
    app = RUN["security"]()["app"]
    read = RUN["read"]
    build, vendor, elf, runtime = map(read, ("build", "vendor", "elf", "runtime"))
    assert app == vendor["image"] == runtime["image"] and vendor["security_verdict"] is None
    assert RUN["git"]("diff", "--name-only", RUN["REV"], BASE, "--", "SAURES-CRM-frappe") == b""
    assert elf["libxml2_sha256"] + "  /lib/x86_64-linux-gnu/libxml2.so.2" in vendor["stdout"]
    assert vendor["probe_sha256"] + "  ./testrecurse" in vendor["stdout"]
    assert vendor["stdout"][-1] == "Total 9 tests, no errors"
    assert runtime["binaries"]["mount"] == "absent" and runtime["binaries"]["nsenter"] == "present"
    rows = scope(RUN["checks"]["rows"](RUN["NEW"]))
    packages = {}
    for _, _, name, _, version, _ in rows:
        prefix = "xml" if name == "libxml2" else "util"
        deb = name + "_" + version.split(":")[-1] + "_amd64.deb"
        digest = build["pinned_packages"][f"infra/{prefix}-patches/{deb}"]
        assert f"{digest}  {deb}" in (INFRA / (prefix + "-patches.lock")).read_text().splitlines()
        assert packages.setdefault(name, digest) == digest
    return {"base": BASE, "candidate": RUN["REV"], "image": app, "rows": len(rows),
            "critical": 1, "high": 34, "unique_cves": 11, "deb_sha256": packages,
            "libxml2_elf": elf["libxml2_sha256"], "security_verdict": None}


def cached(result):
    read, checked = RUN["read"], XML["checked"]
    raw = INFRA / ".runtime/rerun-f54cffe"
    RUN["security"](raw)
    assert RUN["dependencies"]((raw / "dep.log").read_text(), RUN["checks"]["rows"](RUN["NEW"])) == (
        RUN["NEW"] / "dependencies.tsv").read_text()
    scan = json.loads(checked(raw / "app-scan.json", read("scans")["image"]["app"]["sha256"]))
    os_result, = [s for s in scan["Results"] if s["Type"] == "debian"]
    pkgs = {p["Name"]: p for p in os_result["Packages"]}
    assert len(pkgs) == len(os_result["Packages"]) == 261
    assert {k for k, p in pkgs.items() if p["SrcName"] in ("libxml2", "util-linux")} == set(result["deb_sha256"])
    assert "python3-libxml2" not in pkgs
    for hit in os_result["Vulnerabilities"]:
        if hit["PkgName"] in result["deb_sha256"]:
            assert hit["PkgIdentifier"] == pkgs[hit["PkgName"]]["Identifier"]
            assert hit["Status"] == "affected" and not hit.get("FixedVersion")
    info, = (CACHE / "seventh/deb").glob("util-linux_*.buildinfo")
    for key, digest in read("build")["pinned_packages"].items():
        name = Path(key).name.split("_")[0]
        if name not in result["deb_sha256"]:
            continue
        assert digest == result["deb_sha256"][name]
        deb = INFRA / ".runtime" / Path(key).relative_to("infra")
        data = checked(deb, digest)
        control = XML["member"](subprocess.check_output(["ar", "-p", str(deb), "control.tar.xz"]), "./control")
        fields = dict(re.findall(r"^(\S+): (.*)$", control.decode(), re.M))
        p = pkgs[name]
        assert fields["Package"] == name and fields["Architecture"] == "amd64"
        assert fields.get("Source", name).split()[0] == p["SrcName"]
        version = (str(p["Epoch"]) + ":" if p.get("Epoch") else "") + p["Version"] + "-" + p["Release"]
        assert fields["Version"] == version
        if name == "libxml2":
            payload = subprocess.check_output(["ar", "-p", str(deb), "data.tar.xz"])
            elf = XML["member"](payload, "./usr/lib/x86_64-linux-gnu/libxml2.so.2.9.14")
            assert sha256(elf).hexdigest() == result["libxml2_elf"]
            with tarfile.open(fileobj=BytesIO(payload), mode="r:xz") as archive:
                assert not any("python" in item.name.lower() for item in archive)
        else:
            assert f" {digest} {len(data)} {deb.name}" in info.read_text().splitlines()
            assert p["SrcVersion"] + "-" + p["SrcRelease"] == "2.42.4-1~bpo13+saures1"
    return {"xml_patch_sha256": xml_sources(), "util_release_notes": util_sources(),
            "util_buildinfo_sha256": sha256(info.read_bytes()).hexdigest()}


def xml_sources():
    src = CACHE / "second"
    vendor = RUN["read"]("vendor")
    XML["checked"](src / "dry/xml/testrecurse.c", vendor["source_sha256"])
    XML["checked"](src / "xml/libxml2-2.9.14.tar.xz", vendor["archive_sha256"])
    repro = json.loads((XML["REPRO"] / "xml-reproduction.json").read_bytes())
    assert repro["reference"] == repro["independent"] and repro["exit_code"] == 0
    assert repro["reference"]["deb_sha256"] == RUN["read"]("elf")["sha256"]
    XML["checked"](INFRA / "libxml2-rebuild.sh", repro["script_sha256"])
    inputs = XML["checked"](INFRA / "libxml2-inputs.sha256", repro["inputs_sha256"])
    digest, name = next(line.split() for line in inputs.decode().splitlines() if "ubuntu3.10.debian" in line)
    noble = XML["checked"](src / "xml" / name, digest)
    log = XML["checked"](src / "real.log", "2368deb4964dcadba2d67535bc030f835478c9d80f2ffc3e737319ad0f84ad81")
    lines = log.decode().splitlines()
    link, = [l for l in lines if l.startswith("libtool: link: gcc -shared ") and l.endswith("-o .libs/libxml2.so.2.9.14")]
    patches = {}
    for number in XML_IDS:
        patch = "CVE-2026-" + number + ".patch"
        assert patch in repro["patches"] and "dpkg-source: info: applying " + patch in lines
        data = XML["member"](noble, "debian/patches/" + patch)
        files = {s.split("/", 1)[1] for s in re.findall(r"^\+\+\+ (\S+\.c)(?:\s|$)", data.decode(), re.M)}
        if number == "74860":
            assert files == {"python/libxml.c"}
        else:
            files.discard("testrecurse.c")
            assert files and all(".libs/" + s[:-2] + ".o" in link.split() for s in files)
        patches[patch] = sha256(data).hexdigest()
    return patches


def util_sources():
    orig = "util-linux_2.42.4.orig.tar.xz"
    manifest = (XML["REPRO"] / "util-inputs.sha256").read_text().splitlines()
    files = {name: XML["checked"](CACHE / "seventh/sources" / name, digest)
             for digest, name in map(str.split, manifest) if name.startswith("util-linux_")}
    assert len(files) == 3
    dsc = files["util-linux_2.42.4-1.dsc"].decode().splitlines()
    for name in (orig, "util-linux_2.42.4-1.debian.tar.xz"):
        assert f" {sha256(files[name]).hexdigest()} {len(files[name])} {name}" in dsc
    source = files[orig]
    notes = {}
    with tarfile.open(fileobj=BytesIO(source), mode="r:xz") as archive:
        for release in ("2.42.3", "2.42.4"):
            path = "util-linux-2.42.4/Documentation/releases/v" + release + "-ReleaseNotes"
            text = archive.extractfile(path).read().decode()
            notes[release] = ["CVE-2026-" + n for n in UTIL_IDS if "CVE-2026-" + n in text]
    assert len(notes["2.42.3"]) == 4 and "CVE-2026-78408" in notes["2.42.4"]
    return notes


if __name__ == "__main__":
    result = archived()
    if sys.argv[1:] == ["--cached"]:
        result.update(cached(result))
    elif sys.argv[1:]:
        raise SystemExit("Expected optional --cached")
    print(json.dumps(result, indent=2))
