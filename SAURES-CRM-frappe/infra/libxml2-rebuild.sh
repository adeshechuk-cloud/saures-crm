#!/bin/sh
# Internal compilation phase, invoked only by libxml2-prepare.sh.
set -eu
test -d /out/tools && test -d /out/verified && test "$(id -u)" = 0 || exit 1
export LC_ALL=C.UTF-8 TZ=UTC DEBIAN_FRONTEND=noninteractive
mkdir -p /tmp/deb-build /tmp/security
cd /tmp/deb-build
dpkg -i /out/tools/*.deb > /tmp/install.log || { tail -30 /tmp/install.log; exit 1; }
apt-get check
cp /out/libxml2_2.12* .
dpkg-source -x *.dsc libxml2
tar -C /tmp/security -xf /out/*ubuntu*.tar.xz debian/patches
cd libxml2
for cve in 6653 86140 74860 76781 86138 86142 86143 86144; do
  file=CVE-2026-$cve.patch
  cp "/tmp/security/debian/patches/$file" debian/patches/
  if [ "$cve" = 76781 ]; then
    # The Debian catalog code compares prefer here. Only adjust the
    # unchanged context of the patch, preserving every added/removed line.
    sed -i 's/(xmlStrEqual (prev->value, entry->value))/(prev->prefer == entry->prefer)/' "debian/patches/$file"
  fi
  echo "$file" >>debian/patches/series
done
dpkg-source --before-build .
for cve in 6653 86140 74860 76781 86138 86142 86143 86144; do
  grep -Fx "CVE-2026-$cve.patch" .pc/applied-patches
done
cat >/tmp/revision <<'EOF'
libxml2 (2.12.7+dfsg+really2.9.14-2.1+deb13u3+saures1) trixie; urgency=high

  * Local rebuild of Debian deb13u3 with eight security backports from
    Ubuntu noble-security 2.9.14+dfsg-1.3ubuntu3.10 for B01 only.

 -- SAURES B01 <b01@localhost>  Mon, 28 Dec 2026 12:00:00 +0000

EOF
cat debian/changelog >>/tmp/revision
mv /tmp/revision debian/changelog
export DEB_BUILD_PROFILES=nopython DEB_BUILD_OPTIONS="parallel=2"
dpkg-buildpackage -B -us -uc -Pnopython -j2
cp ../libxml2_*amd64.deb ../*.buildinfo /out/verified/
