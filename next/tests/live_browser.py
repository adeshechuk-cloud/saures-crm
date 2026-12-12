"""Live React/Nest/PG smoke; never uses offline HTML or mocks."""
import os, unittest
from playwright.sync_api import sync_playwright, expect

class LiveBrowser(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if os.environ.get('SAURES_PILOT_DEMO')!='1':raise RuntimeError('Demo gate only')
        cls.p=sync_playwright().start();path=os.environ.get('CHROMIUM_PATH');cls.browser=cls.p.chromium.launch(**({'executable_path':path} if path else {}))
    @classmethod
    def tearDownClass(cls):cls.browser.close();cls.p.stop()
    def page(self,role,width=1440,height=1000):
        page=self.browser.new_page(viewport={'width':width,'height':height});self.addCleanup(page.close)
        errors=[];page.on('pageerror',lambda e:errors.append(str(e)));self.addCleanup(lambda:self.assertEqual(errors,[]))
        r=page.goto('http://127.0.0.1:8790/',wait_until='networkidle');self.assertEqual(r.status,200)
        expect(page.get_by_role('heading',name='Вход в CRM')).to_be_visible()
        page.get_by_label('Логин').fill(role);page.get_by_label('Пароль').fill(os.environ['PILOT_'+role.upper()+'_PASSWORD']);page.get_by_role('button',name='Войти',exact=True).click()
        expect(page.get_by_role('heading',name='Главная',exact=True)).to_be_visible();expect(page.get_by_role('region',name='Показатели')).to_be_visible(timeout=20000)
        return page
    def test_local_swagger(self):
        page = self.browser.new_page()
        self.addCleanup(page.close)
        unexpected = []
        page.on('request', lambda request: unexpected.append(request.url)
                if not request.url.startswith('http://127.0.0.1:8790/') else None)
        response = page.goto('http://127.0.0.1:8790/api/v1/docs')
        self.assertEqual(response.status, 200)
        expect(page.get_by_text('/api/v1/health/live', exact=True)).to_be_visible()
        expect(page.get_by_text('/api/v1/ready', exact=True)).to_be_visible()
        self.assertEqual(unexpected, [])

    def test_manager_live(self):
        p=self.page('manager');expect(p.locator('[data-section=integrations]')).to_have_count(0)
        expect(p.get_by_text('Мои записи',exact=False)).to_be_visible();p.get_by_label('Период').select_option('7');expect(p.get_by_role('region',name='Показатели')).to_be_visible()
        p.locator('[data-section=clients]').click();expect(p.get_by_role('heading',name='Клиенты',exact=True)).to_be_visible();expect(p.locator('tbody tr').first).to_be_visible()
        p.get_by_label('Поиск по всей базе').fill('+7 (000) 000-00-01')
        expect(p.locator('tbody tr')).to_have_count(2)
        expect(p.locator('tbody tr td:first-child').first).to_have_text('1')
        expect(p.get_by_role('cell',name='DEMO PROFILE OWNER',exact=True)).to_be_visible()
        p.get_by_label('Поиск по всей базе').fill('DEMO-NO-MATCH-XYZ');expect(p.get_by_text('Нет записей по текущему фильтру')).to_be_visible()
        p.get_by_role('button',name='Выйти',exact=True).click();expect(p.get_by_role('heading',name='Вход в CRM')).to_be_visible()
    def test_client_duplicate_check(self):
        page=self.page('manager')
        page.locator('[data-section=clients]').click()
        row=page.locator('tbody tr').filter(has=page.locator('td:first-child').get_by_text('1',exact=True))
        row.get_by_role('button',name='Открыть').click()
        page.locator('[data-client-tab=profile]').click()
        page.get_by_role('button',name='Проверить совпадения').click()
        candidate=page.get_by_role('listitem').filter(has_text='DEMO PROFILE OWNER')
        expect(candidate).to_be_visible()
        expect(candidate).to_contain_text('ИНН, Телефон')
        expect(page.get_by_text('DEMO PROFILE FOREIGN',exact=True)).to_have_count(0)
        candidate.get_by_role('button',name='DEMO PROFILE OWNER').click()
        expect(page.get_by_role('heading',name='DEMO PROFILE OWNER',exact=True)).to_be_visible()
    def test_global_order_lookup(self):
        page=self.page('admin')
        page.locator('[data-section=orders]').click()
        search=page.get_by_label('Поиск по всей базе')
        search.fill('demo-1')
        expect(page.locator('tbody tr')).to_have_count(1)
        expect(page.locator('tbody tr td:first-child')).to_have_text('1')
        search.fill('DEMO-NO-MATCH-XYZ')
        expect(page.get_by_text('Нет записей по текущему фильтру')).to_be_visible()
    def test_migrated_call_audio_loads(self):
        page=self.page('manager')
        page.locator('[data-section=communication]').click()
        # Match the first column, since the ID can recur in other columns.
        row=page.locator('tbody tr').filter(has=page.locator('td:first-child').get_by_text('1',exact=True))
        row.get_by_role('button',name='Открыть').click()
        page.get_by_role('button',name='Загрузить аудиозапись').click()
        audio=page.locator('audio')
        expect(audio).to_be_visible()
        page.wait_for_function("document.querySelector('audio')?.readyState >= 1")
        self.assertGreater(audio.evaluate('element => element.duration'),0)
    def test_admin_reissues_portal_access(self):
        page=self.page('admin')
        page.locator('[data-section=security]').click()
        page.get_by_role('button',name='Загрузить перенесённые аккаунты').click()
        page.get_by_role('button',name='Выдать доступ').click()
        page.get_by_label('Новый логин').fill('browser-reissued-client')
        page.get_by_label('Новый пароль',exact=True).fill('Synthetic-Browser-Client-1')
        page.get_by_role('button',name='Создать доступ').click()
        expect(page.get_by_text('Доступ выдан.',exact=False)).to_be_visible()
        expect(page.get_by_role('button',name='Выдать доступ')).to_have_count(0)
    def test_staff_password_rotation(self):
        page=self.page('manager')
        original=os.environ['PILOT_MANAGER_PASSWORD']
        replacement=original+'-browser'
        def rotate(current,next_password):
            page.locator('[data-section=security]').click()
            page.get_by_label('Текущий пароль').fill(current)
            page.get_by_label('Новый пароль сотрудника').fill(next_password)
            page.get_by_role('button',name='Сменить пароль и выйти').click()
            expect(page.get_by_role('heading',name='Вход в CRM')).to_be_visible()
        rotate(original,replacement)
        page.get_by_label('Логин').fill('manager')
        page.get_by_label('Пароль').fill(replacement)
        page.get_by_role('button',name='Войти',exact=True).click()
        expect(page.get_by_role('heading',name='Главная',exact=True)).to_be_visible()
        rotate(replacement,original)
    def test_viewer_mobile(self):
        p=self.page('viewer',390,844);p.get_by_role('button',name='Меню',exact=True).click();expect(p.locator('[data-section=communication]')).to_have_count(0);expect(p.locator('[data-section=integrations]')).to_have_count(0)
        p.locator('[data-section=clients]').click()
        expect(p.get_by_role('heading',name='Клиенты',exact=True)).to_be_visible()
        expect(p.get_by_text('Нет записей по текущему фильтру')).to_be_visible()
        expect(p.locator('tbody tr')).to_have_count(0)
        self.assertTrue(p.evaluate('document.documentElement.scrollWidth <= innerWidth'))
if __name__=='__main__':unittest.main(verbosity=2)
