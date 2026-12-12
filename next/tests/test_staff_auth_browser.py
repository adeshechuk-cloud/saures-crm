"""Browser-only Auth contract checks with intercepted synthetic responses."""
import functools
import os
from pathlib import Path
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import threading
import unittest

from playwright.sync_api import expect, sync_playwright


class QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


class StaffAuthBrowser(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        dist = Path(__file__).resolve().parents[1] / 'dist/web'
        handler = functools.partial(QuietHandler, directory=dist)
        cls.server = ThreadingHTTPServer(('127.0.0.1', 0), handler)
        thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        thread.start()
        cls.addClassCleanup(cls.server.server_close)
        cls.addClassCleanup(cls.server.shutdown)
        cls.playwright = sync_playwright().start()
        cls.addClassCleanup(cls.playwright.stop)
        executable = os.environ.get('CHROMIUM_PATH')
        cls.browser = cls.playwright.chromium.launch(
            **({'executable_path': executable} if executable else {}))
        cls.addClassCleanup(cls.browser.close)

    def page(self, feature=True):
        page = self.browser.new_page(viewport={'width': 360, 'height': 760})
        self.addCleanup(page.close)
        page.route('**/api/pilot/auth/capabilities', lambda route: route.fulfill(
            json={'syntheticAuth': feature}))
        page.goto(f'http://127.0.0.1:{self.server.server_port}/')
        expect(page.get_by_role('heading', name='Вход в CRM')).to_be_visible()
        return page

    def test_feature_absence_keeps_existing_login(self):
        page = self.page(feature=False)
        expect(page.get_by_role('button', name='Войти')).to_be_visible()
        expect(page.get_by_role('button', name='Восстановить доступ')).to_have_count(0)
        expect(page.get_by_role('button', name='Активировать приглашение')).to_have_count(0)

    def test_login_challenge_requires_second_factor_before_workspace(self):
        page = self.page()
        login = {'login': 'synthetic', 'password': 'synthetic-password'}
        challenge = 'synthetic-challenge-runtime-only'
        session = {'token': 'synthetic-bearer-runtime-only',
                   'user': {'id': '1', 'name': 'Test', 'role': 'admin'}}

        def begin(route):
            self.assertEqual(route.request.post_data_json, login)
            route.fulfill(json={'challenge': challenge, 'expires_at': '2099-01-01T00:00:00Z'})

        def finish(route):
            params = route.request.post_data_json
            self.assertEqual(params['challenge'], challenge)
            if params['code'] == '123456':
                route.fulfill(json=session)
            else:
                route.fulfill(status=401, json={'message': 'Denied'})

        page.route('**/api/pilot/auth/login', begin)
        page.route('**/api/pilot/auth/mfa/verify', finish)
        page.route('**/api/pilot/dashboard**', lambda route: route.fulfill(status=403))
        page.get_by_label('Логин').fill(login['login'])
        page.get_by_label('Пароль').fill(login['password'])
        page.get_by_role('button', name='Войти').click()
        expect(page.get_by_role('heading', name='Подтверждение входа')).to_be_visible()
        expect(page.get_by_role('heading', name='Главная', exact=True)).to_have_count(0)
        expect(page.get_by_label('Пароль')).to_have_count(0)
        code_field = page.get_by_label('Код подтверждения')
        submit = page.get_by_role('button', name='Подтвердить вход')
        code_field.fill('000000')
        submit.click()
        expect(page.get_by_role('alert')).to_be_visible()
        expect(code_field).to_have_value('')
        code_field.fill('123456')
        submit.click()
        expect(page.get_by_role('heading', name='Главная', exact=True)).to_be_visible()
        storage = page.evaluate('JSON.stringify([localStorage, sessionStorage])')
        for secret in (login['password'], challenge, session['token']):
            self.assertNotIn(secret, storage)
            self.assertNotIn(secret, page.url)

    def test_first_admin_login_requires_enrollment_and_displays_recovery_codes(self):
        page = self.page()
        page.route('**/api/pilot/auth/login', lambda route: route.fulfill(json={
            'challenge': 'synthetic-first-use', 'expires_at': '2099-01-01T00:00:00Z',
            'enrollment_required': True, 'secret': 'SYNTHETICENROLLMENT',
        }))
        page.route('**/api/pilot/auth/mfa/verify', lambda route: route.fulfill(json={
            'token': 'synthetic-admin-bearer',
            'user': {'id': '1', 'name': 'Test', 'role': 'admin'},
            'recovery_codes': ['e' * 64],
        }))
        page.route('**/api/pilot/dashboard**', lambda route: route.fulfill(status=403))
        page.get_by_label('Логин').fill('admin')
        page.get_by_label('Пароль').fill('synthetic-password')
        page.get_by_role('button', name='Войти').click()
        expect(page.get_by_role('heading', name='Обязательная настройка MFA')).to_be_visible()
        expect(page.get_by_text('SYNTHETICENROLLMENT', exact=True)).to_be_visible()
        expect(page.get_by_role('heading', name='Главная', exact=True)).to_have_count(0)
        page.get_by_label('Код подтверждения').fill('123456')
        page.get_by_role('button', name='Подтвердить вход').click()
        expect(page.get_by_role('list', name='Резервные коды')).to_be_visible()
        expect(page.get_by_role('heading', name='Главная', exact=True)).to_have_count(0)
        expect(page.get_by_text('SYNTHETICENROLLMENT', exact=True)).to_have_count(0)
        page.get_by_role('button', name='Скрыть резервные коды').click()
        expect(page.get_by_role('heading', name='Главная', exact=True)).to_be_visible()

    def test_security_can_enroll_mfa_and_dismiss_recovery_codes(self):
        page = self.page()
        recovery_code = 'f' * 64
        setup_secret = 'SYNTHETICSETUPSECRET'
        staff = {'token': 'synthetic-admin-bearer',
                 'user': {'id': '1', 'name': 'Test', 'role': 'admin'}}
        page.route('**/api/pilot/auth/login', lambda route: route.fulfill(json=staff))
        page.route('**/api/pilot/dashboard**', lambda route: route.fulfill(status=403))
        page.route('**/api/pilot/auth/mfa/setup', lambda route: route.fulfill(json={
            'secret': setup_secret, 'challenge': 'synthetic-enrollment',
            'expires_at': '2099-01-01T00:00:00Z',
        }))
        page.route('**/api/pilot/auth/mfa/enroll', lambda route: route.fulfill(json={
            'recovery_codes': [recovery_code],
        }))
        page.get_by_label('Логин').fill('admin')
        page.get_by_label('Пароль').fill('synthetic-password')
        page.get_by_role('button', name='Войти').click()
        page.get_by_role('button', name='Меню', exact=True).click()
        page.get_by_role('button', name='Настройки', exact=True).click()
        expect(page.get_by_role('heading', name='Профиль сотрудника')).to_be_visible()
        page.get_by_label('Текущий пароль для MFA').fill('synthetic-password')
        page.get_by_role('button', name='Настроить MFA').click()
        expect(page.get_by_text(setup_secret, exact=True)).to_be_visible()
        page.get_by_label('Код настройки').fill('123456')
        page.get_by_role('button', name='Включить MFA').click()
        expect(page.get_by_text(setup_secret, exact=True)).to_have_count(0)
        expect(page.get_by_text(recovery_code, exact=True)).to_be_visible()
        page.get_by_role('button', name='Скрыть резервные коды').click()
        expect(page.get_by_text(recovery_code, exact=True)).to_have_count(0)
        storage = page.evaluate('JSON.stringify([localStorage, sessionStorage])')
        for secret in (setup_secret, recovery_code, staff['token']):
            self.assertNotIn(secret, storage)

    def test_activation_and_recovery_keep_token_out_of_url(self):
        page = self.page()
        token = 'synthetic-one-time-token'
        password = 'synthetic-new-password'
        calls = []

        def operation(route):
            calls.append((route.request.url.rsplit('/', 1)[1], route.request.post_data_json))
            route.fulfill(json={'ok': True})

        for path in ('invite/accept', 'reset/request', 'reset/confirm'):
            page.route('**/api/pilot/auth/' + path, operation)
        page.get_by_role('button', name='Активировать приглашение').click()
        page.get_by_label('Одноразовый токен').fill(token)
        page.get_by_label('Новый пароль').fill(password)
        page.get_by_role('button', name='Активировать', exact=True).click()
        expect(page.get_by_text('Приглашение активировано. Войдите в CRM.')).to_be_visible()
        page.get_by_role('button', name='Восстановить доступ').click()
        page.get_by_label('Логин').fill('synthetic')
        page.get_by_role('button', name='Запросить инструкцию').click()
        expect(page.get_by_text('Запрос принят', exact=False)).to_be_visible()
        page.get_by_role('button', name='Назад ко входу').click()
        page.get_by_role('button', name='У меня есть токен восстановления').click()
        page.get_by_label('Одноразовый токен').fill(token)
        page.get_by_label('Новый пароль').fill(password)
        page.get_by_role('button', name='Сохранить пароль').click()
        expect(page.get_by_text('Пароль изменён. Войдите в CRM.')).to_be_visible()
        self.assertEqual(calls, [
            ('accept', {'token': token, 'password': password}),
            ('request', {'login': 'synthetic'}),
            ('confirm', {'token': token, 'password': password}),
        ])
        storage = page.evaluate('JSON.stringify([localStorage, sessionStorage])')
        for secret in (token, password):
            self.assertNotIn(secret, storage)
            self.assertNotIn(secret, page.url)


if __name__ == '__main__':
    unittest.main(verbosity=2)
