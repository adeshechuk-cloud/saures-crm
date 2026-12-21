"""Offline qualification checks: strict clients and blocked real sockets."""

import contextlib
import io
import json
import os
import ssl
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
import mail_transport_probe as probe


CONFIG = {'SAURES_MAIL_IMAP_HOST': 'imap.example.invalid',
          'SAURES_MAIL_SMTP_HOST': 'smtp.example.invalid',
          'SAURES_MAIL_SMTP_MODE': 'starttls'}
CREDENTIALS = {'SAURES_MAIL_IMAP_USER': 'imap-synthetic@example.invalid',
               'SAURES_MAIL_SMTP_USER': 'smtp-synthetic@example.invalid',
               'SAURES_MAIL_IMAP_PASSWORD': 'Synthetic-imap-secret!',
               'SAURES_MAIL_SMTP_PASSWORD': 'Synthetic-smtp-secret!'}
AUTH = ['--probe', '--authorize-sandbox-mailbox']


class ProbeTests(unittest.TestCase):
    def setUp(self):
        # Even a regression which constructs an unmocked real protocol client
        # cannot open a socket or resolve a host in this test process.
        self.addCleanup(patch.stopall)
        patch('socket.create_connection', side_effect=AssertionError('network forbidden')).start()
        patch('socket.getaddrinfo', side_effect=AssertionError('DNS forbidden')).start()
        patch('socket.socket', side_effect=AssertionError('socket forbidden')).start()
        patch.dict(os.environ, {'SSLKEYLOGFILE': ''}, clear=False).start()

    def invoke(self, args=(), env=None):
        output, error = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(error):
            code = probe.main(list(args), CONFIG if env is None else env)
        raw = output.getvalue() + error.getvalue()
        for secret in CREDENTIALS.values():
            self.assertNotIn(secret, raw)
        self.assertNotIn('imap.example.invalid', raw)
        self.assertNotIn('smtp.example.invalid', raw)
        self.assertEqual(error.getvalue(), '')
        return code, json.loads(output.getvalue())

    def test_default_offline_uses_only_configuration(self):
        class NoSecretReads(dict):
            def get(self, key, *args):
                if key.endswith(('_USER', '_PASSWORD')):
                    raise AssertionError('offline mode read credentials')
                return super().get(key, *args)

        env = NoSecretReads(CONFIG, SAURES_PILOT_DEMO='1')
        with patch.object(probe.imaplib, 'IMAP4_SSL') as imap, patch.object(probe.smtplib, 'SMTP') as smtp, patch.object(probe.smtplib, 'SMTP_SSL') as smtps:
            self.assertEqual(self.invoke(env=env), (0, {'mode': 'config', 'network_attempted': False, 'status': 'config_valid'}))
            imap.assert_not_called(); smtp.assert_not_called(); smtps.assert_not_called()

    def test_config_rejects_noncanonical_hosts_unsafe_ports_and_timeouts(self):
        cases = []
        for host in ('localhost', 'https://mail.example.invalid', 'user@mail.example.invalid', 'mail.example.invalid:993', 'mail.example.invalid/path', 'mail.example.invalid\r\n', '127.0.0.1', '::1', '-bad.example.invalid', 'bad_.example.invalid', 'mail..invalid'):
            cases.append({'SAURES_MAIL_IMAP_HOST': host})
        cases += [{'SAURES_MAIL_SMTP_MODE': 'plain'}, {'SAURES_MAIL_IMAP_PORT': '143'},
                  {'SAURES_MAIL_SMTP_PORT': '25'}, {'SAURES_MAIL_SMTP_PORT': '465'},
                  {'SAURES_MAIL_TIMEOUT': '0'}, {'SAURES_MAIL_TIMEOUT': '31'}, {'SAURES_MAIL_TIMEOUT': 'NaN'}]
        for changes in cases:
            with self.subTest(changes=changes):
                code, result = self.invoke(env={**CONFIG, **changes})
                self.assertEqual(code, 2); self.assertFalse(result['network_attempted'])
        self.assertEqual(self.invoke(env={**CONFIG, 'SAURES_MAIL_SMTP_MODE': 'implicit_tls', 'SAURES_MAIL_SMTP_PORT': '465'})[0], 0)

    def test_probe_requires_two_flags_non_demo_credentials_and_no_keylog(self):
        env = {**CONFIG, **CREDENTIALS}
        cases = [(['--probe'], env), (['--authorize-sandbox-mailbox'], env),
                 (AUTH, {**env, 'SAURES_PILOT_DEMO': '1'}), (AUTH, {**env, 'SSLKEYLOGFILE': 'forbidden'}),
                 (AUTH, CONFIG), (AUTH, {**env, 'SAURES_MAIL_IMAP_USER': 'user\r\nNOOP'}),
                 (AUTH, {**env, 'SAURES_MAIL_IMAP_USER': 'unsafe%atom'}),
                 (AUTH, {**env, 'SAURES_MAIL_SMTP_PASSWORD': 'bad\x00password'}),
                 (AUTH, {**env, 'SAURES_MAIL_IMAP_PASSWORD': 'bad\npassword'}),
                 (['--probe', CREDENTIALS['SAURES_MAIL_IMAP_PASSWORD']], env)]
        with patch.object(probe.imaplib, 'IMAP4_SSL') as imap, patch.object(probe.smtplib, 'SMTP') as smtp, patch.object(probe.smtplib, 'SMTP_SSL') as smtps:
            for args, values in cases:
                code, result = self.invoke(args, values)
                self.assertEqual(code, 2); self.assertFalse(result['network_attempted'])
            imap.assert_not_called(); smtp.assert_not_called(); smtps.assert_not_called()

    def run_clients(self, mode='starttls', *, starttls=True, imap_uidnext=[b'19'], validity=[b'42'], fail=None):
        calls = []
        outer = self

        class IMAP:
            def __init__(self, host, port, *, ssl_context, timeout):
                calls.append('imap_tls'); outer.assertEqual((host, port, timeout), ('imap.example.invalid', 993, 10))
                outer.assertTrue(ssl_context.check_hostname); outer.assertEqual(ssl_context.verify_mode, ssl.CERT_REQUIRED)
                outer.assertGreaterEqual(ssl_context.minimum_version, ssl.TLSVersion.TLSv1_2)
                if fail == 'imap_tls': raise ssl.SSLError(CREDENTIALS['SAURES_MAIL_IMAP_PASSWORD'])

            def login(self, user, password):
                calls.append('imap_login'); outer.assertEqual((user, password), (CREDENTIALS['SAURES_MAIL_IMAP_USER'], CREDENTIALS['SAURES_MAIL_IMAP_PASSWORD']))
                if fail == 'imap_auth': raise RuntimeError(CREDENTIALS['SAURES_MAIL_IMAP_PASSWORD'])
                return 'OK', [b'private provider response']

            def select(self, mailbox, readonly=False):
                calls.append('imap_examine'); outer.assertEqual((mailbox, readonly), ('INBOX', True))
                return 'OK', [b'3']

            def response(self, name):
                calls.append(name)
                return name, validity if name == 'UIDVALIDITY' else imap_uidnext

            def logout(self): calls.append('imap_logout')

        class SMTP:
            def __init__(self, host, port, *, local_hostname, timeout, context=None):
                self.tls = context is not None
                calls.append('smtp_tls' if self.tls else 'smtp_connect')
                outer.assertEqual((host, port, local_hostname, timeout), ('smtp.example.invalid', 465 if self.tls else 587, 'localhost', 10))
                if context is not None:
                    outer.assertTrue(context.check_hostname); outer.assertEqual(context.verify_mode, ssl.CERT_REQUIRED)

            def ehlo(self):
                calls.append('ehlo_tls' if self.tls else 'ehlo_plain')
                return (500 if fail == 'ehlo' and self.tls else 250), b'private provider response'

            def has_extn(self, name):
                calls.append('ext_' + name)
                return starttls if name == 'starttls' else True

            def starttls(self, *, context):
                calls.append('starttls'); outer.assertTrue(context.check_hostname); outer.assertEqual(context.verify_mode, ssl.CERT_REQUIRED)
                if fail == 'starttls': raise ssl.SSLError(CREDENTIALS['SAURES_MAIL_SMTP_PASSWORD'])
                self.tls = True
                return 220, b'private provider response'

            def login(self, user, password):
                calls.append('smtp_login'); outer.assertTrue(self.tls)
                outer.assertEqual((user, password), (CREDENTIALS['SAURES_MAIL_SMTP_USER'], CREDENTIALS['SAURES_MAIL_SMTP_PASSWORD']))
                if fail == 'smtp_auth': raise RuntimeError(CREDENTIALS['SAURES_MAIL_SMTP_PASSWORD'])
                return 235, b'private provider response'

            def quit(self): calls.append('smtp_quit')
            def close(self): calls.append('smtp_close')

        with patch.object(probe.imaplib, 'IMAP4_SSL', IMAP), patch.object(probe.smtplib, 'SMTP', SMTP), patch.object(probe.smtplib, 'SMTP_SSL', SMTP):
            code, result = self.invoke(AUTH, {**CONFIG, **CREDENTIALS, 'SAURES_MAIL_SMTP_MODE': mode})
        return code, result, calls

    def test_tls_modes_exact_command_order_no_fetch_or_send(self):
        prefix = ['imap_tls', 'imap_login', 'imap_examine', 'UIDVALIDITY', 'UIDNEXT', 'imap_logout']
        for mode, smtp in [('starttls', ['smtp_connect', 'ehlo_plain', 'ext_starttls', 'starttls']), ('implicit_tls', ['smtp_tls'])]:
            with self.subTest(mode=mode):
                code, result, calls = self.run_clients(mode)
                self.assertEqual(code, 0); self.assertEqual(result['status'], 'qualified')
                self.assertEqual(result['imap'], {'uidvalidity': 42, 'uidnext': 19, 'message_count': 3})
                self.assertEqual(result['messages_sent'], 0)
                self.assertEqual(calls, prefix + smtp + ['ehlo_tls', 'ext_auth', 'smtp_login', 'smtp_quit', 'smtp_close'])
        code, result, _ = self.run_clients(imap_uidnext=[None])
        self.assertEqual(code, 0); self.assertIsNone(result['imap']['uidnext'])

    def test_protocol_errors_fail_closed_and_redact(self):
        for changes, stage, forbidden_call in [({'fail': 'imap_tls'}, 'imap_tls', 'imap_login'),
                 ({'fail': 'imap_auth'}, 'imap_auth', 'imap_examine'),
                 ({'validity': [b'0']}, 'imap_metadata', 'smtp_connect'),
                 ({'validity': [b'4294967296']}, 'imap_metadata', 'smtp_connect'),
                 ({'starttls': False}, 'smtp_starttls', 'smtp_login'),
                 ({'fail': 'starttls'}, 'smtp_starttls', 'smtp_login'),
                 ({'fail': 'ehlo'}, 'smtp_ehlo_tls', 'smtp_login'),
                 ({'fail': 'smtp_auth'}, 'smtp_auth', None)]:
            with self.subTest(changes=changes):
                code, result, calls = self.run_clients(**changes)
                self.assertEqual(code, 1); self.assertEqual(result, {'mode': 'probe', 'network_attempted': True, 'status': 'failed', 'stage': stage})
                self.assertNotIn('smtp_tls', calls)  # No fallback to a different endpoint/mode.
                if forbidden_call is not None: self.assertNotIn(forbidden_call, calls)


if __name__ == '__main__':
    unittest.main()
