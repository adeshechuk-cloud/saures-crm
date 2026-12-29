#!/bin/sh
# Run with sh from the repository to populate the ignored package cache.
# Only official signed indexes are used, and unavailable locked releases fail closed.
set -eu
cd "$(dirname "$0")"
umask 077
base=ghcr.io/frappe/crm@sha256:c27868f8d1e9974247452f52839791835121c8984b1c9e3ba70fa968f7511a55
out=.runtime/os-patches
test ! -L .runtime && test ! -L "$out" || exit 1
mkdir -p "$out"
verify() {
    (cd "$1" && export LC_ALL=C && shasum -a 256 *.deb) | cmp -s - os-patches.lock
}
# Only pinned libraries from the signed Debian archive. Keep testing
# out of the system's APT sources and verify every cache before fetching.
for group in os-patches x11-patches debian-libs; do
    cache=.runtime/$group
    test ! -L "$cache" && test ! -L "$group.lock" || exit 1
    mkdir -p "$cache"
    for file in "$cache"/*.deb; do
        if test -L "$file" || { test -e "$file" && ! test -f "$file"; }; then
            echo "Non-regular file in DEB cache" >&2
            exit 1
        fi
    done
done
for group in x11-patches debian-libs; do
    cache=.runtime/$group
    test -f "$group.lock" || exit 1
    while read -r hash file; do
        case "$file" in
            */*|'') exit 1 ;;
            libfontenc1_*) source_dir=libf/libfontenc ;;
            libx11-6_*|libx11-xcb1_*|libx11-data_*) source_dir=libx/libx11 ;;
            libxi6_*) source_dir=libx/libxi ;;
            libxrender1_*) source_dir=libx/libxrender ;;
            libxtst6_*) source_dir=libx/libxtst ;;
            libacl1_*) source_dir=a/acl ;;
            libnss3_*) source_dir=n/nss ;;
            libsqlite3-0_*) source_dir=s/sqlite3 ;;
            libsystemd0_*|libudev1_*) source_dir=s/systemd ;;
            *) exit 1 ;;
        esac
        test ! -L "$cache/$file" || exit 1
        if test ! -f "$cache/$file"; then
            tmp=$(mktemp "$cache/download.XXXXXXXX")
            curl --fail --silent --show-error --proto '=https' --retry 2 \
                "https://deb.debian.org/debian/pool/main/$source_dir/$file" -o "$tmp"
            printf '%s  %s\n' "$hash" "$tmp" | shasum -a 256 -c -
            mv "$tmp" "$cache/$file"
        fi
    done < "$group.lock"
    (cd "$cache" && export LC_ALL=C && shasum -a 256 *.deb) | cmp -s - "$group.lock"
done
if verify "$out" 2>/dev/null; then exit 0; fi
context=$(python3 -B -c 'import local; print(local.Docker().context)')
stage=$(mktemp -d "$out/fetch.XXXXXXXX")
docker --context "$context" run --rm -i --pull never --platform linux/amd64 --user root --cpus 1 --memory 512m \
    --mount "type=bind,src=$PWD/$stage,dst=/out" --entrypoint /bin/sh "$base" -s <<'APT'
set -eu
export LC_ALL=C
test "$(dpkg --print-architecture)" = amd64
test "$(cat /etc/debian_version)" = 13.8
sed -i 's@http://deb.debian.org/@https://deb.debian.org/@g' /etc/apt/sources.list.d/debian.sources
apt-get -o Acquire::Retries=2 -o APT::Update::Error-Mode=any update
sha256sum /var/lib/apt/lists/*InRelease
cd /tmp
apt-get -o Acquire::Retries=2 download \
    chromium-common=156.0.8078.159-1~deb13u1 chromium-headless-shell=156.0.8078.159-1~deb13u1 \
    passwd=1:4.17.5-0+deb13u1 login.defs=1:4.17.5-0+deb13u1 \
    libmariadb3=1:11.8.10+ds-0+deb13u1 mariadb-common=1:11.8.10+ds-0+deb13u1 \
    mariadb-client=1:11.8.10+ds-0+deb13u1 mariadb-client-core=1:11.8.10+ds-0+deb13u1
cp ./*.deb /out/
APT
# Vendor stable package from the signed trixie index. Pin the artifact
# independently of future changes to the index and never add an apt source.
pkg=nginx_1.30.9-1~trixie_amd64.deb
curl --fail --silent --show-error --proto '=https' --retry 2 \
    "https://nginx.org/packages/debian/pool/nginx/n/nginx/$pkg" -o "$stage/$pkg"
verify "$stage" || { echo "OS package set differs from os-patches.lock" >&2; exit 1; }
mv "$stage"/*.deb "$out/"
rmdir "$stage"
verify "$out" || { echo "Check for stale packages in $out" >&2; exit 1; }
