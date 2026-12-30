"""Offline replay and negative checks. Arguments are the baseline and client report directories."""
import json
from pathlib import Path
import runpy
import sys
from unittest.mock import patch


module = runpy.run_path(str(Path(__file__).with_name("e1-image-delta-4fd3321.py")))
compare, decode, read, require = (module[key] for key in ("compare", "decode", "read", "require"))
canonical = module["canonical"]


def replay(gateway, folder):
    scan, test = folder / "trivy.json", folder / "test.json"
    image = decode(read(test))["image"]
    original = compare(gateway, scan, image, test)
    require(canonical(original) == canonical(decode(read(folder / "delta.json"))))
    require(original["image_test_verified"] is True and original["installed_b01_verified"] is False)

    def check(path, mutate):
        data = decode(read(path))
        mutate(data)
        raw = json.dumps(data).encode()
        with patch.dict(compare.__globals__, read=lambda p: raw if p == path else read(p)):
            try:
                compare(gateway, scan, image, test)
            except ValueError:
                return
        raise AssertionError("Accepted changed evidence")

    def package(data, name="saures-mariadb-tools"):
        group, = (g for g in data["Results"] if g["Class"] == "os-pkgs")
        return next(p for p in group["Packages"] if p["Name"] == name)

    def language(data):
        return next(g for g in data["Results"] if g["Class"] == "lang-pkgs")

    def change_layer(data):
        meta = data["Metadata"]
        meta["Layers"][0]["DiffID"] = meta["DiffIDs"][0] = meta["ImageConfig"]["rootfs"]["diff_ids"][0] = (
            "sha256:" + "0" * 64)

    scans = (
        lambda o: o.update(ArtifactID=original["baseline_image"]),
        lambda o: o["Metadata"].update(ImageID=original["baseline_image"]),
        lambda o: o["Metadata"]["ImageConfig"]["config"].update(User="other"),
        change_layer,
        lambda o: o["Trivy"].update(Version="different"),
        lambda o: package(o, "perl-base").update(InstalledFiles=[]),
        lambda o: package(o, "mariadb-client-core").update(DependsOn=[]),
        lambda o: package(o).update(SrcName="other"),
        lambda o: package(o)["Identifier"].update(PURL="other"),
        lambda o: package(o)["InstalledFiles"].pop(),
        lambda o: package(o)["InstalledFiles"].append("other"),
        lambda o: package(o)["DependsOn"].pop(),
        lambda o: package(o).update(Layer=package(o, "perl-base")["Layer"]),
        lambda o: language(o)["Packages"].pop(),
        lambda o: language(o)["Packages"][0].update(Licenses=["changed"]),
        lambda o: next(g for g in o["Results"] if g["Class"] == "os-pkgs")["Vulnerabilities"].pop(),
    )
    tests = (
        lambda o: o.update(image=o["base"]),
        lambda o: o.update(package_inventory_sha256="0" * 64),
        lambda o: o.update(pip_check=False),
        lambda o: o.update(site_started=True),
        lambda o: o.update(network="other"),
        lambda o: o["versions"].update(crm_commit="0" * 40),
        lambda o: o["versions"].update(python="3.13.0"),
        lambda o: o["versions"].update(verified_files=1264.0),
        lambda o: o["tests"].update(passed=116),
        lambda o: o["tests"].update(skipped=False),
        lambda o: o["tests"].update(skipped=1),
    )
    for change in scans:
        check(scan, change)
    for change in tests:
        check(test, change)
    print(json.dumps(dict(replayed=True, rejected_scans=len(scans), rejected_tests=len(tests))))


if __name__ == "__main__":
    try:
        replay(*map(Path, sys.argv[1:]))
    except Exception:
        raise SystemExit("Offline client replay failed") from None
