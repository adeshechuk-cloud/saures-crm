"""TLS-only mail connections. Resolve once and keep the DNS name for SNI."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, suppress
import imaplib
import ipaddress
import re
import smtplib
import socket
import ssl

import frappe

from .counterparty.install import QUALIFICATION_SITE

TIMEOUT = 8
PORTS = {"IMAP": (993, 143), "SMTP": (465, 587), "HTTPS": (443,)}
_dns = ThreadPoolExecutor(max_workers=2, thread_name_prefix="mail-dns")


class MailError(Exception):
    """Only fixed, public error messages may be passed to this exception."""


def validate_host(host, port, protocol):
    if port not in PORTS[protocol]:
        raise MailError("Недопустимый порт")
    label = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
    if (
        len(host) > 253
        or not re.fullmatch(rf"(?:{label}\.)+[a-z]{{2,63}}", host)
        or host.endswith((".localhost", ".local", ".internal", ".lan", ".onion"))
    ):
        raise MailError("Неверный адрес сервера")


def public_endpoint(host, port):
    protocol = "HTTPS" if port == 443 else "IMAP" if port in PORTS["IMAP"] else "SMTP"
    validate_host(host, port, protocol)
    lookup = _dns.submit(socket.getaddrinfo, host + ".", port, type=socket.SOCK_STREAM)
    try:
        records = lookup.result(timeout=TIMEOUT)
    finally:
        lookup.cancel()
    addresses = [ipaddress.ip_address(row[4][0]) for row in records]
    if not addresses or any(
        not ip.is_global or ip.is_multicast or ip.is_reserved or ip.is_loopback
        or ip.is_link_local or ip.is_private or ip.is_unspecified
        or (ip.version == 6 and (
            ip.ipv4_mapped or ip.sixtofour or ip.teredo or ip.is_site_local
            or ip in ipaddress.ip_network("64:ff9b::/96")
        ))
        for ip in addresses
    ):
        raise MailError("Недопустимый сетевой адрес")
    return str(addresses[0]), port


def offline_site(site, conf):
    # A qualification profile alone never grants network access.
    return (site in ("saures-test.localhost", QUALIFICATION_SITE)
            or conf.get("saures_catalog_test_mode") or conf.get("saures_qualification"))


def endpoint(host, port):
    if offline_site(frappe.local.site, frappe.conf):
        raise MailError("Сетевые подключения отключены в тестовой среде")
    return public_endpoint(host, port)


def _connect(host, port, timeout):
    ip, target_port = endpoint(host, port)
    address = ipaddress.ip_address(ip)
    sock = socket.socket(socket.AF_INET6 if address.version == 6 else socket.AF_INET)
    try:
        sock.settimeout(timeout)
        sock.connect((str(address), target_port))
        if ipaddress.ip_address(sock.getpeername()[0]) != address:
            raise MailError("Адрес подключения изменился")
        if port in (993, 465, 443):
            return ssl.create_default_context().wrap_socket(sock, server_hostname=host)
        return sock
    except BaseException:
        sock.close()
        raise


class _IMAP(imaplib.IMAP4):
    def _create_socket(self, timeout):
        return _connect(self.host, self.port, timeout)


class _SMTP(smtplib.SMTP):
    def _get_socket(self, host, port, timeout):
        return _connect(host, port, timeout)


def _credentials(doc):
    password = doc.get_password(raise_exception=False)
    if not password:
        raise MailError("Пароль отсутствует")
    return doc.login_id or doc.email_id, password


@contextmanager
def imap(doc):
    port = int(doc.incoming_port)
    validate_host(doc.email_server, port, "IMAP")
    client = _IMAP(doc.email_server, port, timeout=TIMEOUT)
    try:
        if port == 143:
            client.starttls(ssl_context=ssl.create_default_context())
        try:
            client.login(*_credentials(doc))
        except imaplib.IMAP4.abort:
            raise
        except imaplib.IMAP4.error:
            raise MailError("Ошибка авторизации IMAP") from None
        yield client
    finally:
        # A failed STARTTLS handshake already closes the underlying socket.
        with suppress(OSError):
            client.shutdown()


@contextmanager
def smtp(doc):
    port = int(doc.smtp_port)
    validate_host(doc.smtp_server, port, "SMTP")
    client = _SMTP(doc.smtp_server, port, local_hostname="localhost", timeout=TIMEOUT)
    try:
        if port == 587:
            client.starttls(context=ssl.create_default_context())
        client.login(*_credentials(doc))
        yield client
    finally:
        client.close()


def error_message(exc):
    if isinstance(exc, MailError):
        if str(exc) in ("Недопустимый порт", "Неверный адрес сервера", "Недопустимый сетевой адрес",
                        "Сетевые подключения отключены в тестовой среде", "Адрес подключения изменился",
                        "Пароль отсутствует", "Ошибка авторизации IMAP", "Ошибка IMAP", "Неполное письмо",
                        "Отсутствует UIDVALIDITY", "Неверный UIDVALIDITY", "Неверный UID"):
            return str(exc)
        return "Ошибка почтового протокола"
    if isinstance(exc, socket.gaierror):
        return "Имя сервера не найдено в DNS"
    if isinstance(exc, ssl.SSLCertVerificationError):
        return "Недействительный сертификат"
    if isinstance(exc, ssl.SSLError):
        return "Ошибка TLS"
    if isinstance(exc, TimeoutError):
        return "Превышено время ожидания"
    if isinstance(exc, smtplib.SMTPAuthenticationError):
        return "Ошибка авторизации SMTP"
    if isinstance(exc, smtplib.SMTPNotSupportedError):
        return "Сервер не поддерживает необходимое расширение"
    if isinstance(exc, smtplib.SMTPResponseException) and 400 <= exc.smtp_code < 500:
        return "Временное ограничение почтового сервера"
    if isinstance(exc, (imaplib.IMAP4.error, smtplib.SMTPException, UnicodeError)):
        return "Ошибка почтового протокола"
    return "Сервер недоступен"
