"""Verify installed ELF bytes against the locked B01 DEB. Does not change scanner verdicts."""
from pathlib import Path
import hashlib
import json
import re
import sys

sys.path.insert(0, str(Path("infra").resolve()))
import local

image, = sys.argv[1:]
if not __debug__ or not re.fullmatch(r"sha256:[0-9a-f]{64}", image):
    raise ValueError("Exact image required")
key, name = (local.INFRA/"xml-patches.lock").read_text().split()
if not re.fullmatch(r"libxml2_[A-Za-z0-9+.-]+_amd64\.deb", name):
    raise ValueError("Unexpected XML package")
deb = local.checked(local.STATE/"xml-patches"/name).read_bytes()
if hashlib.sha256(deb).hexdigest() != key:
    raise ValueError("DEB changed")
engine = local.Docker()
assert engine.image(image)["Id"] == image
script = r"""
set -eu
test "$(id -un)" = frappe
test ! -e /usr/bin/mount
test ! -e /usr/lib/x86_64-linux-gnu/libcurl.so.4
test ! -e /usr/lib/x86_64-linux-gnu/libcurl-gnutls.so.4
test -x /usr/bin/login
test -z "$(dpkg --audit)"
env/bin/python -B -c 'import curses, sqlite3, xml.parsers.expat, frappe, crm'
cat > /tmp/locked.deb
dpkg-deb -x /tmp/locked.deb /tmp/package
linked=$(ldd /usr/lib/x86_64-linux-gnu/libLLVM.so.19.1 | awk '$1=="libxml2.so.2" {print $3}')
library=$(readlink -f "$linked")
test "$library" = /usr/lib/x86_64-linux-gnu/libxml2.so.2.9.14
test "$(dpkg-deb -f /tmp/locked.deb Version)" = "$(dpkg-query -W -f='${Version}' libxml2)"
cmp "$library" "/tmp/package$library"
sha256sum "$library" "/tmp/package$library"
"""
out = engine.call("run", "--rm", "-i", "--network", "none", "--pull", "never", "--platform", "linux/amd64",
                  "--read-only", "--tmpfs", "/tmp:mode=1777,size=32m", "--user", "frappe",
                  "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
                  "--entrypoint", "sh", image, "-ec", script, payload=deb)
installed, archive = [s.split()[0] for s in out.splitlines()]
assert installed == archive
print(json.dumps(dict(image=image, package=name, sha256=key, libxml2_sha256=installed,
                      extracted_sha256=archive, consumer="libLLVM.so.19.1", mount=False, system_curl=False,
                      protected_login=True, python_imports=["curses","sqlite3","xml.parsers.expat","frappe","crm"]),
                 indent=2))
