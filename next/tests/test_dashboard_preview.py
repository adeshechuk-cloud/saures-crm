"""Chromium smoke test of standalone generated JSX-derived HTML; no backend."""
import os, unittest
from pathlib import Path
from playwright.sync_api import sync_playwright
ROOT=Path(__file__).resolve().parents[2]
class DashboardPreview(unittest.TestCase):
 @classmethod
 def setUpClass(cls):
  cls.p=sync_playwright().start();cls.browser=cls.p.chromium.launch(executable_path=os.environ.get('CHROMIUM_PATH','/usr/bin/chromium'),args=['--no-sandbox'])
 @classmethod
 def tearDownClass(cls): cls.browser.close();cls.p.stop()
 def page(self,w,h):
  p=self.browser.new_page(viewport={'width':w,'height':h});self.addCleanup(p.close);p.set_content((ROOT/'design/dashboard-preview/index.html').read_text());return p
 def test_desktop(self):
  p=self.page(1648,928);self.assertEqual(p.locator('.dash-kpi').count(),4);self.assertEqual(p.locator('.dash-panel[data-slot=card]').count(),7);self.assertEqual(p.locator('.dash-panel [data-slot=card-content]').count(),7);self.assertEqual(p.locator('.funnel-row').count(),6);self.assertEqual(p.locator('.message-row').count(),4);self.assertTrue(p.locator('.brand img').evaluate('(img)=>img.complete && img.naturalWidth>0'));self.assertTrue(p.evaluate('document.documentElement.scrollWidth <= innerWidth'));self.assertIn('Не подключено',p.locator('.dash-support').inner_text());p.screenshot(path=str(ROOT/'design/dashboard-preview/desktop.png'),full_page=True)
  p.locator('[data-channel=telegram]').click();self.assertEqual(p.locator('.message-row').count(),1);self.assertIn('Дилерский запрос',p.locator('.message-row').inner_text());self.assertEqual(p.locator('[data-channel=telegram]').get_attribute('aria-pressed'),'true');p.locator('[data-channel=all]').click();self.assertEqual(p.locator('.message-row').count(),4);p.locator('[data-nav=orders]').first.click();self.assertIn('Предпросмотр',p.locator('#preview-status').inner_text());p.keyboard.press('Control+k');self.assertEqual(p.evaluate('document.activeElement.id'),'search')
 def test_mobile(self):
  p=self.page(390,844);self.assertTrue(p.evaluate('document.documentElement.scrollWidth <= innerWidth'));self.assertFalse(p.locator('#main-nav').is_visible());p.get_by_role('button',name='Меню').click();self.assertTrue(p.locator('#main-nav').is_visible());p.locator('[data-section=orders]').click();self.assertFalse(p.locator('#main-nav').is_visible());p.screenshot(path=str(ROOT/'design/dashboard-preview/mobile.png'),full_page=True)
 def test_shell_theme_and_collapse(self):
  p=self.page(1648,928);self.assertEqual(p.locator('.tail-nav-group').count(),3);self.assertEqual(p.locator('.tail-inset .app-header').count(),1);p.get_by_role('button',name='Свернуть меню').click();self.assertTrue(p.locator('.tail-layout').evaluate("el=>el.classList.contains('is-collapsed')"));self.assertFalse(p.locator('[data-section=clients] span').is_visible());self.assertTrue(p.get_by_role('button',name='Клиенты',exact=True).is_visible());p.get_by_role('button',name='Развернуть меню').click();self.assertTrue(p.locator('[data-section=clients] span').is_visible());p.get_by_label('Тема оформления').select_option('dark');self.assertEqual(p.locator('html').get_attribute('data-color-scheme'),'dark');self.assertTrue(p.evaluate('document.documentElement.scrollWidth <= innerWidth'));p.screenshot(path=str(ROOT/'design/dashboard-preview/dark.png'),full_page=True);p.emulate_media(color_scheme='dark');p.get_by_label('Тема оформления').select_option('auto');self.assertEqual(p.locator('html').get_attribute('data-color-scheme'),'dark');p.emulate_media(color_scheme='light');p.wait_for_function("document.documentElement.dataset.colorScheme==='light'");p.get_by_label('Тема оформления').select_option('light')
 def test_mobile_backdrop(self):
  p=self.page(390,844);p.get_by_role('button',name='Меню',exact=True).click();self.assertTrue(p.locator('.nav-backdrop').is_visible());p.locator('.nav-backdrop').click(position={'x':380,'y':20});self.assertFalse(p.locator('#main-nav').is_visible());p.get_by_role('button',name='Меню',exact=True).click();p.keyboard.press('Escape');self.assertFalse(p.locator('#main-nav').is_visible());self.assertTrue(p.evaluate('document.documentElement.scrollWidth <= innerWidth'))
if __name__=='__main__':unittest.main(verbosity=2)
