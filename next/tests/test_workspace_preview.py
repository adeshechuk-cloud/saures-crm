import os, unittest
from pathlib import Path
from playwright.sync_api import sync_playwright
ROOT=Path(__file__).resolve().parents[2]
class WorkspacePreview(unittest.TestCase):
 @classmethod
 def setUpClass(cls):
  cls.p=sync_playwright().start();cls.browser=cls.p.chromium.launch(executable_path=os.environ.get('CHROMIUM_PATH','/usr/bin/chromium'),args=['--no-sandbox'])
 @classmethod
 def tearDownClass(cls):cls.browser.close();cls.p.stop()
 def page(self,w,h):
  p=self.browser.new_page(viewport={'width':w,'height':h});self.addCleanup(p.close);p.set_content((ROOT/'design/workspace-preview/index.html').read_text());return p
 def test_client(self):
  p=self.page(1440,1000);self.assertIn('ДемоТепло',p.locator('h1').inner_text());p.screenshot(path=str(ROOT/'design/workspace-preview/client.png'),full_page=True)
  for tab,expected in [('profile','Демо-инженер'),('sales','Контроллеры R5'),('orders','31\u00a0500,00 ₽'),('timeline','TELEGRAM'),('service','DEMO-123'),('tasks','Согласовать поставку'),('finance','15\u00a0000,00 ₽'),('partner','Монтаж и диспетчеризация')]:
   p.locator('[data-client-tab='+tab+']').click();self.assertIn(expected,p.locator('#demo-content').inner_text())
  p.locator('[data-client-tab=profile]').click();self.assertIn('Реквизиты',p.locator('#demo-content').inner_text());p.locator('[data-client-tab=profile]').hover();self.assertEqual(p.locator('[data-client-tab=profile]').evaluate('(e)=>getComputedStyle(e).backgroundColor'),'rgb(0, 102, 191)');p.screenshot(path=str(ROOT/'design/workspace-preview/profile.png'),full_page=True)
  p.locator('[data-demo=registry]').click();p.locator('#registry-search').fill('Казань');self.assertEqual(p.locator('tbody tr:visible').count(),1);self.assertIn('ДемоМонтаж',p.locator('tbody tr:visible').inner_text())
  p.screenshot(path=str(ROOT/'design/workspace-preview/registry.png'),full_page=True)
 def test_order_calendar(self):
  p=self.page(1440,1000);p.locator('[data-demo=order]').click();self.assertIn('31\u00a0500,00 ₽',p.locator('#demo-content').inner_text());self.assertEqual(p.locator('tbody tr').count(),2)
  p.locator('[data-demo=calendar]').click();self.assertEqual(p.locator('.calendar-day').count(),42);self.assertEqual(p.locator('.calendar-task').count(),2);p.screenshot(path=str(ROOT/'design/workspace-preview/calendar.png'),full_page=True)
 def test_mobile_dark(self):
  p=self.page(390,844);p.locator('[data-client-tab=service]').click();self.assertTrue(p.evaluate('document.documentElement.scrollWidth <= innerWidth'));p.get_by_label('Тема оформления').select_option('dark');self.assertEqual(p.locator('html').get_attribute('data-color-scheme'),'dark');p.screenshot(path=str(ROOT/'design/workspace-preview/mobile.png'),full_page=True)
  p.get_by_role('button',name='Меню',exact=True).click();p.locator('[data-section=tasks]').click();self.assertFalse(p.locator('#main-nav').is_visible());self.assertEqual(p.locator('.calendar-day').count(),42);self.assertTrue(p.evaluate('document.documentElement.scrollWidth <= innerWidth'))
if __name__=='__main__':unittest.main(verbosity=2)
