"""Offline audit of the two DEBs in the 444630f LLVM trial. No installation or execution."""
from hashlib import sha256
import io
import json
import lzma
from pathlib import Path
import re
import struct
import subprocess
import tarfile

if not __debug__:
    raise SystemExit("Assertions required")

DATA = Path(__file__).resolve().parents[2] / "SAURES-CRM-frappe/infra/.runtime"
RUN = DATA / "follow-ed1f5fa"
SID, FORKY = RUN / "llvm", RUN / "debian"
DEBS = FORKY / "xml"
REV = "444630f1b3b7b11dc70555cec576687b1d1b6978"
KEYS = ["04B54C3CDCA79751B16BC6B5225629DF75B188BD", "B8B80B5B623EAB6AD8775C45B7C5D7D6350947F8"]


def checked(path, digest):
    assert path.is_file() and not path.is_symlink(), path
    data = path.read_bytes()
    assert sha256(data).hexdigest() == digest, path
    return data


def fields(block):
    return dict(re.findall(r"^([A-Za-z0-9-]+): (.*)$", block.decode(), re.M))


def index(folder, prefix, release, digest, package):
    # Pin the exact signed bytes and identify the saved sqv output. See the
    # companion note to repeat signature verification with Debian's keyring.
    meta = checked(folder / release, digest).decode()
    assert (folder / (prefix + "verify.log")).read_text().splitlines() == KEYS
    codename = "sid" if folder == SID else "forky"
    assert {"Origin: Debian", "Codename: " + codename, "Acquire-By-Hash: yes"} <= set(meta.splitlines())

    def match(filename, value, size):
        pattern = r"^ ([a-f0-9]{64}) +([0-9]+) main/binary-amd64/" + re.escape(filename) + "$"
        assert re.findall(pattern, meta, re.M) == [(value, str(size))]

    path = folder / (prefix + "Packages.xz")
    packed = sha256(path.read_bytes()).hexdigest()
    match("Packages.xz", packed, path.stat().st_size)
    total, raw, found, lines = 0, sha256(), [], []
    with lzma.open(path) as stream:
        for line in stream:
            raw.update(line)
            total += len(line)
            if line.strip():
                lines.append(line)
            else:
                if lines and lines[0] == ("Package: " + package + "\n").encode():
                    found.append(fields(b"".join(lines)))
                lines = []
    assert not lines
    match("Packages", raw.hexdigest(), total)
    stamp = fields(meta.encode())
    return found, dict(codename=codename, issued=stamp["Date"], valid_until=stamp["Valid-Until"],
                       release_sha256=digest, packages_xz_sha256=packed, packages_sha256=raw.hexdigest(),
                       matches=len(found))


def elf_info(stream):
    # Read the x86-64 program headers without loading either library.
    header = stream.read(64)
    assert header[:6] == b"\x7fELF\x02\x01" and struct.unpack_from("<H", header, 18)[0] == 62
    stream.seek(struct.unpack_from("<Q", header, 32)[0])
    size, count = struct.unpack_from("<HH", header, 54)
    segments = [struct.unpack("<IIQQQQQQ", stream.read(size)) for _ in range(count)]
    dynamic, = [p for p in segments if p[0] == 2]
    stream.seek(dynamic[2])
    tags = list(struct.iter_unpack("<qQ", stream.read(dynamic[5])))
    table = dict(tags)[5]
    segment, = [p for p in segments if p[0] == 1 and p[3] <= table < p[3] + p[5]]
    stream.seek(table - segment[3] + segment[2])
    strings = stream.read(dict(tags)[10])

    def name(start):
        return strings[start:strings.index(0, start)].decode()

    return name(dict(tags)[14]), [name(value) for tag, value in tags if tag == 1]


def package(record, filename, trial):
    deb = DEBS / Path(record["Filename"]).name
    digest = record["SHA256"]
    assert len(checked(deb, digest)) == int(record["Size"])
    assert f"{digest}  {deb.name}" in (DEBS / "packages.lock").read_text().splitlines()
    assert deb.name + ": OK" in trial

    def archive(part):
        data = subprocess.check_output(["ar", "-p", str(deb), part + ".tar.xz"])
        return tarfile.open(fileobj=io.BytesIO(data), mode="r:xz")

    with archive("control") as tar:
        control = fields(tar.extractfile("./control").read())
    for key in ("Package", "Version", "Architecture", "Source", "Depends", "Pre-Depends",
                "Replaces", "Multi-Arch", "Breaks", "Conflicts", "Provides"):
        assert control.get(key) == record.get(key), key
    assert control["Architecture"] == "amd64" and not control.get("Pre-Depends")
    assert f"{control['Package']}:amd64\t{control['Version']}" in trial
    with archive("data") as tar:
        member = tar.getmember("./usr/lib/x86_64-linux-gnu/" + filename)
        assert member.isfile()
        stream = tar.extractfile(member)
        sha = sha256()
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            sha.update(block)
        stream.seek(0)
        soname, needed = elf_info(stream)
    assert f"{sha.hexdigest()}  /usr/lib/x86_64-linux-gnu/{soname}" in trial
    return dict(deb=record["Filename"], version=control["Version"], sha256=digest,
                depends=control["Depends"], soname=soname, needed=needed, elf_sha256=sha.hexdigest())


