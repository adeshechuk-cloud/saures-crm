"""Standalone sandbox mail qualification. No CRM runtime, fetch, or delivery.

Default: validate configuration only, without credentials or network. A later
operator may explicitly authorize a sandbox-only connection via both flags.
Credentials are supplied separately in the environment, never command arguments.
"""

import argparse
import imaplib
import json
import os
import re
import smtplib
import ssl
from dataclasses import dataclass, field


class Rejected(Exception):
    def __init__(self, stage):
        self.stage = stage


@dataclass(frozen=True)
class Config:
    imap_host: str
    smtp_host: str
    smtp_mode: str
    imap_port: int
    smtp_port: int
    timeout: int


@dataclass(frozen=True)
class Credentials:
    imap_user: str = field(repr=False)
    imap_password: str = field(repr=False)
    smtp_user: str = field(repr=False)
    smtp_password: str = field(repr=False)


def dns_host(value):
    # DNS names only, not URLs, address literals, local aliases or commands.
    if not isinstance(value, str) or not 1 <= len(value) <= 253:
        raise Rejected('config_host')
    parts = value.split('.')
    if len(parts) < 2 or not re.fullmatch(r'[A-Za-z][A-Za-z0-9-]*', parts[-1]):
        raise Rejected('config_host')
    if any(not re.fullmatch(r'[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?', p) for p in parts):
        raise Rejected('config_host')
    return value.lower()


def config_from_env(env):
    imap_host = dns_host(env.get('SAURES_MAIL_IMAP_HOST'))
    smtp_host = dns_host(env.get('SAURES_MAIL_SMTP_HOST'))
    mode = env.get('SAURES_MAIL_SMTP_MODE')
    if mode not in ('implicit_tls', 'starttls'):
        raise Rejected('config_tls_mode')
    smtp_port = 465 if mode == 'implicit_tls' else 587
    if env.get('SAURES_MAIL_IMAP_PORT', '993') != '993' or env.get('SAURES_MAIL_SMTP_PORT', str(smtp_port)) != str(smtp_port):
        raise Rejected('config_ports')
    timeout = env.get('SAURES_MAIL_TIMEOUT', '10')
    if not isinstance(timeout, str) or not re.fullmatch(r'[0-9]{1,2}', timeout) or not 3 <= int(timeout) <= 30:
        raise Rejected('config_timeout')
    return Config(imap_host, smtp_host, mode, 993, smtp_port, int(timeout))


def credentials_from_env(env):
    def user(name):
        value = env.get(name)
        # imaplib LOGIN sends username as an atom. Do not accept IMAP syntax,
        # whitespace, controls, or non-ASCII credentials in this bounded tool.
        if not isinstance(value, str) or not re.fullmatch(r'[A-Za-z0-9._+@-]{1,254}', value):
            raise Rejected('credentials')
        return value

    def password(name):
        value = env.get(name)
        if not isinstance(value, str) or not re.fullmatch(r'[\x20-\x7e]{1,1024}', value):
            raise Rejected('credentials')
        return value

    return Credentials(user('SAURES_MAIL_IMAP_USER'), password('SAURES_MAIL_IMAP_PASSWORD'),
                       user('SAURES_MAIL_SMTP_USER'), password('SAURES_MAIL_SMTP_PASSWORD'))


def tls_context():
    context = ssl.create_default_context(ssl.Purpose.SERVER_AUTH)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    if not context.check_hostname or context.verify_mode != ssl.CERT_REQUIRED:
        raise Rejected('tls_context')
    return context


def metadata_number(value, minimum, optional=False):
    if optional and value in (None, [None], []):
        return None
    if not isinstance(value, list) or len(value) != 1 or not isinstance(value[0], bytes):
        raise Rejected('imap_metadata')
    if not re.fullmatch(rb'[0-9]{1,10}', value[0]):
        raise Rejected('imap_metadata')
    number = int(value[0])
    if not minimum <= number <= 4294967295:
        raise Rejected('imap_metadata')
    return number


