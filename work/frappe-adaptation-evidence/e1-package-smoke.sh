#!/bin/sh
# Inside the exact B01 candidate. Stdin to a one-shot frappe container with no network.
set -eu
test "$(id -un)" = frappe
test "$(awk '/^NoNewPrivs:/{print $2}' /proc/self/status)" = 1
test "$(awk '/^CapEff:/{print $2}' /proc/self/status)" = 0000000000000000
test -z "${DISPLAY:-}"
test ! -e /tmp/.X11-unix
for tool in pip pip3 pip3.14 git vim curl gpg psql krb5kdc kadmind kdb5_util dpkg-source sqlite3; do
    if command -v "$tool"; then exit 1; fi
done
echo 'frappe, empty CapEff, NoNewPrivs, no X11 socket or DISPLAY'
echo 'absent git vim curl gpg psql krb5kdc kadmind kdb5_util dpkg-source sqlite3'
dpkg-query -W libxml2 libmariadb3 libsqlite3-0 libexpat1 nginx libnss3 libacl1 libudev1 libsystemd0
test -z "$(dpkg --audit)"
for name in libkrb5-3 libgssapi-krb5-2 libk5crypto3 libkrb5support0 libpq5; do
    if dpkg-query -W "$name" >/dev/null 2>&1; then exit 1; fi
done
test -z "$(find env /usr/lib /opt/saures -name 'libkrb5*.so*' -print)"
sha256sum /etc/nginx/nginx.conf /etc/nginx/mime.types /etc/nginx/snippets/security_headers.conf
for llvm in /usr/lib/x86_64-linux-gnu/libLLVM.so.19*; do
    test -f "$llvm" || continue
    ldd "$llvm" | grep 'libxml2.so.2 => /'
done
bench --version
chromium-headless-shell --version
wkhtmltopdf --version
printf '%s' '<html><body><p>SAURES B01</p></body></html>' |
    wkhtmltopdf --quiet --disable-local-file-access --disable-javascript - /tmp/test.pdf
env/bin/python -B - <<'PY'
import ctypes as c
import importlib.util as iu
import importlib.metadata as md
from pypdf import PdfReader

assert not iu.find_spec("orjson")
assert md.version("pypdf") == "7.4.2"
assert md.version("frappe") == "16.67.1+saures.2"
assert not iu.find_spec("psycopg2") and md.version("plutoprint") == "0.24.0"
from io import BytesIO
import plutoprint
book = plutoprint.Book()
book.load_html("<p>SAURES CRM 42</p>")
output = BytesIO()
book.write_to_pdf_stream(output)
assert len(PdfReader(output).pages) == 1
print("PlutoPrint", md.version("plutoprint"), "one readable page")
p = PdfReader("/tmp/test.pdf", strict=True)
assert len(p.pages) == 1 and "SAURES" in p.pages[0].extract_text()
print("pypdf", md.version("pypdf"), "wkhtmltopdf text roundtrip OK")
lib = c.CDLL("libxml2.so.2")
lib.xmlReadMemory.argtypes = [c.c_char_p, c.c_int, c.c_char_p, c.c_char_p, c.c_int]
lib.xmlReadMemory.restype = c.c_void_p
lib.xmlFreeDoc.argtypes = [c.c_void_p]
lib.xmlFreeDoc.restype = None
xml = "<root><test>Проверка</test></root>".encode()
doc = lib.xmlReadMemory(xml, len(xml), None, b"UTF-8", 2048)
assert doc
lib.xmlFreeDoc(doc)
print("libxml2.so.2 UTF-8 document OK")
PY
