"""Offline OBS-01. Real verified TLS over Unix socket pairs. No CRM connections."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import socket
import ssl
import sys
from tempfile import TemporaryDirectory
import time

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "SAURES-CRM-frappe/gates"))
import monitoring

HOST = "observer.invalid"
PEM = serialization.Encoding.PEM


def issue(key, end_days, ca=None):
    root = ca is None
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Local OBS CA" if root else HOST)])
    issuer, signer = (name, key) if root else (ca.subject, ca_key)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(issuer)
            .serial_number(x509.random_serial_number()).public_key(key.public_key())
            .not_valid_before(start - timedelta(days=3 if root else 2))
            .not_valid_after(start + timedelta(days=end_days))
            .add_extension(x509.BasicConstraints(ca=root, path_length=0 if root else None), True)
            .add_extension(x509.KeyUsage(not root, False, False, False, False, root, root, None, None), True)
            .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), False)
            .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(signer.public_key()), False))
    if not root:
        cert = (cert.add_extension(x509.SubjectAlternativeName([x509.DNSName(HOST)]), False)
                .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), False))
    return cert.sign(signer, hashes.SHA256())


def handshake(leaf, key, directory):
    path = Path(directory)
    (path / "leaf.pem").write_bytes(leaf.public_bytes(PEM))
    (path / "key.pem").write_bytes(key.private_bytes(PEM, serialization.PrivateFormat.PKCS8,
                                                     serialization.NoEncryption()))
    server = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server.load_cert_chain(path / "leaf.pem", path / "key.pem")
    client = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    client.verify_flags |= ssl.VERIFY_X509_STRICT
    client.hostname_checks_common_name = False
    client.load_verify_locations(cadata=ca.public_bytes(PEM).decode("ascii"))
    assert client.check_hostname and client.verify_mode == ssl.CERT_REQUIRED
    expires = int(leaf.not_valid_after_utc.timestamp())
    left, right = socket.socketpair()
    with left, right, ThreadPoolExecutor(1) as pool:
        left.settimeout(5)
        right.settimeout(5)

        def serve():
            with server.wrap_socket(left, server_side=True) as connection:
                connection.sendall(b"ok")

        task = pool.submit(serve)
        try:
            with client.wrap_socket(right, server_hostname=HOST) as tls:
                assert tls.getpeercert(binary_form=True) == leaf.public_bytes(serialization.Encoding.DER)
                assert ssl.cert_time_to_seconds(tls.getpeercert()["notAfter"]) == expires
                assert tls.recv(2) == b"ok"
                result = dict(verified=True, tls=tls.version(), not_after=expires)
        except ssl.SSLCertVerificationError as exc:
            assert exc.verify_code == 10 and "expired" in exc.verify_message.lower()
            result = dict(verified=False, verify_code=exc.verify_code, reason=exc.verify_message, not_after=expires)
        try:
            task.result()
        except ssl.SSLError as exc:
            assert not result["verified"] and exc.reason == "SSLV3_ALERT_CERTIFICATE_EXPIRED"
    return result


def check(days, expected):
    key = ec.generate_private_key(ec.SECP256R1())
    with TemporaryDirectory() as temp:
        result = handshake(issue(key, days, ca), key, temp)
    now = int(time.time())
    assert result["verified"] == (days > 0)
    minutes = [monitoring.Minute(now - now % 60 - n*60, 1, 0, 10) for n in range(4, -1, -1)]
    assessment = monitoring.evaluate(now=now, live=result["verified"], tls_expires=result["not_after"],
        db=True, queue=True, optional=True, outbox_seconds=0, backup_due=now+900, binlog_due=now+900,
        operation="read", minutes=minutes)
    assert assessment["alerts"] == expected
    assert assessment["readiness"] == ("READY" if days > 0 else "NOT_READY")
    return dict(**result, observed=now, assessment=assessment)


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Assertions required")
    os.umask(0o077)
    start = datetime.now(timezone.utc).replace(microsecond=0)
    ca_key = ec.generate_private_key(ec.SECP256R1())
    ca = issue(ca_key, 60)
    print(json.dumps(dict(revision="31c5e5cfc178a7584e7bb5778028a86996329465",
        monitoring_sha256=sha256(Path(monitoring.__file__).read_bytes()).hexdigest(),
        scope="Unix socketpair, temporary CA, strict chain and SAN verification, no B01 or operator",
        measured="live = verified TLS handshake, tls_expires = signed leaf notAfter, now = wall clock",
        synthetic="database, queue, background services, backup, binlog, outbox, HTTP traffic and latency",
        expiring=check(1, ["TLS_EXPIRING"]),
        expired=check(-1, ["LIVENESS", "TLS_EXPIRING"]),
        renewed=check(30, [])), indent=2))
