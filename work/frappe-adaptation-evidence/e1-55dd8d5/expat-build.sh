#!/bin/sh
set -eu
export LC_ALL=C.UTF-8 TZ=UTC HOME="$PWD"
test "$(id -u)" != 0
sha256sum -c inputs.sha256
dpkg-source -x expat_2.11.0-2.dsc src
cd src
test -f expat/lib/xmlparse.c
grep '^#.*docbook-to-man ' debian/rules
sed -i -e 's/^Build-Depends: debhelper-compat (= 13), docbook-to-man,$/Rules-Requires-Root: no\nBuild-Depends: debhelper-compat (= 13),/' debian/control
sed -i '1s/(2.11.0-2) unstable/(2.11.0-2~bpo13+saures2) trixie/' debian/changelog
test "$(dpkg-parsechangelog -S Version)" = '2.11.0-2~bpo13+saures2'
sha256sum expat/lib/xmlparse.c
patch --batch --forward -p1 -F 0 < ../upstream.patch
sha256sum expat/lib/xmlparse.c
dpkg-buildpackage -us -uc -B -Pstage1,noudeb -j2
make -C build check
cd ..
sha256sum libexpat1_*_amd64.deb
dpkg-deb -f libexpat1_*_amd64.deb Package Version Depends