def imap_probe(config, credentials, context):
    client = None
    stage = 'imap_tls'
    try:
        client = imaplib.IMAP4_SSL(config.imap_host, config.imap_port,
                                   ssl_context=context, timeout=config.timeout)
        stage = 'imap_auth'
        if client.login(credentials.imap_user, credentials.imap_password)[0] != 'OK':
            raise Rejected(stage)
        stage = 'imap_examine'
        status, count = client.select('INBOX', readonly=True)
        if status != 'OK':
            raise Rejected(stage)
        stage = 'imap_metadata'
        validity = client.response('UIDVALIDITY')
        uidnext = client.response('UIDNEXT')
        if validity[0] != 'UIDVALIDITY' or uidnext[0] != 'UIDNEXT':
            raise Rejected(stage)
        return {'uidvalidity': metadata_number(validity[1], 1),
                'uidnext': metadata_number(uidnext[1], 1, optional=True),
                'message_count': metadata_number(count, 0)}
    except Exception:
        # Provider/library errors may contain account names or raw responses.
        raise Rejected(stage) from None
    finally:
        if client is not None:
            try:
                client.logout()  # Never CLOSE (which can expunge on a writable selection).
            except Exception:
                try:
                    client.shutdown()
                except Exception:
                    pass


def smtp_probe(config, credentials, context):
    client = None
    stage = 'smtp_tls' if config.smtp_mode == 'implicit_tls' else 'smtp_connect'
    try:
        kwargs = {'local_hostname': 'localhost', 'timeout': config.timeout}
        if config.smtp_mode == 'implicit_tls':
            client = smtplib.SMTP_SSL(config.smtp_host, config.smtp_port, context=context, **kwargs)
        else:
            client = smtplib.SMTP(config.smtp_host, config.smtp_port, **kwargs)
            stage = 'smtp_ehlo_before_tls'
            if client.ehlo()[0] != 250:
                raise Rejected(stage)
            stage = 'smtp_starttls'
            if not client.has_extn('starttls') or client.starttls(context=context)[0] != 220:
                raise Rejected(stage)
        stage = 'smtp_ehlo_tls'
        if client.ehlo()[0] != 250:
            raise Rejected(stage)
        stage = 'smtp_auth'
        if not client.has_extn('auth') or client.login(credentials.smtp_user, credentials.smtp_password)[0] != 235:
            raise Rejected(stage)
        # No MAIL, RCPT, DATA, sendmail, or send_message (even on explicit probe).
    except Exception:
        raise Rejected(stage) from None
    finally:
        if client is not None:
            try:
                client.quit()
            except Exception:
                pass
            finally:
                try:
                    client.close()
                except Exception:
                    pass


class QuietParser(argparse.ArgumentParser):
    def error(self, message):
        # In particular, never echo a mistyped credential as an unknown argument.
        raise Rejected('arguments')


def main(argv=None, env=None):
    env = os.environ if env is None else env
    mode = 'config'
    network_attempted = False
    try:
        parser = QuietParser(description=__doc__, allow_abbrev=False)
        parser.add_argument('--probe', action='store_true', help='Attempt authorized sandbox transport qualification')
        parser.add_argument('--authorize-sandbox-mailbox', action='store_true', help='Confirm both configured accounts are authorized sandbox mailboxes')
        args = parser.parse_args(argv)
        if args.probe:
            mode = 'probe'
        if args.probe != args.authorize_sandbox_mailbox:
            raise Rejected('authorization')
        config = config_from_env(env)
        if not args.probe:
            print(json.dumps({'mode': mode, 'network_attempted': False, 'status': 'config_valid'}))
            return 0
        if env.get('SAURES_PILOT_DEMO', '') not in ('', '0') or env.get('SSLKEYLOGFILE') or os.environ.get('SSLKEYLOGFILE'):
            raise Rejected('environment')
        credentials = credentials_from_env(env)
        context = tls_context()
        network_attempted = True
        imap = imap_probe(config, credentials, context)
        smtp_probe(config, credentials, context)
        print(json.dumps({'mode': mode, 'network_attempted': True, 'status': 'qualified',
                          'imap': imap, 'smtp': 'authenticated', 'messages_sent': 0}))
        return 0
    except Rejected as error:
        stage = error.stage
    except KeyboardInterrupt:
        stage = 'cancelled'
    except Exception:
        stage = 'internal_error'
    print(json.dumps({'mode': mode, 'network_attempted': network_attempted, 'status': 'failed', 'stage': stage}))
    return 1 if network_attempted else 2


if __name__ == '__main__':
    raise SystemExit(main())