def baseline():
    build = json.loads(checked(RUN / "build.json", "300bf470915c7735f823abce0d716eca0260741b43e4edabeecae2999a983524"))
    scan = json.loads(checked(RUN / "app-scan.json", "eac881e83c7bc5b3a00944e5bfbeced5297c1dc70d727bbc196764229322011b"))
    assert build["revision"] == REV and build["local_build"]["image"] == scan["Metadata"]["ImageID"]
    system, = [r for r in scan["Results"] if r["Type"] == "debian"]
    pkgs = {p["Name"]: p for p in system["Packages"]}
    assert len(pkgs) == len(system["Packages"]) == 261
    assert not set(pkgs).intersection({"llvm-19-dev", "libxml-libxml-perl", "w3c-dtd-xhtml", "libxml2-16"})
    dep = checked(DATA / "rerun-f54cffe/dep.log", "54bd3d358a0c7c71a9098c1064b8ad84b1930c909de9017c728a9303e1e951e0")
    rows = {r[0]: r for r in (line.split("\t") for line in dep.decode().split("END PKGS")[0].splitlines())}
    chain = ["chromium-headless-shell", "libgbm1", "mesa-libgallium", "libllvm19", "libxml2"]
    for name in chain:
        assert pkgs[name]["ID"] == name + "@" + rows[name][1]
    for parent, child in zip(chain, chain[1:]):
        assert pkgs[child]["ID"] in pkgs[parent]["DependsOn"]
        assert any(re.fullmatch(re.escape(child) + r" \((?:>=|=) [^()|]+\)", part)
                   for part in rows[parent][4].split(", "))
    for child, parent in (("libllvm19", "mesa-libgallium"), ("libxml2", "libllvm19")):
        assert [name for name, p in pkgs.items() if pkgs[child]["ID"] in p.get("DependsOn", [])] == [parent]
    mandatory = ["libc6", "libedit2", "libffi8", "libgcc-s1", "libstdc++6", "libz3-4", "libzstd1", "zlib1g"]
    return dict(image=scan["Metadata"]["ImageID"], chain=[pkgs[k]["ID"] for k in chain],
                dependencies=[pkgs[k]["ID"] for k in mandatory])


def main():
    result = dict(revision=REV, before=baseline(), sqv_fingerprints=KEYS)
    old, result["archived_sid"] = index(SID, "20261123.", "20261123.InRelease",
        "20b656365356548e22e99423d27101f5da9ab940ef9fd24ce1b7192748681642", "libllvm19")
    current, result["sid_at_trial"] = index(SID, "", "InRelease",
        "b0307756e8c223dc964be54b72bab1a902910c950195e372d4e31ddd0c571189", "libllvm19")
    xml, result["forky"] = index(FORKY, "", "release",
        "76c931b759e78dafa8b2e38555e7eff6fa6fafc2521ea8e623c2aded1059dca4", "libxml2-16")
    assert len(old) == len(xml) == 1 and not current
    checked(RUN / "llvmtrial.sh", "3fc6ea55bccac560c947533beff0c9b24fa4ae5ef4584f700c1cbac64fb3367d")
    checked(DEBS / "smoke", "d6d84c75aec88e366e0285f9ff9a1ea0bdf66037dab8fba47ad23194cc936c28")
    trial = checked(RUN / "llvmtrial.log", "8e21f6e897eeb6286b3d347e02421544a60e6022fbdd831ab9008423b8761c76").decode().splitlines()
    assert "261 /tmp/after" in trial and trial[-1] == "ABI trial PASS"
    llvm = package(old[0], "libLLVM.so.19.1", trial)
    xml = package(xml[0], "libxml2.so.16.1.4", trial)
    assert llvm["soname"] == "libLLVM.so.19.1" and xml["soname"] == "libxml2.so.16"
    assert [s for s in llvm["needed"] if s.startswith("libxml2.")] == [xml["soname"]]
    assert "libxml2-16 (>= 2.14.1)" in llvm["depends"].split(", ")
    print(json.dumps(dict(result, llvm=llvm, xml=xml, archived_llvm=True, security_verdict=None), indent=2))


if __name__ == "__main__":
    main()
