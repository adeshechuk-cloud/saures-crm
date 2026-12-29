"""Read-only validation of the eight util-linux packages inside a B01 image."""
import hashlib
import json
from pathlib import Path
import stat
import subprocess
import tarfile

if not __debug__:
    raise SystemExit("Run with assertions enabled")

def output(*args):
    return subprocess.check_output(args, text=True).strip()


assert output("id", "-un") == "frappe"
assert not Path("/usr/bin/lsfd").exists()
inventory = {}
for deb in sorted(Path("/util").glob("*.deb")):
    fields = output("dpkg-deb", "-f", deb, "Package", "Version")
    pkg, version = (s.split(": ", 1)[1] for s in fields.splitlines())
    assert pkg not in inventory
    assert output("dpkg-query", "-W", "-f=${Version}", pkg) == version
    files = links = excluded = 0
    with subprocess.Popen(["dpkg-deb", "--fsys-tarfile", deb], stdout=subprocess.PIPE) as proc:
        with tarfile.open(mode="r|", fileobj=proc.stdout) as archive:
            for member in archive:
                if member.isdir():
                    continue
                relative = Path(member.name)
                assert not relative.is_absolute() and ".." not in relative.parts
                target = Path("/") / relative
                if not target.exists() and not target.is_symlink():
                    assert relative.parts[:2] == ("usr", "share") and relative.parts[2] in {"doc","man","lintian"}, target
                    excluded += 1
                    continue
                if member.issym():
                    assert target.is_symlink() and str(target.readlink()) == member.linkname, target
                    links += 1
                    continue
                assert member.isfile() and not target.is_symlink() and target.is_file(), target
                assert target.read_bytes() == archive.extractfile(member).read(), target
                info = target.stat()
                assert (stat.S_IMODE(info.st_mode), info.st_uid, info.st_gid) == (member.mode, member.uid, member.gid), target
                files += 1
        assert proc.wait() == 0
    assert files
    inventory[pkg] = dict(version=version, files=files, links=links, excluded_documentation=excluded,
                          sha256=hashlib.sha256(deb.read_bytes()).hexdigest())
assert set(inventory) == {"bsdutils","libblkid1","liblastlog2-2","libmount1","libsmartcols1","libuuid1","login","util-linux"}
for flag, pkg in (("Essential", "bsdutils"), ("Essential", "util-linux"), ("Protected", "login")):
    assert output("dpkg-query", "-W", "-f=${"+flag+"}", pkg) == "yes"
print(json.dumps(inventory, indent=2))
