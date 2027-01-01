#!/usr/bin/env bash
# One offline package family per invocation. No site or installed image is modified.
set -euo pipefail
umask 077
repo=$(git rev-parse --show-toplevel)
infra=$repo/SAURES-CRM-frappe/infra
evidence=$repo/work/frappe-adaptation-evidence
work=$(realpath -e "${1:?Usage: build-debs.sh WORK xml|util|expat}")
case "$work/" in "$repo/"*) exit 2 ;; esac
family=${2:?Specify xml, util or expat}
case "$family" in
    xml|util|expat) ;;
    *) exit 2 ;;
esac
test -O "$work" && test "$(stat -c %a "$work")" = 700 || exit 2
case "$work" in *:*) exit 2 ;; esac
for dir in "$work/$family" "$work/xml"; do
    if [[ -L $dir ]] || [[ -d $dir && -n $(find "$dir" -type l -print -quit) ]]; then
        echo "Redirected inputs refused" >&2
        exit 2
    fi
done
cd "$repo"
bash tools/codex/build.sh --verify-base
image=$(cd "$infra" && python3 -B -c 'import canonical_image; print(canonical_image.FLAT_ID)')
verify_tools() {
    (cd "$work/$1"
     LC_ALL=C find tools -type f -print | LC_ALL=C sort > "$out/tools.list"
     awk '$2 ~ /^tools\// {print $2}' "$2" | LC_ALL=C sort | cmp - "$out/tools.list"
    )
}
verify() {
    (cd "$work/$1" && sha256sum --quiet -c "$2")
}
xml_lock=$infra/libxml2-inputs.sha256
util_lock=$evidence/e1-continuation/util-inputs.sha256
expat_dir=$evidence/e1-55dd8d5
out=$work/$family-patches
mkdir "$out"
run=(docker --context default run --rm --pull never --network none --user root
     --platform linux/amd64 --entrypoint /bin/sh -i)
case "$family" in
    xml)
        verify_tools xml "$xml_lock"
        verify xml "$xml_lock"
        mkdir -p "$work/xml/verified"
        "${run[@]}" -v "$work/xml:/out:ro" -v "$out:/out/verified" \
            "$image" -s < "$infra/libxml2-rebuild.sh"
        ;;
    util)
        verify_tools util "$util_lock"
        verify util "$util_lock"
        "${run[@]}" -v "$work/util:/inputs:ro" -v "$util_lock:/manifest:ro" \
            -v "$out:/out" "$image" -s < "$evidence/e1-continuation/util-build.sh"
        ;;
    expat)
        verify_tools xml "$xml_lock"
        verify xml "$xml_lock"
        verify expat "$expat_dir/expat-inputs.sha256"
        cmp "$work/expat/inputs.sha256" "$expat_dir/expat-inputs.sha256"
        "${run[@]}" -v "$work/xml/tools:/tools:ro" -v "$work/expat:/src:ro" \
            -v "$expat_dir/expat-build.sh:/build.sh:ro" -v "$out:/out" "$image" -s <<'SCRIPT'
set -eu
export DEBIAN_FRONTEND=noninteractive LC_ALL=C.UTF-8 TZ=UTC
dpkg -i /tools/*.deb >/tmp/install.log || { tail -12 /tmp/install.log; exit 1; }
apt-get check
mkdir /tmp/expat
cd /tmp/expat
cp /src/* .
cp /build.sh .
chown -R nobody:nogroup .
setpriv --reuid=nobody --regid=nogroup --clear-groups --no-new-privs sh build.sh
cp libexpat1_*amd64.deb /out/
SCRIPT
        ;;
esac
verify "$family-patches" "$infra/$family-patches.lock"
python3 -B tools/codex/fetch-debs.py --cache "$work" --group "$family-patches"
