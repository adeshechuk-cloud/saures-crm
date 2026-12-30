#!/bin/sh
# Offline trial, only in a fresh disposable application container. Keep the
# Essential interpreter and all native MariaDB utilities used by bench.
set -eu
umask 022
export LC_ALL=C DEBIAN_FRONTEND=noninteractive SOURCE_DATE_EPOCH=1798502400
test "$(id -u)" = 0
test "$(dpkg --print-architecture)" = amd64
version='1:11.8.10+ds-0+deb13u1'
for p in mariadb-client mariadb-client-core; do
    test "$(dpkg-query -W -f='${source:Package} ${Version} ${db:Status-Status}' "$p")" = "mariadb $version installed"
done
essential=$(dpkg-query -W -f='${Version} ${Essential} ${db:Status-Status}' perl-base)
case "$essential" in *" yes installed") ;; *) exit 1;; esac
packages='mariadb-client libconfig-inifiles-perl liberror-perl perl libperl5.40 perl-modules-5.40'
# No automatic removals or dependency overrides.
plan=$(apt-get -s purge $packages)
printf '%s\n' "$plan" | grep '^Purg '
test "$(printf '%s\n' "$plan" | awk '/^Purg / {print $2}' | sort)" = "$(printf '%s\n' $packages | sort)"
test -z "$(printf '%s\n' "$plan" | grep -E '^(Inst|Remv|Conf) ' || :)"
cd /
sha256sum -c - <<'DIGESTS'
7af9a8469fdc53ee8ed5d0a5ade915623525085967a336844b138ec828324a17  usr/bin/mariadb-admin
439fdeb111dc89e5e7048a320595ae149e449fc6b9f691197682c196eb1c50ff  usr/bin/mariadb-binlog
683411e613aaec56ac7e2ec57783443ac178b8a3e1a9d5c70bff34770f3abc4b  usr/bin/mariadb-dump
af267a92c9a9b94dca69e2be9bfb48820f175ebdf368fcae016f0aa8bb2f4be1  usr/share/doc/mariadb-client/copyright
DIGESTS
tmp=$(mktemp -d)
pkg=$tmp/tools
mkdir -p "$pkg/DEBIAN" "$pkg/usr/bin" "$pkg/usr/share/doc/saures-mariadb-tools"
for exe in mariadb-admin mariadb-binlog mariadb-dump; do
    install -m755 "/usr/bin/$exe" "$pkg/usr/bin/"
done
for link in mysqladmin mysqldump; do
    test "$(readlink "/usr/bin/$link")" = "mariadb-${link#mysql}"
    cp -P "/usr/bin/$link" "$pkg/usr/bin/"
done
install -m644 /usr/share/doc/mariadb-client/copyright "$pkg/usr/share/doc/saures-mariadb-tools/"
cat > "$pkg/DEBIAN/control" <<END
Package: saures-mariadb-tools
Source: mariadb ($version)
Version: $version+saures1
Architecture: amd64
Maintainer: SAURES CRM <build@localhost.invalid>
Depends: debianutils (>= 1.6), mariadb-client-core (= $version), libc6 (>= 2.38), libgcc-s1 (>= 3.0), libpcre2-posix3 (>= 10.34), libssl3t64 (>= 3.0.0), libstdc++6 (>= 14), zlib1g (>= 1:1.2.0)
Conflicts: mariadb-client
Description: Local native MariaDB tools for bench
 Subset of Debian mariadb-client, no Perl scripts. Original deb SHA256
 087231f324ace049a269ba7681911b3d9fcd7fd026b70fd6ac0fdff1c237ba9b
END
(cd "$pkg" && find usr -type f | sort | xargs md5sum > DEBIAN/md5sums)
find "$pkg" -exec touch -h -d "@$SOURCE_DATE_EPOCH" {} +
dpkg-deb --root-owner-group -Zxz -z1 --build "$pkg" "$tmp/tools.deb"
sha256sum "$tmp/tools.deb"
dpkg --purge $packages
dpkg -i "$tmp/tools.deb"
apt-get check
audit=$(dpkg --audit)
test -z "$audit" || { printf "%s\n" "$audit"; exit 1; }
verified=$(dpkg -V saures-mariadb-tools)
test -z "$verified" || { printf "%s\n" "$verified"; exit 1; }
echo 'af267a92c9a9b94dca69e2be9bfb48820f175ebdf368fcae016f0aa8bb2f4be1  usr/share/doc/saures-mariadb-tools/copyright' | sha256sum -c -
for lic in Artistic GPL-2 LGPL-2 LGPL-2.1; do
    test -s "/usr/share/common-licenses/$lic"
done
test "$essential" = "$(dpkg-query -W -f='${Version} ${Essential} ${db:Status-Status}' perl-base)"
test "$(dpkg-query -W -f='${source:Package} ${source:Version}' saures-mariadb-tools)" = "mariadb $version"
# A virtual package can remain known to dpkg-query as not-installed.
# Check the actual package database and fail for any non-purged state.
dpkg-query -W -f='${Package} ${db:Status-Status}\n' > "$tmp/inventory"
awk -v names="$packages" '
    BEGIN { n=split(names, pkgs, " "); for(i=1;i<=n;i++) removed[pkgs[i]]=1 }
    $1 in removed && $2 != "not-installed" {print; bad=1}
    END { exit bad }
' "$tmp/inventory"
unlink "$tmp/inventory"
for link in mysqladmin mysqldump; do
    test "$(readlink "/usr/bin/$link")" = "mariadb-${link#mysql}"
done
for cmd in mariadb mysql mariadb-admin mysqladmin mariadb-binlog mariadb-dump mysqldump; do
    "$cmd" --version
    libs=$(ldd "/usr/bin/$cmd")
    case "$libs" in *"not found"*) exit 1;; esac
done
cd "$tmp"
find tools -depth -delete
unlink tools.deb
cd /
rmdir "$tmp"
echo 'Native client inventory verified'
