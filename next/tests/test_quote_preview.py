import os,unittest
from pathlib import Path
from playwright.sync_api import sync_playwright
ROOT=Path(__file__).resolve().parents[2]
class QuotePreview(unittest.TestCase):
 @classmethod
 def setUpClass(cls):
  cls.p=sync_playwright().start();cls.browser=cls.p.chromium.launch(executable_path=os.environ.get('CHROMIUM_PATH','/usr/bin/chromium'),args=['--no-sandbox'])
 @classmethod
 def tearDownClass(cls):cls.browser.close();cls.p.stop()
 def page(self,w,h):
  p=self.browser.new_page(viewport={'width':w,'height':h});self.addCleanup(p.close);p.set_content((ROOT/'design/quote-preview/index.html').read_text());return p
 def test_quote(self):
  p=self.page(1440,1000);self.assertEqual(p.locator('#total').inner_text(),'20\u00a0700,00 ₽');p.screenshot(path=str(ROOT/'design/quote-preview/desktop.png'),full_page=True)
  p.get_by_label('Скидка SAURES R5').fill('12,5');self.assertTrue(p.locator('#approval').is_visible());self.assertEqual(p.locator('#total').inner_text(),'18\u00a0825,00 ₽')
  p.locator('#tier').select_option('dealer');self.assertEqual(p.locator('#total').inner_text(),'11\u00a0295,00 ₽');p.locator('#query').fill('давления');self.assertEqual(p.locator('#catalog button').count(),1);p.locator('#catalog button').click();self.assertEqual(p.locator('.quote-line').count(),3);self.assertTrue(p.locator('#catalog button').is_disabled());p.locator('#submit').click();self.assertIn('Никаких данных не отправлено',p.locator('#quote-results').inner_text());p.get_by_label('Убрать Датчик давления').click();self.assertEqual(p.locator('.quote-line').count(),2)
 def test_invalid_mobile_dark(self):
  p=self.page(390,844);p.get_by_label('Количество SAURES R5').fill('0');self.assertTrue(p.locator('#submit').is_disabled());p.get_by_label('Количество SAURES R5').fill('1');self.assertFalse(p.locator('#submit').is_disabled());p.locator('#theme').click();self.assertTrue(p.locator('html').get_attribute('class')=='dark');self.assertTrue(p.evaluate('document.documentElement.scrollWidth <= innerWidth'));p.screenshot(path=str(ROOT/'design/quote-preview/mobile.png'),full_page=True);p.locator('#reset').click();self.assertTrue(p.locator('#submit').is_disabled())
if __name__=='__main__':unittest.main(verbosity=2)
