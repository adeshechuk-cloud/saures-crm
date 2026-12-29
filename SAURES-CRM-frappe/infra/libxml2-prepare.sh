#!/bin/sh
# Run from the host. Fetch sources and compiler packages, then compile offline.
set -eu
cd "$(dirname "$0")"
umask 077
context=$(python3 -B -c 'import local; print(local.Docker().context)')
export LC_ALL=C
base=ghcr.io/frappe/crm@sha256:c27868f8d1e9974247452f52839791835121c8984b1c9e3ba70fa968f7511a55
out=.runtime/xml-patches
test ! -L .runtime && test ! -L "$out" || exit 1
mkdir -p "$out"
if (cd "$out" && shasum -a 256 -c ../../xml-patches.lock) 2>/dev/null; then exit 0; fi
stage=$(mktemp -d "$out/build.XXXXXXXX")
mkdir "$stage/verified"
# No Ubuntu binary or APT repository is added to Debian. The source archive
# is pinned from the independently verified noble-security Sources index.
pkg=libxml2_2.9.14+dfsg-1.3ubuntu3.10.debian.tar.xz
curl --fail --silent --show-error --proto '=https' --retry 2 \
    "https://security.ubuntu.com/ubuntu/pool/main/libx/libxml2/$pkg" -o "$stage/$pkg"
docker --context "$context" run --rm -i --pull never --user root --platform linux/amd64 --cpus 1 --memory 650m \
    --mount "type=bind,src=$PWD/$stage,dst=/out" --entrypoint /bin/sh "$base" -s <<'APT'
set -eu
export LC_ALL=C DEBIAN_FRONTEND=noninteractive
sed -i 's@http://deb.debian.org/@https://deb.debian.org/@g;s/^Types: deb$/Types: deb deb-src/' /etc/apt/sources.list.d/debian.sources
apt-get -o Acquire::Retries=2 -o APT::Update::Error-Mode=any update
cd /out
apt-get source --download-only libxml2=2.12.7+dfsg+really2.9.14-2.1+deb13u3
apt-get -y -o Acquire::Retries=2 --no-install-recommends --download-only install \
    build-essential debhelper rename g++ gcc libc6-dev make dpkg-dev liblzma-dev zlib1g-dev patch pkg-config
mkdir tools
cp /var/cache/apt/archives/*.deb tools/
APT
# Reject changes in the complete compiler input set, including extra .debs.
(cd "$stage" && shasum -a 256 libxml2_*.tar.xz *.dsc tools/*.deb) | cmp - libxml2-inputs.sha256
docker --context "$context" run --rm -i --pull never --network none --user root --platform linux/amd64 --cpus 2 --memory 1350m \
    --mount "type=bind,src=$PWD/$stage,dst=/out" --entrypoint /bin/sh "$base" -s < libxml2-rebuild.sh
(cd "$stage/verified" && shasum -a 256 *.deb) | cmp - xml-patches.lock
mv "$stage"/verified/*.deb "$out/"
