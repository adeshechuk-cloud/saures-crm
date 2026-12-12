"""Real Chromium, React, NestJS and disposable PostgreSQL Auth rehearsal."""
import base64
import hashlib
import hmac
import json
import os
from pathlib import Path
import secrets
import stat
import struct
import subprocess
import sys
import time
import unittest

from playwright.sync_api import expect, sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from build_gate import demo_database


ORIGIN = 'http://127.0.0.1:8790'
API = ORIGIN + '/api/pilot/'
ADMIN_ID = '987667'
ADMIN_LOGIN = 'browser-auth-admin'
STAFF_ID = '987668'
STAFF_LOGIN = 'browser-auth-recipient'


def totp(secret, step):
    key = base64.b32decode(secret + '=' * (-len(secret) % 8))
    counter = struct.pack('>Q', step)
    digest = hmac.new(key, counter, hashlib.sha1).digest()
    offset = digest[-1] & 15
    number = int.from_bytes(digest[offset:offset + 4], 'big') & 0x7fffffff
    return str(number % 1000000).zfill(6)


class StaffAuthLive(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if os.environ.get('SAURES_PILOT_DEMO') != '1' or os.environ.get('SAURES_SYNTHETIC_AUTH') != '1':
            raise RuntimeError('Synthetic Auth fixture required')
        cls.mock_dir = Path(os.environ['SAURES_SYNTHETIC_AUTH_MOCK_DIR'])
        directory = cls.mock_dir.stat()
        if directory.st_uid != os.getuid() or stat.S_IMODE(directory.st_mode) != 0o700:
            raise RuntimeError('Private synthetic mock directory required')
        (cls.mock_dir / f'{STAFF_LOGIN}.json').unlink(missing_ok=True)
        cls.admin_password = secrets.token_urlsafe(24)
        cls.seed_accounts()
        cls.playwright = sync_playwright().start()
        cls.addClassCleanup(cls.playwright.stop)
        binary = os.environ.get('CHROMIUM_PATH')
        cls.browser = cls.playwright.chromium.launch(
            **({'executable_path': binary} if binary else {}))
        cls.addClassCleanup(cls.browser.close)

    @classmethod
    def seed_accounts(cls):
        password = demo_database(os.environ['DATABASE_URL'])
        env = {key: value for key, value in os.environ.items() if not key.upper().startswith('PG')}
        env.update(PGPASSWORD=password, PGCONNECT_TIMEOUT='5')
        result = subprocess.run(
            ['psql', '-X', '--no-password', '-h', '127.0.0.1', '-p', '55432',
             '-U', 'saures_demo', '-d', 'saures_demo', '-qAt', '-v', 'ON_ERROR_STOP=1'],
            input=f"""BEGIN;
                DO $$ BEGIN
                    IF current_database() <> 'saures_demo' OR current_user <> 'saures_demo'
                       OR (SELECT value FROM saures_pilot.meta WHERE key='mode') IS DISTINCT FROM 'demo'
                    THEN RAISE EXCEPTION 'Not the disposable database'; END IF;
                END $$;
                INSERT INTO saures_pilot.users(id, role, name, active)
                    VALUES ({STAFF_ID}, 'manager', 'Synthetic browser recipient', 1),
                           ({ADMIN_ID}, 'admin', 'Synthetic browser MFA administrator', 1);
                COMMIT;""", text=True, capture_output=True, env=env, timeout=12,
        )
        if result.returncode:
            raise RuntimeError('Could not seed synthetic browser accounts')
        boot = subprocess.run(
            ['node', 'dist/api/apps/api/src/bootstrap.js', ADMIN_ID, ADMIN_LOGIN],
            cwd=Path(__file__).resolve().parents[1], text=True, capture_output=True, timeout=12,
            env={**os.environ, 'PILOT_USER_PASSWORD': cls.admin_password},
        )
        if boot.returncode:
            raise RuntimeError('Could not set synthetic browser admin credentials')

    def page(self, *, mobile=True):
        page = self.browser.new_page(viewport={'width': 390 if mobile else 1440, 'height': 850})
        page.on('console', lambda message: self.console.append(message.text))
        page.on('pageerror', lambda error: self.errors.append(str(error)))
        page.on('request', lambda request: self.urls.append(request.url))
        self.addCleanup(page.close)
        self.assertEqual(page.goto(ORIGIN).status, 200)
        expect(page.get_by_role('heading', name='Вход в CRM')).to_be_visible()
        return page

    def observed_submit(self, page, button, route, expected=200):
        with page.expect_response(lambda reply: reply.url == API + route and reply.request.method == 'POST') as seen:
            page.get_by_role('button', name=button, exact=True).click()
        reply = seen.value
        self.assertEqual(reply.status, expected, route)
        self.assertIn('no-store', reply.headers.get('cache-control', ''), route)
        return reply.json()

    def login(self, page, login, password, expected=200):
        page.get_by_label('Логин', exact=True).fill(login)
        page.get_by_label('Пароль', exact=True).fill(password)
        return self.observed_submit(page, 'Войти', 'auth/login', expected)

    def second_factor(self, page, code, expected=200):
        expect(page.get_by_role('heading', name='Подтверждение входа')).to_be_visible()
        expect(page.get_by_role('heading', name='Главная', exact=True)).to_have_count(0)
        page.get_by_label('Код подтверждения', exact=True).fill(code)
        return self.observed_submit(page, 'Подтвердить вход', 'auth/mfa/verify', expected)

    def settings(self, page, *, mobile=True):
        expect(page.get_by_role('heading', name='Главная', exact=True)).to_be_visible()
        if mobile:
            page.get_by_role('button', name='Меню', exact=True).click()
        page.get_by_role('button', name='Настройки', exact=True).click()
        expect(page.get_by_role('heading', name='Профиль сотрудника')).to_be_visible()

    def protected(self, page, token, expected):
        response = page.request.get(API + 'auth/me', headers={'Authorization': 'Bearer ' + token})
        self.assertEqual(response.status, expected)
        self.assertIn('no-store', response.headers.get('cache-control', ''))

    def assert_no_secret_persistence(self, pages, values):
        self.assertTrue(not self.errors, 'Uncaught browser error')
        observed = self.console + self.urls
        for page in pages:
            observed.append(page.url)
            observed.append(page.evaluate('JSON.stringify([localStorage, sessionStorage])'))
        self.assertTrue(all(secret not in item for secret in values for item in observed),
                        'A synthetic credential reached browser storage, console or a URL')

    def test_invitation_mfa_sessions_and_password_recovery(self):
        self.console, self.urls, self.errors = [], [], []
        initial_password, new_password = secrets.token_urlsafe(24), secrets.token_urlsafe(24)
        admin = self.page(mobile=False)
        admin_password = self.admin_password
        admin_begin = self.login(admin, ADMIN_LOGIN, admin_password)
        self.assertTrue(admin_begin.get('enrollment_required') is True, 'Admin first login must enroll MFA')
        self.assertTrue('token' not in admin_begin, 'Pre-MFA response contained a session')
        expect(admin.get_by_role('heading', name='Обязательная настройка MFA')).to_be_visible()
        admin.get_by_label('Код подтверждения', exact=True).fill(totp(admin_begin['secret'], int(time.time()) // 30))
        admin_auth = self.observed_submit(admin, 'Подтвердить вход', 'auth/mfa/verify')
        admin_session = admin_auth['token']
        expect(admin.get_by_role('list', name='Резервные коды')).to_be_visible()
        expect(admin.get_by_role('heading', name='Главная', exact=True)).to_have_count(0)
        admin.get_by_role('button', name='Скрыть резервные коды').click()
        self.settings(admin, mobile=False)
        admin.get_by_label('ID сотрудника для приглашения').fill(STAFF_ID)
        admin.get_by_label('Логин приглашения').fill(STAFF_LOGIN)
        invitation = self.observed_submit(admin, 'Создать приглашение', 'auth/invitations', expected=201)['token']
        expect(admin.get_by_role('button', name='Скрыть токен')).to_be_visible()
        admin.get_by_role('button', name='Скрыть токен').click()

        staff = self.page()
        staff.get_by_role('button', name='Активировать приглашение').click()
        staff.get_by_label('Одноразовый токен').fill(invitation)
        staff.get_by_label('Новый пароль').fill(initial_password)
        self.observed_submit(staff, 'Активировать', 'auth/invite/accept')
        expect(staff.get_by_text('Приглашение активировано. Войдите в CRM.')).to_be_visible()
        first_session = self.login(staff, STAFF_LOGIN, initial_password)['token']
        self.settings(staff)
        staff.get_by_label('Текущий пароль для MFA').fill(initial_password)
        setup = self.observed_submit(staff, 'Настроить MFA', 'auth/mfa/setup')
        if time.time() % 30 > 26:
            time.sleep(30 - time.time() % 30 + .1)
        step = int(time.time()) // 30
        staff.get_by_label('Код настройки').fill(totp(setup['secret'], step - 1))
        recovery = self.observed_submit(staff, 'Включить MFA', 'auth/mfa/enroll')['recovery_codes']
        self.assertTrue(len(recovery) >= 2, 'Recovery code inventory unavailable')
        expect(staff.get_by_role('list', name='Резервные коды')).to_be_visible()
        self.assertTrue(staff.evaluate('document.documentElement.scrollWidth <= innerWidth'))
        self.assert_no_secret_persistence((admin, staff), (admin_password, admin_session, invitation,
                                                             initial_password, first_session, setup['secret'],
                                                             setup['challenge'], *recovery))
        staff.get_by_role('button', name='Скрыть резервные коды').click()
        expect(staff.get_by_role('list', name='Резервные коды')).to_have_count(0)

        staff = self.page()
        challenge = self.login(staff, STAFF_LOGIN, initial_password)
        self.assertTrue('token' not in challenge, 'Pre-MFA response contained a session')
        self.protected(staff, challenge['challenge'], 401)
        valid = totp(setup['secret'], int(time.time()) // 30)
        candidates = {totp(setup['secret'], int(time.time()) // 30 + shift) for shift in range(-2, 3)}
        bad = next(f'{value:06d}' for value in range(10) if f'{value:06d}' not in candidates)
        self.second_factor(staff, bad, expected=401)
        expect(staff.get_by_role('alert')).to_be_visible()
        expect(staff.get_by_label('Код подтверждения')).to_have_value('')
        staff_session = self.second_factor(staff, valid)['token']
        self.settings(staff)

        peer = self.page()
        peer_challenge = self.login(peer, STAFF_LOGIN, initial_password)
        self.assertTrue('token' not in peer_challenge, 'Pre-MFA response contained a session')
        peer_session = self.second_factor(peer, recovery[0])['token']
        self.protected(peer, peer_session, 200)
        with staff.expect_response(lambda reply: reply.url == API + f'security/users/{STAFF_ID}/sessions') as loaded:
            staff.get_by_role('button', name='Обновить список', exact=True).click()
        listing = loaded.value
        self.assertEqual(listing.status, 200)
        self.assertIn('no-store', listing.headers.get('cache-control', ''))
        expect(staff.get_by_text('Текущая сессия', exact=False)).to_be_visible()
        self.observed_submit(staff, 'Завершить остальные сессии', f'security/users/{STAFF_ID}/revoke')
        self.protected(peer, peer_session, 401)
        self.protected(staff, staff_session, 200)

        reset = self.page()
        reset.get_by_role('button', name='Восстановить доступ').click()
        reset.get_by_label('Логин', exact=True).fill(STAFF_LOGIN)
        neutral = self.observed_submit(reset, 'Запросить инструкцию', 'auth/reset/request')
        self.assertEqual(set(neutral), {'ok'})
        self.assertTrue(neutral['ok'])
        expect(reset.get_by_text('Запрос принят', exact=False)).to_be_visible()
        delivery = self.mock_dir / f'{STAFF_LOGIN}.json'
        try:
            mode = delivery.stat().st_mode
            self.assertEqual(stat.S_IMODE(mode), 0o600)
            token = json.loads(delivery.read_text(encoding='utf-8'))['token']
        finally:
            delivery.unlink(missing_ok=True)
        reset.get_by_role('button', name='Назад ко входу').click()
        reset.get_by_role('button', name='У меня есть токен восстановления').click()
        reset.get_by_label('Одноразовый токен').fill(token)
        reset.get_by_label('Новый пароль').fill(new_password)
        self.observed_submit(reset, 'Сохранить пароль', 'auth/reset/confirm')
        expect(reset.get_by_text('Пароль изменён. Войдите в CRM.')).to_be_visible()
        self.protected(staff, staff_session, 401)
        self.login(reset, STAFF_LOGIN, initial_password, expected=401)
        recovered = self.login(reset, STAFF_LOGIN, new_password)
        self.assertTrue('token' not in recovered, 'Pre-MFA response contained a session')
        reset_session = self.second_factor(reset, recovery[1])['token']
        self.protected(reset, reset_session, 200)
        expect(reset.get_by_role('heading', name='Главная', exact=True)).to_be_visible()
        self.assert_no_secret_persistence((admin, staff, peer, reset), (
            admin_password, admin_session, admin_begin['secret'], admin_begin['challenge'], *admin_auth['recovery_codes'],
            invitation, initial_password, new_password, first_session,
            setup['secret'], setup['challenge'], challenge['challenge'], peer_challenge['challenge'],
            staff_session, peer_session, token, recovered['challenge'], reset_session, *recovery))


if __name__ == '__main__':
    unittest.main(verbosity=2)
