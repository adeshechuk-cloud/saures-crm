"""B01 only. Exercise the Framework's PDF path and check both runtime Python installations."""
from importlib.util import find_spec
from io import BytesIO
from pathlib import Path
import sys
from unittest.mock import patch

sys.path.insert(0, "/opt/saures")
import ops

if not __debug__:
    raise SystemExit("Assertions required")
cfg = ops.site_config()
assert ops.SITE == "saures-test.localhost" and cfg["saures_local_owner"] == ops.owner()
assert cfg["saures_b01"] == cfg["mute_emails"] == 1
assert cfg["saures_messenger_network"] == cfg["saures_telephony_network"] == 0
assert find_spec("orjson") is None
assert find_spec("pip") is None
for prefix in (Path("/usr/local"), Path("env")):
    site = prefix / "lib/python3.14/site-packages"
    assert site.is_dir() and not (site / "pip").exists() and not list(site.glob("pip-*.dist-info"))
    assert all(not (prefix / "bin" / exe).exists() for exe in ("pip", "pip3", "pip3.14"))
    print("no installed pip", prefix, flush=True)

from lxml import etree
from pypdf import PdfReader
from frappe.utils import pdf
import pdfkit
import plutoprint

print("lxml linked libxml2", etree.LIBXML_VERSION, "compiled", etree.LIBXML_COMPILED_VERSION, flush=True)
assert pdfkit.api.PDFKit is pdfkit.pdfkit.PDFKit is pdfkit.PDFKit is pdf.FrappePDFKit
html = '<html><head><meta name="pdfkit-page-size" content="A5"></head><body>SAURES B01</body></html>'
assert pdf.FrappePDFKit._find_options_in_meta(None, html) == {}
frappe = ops.connect()
try:
    original = pdf.FrappePDFKit.command
    observed = []

    def checked_command(kit, *args, **kwargs):
        command = original(kit, *args, **kwargs)
        flags = set(command)
        assert {"--disable-javascript", "--disable-local-file-access"} <= flags
        assert not flags.intersection({"--enable-javascript", "--enable-local-file-access", "--allow"})
        observed.append(True)
        return command

    with patch.object(pdf.FrappePDFKit, "command", checked_command):
        buf = pdf.get_pdf(html)
    assert observed
    print("get_pdf command disables JavaScript and local file access")
    doc = PdfReader(BytesIO(buf), strict=True)
    assert len(doc.pages) == 1 and "SAURES" in doc.pages[0].extract_text()
    print("Framework PDFKit ignores HTML option, get_pdf rendered one readable page")
finally:
    frappe.db.rollback()
    frappe.destroy()

# Test PlutoPrint directly. The synthetic HTML uses only an installed font.
expected = ("Первая страница. Счёт 101", "Вторая страница. Итог 202")
book = plutoprint.Book()
book.load_html(f"""<!doctype html><html lang="ru"><head><meta charset="utf-8">
<style>body {{ font-family: "DejaVu Sans" }} p + p {{ page-break-before: always }}</style>
</head><body><p>{expected[0]}</p><p>{expected[1]}</p></body></html>""")
rendered = BytesIO()
book.write_to_pdf_stream(rendered)
rendered.seek(0)
pages = PdfReader(rendered, strict=True).pages
assert len(pages) == 2
assert tuple(" ".join(page.extract_text().split()) for page in pages) == expected
print("PlutoPrint rendered two pages with matching Cyrillic text in order")
