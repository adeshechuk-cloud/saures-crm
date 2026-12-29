#!/bin/sh
set -eu
export DEBIAN_FRONTEND=noninteractive LC_ALL=C.UTF-8 TZ=UTC
# Offline experiment for fixed inputs only. Does not authorise use of packages.
(
  cd /inputs
  sha256sum -c /manifest
  cut -c67- /manifest | sort > /tmp/expected
  printf '%s\n' tools/*.deb util-linux_2.42* | sort > /tmp/actual
  cmp /tmp/expected /tmp/actual
  for f in tools/*.deb util-linux_2.42*; do test -f "$f" && test ! -L "$f" || exit 1; done
)
mkdir /tmp/u; cd /tmp/u
cp /inputs/util-linux_2.42* .
apt-get -o Dir::Etc::sourcelist=/dev/null -o Dir::Etc::sourceparts=- install -y --no-remove --no-install-recommends /inputs/tools/*.deb >/tmp/install.log 2>&1 || { tail -20 /tmp/install.log;exit 1; }
apt-get check
dpkg-source -x ./*.dsc src
cd src
sed -i '/^ debhelper (>= 14.1~),/d;s/debhelper-compat (= 14)/debhelper-compat (= 13)/;s/libselinux-dev/libselinux1-dev/g' debian/control
# No installer images in B01. Skip the unrelated second udeb toolchain.
sed -i '/^\s*dh_auto_configure -- $(CONFOPTS_UDEB)/,/^\s*rm -rf debian\/\*-udeb\/usr\/share\/doc/d' debian/rules
sed -i 's/dh_auto_configure -- $(CONFOPTS)$/dh_auto_configure -- $(CONFOPTS) --disable-poman/' debian/rules
# The login package lists localized pages separately from the English originals.
test "$(grep -cF 'man/*/' debian/login.install)" = 2
sed -i '\|usr/share/man/\*/man1/login\.1$|d;\|usr/share/man/\*/man8/nologin\.8$|d' debian/login.install
test "$(grep -cF 'man/*/' debian/login.install)" = 0
grep -Fq 'usr/share/man/man1/login.1' debian/login.install
grep -Fq 'usr/share/man/man8/nologin.8' debian/login.install
python3 - <<'PY'
from pathlib import Path
import re
from hashlib import sha256
control = Path("debian/control")
if sha256(control.read_bytes()).hexdigest() != "d9e4c3cfbd8bf603dd211fda406d4806934e262b0425e644c8ff0edb74dc1ad3":
    raise SystemExit("Unexpected Debian control file")
def compat(p):
    if not p.startswith("Package: ") or "Package-Type: udeb" in p:
        return p
    name = p.splitlines()[0].split()[1]
    fields = {}
    if name == "bsdutils":
        fields["Essential"] = ["yes"]
    if name == "login":
        fields["Protected"] = ["yes"]
    fields["Depends"] = ["${misc:Depends}"]
    fields["Pre-Depends"] = ["${misc:Pre-Depends}"]
    if "${shlibs:Depends}" not in p and "Architecture: all" not in p and not name.endswith("-dev"):
        field = "Pre-Depends" if name in ("bsdutils", "util-linux") else "Depends"
        fields[field].append("${shlibs:Depends}")
    for key, values in fields.items():
        entry = key + ": " + ", ".join(values)
        if re.search("^"+key+":", p, re.M):
            if key in ("Essential", "Protected"):
                p = re.sub("^"+key+":.*$", entry, p, count=1, flags=re.M)
            else:
                p = re.sub("^"+key+":", lambda m:entry + ",", p, count=1, flags=re.M)
        else:
            p = p.replace("\nDescription:", "\n"+entry+"\nDescription:")
    return p
control.write_text("\n\n".join(compat(p) for p in control.read_text().split("\n\n")))
if sha256(control.read_bytes()).hexdigest() != "a747787f0d1e47ae2d0fdaeaedd283a8f3fdb15f17b5a3b26acfc65b5ce4b73e":
    raise SystemExit("Unexpected trixie controls")
PY
export DH_OPTIONS="-Neject-udeb -Nfdisk-udeb -Nlibblkid1-udeb -Nlibfdisk1-udeb -Nlibmount1-udeb -Nlibsmartcols1-udeb -Nlibuuid1-udeb -Nutil-linux-udeb"
sed -i '1s/2.42.4-1) unstable/2.42.4-1~bpo13+saures1) trixie/' debian/changelog
dpkg-checkbuilddeps
export DEB_BUILD_OPTIONS='parallel=2'
dpkg-buildpackage -us -uc -B -j2 > /tmp/build.log 2>&1 || { tail -23 /tmp/build.log;exit 1; }
cp ../*.deb ../*.buildinfo /out/

# debhelper may finish successfully as root while skipping the upstream tests.
# Re-run the upstream suite as an unprivileged user in a private copy.
mkdir /tmp/nonroot
tar --exclude='./debian' -cf /tmp/retest.tar .
tar -xf /tmp/retest.tar -C /tmp/nonroot
rm /tmp/retest.tar
cd /tmp/nonroot
mkdir -p tmpuser
chown -R nobody:nogroup .
setpriv --reuid=nobody --regid=nogroup --clear-groups --no-new-privs env SHELL=/bin/sh HOME=/tmp/nonroot/tmpuser PATH=/usr/sbin:/usr/bin:/sbin:/bin ./tests/run.sh --srcdir=/tmp/nonroot --builddir=/tmp/nonroot --nonroot --show-diff --verbose --parallel=2 > /out/suite.log 2>&1 || { tail -10 /out/suite.log; exit 1; }
tail -10 /out/suite.log
