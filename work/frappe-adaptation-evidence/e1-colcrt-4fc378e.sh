#!/bin/bash
# Inside a disposable copy of the offline QEMU runner. No host mounts, no network.
set -euo pipefail
umask 077
test "$(id -u)" = 65534
if [[ ${2:-} == small ]]; then
    # The original runner has no /replay mount. Only use our new private directory.
    work=$(mktemp -d /tmp/short.XXXXXXXX)
    cat >"$work/smaller.cpio.gz"
    (cd "$work" && echo '181e504368ee2480dcdb09ac5fe56e3d23a91a7b3e2c6c05cc853a63e658fded  smaller.cpio.gz' | sha256sum -c -)
else
    work=$(mktemp -d /replay/colcrt.XXXXXXXX)
fi
cd "${1:-/tmp/util-capacity.iAF0ba5B}"
kernel=/kernel/boot/vmlinuz-6.1.0-59-cloud-amd64
sha256sum -c - <<'INPUTS'
8acf462da92e62a3392058082f7cb20f00897474768e0f5ed3f07a936e1b94f0  init
d97bf2ecefde86e56129ca8e305a35d788684b5079be004c2335b02f17136a0c  corrected.cpio.gz
6e571b30ca2dee3ec868c8515ddd6a66bc60d2f2ed16f7b83c4aca02950f2597  /kernel/boot/vmlinuz-6.1.0-59-cloud-amd64
INPUTS
src=$PWD
cd "$work"
export TMPDIR=$PWD
qemu-system-x86_64 --version | head -n 1
# Preserve guest setup, kernel, tests, user, timeouts and fixtures. Select only two
# components. Retain both outcomes even if the first schedule fails.
sed '/^exec \.\/tests\/run.sh /,$d' "$src/init" >init
cat >>init <<'GUEST'
sha256sum colcrt test_script tests/run.sh tests/ts/colcrt/regressions tests/ts/colcrt/hang1 tests/ts/script/options tests/expected/script/options-size || exit 3
ret=0
for n in 2 1; do
    echo "BEGIN-REPLAY jobs=$n"
    ./tests/run.sh --srcdir=/tmp/testonly --builddir=/tmp/testonly --nonroot --show-diff --verbose --parallel="$n" colcrt script/options
    rc=$?
    echo "END-REPLAY jobs=$n rc=$rc"
    if [ "$rc" != 0 ]; then ret=1; fi
done
# This supplementary trace cannot turn a failed test into a pass.
(
    set +e
    d=$(mktemp -d tests/output/diag.XXXXXXXX) || exit 3
    TIMEFORMAT="hang1 wall=%3R user=%3U sys=%3S cpu=%P"
    time timeout 2 env LC_ALL=C.UTF-8 ./colcrt <tests/ts/colcrt/hang1 >"$d/o" 2>"$d/e"
    echo "hang1 rc=$?"
    wc -c "$d/o" "$d/e"
    export SCRIPT_TEST_SECOND_SINCE_EPOCH=1432489398 TZ=GMT SCRIPT_DEBUG=8
    unset ULPTY_DEBUG
    for i in 1 2; do
        opt=; [ "$i" = 2 ] && opt=-a
        TIMEFORMAT="pty$i wall=%3R user=%3U sys=%3S"
        time ./test_script $opt --quiet --output-limit 9 --command "echo $i:1234567890" "$d/log" </dev/null >"$d/o$i" 2>"$d/t$i"
        r=$?
        echo "pty$i rc=$r"
        printf "%s:1234567890\r\n" "$i" >"$d/want$i"
        if cmp "$d/want$i" "$d/o$i"; then
            echo "stdout$i $(wc -c <"$d/o$i") bytes"
        fi
        grep -Eo "append [0-9]+ bytes" "$d/t$i"
    done
    echo "$r" >>"$d/log"
    wc -c "$d/log"
    cmp tests/expected/script/options-size "$d/log"
) || echo "DIAG differs"
exit "$ret"
'
rc=$?
echo "END-UTIL rc=$rc"
GUEST
bash -n init
chmod 755 init
touch -d @0 init
if [[ ${2:-} == small ]]; then
    mv smaller.cpio.gz replay.gz
else
    cp "$src/corrected.cpio.gz" replay.gz
fi
truncate -s "$(( ($(stat -c %s replay.gz) + 3) / 4 * 4 ))" replay.gz
echo init | cpio --reproducible -o --owner=0:0 -H newc | gzip -n -1 >>replay.gz
sha256sum init replay.gz
timeout -k 10 900 qemu-system-x86_64 -machine pc,accel=tcg -cpu max -smp 2 -m 1248M \
    -nodefaults -display none -nic none -no-reboot -serial stdio -kernel "$kernel" \
    -initrd replay.gz -append 'console=ttyS0 panic=-1 quiet random.trust_cpu=on' </dev/null | tee console
tr -d '\r' <console >report
grep -qx 'END-UTIL rc=0' report
grep -qx 'END-REPLAY jobs=2 rc=0' report
grep -qx 'END-REPLAY jobs=1 rc=0' report
test "$(grep -c 'All 3 tests PASSED' report)" = 2
for name in hang1 size; do
    test "$(grep -Ec "[[:space:]]$name +\.\.\. OK$" report)" = 2
done
for count in 3 4 12; do
    test "$(grep -c "OK (all $count sub-tests PASSED)" report)" = 2
done
echo 'colcrt and script/options replay verified'
