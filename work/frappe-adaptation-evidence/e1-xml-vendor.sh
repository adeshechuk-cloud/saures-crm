#!/bin/bash
# Run from SAURES-CRM-frappe with the reviewed libxml2 source cache and an exact B01 image ID.
set -euo pipefail
umask 077
inputs=${1:?input directory required}
image=${2:?image ID required}
[[ "$inputs" = /* && "$image" =~ ^sha256:[0-9a-f]{64}$ ]]
context=$(python3 -B -c 'import sys;sys.path.insert(0,"infra");import local;print(local.Docker().context)')
engine=(docker --context "$context")
base=$(sed -n 's/^base=//p' infra/libxml2-prepare.sh)
test "$("${engine[@]}" image inspect "$image" --format '{{.Id}}')" = "$image"
tmp=$(mktemp -d "${TMPDIR:-/tmp}/e1-vendor.XXXXXXXX")
trap 'rm -rf -- "$tmp"' EXIT
mkdir -p "$tmp/stage/verified" "$tmp/stage/tools"
while read -r digest filename; do
    [[ "$filename" =~ ^(tools/)?[a-zA-Z0-9._+%~-]+$ ]]
    [[ -f "$inputs/$filename" && ! -L "$inputs/$filename" ]] || exit 1
    cp "$inputs/$filename" "$tmp/stage/$filename"
done <infra/libxml2-inputs.sha256
[[ -f "$inputs/libxml2-2.9.14.tar.xz" && ! -L "$inputs/libxml2-2.9.14.tar.xz" ]] || exit 1
cp "$inputs/libxml2-2.9.14.tar.xz" "$tmp/stage/"
lock=$PWD/infra/libxml2-inputs.sha256
(cd "$tmp/stage" && shasum -a 256 -c "$lock" >/dev/null &&
 echo "60d74a257d1ccec0475e749cba2f21559e48139efba6ff28224357c7c798dfee  libxml2-2.9.14.tar.xz" | shasum -a 256 -c -)
# Use the same source preparation as the package, stopping before packaging.
sed '/^cat >\/tmp\/revision/,$d' infra/libxml2-rebuild.sh >"$tmp/prepare.sh"
grep -q '^dpkg-source --before-build' "$tmp/prepare.sh"
common=(--pull never --rm -i --platform linux/amd64 --cpus 1 --memory 700m --network none)
"${engine[@]}" run "${common[@]}" --user root --mount "type=bind,src=$tmp/stage,dst=/out,readonly" \
    --mount "type=bind,src=$tmp/prepare.sh,dst=/prepare.sh,readonly" --entrypoint /bin/bash "$base" -se >"$tmp/check.tar" <<'BUILD'
set -o pipefail
{
. /prepare.sh
./configure --without-python --prefix=/usr > /tmp/configure.log
mkdir /tmp/vendortest
cc -O1 -I. -Iinclude -o /tmp/vendortest/testrecurse testrecurse.c -l:libxml2.so.2 -lpthread
sha256sum testrecurse.c /tmp/vendortest/testrecurse
tar -C /tmp/vendortest --strip-components=1 -xf /out/libxml2-2.9.14.tar.xz libxml2-2.9.14/test libxml2-2.9.14/result
cp -R test result /tmp/vendortest/
} >&2
tar -C /tmp/vendortest -cf - testrecurse test result
BUILD
"${engine[@]}" run "${common[@]}" --user frappe --cap-drop ALL --security-opt no-new-privileges \
    --read-only --tmpfs /tmp:rw,exec,nosuid,nodev,mode=1777,size=180m --entrypoint /bin/bash "$image" -ec '
set -o pipefail
cd /tmp
tar xf -
lib=$(ldd ./testrecurse | awk "\$1==\"libxml2.so.2\" {print \$3}")
test "$(readlink -f "$lib")" = /usr/lib/x86_64-linux-gnu/libxml2.so.2.9.14
echo "3ffa1ff75cb823b8a965d7b10a16917787953e994fbd3c81b0d686094ec1a603  $lib" | sha256sum -c -
sha256sum ./testrecurse "$lib"
timeout 180 ./testrecurse 2>&1 | tee result.log
grep -Fxq "Total 9 tests, no errors" result.log
' <"$tmp/check.tar"
