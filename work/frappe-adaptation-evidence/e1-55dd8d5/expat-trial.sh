#!/bin/sh
# Disposable B01 image only. No sites, secrets, host sockets, network or database.
set -eu
cd /trial
sha256sum -c lib.sha256
test "$(dpkg-query -W -f='${Version}' libexpat1)" = '2.11.0-2~bpo13+saures1'
dpkg-query -W -f='${binary:Package} ${Version}\n' >/tmp/before
DEBIAN_FRONTEND=noninteractive apt-get --no-install-recommends --no-remove -o Dir::Etc::sourcelist=/dev/null -o Dir::Etc::sourceparts=- -y install /trial/libexpat1_*.deb
apt-get check
test -z "$(dpkg --audit)"
dpkg-query -W -f='${binary:Package} ${Version}\n' >/tmp/after
grep -v '^libexpat1:' /tmp/before >/tmp/base
grep -v '^libexpat1:' /tmp/after >/tmp/trial
cmp /tmp/base /tmp/trial
test "$(dpkg-query -W -f='${Version}' libexpat1)" = '2.11.0-2~bpo13+saures2'
sha256sum /usr/lib/x86_64-linux-gnu/libexpat.so.1; wc -l /tmp/after
cd /home/frappe/frappe-bench
export HOME=/tmp
exec setpriv --reuid="$(id -u frappe)" --regid="$(id -g frappe)" --clear-groups --no-new-privs env/bin/python -B - <<'PY'
import ctypes, io, subprocess, xml.etree.ElementTree as ET
from pypdf import PdfReader
lib = ctypes.CDLL("libexpat.so.1")
lib.XML_ExpatVersion.restype = ctypes.c_char_p
assert lib.XML_ExpatVersion() == b'expat_2.11.0'
assert ET.fromstring("<root>Тест</root>").text == "Тест"
assert subprocess.check_output(["fc-match","sans"]).strip()
print(subprocess.check_output(["chromium-headless-shell","--version"],text=True).strip())
pdf = subprocess.run(["wkhtmltopdf","--quiet","--disable-javascript","--disable-local-file-access","-","-"],input=b"<p>B01 test</p>",stdout=subprocess.PIPE,check=True,timeout=60)
pages=PdfReader(io.BytesIO(pdf.stdout),strict=True).pages
assert len(pages)==1 and 'B01' in pages[0].extract_text()
print("Expat 2.11.0, XML, fontconfig and one readable PDF page OK")
PY
