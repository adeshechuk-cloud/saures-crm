"""Optional Chromium test for standalone HTML only, not React or backend."""
import unittest,os
from pathlib import Path
from playwright.sync_api import sync_playwright
ROOT=Path(__file__).resolve().parents[2]
class PreviewTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.p=sync_playwright().start();cls.browser=cls.p.chromium.launch(executable_path=os.environ.get('CHROMIUM_PATH','/usr/bin/chromium'),args=['--no-sandbox'])
    @classmethod
    def tearDownClass(cls): cls.browser.close();cls.p.stop()
    def page(self,w,h):
        p=self.browser.new_page(viewport={'width':w,'height':h});self.addCleanup(p.close);p.set_content((ROOT/'design/preview/index.html').read_text(encoding='utf-8'));return p
    def test_desktop(self):
        p=self.page(1440,1000);self.assertEqual(p.locator('h1').inner_text(),'Главная');self.assertTrue(p.locator('.brand img').evaluate('(img)=>img.complete && img.naturalWidth>0'));self.assertTrue(p.evaluate('document.documentElement.scrollWidth <= innerWidth'));p.get_by_role('button',name='Клиенты',exact=True).click();self.assertEqual(p.locator('h1').inner_text(),'Клиенты');p.keyboard.press('Control+k');self.assertEqual(p.evaluate('document.activeElement.id'),'search');p.locator('#search').fill('Логистика');p.keyboard.press('Enter');self.assertEqual(p.locator('h1').inner_text(),'Логистика');p.locator('#sample-primary').click();self.assertIn('работает',p.locator('#status').inner_text());p.locator('#client-name').fill('Тест');p.get_by_role('button',name='Сохранить',exact=True).click();self.assertIn('не отправлены',p.locator('#form-status').inner_text());p.locator('.task-check').first.check();self.assertEqual(p.locator('tbody tr').first.locator('.ui-status').inner_text(),'Выполнено')
    def test_mobile(self):
        p=self.page(390,844);self.assertTrue(p.evaluate('document.documentElement.scrollWidth <= innerWidth'));self.assertFalse(p.locator('#main-nav').is_visible());p.get_by_role('button',name='Меню',exact=True).click();self.assertTrue(p.locator('#main-nav').is_visible());p.get_by_role('button',name='Заказы',exact=True).click();self.assertEqual(p.locator('h1').inner_text(),'Заказы');self.assertFalse(p.locator('#main-nav').is_visible())
if __name__=='__main__': unittest.main()
