"""B01 only. Exercise the Framework's PDF path and check both vendored pip subsets."""
from importlib.util import find_spec
from io import BytesIO
import json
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
for site in (Path("/usr/local/lib/python3.14/site-packages"), Path("env/lib/python3.14/site-packages")):
    vendor = site / "pip/_vendor"
    bom = json.loads((vendor / "bom.cdx.json").read_bytes())
    assert any(c.get("purl") == "pkg:pypi/setuptools@70.3.0" for c in bom["components"])
    assert (vendor / "pkg_resources/__init__.py").exists() and not (vendor / "setuptools").exists()
    files = list(vendor.rglob("*.py"))
    assert files and not any(p.name == "package_index.py" or b"class PackageIndex" in p.read_bytes()
                             for p in files)
    print("pip vendor", site, len(files), "Python files, no PackageIndex", flush=True)

from lxml import etree
from pypdf import PdfReader
from frappe.utils import pdf
import pdfkit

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
