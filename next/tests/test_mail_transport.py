"""Synthetic offline tests; sockets and DNS are deliberately prohibited."""

import hashlib
import ssl
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
import mail_transport as mail


HOST = 'mail.example.invalid'
SENDER = 'sender@example.invalid'
RECIPIENT = 'recipient@example.invalid'
MAILBOX = 'test-account:INBOX'
CURSOR = mail.Cursor(MAILBOX, 19, 3)
NOW = datetime(2026, 12, 21, 10, 0, tzinfo=timezone.utc)
RAW = b'From: <sender@example.invalid>\r\nTo: recipient@example.invalid\r\nSubject: Test\r\nContent-Type: text/plain; charset=utf-8\r\n\r\nSynthetic message\r\n'


class Imap:
    def __init__(self):
        self.calls = []
        self.validity = 19
        self.next = 8
        self.search = b'4 7'
        self.raw = RAW
        self.metadata_override = None

    def select(self, folder, readonly):
        self.calls.append(('select', folder, readonly))
        return 'OK', [b'2']

    def response(self, name):
        return name, [str(self.validity if name == 'UIDVALIDITY' else self.next).encode()]

    def uid(self, command, *args):
        self.calls.append((command, *args))
        if command == 'SEARCH':
            return 'OK', [self.search]
        uid = int(args[0]); size = len(self.raw)
        meta = f'1 (UID {uid} RFC822.SIZE {size} BODY[]<0> {{{size}}}'.encode()
        return 'OK', [(self.metadata_override or meta, self.raw), b')']

    def logout(self):
        self.calls.append(('logout',))


class Smtp:
    def __init__(self, mail_code=250, rcpt_code=250, data_code=250, data_error=False):
        self.calls = []
        self.mail_code, self.rcpt_code, self.data_code, self.data_error = mail_code, rcpt_code, data_code, data_error

    def mail(self, sender):
        self.calls.append(('mail', sender)); return self.mail_code, b'fixture'

    def rcpt(self, recipient):
        self.calls.append(('rcpt', recipient)); return self.rcpt_code, b'fixture'

    def data(self, wire):
        self.calls.append(('data', wire))
        if self.data_error:
            raise TimeoutError('secret server error')
        return self.data_code, b'fixture'

    def close(self):
        self.calls.append(('close',))


class TransportTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(patch.stopall)
        patch('socket.create_connection', side_effect=AssertionError('network forbidden')).start()
        patch('socket.getaddrinfo', side_effect=AssertionError('DNS forbidden')).start()
        patch('socket.socket', side_effect=AssertionError('socket forbidden')).start()

    def draft(self, **kw):
        args = dict(request_id='approved-draft-7', sender=SENDER, recipient=RECIPIENT,
                    approved_sender=SENDER, approved_recipient=RECIPIENT, subject='Тест',
                    body='Только тестовое сообщение.', created_at=NOW)
        return mail.build_smtp(**(args | kw))

    def pull(self, session, **kw):
        args = dict(host=HOST, sandbox_authorized=True, mailbox=MAILBOX, approved_recipient=RECIPIENT, cursor=CURSOR)
        return mail.pull_inbox(session, **(args | kw))

    def submit(self, session, outbound=None, **kw):
        args = dict(host=HOST, sandbox_authorized=True, approved_sender=SENDER, approved_recipient=RECIPIENT,
                    outbound=outbound or self.draft(), claim_once=lambda *_: True)
        return mail.submit_smtp(session, **(args | kw))

    def test_uid_scope_epoch_and_bounds(self):
        plan = mail.plan_fetch(CURSOR, MAILBOX, 19, 1000)
        self.assertEqual((plan.status, plan.start, plan.end), ('FETCH', 4, 53))
        self.assertEqual(mail.plan_fetch(CURSOR, MAILBOX, 20, 1000).status, 'RESET_REQUIRED')
        self.assertEqual(mail.plan_fetch(CURSOR, MAILBOX, 19, 3).status, 'RESET_REQUIRED')
        self.assertEqual(mail.plan_fetch(CURSOR, MAILBOX, 19, 4).status, 'EMPTY')
        with self.assertRaises(mail.Rejected):
            mail.plan_fetch(CURSOR, 'other:INBOX', 19, 1000)
        for bad in (0, 51, True, 2**32):
            with self.assertRaises(mail.Rejected):
                mail.plan_fetch(CURSOR, MAILBOX, 19, 1000, bad)
        key = mail.external_key(MAILBOX, 19, 4)
        self.assertEqual(key, mail.external_key(MAILBOX, 19, 4))
        self.assertNotEqual(key, mail.external_key(MAILBOX, 20, 4))
        self.assertNotEqual(key, mail.external_key('other:INBOX', 19, 4))
        self.assertNotEqual(key, mail.external_key(MAILBOX, 19, 5))

    def test_plain_mime_and_invalid_scope(self):
        row = mail.normalize_plain(RAW, MAILBOX, 19, 4, RECIPIENT)
        self.assertEqual((row.sender, row.recipient, row.subject, row.body), (SENDER, RECIPIENT, 'Test', 'Synthetic message'))
        self.assertEqual(row.raw_sha256, hashlib.sha256(RAW).hexdigest())
        for altered in (RAW.replace(b'text/plain', b'text/html'), RAW.replace(b'From:', b'From: other@example.invalid\r\nFrom:'),
                        RAW.replace(b'From:', b'From: test@example.invalid, '), RAW.replace(b'To:', b'Cc: x@example.invalid\r\nTo:'),
                        RAW.replace(b'To:', b'Reply-To: x@example.invalid\r\nTo:'), RAW.replace(b'utf-8', b'utf-7'),
                        RAW.replace(b'Synthetic message', b'\x00'), RAW.replace(b'Subject: Test', b'Subject: ' + b'x' * 251),
                        RAW + b'x' * mail.MAX_RAW):
            with self.subTest(altered=altered[:55]), self.assertRaises(mail.Rejected):
                mail.normalize_plain(altered, MAILBOX, 19, 4, RECIPIENT)
        with self.assertRaises(mail.Rejected):
            mail.normalize_plain(RAW, MAILBOX, 19, 4, 'wrong@example.invalid')

    def test_unverified_or_unauthorized_sessions_fail_before_commands(self):
        for authorized in (False, True):
            imap, smtp = Imap(), Smtp()
            with self.assertRaises(mail.Rejected):
                self.pull(imap, sandbox_authorized=authorized)
            with self.assertRaises(mail.Rejected):
                self.submit(smtp, sandbox_authorized=authorized, claim_once=lambda *_: self.fail('unexpected claim'))
            self.assertEqual(imap.calls, [])
            self.assertEqual(smtp.calls, [])

    def test_tls_guard_checks_hostname_cert_protocol_and_debug(self):
        class FakeSocket:
            server_hostname = HOST
            def __init__(self):
                self.context = SimpleNamespace(check_hostname=True, verify_mode=ssl.CERT_REQUIRED, keylog_filename=None)
            def getpeercert(self): return {'subject': 'synthetic'}
            def version(self): return 'TLSv1.3'
        with patch.object(mail.ssl, 'SSLSocket', FakeSocket):
            session = SimpleNamespace(sock=FakeSocket(), debuglevel=0)
            mail._require_tls(session, HOST, True)
            for change in (lambda s: setattr(s.sock, 'server_hostname', 'other.example.invalid'),
                           lambda s: setattr(s.sock.context, 'verify_mode', ssl.CERT_NONE),
                           lambda s: setattr(s.sock.context, 'check_hostname', False),
                           lambda s: setattr(s.sock.context, 'keylog_filename', 'bad.log'),
                           lambda s: setattr(s.sock, 'version', lambda: 'TLSv1.1'),
                           lambda s: setattr(s, 'debuglevel', 1)):
                session = SimpleNamespace(sock=FakeSocket(), debuglevel=0)
                change(session)
                with self.assertRaises(mail.Rejected):
                    mail._require_tls(session, HOST, True)

    def test_imap_only_readonly_peek_and_bounded_search(self):
        session = Imap()
        with patch.object(mail, '_require_tls'):
            batch = self.pull(session)
        self.assertEqual(batch.status, 'FETCHED')
        self.assertEqual([x.uid for x in batch.messages], [4, 7])
        self.assertEqual(batch.proposed_cursor, mail.Cursor(MAILBOX, 19, 7))
        self.assertEqual(session.calls, [('select', 'INBOX', True), ('SEARCH', None, 'UID', '4:7'),
                         ('FETCH', '4', f'(UID RFC822.SIZE BODY.PEEK[]<0.{mail.MAX_RAW+1}>)'),
                         ('FETCH', '7', f'(UID RFC822.SIZE BODY.PEEK[]<0.{mail.MAX_RAW+1}>)'), ('logout',)])

    def test_imap_epoch_and_bad_responses_do_not_advance(self):
        with patch.object(mail, '_require_tls'):
            session = Imap(); session.validity = 20
            batch = self.pull(session)
            self.assertEqual((batch.status, batch.proposed_cursor, batch.messages), ('RESET_REQUIRED', None, ()))
            self.assertEqual(session.calls, [('select', 'INBOX', True), ('logout',)])
            for bad in (b'4 4', b'7 4', b'4 8', b'3', b'4 *'):
                session = Imap(); session.search = bad
                with self.assertRaises(mail.Rejected): self.pull(session)
                self.assertEqual(session.calls[-1], ('logout',))
                self.assertFalse(any(c[0] == 'FETCH' for c in session.calls))
            session = Imap(); session.metadata_override = b'1 (UID 99 RFC822.SIZE 1 BODY[]<0> {1}'
            with self.assertRaises(mail.Rejected): self.pull(session)
            self.assertEqual(session.calls[-1], ('logout',))

    def test_smtp_build_is_deterministic_scoped_and_plain(self):
        first = self.draft(); same = self.draft()
        self.assertEqual(first, same)
        other = self.draft(body='second text')
        self.assertEqual(first.message_id, other.message_id)
        self.assertNotEqual(first.sha256, other.sha256)
        self.assertNotEqual(first.message_id, self.draft(request_id='draft-8').message_id)
        self.assertTrue(first.wire.isascii())
        for args in ({'subject': 'ok\r\nBcc: other@example.invalid'}, {'recipient': 'other@example.invalid'},
                     {'sender': 'name <sender@example.invalid>'}, {'body': '\x00'}, {'created_at': NOW.replace(tzinfo=None)}):
            with self.assertRaises(mail.Rejected): self.draft(**args)

    def test_smtp_ack_is_not_delivery_and_claim_blocks_second_attempt(self):
        claims = {}; events = []
        draft = self.draft()
        def claim(key, digest):
            events.append(('claim', key, digest))
            if key in claims: return False
            claims[key] = digest; return True
        with patch.object(mail, '_require_tls'):
            first = Smtp()
            self.assertEqual(self.submit(first, draft, claim_once=claim), mail.Submission('SMTP_ACCEPTED', 'data'))
            self.assertEqual(events[0], ('claim', draft.request_id, draft.sha256))
            self.assertEqual(first.calls, [('mail', SENDER), ('rcpt', RECIPIENT), ('data', draft.wire), ('close',)])
            second = Smtp()
            self.assertEqual(self.submit(second, draft, claim_once=claim).status, 'BLOCKED_CLAIM')
            self.assertEqual(second.calls, [('close',)])
            changed = Smtp()
            self.assertEqual(self.submit(changed, self.draft(body='Changed'), claim_once=claim).status, 'BLOCKED_CLAIM')
            self.assertEqual(changed.calls, [('close',)])

    def test_smtp_stages_reject_and_uncertain(self):
        with patch.object(mail, '_require_tls'):
            for session, status, stage in ((Smtp(mail_code=550), 'NOT_SUBMITTED', 'mail'),
                                           (Smtp(rcpt_code=550), 'NOT_SUBMITTED', 'rcpt'),
                                           (Smtp(data_code=550), 'SMTP_REJECTED', 'data'),
                                           (Smtp(data_code=354), 'UNKNOWN', 'data'),
                                           (Smtp(data_error=True), 'UNKNOWN', 'data')):
                self.assertEqual(self.submit(session), mail.Submission(status, stage))
                self.assertEqual(session.calls[-1], ('close',))
                self.assertEqual(sum(call[0] == 'data' for call in session.calls), int(stage == 'data'))

    def test_forged_wire_refused_without_claim(self):
        draft = self.draft()
        wire = draft.wire.replace(b'To: recipient@example.invalid', b'To: recipient@example.invalid\r\nBcc: other@example.invalid')
        forged = mail.Outbound(draft.request_id, draft.message_id, draft.sender, draft.recipient, wire, hashlib.sha256(wire).hexdigest())
        with patch.object(mail, '_require_tls'), self.assertRaises(mail.Rejected):
            self.submit(Smtp(), forged, claim_once=lambda *_: self.fail('unexpected claim'))


if __name__ == '__main__':
    unittest.main(verbosity=2)
