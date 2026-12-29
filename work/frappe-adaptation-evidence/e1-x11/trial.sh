#!/bin/bash
# Offline trial on a disposable B01 image with an empty site and no network.
set -euo pipefail
export LC_ALL=C.UTF-8
snapshot() {
    local d=/tmp/"$1"
    mkdir -p "$d/etc" "$d/var/lib/dpkg"
    cp -L /etc/os-release /etc/debian_version "$d/etc"
    cp /var/lib/dpkg/status "$d/var/lib/dpkg"
    dpkg-query -W -f='${Package}\t${Version}\n' | sort > "$d/installed"
}
{
    cd /trial
    sha256sum -c packages.lock
    test "$(wc -l <packages.lock)" -eq 7
    set -- *.deb
    test "$#" -eq 7
    snapshot before
    mkdir -p /tmp/offline/empty
    : > /tmp/offline/none.list
    for p in *.deb; do cp "$p" "/tmp/offline/$(dpkg-deb -f "$p" Package).deb"; done
    DEBIAN_FRONTEND=noninteractive apt-get -y --no-install-recommends --no-remove \
        -o Dir::Etc::sourcelist=/tmp/offline/none.list -o Dir::Etc::sourceparts=/tmp/offline/empty install /tmp/offline/*.deb
    apt-get check
    test -z "$(dpkg --audit)"
    snapshot after
    cd /home/frappe/frappe-bench
    export HOME=/tmp
    setpriv --reuid="$(id -u frappe)" --regid="$(id -g frappe)" --clear-groups --no-new-privs env/bin/python -I -B - <<'PY'
import ctypes, hashlib, io, os, subprocess
from pathlib import Path
from pypdf import PdfReader

def packages(folder):
    lines = (Path('/tmp') / folder / 'installed').read_text().splitlines()
    result = dict(line.split('\t') for line in lines)
    assert len(result) == len(lines)
    return result

old, new = packages('before'), packages('after')
assert old.keys() == new.keys()
expected = {'libx11-6','libx11-data','libx11-xcb1','libxrender1','libxi6','libxtst6','libfontenc1'}
assert {name for name in old if old[name] != new[name]} == expected
assert not os.getuid() == 0 and not os.getenv('DISPLAY')
print('Inventory',len(new),'changed',len(expected))
for name in sorted(expected):
    print(name, old[name], new[name])
for soname in ('libX11.so.6','libX11-xcb.so.1','libXi.so.6','libXrender.so.1','libXtst.so.6','libfontenc.so.1'):
    lib = ctypes.CDLL(soname, mode=os.RTLD_NOW)
    file = (Path('/usr/lib/x86_64-linux-gnu') / soname).resolve(strict=True)
    assert str(file) in Path('/proc/self/maps').read_text()
    print(soname,hashlib.sha256(file.read_bytes()).hexdigest())
assert subprocess.check_output(['fc-match','sans']).strip()
print(subprocess.check_output(['chromium-headless-shell','--version'],text=True,timeout=45).strip())
blob = subprocess.run(['wkhtmltopdf','--quiet','--disable-javascript','--disable-local-file-access','-','-'],
                      input=b'<html><body><p>SAURES X11</p></body></html>',stdout=subprocess.PIPE,check=True,timeout=60)
pages = PdfReader(io.BytesIO(blob.stdout),strict=True).pages
assert len(pages)==1 and 'SAURES' in pages[0].extract_text()
print('PASS fontconfig and single readable PDF')
PY
} >&2
tar -C /tmp -cf - before after
