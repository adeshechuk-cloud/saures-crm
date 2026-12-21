"""Synthetic browser regression for record identity while a workspace form is open."""
import functools
import os
import re
from pathlib import Path
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import threading
import unittest

from playwright.sync_api import expect, sync_playwright


class QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, *_):
        pass


class WorkspaceEditorBrowser(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        dist = Path(os.environ.get('SAURES_FRONTEND_TEST_DIST',
                                   Path(__file__).resolve().parents[1] / 'dist/web'))
        if not (dist / 'index.html').is_file():
            raise RuntimeError('Built frontend required')
        cls.server = ThreadingHTTPServer(('127.0.0.1', 0),
                                         functools.partial(QuietHandler, directory=dist))
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.addClassCleanup(cls.server.server_close)
        cls.addClassCleanup(cls.server.shutdown)
        cls.playwright = sync_playwright().start()
        cls.addClassCleanup(cls.playwright.stop)
        executable = os.environ.get('CHROMIUM_PATH')
        cls.browser = cls.playwright.chromium.launch(**({'executable_path': executable} if executable else {}))
        cls.addClassCleanup(cls.browser.close)

    def workspace(self, pending=None):
        page = self.browser.new_page(viewport={'width': 1440, 'height': 900})
        self.addCleanup(page.close)
        unexpected = []
        writes = []
        clients = [
            {'id': '1', 'name': 'Client A', 'kind': 'Организация', 'city': 'A', 'status': 'Активный', 'owner_id': '1'},
            {'id': '2', 'name': 'Client B', 'kind': 'Организация', 'city': 'B', 'status': 'Активный', 'owner_id': None},
        ]
        deal = {'id': '1', 'title': 'Deal A', 'stage': 'Подбор оборудования', 'amount': '10000',
                'owner_id': '1', 'client_id': '1', 'pipeline': 'B2B', 'next_action': '', 'next_due': ''}

        def intercept(route):
            request = route.request
            path = request.url.split('/api/pilot/', 1)[-1].split('?', 1)[0]
            if request.method == 'GET' and path == 'auth/capabilities':
                route.fulfill(json={'syntheticAuth': False})
            elif request.method == 'POST' and path == 'auth/login':
                route.fulfill(json={'token': 'synthetic-only', 'user': {'id': '1', 'role': 'admin', 'name': 'Test'}})
            elif request.method == 'GET' and path == 'dashboard':
                route.fulfill(status=403)
            elif request.method == 'GET' and path == 'summary':
                route.fulfill(json={'clients': 2, 'products': 0, 'orders': 0, 'orderTotal': '0'})
            elif request.method == 'GET' and path == 'clients':
                route.fulfill(json=clients)
            elif request.method == 'GET' and path == 'orders':
                route.fulfill(json=[])
            elif request.method == 'GET' and path == 'products':
                route.fulfill(json=[{'id': '1', 'name': 'Product A', 'sku': 'P1', 'retail': '10000', 'dealer': '8000', 'active': '1'}])
            elif request.method == 'GET' and path == 'sales/leads':
                route.fulfill(json=[])
            elif request.method == 'GET' and path == 'sales/deals':
                route.fulfill(json=[deal])
            elif request.method == 'GET' and path == 'sales/deals/1':
                route.fulfill(json={'deal': deal, 'quotes': [], 'tasks': [], 'drafts': []})
            elif request.method == 'GET' and path == 'sales/summary':
                route.fulfill(json={'count': 1, 'amount': '10000', 'weighted': '0'})
            elif request.method == 'PATCH' and path == 'clients/2':
                writes.append((path, request.post_data_json))
                if pending is None:
                    route.fulfill(json=clients[1])
                else:
                    pending.append(route)
            elif request.method == 'POST' and path in ('clients', 'orders', 'sales/deals/1/quotes') and pending is not None:
                writes.append((path, request.post_data_json))
                pending.append(route)
            else:
                unexpected.append((request.method, path))
                route.fulfill(status=403, json={'message': 'Blocked by test'})

        page.route('**/api/**', intercept)
        page.goto(f'http://127.0.0.1:{self.server.server_port}/')
        page.get_by_label('Логин').fill('synthetic')
        page.get_by_label('Пароль').fill('synthetic-password')
        page.get_by_role('button', name='Войти', exact=True).click()
        expect(page.get_by_role('heading', name='Главная', exact=True)).to_be_visible()
        page.locator('[data-section=clients]').click()
        return page, writes, unexpected

    def test_workspace_editor_prevents_changing_record_while_open(self):
        page, writes, unexpected = self.workspace()
        a = page.locator('tbody tr').filter(has_text='Client A')
        b = page.locator('tbody tr').filter(has_text='Client B')
        a.get_by_role('button', name='Изменить').click()
        form = page.locator('form.editor')
        field = form.get_by_label('Название')
        expect(field).to_have_value('Client A')
        field.fill('Unsaved A')
        expect(b.get_by_role('button', name='Изменить')).to_be_disabled(timeout=1000)
        expect(b.get_by_role('button', name='Открыть')).to_be_disabled(timeout=1000)
        expect(field).to_have_value('Unsaved A')
        self.assertEqual(writes, [])
        page.once('dialog', lambda dialog: dialog.accept())
        form.get_by_role('button', name='Отмена').click()
        expect(b.get_by_role('button', name='Изменить')).to_be_enabled()
        b.get_by_role('button', name='Изменить').click()
        expect(field).to_have_value('Client B')
        field.fill('Changed B')
        form.get_by_role('button', name='Сохранить').click()
        expect(form).to_have_count(0)
        self.assertEqual(writes, [('clients/2', {
            'expected': {'name': 'Client B', 'kind': 'Организация', 'city': 'B', 'status': 'Активный', 'owner_id': None},
            'data': {'name': 'Changed B', 'kind': 'Организация', 'city': 'B', 'status': 'Активный'},
        })])
        self.assertEqual(unexpected, [])
        page.get_by_role('button', name='Добавить').click()
        expect(a.get_by_role('button', name='Изменить')).to_be_disabled()
        expect(a.get_by_role('button', name='Открыть')).to_be_disabled()

    def test_dirty_workspace_editor_guards_navigation_and_cancel(self):
        page, writes, unexpected = self.workspace()
        row = page.locator('tbody tr').filter(has_text='Client A')
        form = page.locator('form.editor')
        field = form.get_by_label('Название')
        main = page.locator('[data-section=main]')
        dialogs = []
        accept = False

        def handle(dialog):
            dialogs.append((dialog.type, dialog.message))
            dialog.accept() if accept else dialog.dismiss()

        page.on('dialog', handle)
        row.get_by_role('button', name='Изменить').click()
        field.fill('Unsaved A')
        main.click()
        expect(field).to_have_value('Unsaved A', timeout=1500)
        self.assertEqual(len(dialogs), 1)
        self.assertEqual(dialogs[0][0], 'confirm')
        self.assertIn('несохранённые изменения', dialogs[0][1])
        self.assertTrue(page.evaluate("""() => {
            const event = new Event('beforeunload', {cancelable: true});
            window.dispatchEvent(event); return event.defaultPrevented;
        }"""))
        form.get_by_role('button', name='Отмена').click()
        expect(field).to_have_value('Unsaved A')
        page.get_by_role('button', name='Выйти', exact=True).click()
        expect(field).to_have_value('Unsaved A')
        self.assertEqual(len(dialogs), 3)
        field.fill('Client A')
        self.assertFalse(page.evaluate("""() => {
            const event = new Event('beforeunload', {cancelable: true});
            window.dispatchEvent(event); return event.defaultPrevented;
        }"""))
        main.click()
        expect(page.get_by_role('heading', name='Главная', exact=True)).to_be_visible()
        self.assertEqual(len(dialogs), 3)
        page.locator('[data-section=clients]').click()
        row.get_by_role('button', name='Изменить').click()
        field.fill('Discard A')
        accept = True
        main.click()
        expect(page.get_by_role('heading', name='Главная', exact=True)).to_be_visible()
        self.assertEqual(len(dialogs), 4)
        self.assertEqual(writes, [])
        self.assertEqual(unexpected, [])

    def test_generic_editor_freezes_inputs_while_save_pending(self):
        pending = []
        page, writes, unexpected = self.workspace(pending)
        row = page.locator('tbody tr').filter(has_text='Client B')
        row.get_by_role('button', name='Изменить').click()
        form = page.locator('form.editor')
        field = form.get_by_label('Название')
        field.fill('Saving B')
        with page.expect_request(lambda request: request.method == 'PATCH' and request.url.endswith('/clients/2')):
            form.get_by_role('button', name='Сохранить').click()
        expect(field).to_be_disabled(timeout=1500)
        expect(form.get_by_label('Статус')).to_be_disabled()
        expect(field).to_have_value('Saving B')
        expect(form.get_by_role('button', name='Отмена')).to_be_disabled()
        form.dispatch_event('submit')
        dialogs = []
        page.on('dialog', lambda d: (dialogs.append(d.type), d.accept()))
        page.locator('[data-section=main]').click()
        page.get_by_role('button', name='Выйти', exact=True).click()
        expect(field).to_have_value('Saving B')
        self.assertEqual(dialogs, ['alert', 'alert'])
        self.assertEqual(writes[0][1]['data']['name'], 'Saving B')
        self.assertEqual(len(writes), 1)
        self.assertEqual(len(pending), 1)
        pending[0].fulfill(status=409, json={'message': 'Conflict'})
        expect(form.get_by_role('alert')).to_have_text('Conflict')
        expect(field).to_be_enabled()
        expect(field).to_have_value('Saving B')
        field.fill('Retry B')
        with page.expect_request(lambda request: request.method == 'PATCH' and request.url.endswith('/clients/2')):
            form.get_by_role('button', name='Сохранить').click()
        expect(field).to_be_disabled()
        self.assertEqual(writes[1][1]['data']['name'], 'Retry B')
        self.assertEqual(writes[0][1]['expected'], writes[1][1]['expected'])
        pending[1].fulfill(json={'id': '2'})
        expect(form).to_have_count(0)
        self.assertEqual(unexpected, [])

    def test_generic_create_after_failed_save_requires_explicit_retry(self):
        pending = []
        page, writes, unexpected = self.workspace(pending)
        page.get_by_role('button', name='Добавить').click()
        form = page.locator('form.editor')
        field = form.get_by_label('Название')
        field.fill('New client')
        submit = form.get_by_role('button', name='Сохранить')
        with page.expect_request(lambda request: request.method == 'POST' and request.url.endswith('/clients')):
            submit.click()
        expect(field).to_be_disabled()
        pending[0].fulfill(status=500, json={'message': 'Unconfirmed'})
        expect(form.get_by_role('alert')).to_have_text('Unconfirmed')
        expect(field).to_have_value('New client')
        dialogs = []
        retry = False
        def handle(dialog):
            dialogs.append(dialog.type)
            dialog.accept() if retry else dialog.dismiss()
        page.on('dialog', handle)
        submit.click()
        expect(field).to_have_value('New client')
        self.assertEqual(len(writes), 1)
        retry = True
        with page.expect_request(lambda request: request.method == 'POST' and request.url.endswith('/clients')):
            submit.click()
        expect(field).to_be_disabled()
        self.assertEqual(writes[0], writes[1])
        pending[1].fulfill(json={'id': '3'})
        expect(form).to_have_count(0)
        self.assertEqual(dialogs, ['confirm', 'confirm'])
        self.assertEqual(unexpected, [])

    def test_order_draft_retained_on_declined_navigation(self):
        page, writes, unexpected = self.workspace()
        page.locator('[data-section=orders]').click()
        page.get_by_role('button', name='Добавить').click()
        form = page.locator('form.quote-composer')
        form.get_by_role('button', name=re.compile('Client A')).click()
        form.get_by_role('button', name=re.compile('Product A')).click()
        qty = form.get_by_label('Количество Product A')
        qty.fill('4')
        dialogs = []
        page.on('dialog', lambda d: (dialogs.append(d.type), d.dismiss()))
        page.locator('[data-section=main]').click()
        expect(qty).to_have_value('4', timeout=1500)
        form.get_by_role('button', name='Отмена').click()
        expect(qty).to_have_value('4')
        self.assertEqual(dialogs, ['confirm', 'confirm'])
        self.assertEqual(writes, [])
        self.assertEqual(unexpected, [])

    def test_order_retry_keeps_request_id_and_exact_payload(self):
        pending = []
        page, writes, unexpected = self.workspace(pending)
        page.locator('[data-section=orders]').click()
        page.get_by_role('button', name='Добавить').click()
        form = page.locator('form.quote-composer')
        form.get_by_role('button', name=re.compile('Client A')).click()
        form.get_by_role('button', name=re.compile('Product A')).click()
        qty = form.get_by_label('Количество Product A')
        qty.fill('4')
        with page.expect_request(lambda request: request.method == 'POST' and request.url.endswith('/orders')):
            form.get_by_role('button', name='Создать заказ').click()
        expect(qty).to_be_disabled()
        form.dispatch_event('submit')
        self.assertEqual(len(writes), 1)
        pending[0].fulfill(status=500, json={'message': 'Unconfirmed'})
        expect(form.get_by_role('alert')).to_have_text('Unconfirmed')
        expect(qty).to_be_disabled()
        with page.expect_request(lambda request: request.method == 'POST' and request.url.endswith('/orders')):
            form.get_by_role('button', name='Повторить запрос').click()
        self.assertEqual(len(writes), 2)
        self.assertEqual(writes[0], writes[1])
        self.assertTrue(writes[0][1]['request_id'])
        pending[1].fulfill(json={'id': '1'})
        expect(form).to_have_count(0)
        self.assertEqual(unexpected, [])

    def test_quote_draft_retained_on_sales_context_and_navigation(self):
        page, writes, unexpected = self.workspace()
        page.locator('[data-section=sales]').click()
        page.get_by_role('button', name='Сделки', exact=True).click()
        page.locator('tbody tr').filter(has_text='Deal A').get_by_role('button', name='Открыть').click()
        page.get_by_role('button', name='Новое КП').click()
        form = page.locator('form.quote-composer')
        title = form.get_by_label('Название', exact=True)
        title.fill('Unsaved quote')
        dialogs = []
        page.on('dialog', lambda d: (dialogs.append(d.type), d.dismiss()))
        page.get_by_role('button', name='Лиды', exact=True).click()
        expect(title).to_have_value('Unsaved quote', timeout=1500)
        page.get_by_role('button', name='Закрыть', exact=True).click()
        expect(title).to_have_value('Unsaved quote')
        page.locator('[data-section=main]').click()
        expect(title).to_have_value('Unsaved quote')
        self.assertEqual(dialogs, ['confirm', 'confirm', 'confirm'])
        self.assertEqual(writes, [])
        self.assertEqual(unexpected, [])

    def test_quote_pending_save_blocks_context_and_requires_explicit_retry(self):
        pending = []
        page, writes, unexpected = self.workspace(pending)
        page.locator('[data-section=sales]').click()
        page.get_by_role('button', name='Сделки', exact=True).click()
        page.locator('tbody tr').filter(has_text='Deal A').get_by_role('button', name='Открыть').click()
        page.get_by_role('button', name='Новое КП').click()
        form = page.locator('form.quote-composer')
        title = form.get_by_label('Название', exact=True)
        title.fill('Quote pending')
        form.get_by_role('button', name=re.compile('Product A')).click()
        submit = form.get_by_role('button', name='Создать КП')
        with page.expect_request(lambda request: request.method == 'POST' and request.url.endswith('/quotes')):
            submit.click()
        expect(title).to_be_disabled()
        form.dispatch_event('submit')
        dialogs = []
        retry = False
        def handle(dialog):
            dialogs.append(dialog.type)
            dialog.accept() if retry else dialog.dismiss()
        page.on('dialog', handle)
        page.get_by_role('button', name='Лиды', exact=True).click()
        expect(title).to_have_value('Quote pending')
        self.assertEqual(dialogs, ['alert'])
        self.assertEqual(len(writes), 1)
        pending[0].fulfill(status=500, json={'message': 'Unconfirmed'})
        expect(form.get_by_role('alert')).to_have_text('Unconfirmed')
        expect(title).to_be_enabled()
        submit.click()
        self.assertEqual(dialogs, ['alert', 'confirm'])
        self.assertEqual(len(writes), 1)
        retry = True
        with page.expect_request(lambda request: request.method == 'POST' and request.url.endswith('/quotes')):
            submit.click()
        self.assertEqual(writes[0], writes[1])
        pending[1].fulfill(json={'id': '1'})
        expect(form).to_have_count(0)
        self.assertEqual(unexpected, [])


if __name__ == '__main__':
    unittest.main(verbosity=2)
