"""Exercise the saved snapshot renderer in Chromium; no external resources."""
import base64, os, unittest, tempfile, sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from local_documents import render
from playwright.sync_api import sync_playwright
from browser_runtime import chromium_options

class PrintPreview(unittest.TestCase):
    def test_a4(self):
        q=dict(id=1,version=1,created='2026-12-09T12:00:00+00:00',title='Коммерческое предложение',client_snapshot='Демо-компания 001',valid_until='2030-01-01',status='Готово',total=1020000,terms='Демонстрационная спецификация. Условия оплаты и доставки уточняются.')
        items=[dict(name='Контроллер SAURES R1',sku='DEMO-R1',quantity=2,unit_price=600000,discount_bp=1500,line_total=1020000)]
        html=render(q,items,'2026-12-09').replace('/brand-logo.png','data:image/png;base64,'+base64.b64encode((ROOT/'web/brand-logo.png').read_bytes()).decode())
        with sync_playwright() as pw:
            browser=pw.chromium.launch(**chromium_options())
            page=browser.new_page(viewport={'width':1000,'height':1150});page.set_content(html);page.add_style_tag(content=(ROOT/'web/quote-print.css').read_text());page.emulate_media(media='print')
            self.assertTrue(page.get_by_text('Итого: 10\u00a0200,00 ₽',exact=True).is_visible());self.assertFalse(page.locator('.screen-only').is_visible())
            self.assertTrue(page.locator('header img').evaluate('(e)=>e.complete && e.naturalWidth>0'))
            with tempfile.TemporaryDirectory() as td:
                pdf=Path(os.environ.get('SAURES_PRINT_PDF',str(Path(td)/'preview.pdf')))
                page.pdf(path=str(pdf),prefer_css_page_size=True,print_background=True)
                self.assertTrue(pdf.read_bytes().startswith(b'%PDF-'))
            browser.close()

if __name__=='__main__':unittest.main(verbosity=2)
