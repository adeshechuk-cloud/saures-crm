"""Offline CVE-2026-6653 evidence check. No extraction to disk or execution of package code."""
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import runpy
import subprocess
import tarfile

HERE = Path(__file__).resolve().parent
INFRA = HERE.parents[1] / "SAURES-CRM-frappe/infra"
CACHE = Path.home() / ".cache/saures-bc1b"
FINAL = CACHE / "tenth/final"
RUN = HERE / "e1-392cc37"
REPRO = HERE / "e1-continuation"
CVE = "CVE-2026-6653"

if not __debug__:
    raise SystemExit("Assertions required")


def checked(path, expected):
    assert not path.is_symlink() and path.is_file(), path
    data = path.read_bytes()
    assert sha256(data).hexdigest() == expected, path
    return data


def member(blob, name):
    with tarfile.open(fileobj=BytesIO(blob), mode="r:xz") as archive:
        entry, = [e for e in archive if e.name == name]
        assert entry.isfile(), name
        return archive.extractfile(entry).read()


def main():
    # Anchor both manifests independently of the files they describe.
    verify = runpy.run_path(str(HERE / "e1-expat-b01-check.py"))["verify"]
    for folder, digest in (
        (RUN, "53d7b8fe6c2f01d69436d206266789cdd233aeceb0324269760ea5dbf907421e"),
        (REPRO, "dccfa77d138dd808ff62694661c361c80d8d491ab1d87b2d2756f09790ad9461"),
    ):
        checked(folder / "checksums.sha256", digest)
        verify(folder)
    xml = json.loads((REPRO / "xml-reproduction.json").read_bytes())
    inputs = checked(INFRA / "libxml2-inputs.sha256", xml["inputs_sha256"])
    checked(INFRA / "libxml2-rebuild.sh", xml["script_sha256"])
    lock = checked(INFRA / "xml-patches.lock", xml["lock_sha256"])
    deb_hash, filename = lock.decode().split()
    assert filename == xml["filename"]
    previous = json.loads(checked(HERE / "e1-bb8bfde/elf.json",
                                  "90a19821e92f0b31d50a723869880c6136e29860efd2d047de31a9bc10d73aee"))
    assert previous["image"] == xml["candidate_image"] and previous["consumer"] == "libLLVM.so.19.1"
    assert xml["reference"] == xml["independent"] and xml["exit_code"] == 0
    assert deb_hash == xml["reference"]["deb_sha256"] == previous["sha256"]
    assert xml["reference"]["elf_sha256"] == previous["libxml2_sha256"] == previous["extracted_sha256"]

    # Compare the first Noble patch with the one in the locked build input.
    old = checked(CACHE / "second/noble/snapshot/libxml2_2.9.14+dfsg-1.3ubuntu3.8.debian.tar.xz",
                  "f0f8de7efd6370a8fe39a5c88e9a2ee9350ee2882ccc8aaf8ae8f30fbde34ff4")
    noble = "libxml2_2.9.14+dfsg-1.3ubuntu3.10.debian.tar.xz"
    sources = CACHE / "second/xml"
    assert len(inputs.splitlines()) == xml["source_files"] + xml["tool_debs"] == 79
    for digest, name in map(str.split, inputs.decode().splitlines()):
        data = checked(sources / name, digest)
        if name == noble:
            new = data
    path = "debian/patches/" + CVE + ".patch"
    patch = member(new, path)
    assert patch == member(old, path) and CVE + ".patch" in xml["patches"]
    log = checked(CACHE / "second/real.log", "2368deb4964dcadba2d67535bc030f835478c9d80f2ffc3e737319ad0f84ad81")
    applied = f"dpkg-source: info: applying {CVE}.patch"
    assert applied in log.decode().splitlines() and applied in (REPRO / "xml-build-excerpt.txt").read_text().splitlines()
    link, = [line for line in log.decode().splitlines() if line.startswith("libtool: link: gcc -shared ")
             and line.endswith("-o .libs/libxml2.so.2.9.14")]
    for obj in ("SAX2", "entities", "parser", "parserInternals"):
        assert f"+++ libxml2-2.9.14+dfsg/{obj}.c\t" in patch.decode() and f".libs/{obj}.o" in link.split()
    original = sources / "verified" / filename.replace(".deb", ".buildinfo")
    for info in (checked(original, xml["buildinfo_ref_sha256"]), (REPRO / "xml-reproduction.buildinfo").read_bytes()):
        assert f" {deb_hash} {xml['reference']['deb_size']} {filename}" in info.decode().splitlines()

    build, runtime, scans, tests = (json.loads((RUN / (key + ".json")).read_bytes())
                                    for key in ("build", "runtime", "scans", "tests"))
    assert build["revision"] == "392cc37709076b62207fa493c60371e9266541cd"
    image = build["local_build"]["image"]
    assert image == runtime["image"] == scans["images"]["app"]
    assert build["pinned_packages"]["infra/xml-patches/" + filename] == deb_hash
    deb_path = Path(".runtime/xml-patches") / filename
    package = INFRA / deb_path
    deb = checked(package, deb_hash)
    checked(FINAL / "source/SAURES-CRM-frappe/infra" / deb_path, deb_hash)

    def unpack(part, entry):
        data = subprocess.check_output(["ar", "-p", str(package), part])
        assert sha256(data).hexdigest() == xml["reference"]["members"][part]
        return member(data, entry)

    fields = unpack("control.tar.xz", "./control").decode().splitlines()
    version, = [line.split()[1] for line in fields if line.startswith("Version: ")]
    assert "Package: libxml2" in fields and "Architecture: amd64" in fields
    assert filename == f"libxml2_{version}_amd64.deb"
    elf = unpack("data.tar.xz", "./usr/lib/x86_64-linux-gnu/libxml2.so.2.9.14")
    assert elf.startswith(b"\x7fELF") and sha256(elf).hexdigest() == previous["libxml2_sha256"]
    log = checked(FINAL / "framework.log", tests["framework"]["sha256"])
    assert b"lxml linked libxml2 (2, 14, 6) compiled (2, 14, 6)" in log.splitlines()

    def compare(package_bytes, installed, scanned_image, runtime_hash):
        assert sha256(package_bytes).hexdigest() == deb_hash, "DEB"
        assert installed == version, "version"
        assert scanned_image == image, "image"
        assert runtime_hash == sha256(elf).hexdigest(), "ELF"

    for phase, folder in (("pre", FINAL), ("post", FINAL / "post")):
        report = json.loads(checked(folder / "app-scan.json", scans[phase]["app"]["sha256"]))
        finding, = [v for result in report["Results"] for v in result.get("Vulnerabilities", [])
                    if v["VulnerabilityID"] == CVE or v["Severity"] == "CRITICAL"]
        assert (finding["PkgName"], finding["VulnerabilityID"], finding["Severity"]) == ("libxml2", CVE, "CRITICAL")
        assert finding["Status"] == "affected" and not finding.get("FixedVersion")
        args = [deb, finding["InstalledVersion"], report["Metadata"]["ImageID"], runtime["elf"]["libxml2_sha256"]]
        compare(*args)

    # Mutation probes operate on copies of the validated post-scan inputs.
    for i, (reason, change) in enumerate((("DEB", deb[:-1]), ("version", version + ".0"),
                                            ("image", previous["image"]), ("ELF", "0" * 64))):
        bad = args.copy()
        bad[i] = change
        try:
            compare(*bad)
        except AssertionError as error:
            assert str(error) == reason
        else:
            raise RuntimeError(f"Undetected substitution of {reason}")
    print(CVE, sha256(patch).hexdigest(), filename, image)
    print("DEB", deb_hash, "ELF", sha256(elf).hexdigest())
    print("Rejected 4/4 substitutions. CRITICAL affected pre/post. SEC-01 FAIL, G-E1 OPEN.")


if __name__ == "__main__":
    main()
