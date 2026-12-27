"""One complete offline application request, captured after authentication.

The simulator consumes exactly these bytes. No network, TLS negotiation,
credentials, retries or fallback to a live adapter are available here.
"""
from dataclasses import dataclass
from email.message import EmailMessage
from email.policy import SMTP
import re

from . import qualification_https
from .qualification_limits import OutsideScope, require


@dataclass(frozen=True)
class Wire:
    host: str
    port: int
    account: str
    data: bytes
    # From the simulator's read-only INBOX session, not a UID supplied by the caller.
    uidvalidity: str = ""


def _smtp(request):
    rule = request.rule
    require(re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", rule.event), "invalid SMTP event")
    try:
        text = request.payload.decode("utf-8")
    except UnicodeDecodeError:
        raise OutsideScope("invalid message encoding") from None
    require(text.strip() and not re.search(r"[\x00-\x09\x0b-\x1f\x7f]", text), "invalid SMTP text")
    message = EmailMessage(policy=SMTP)
    message["From"] = rule.account
    message["To"] = rule.peer
    message["Subject"] = "SAURES synthetic"
    message["Message-ID"] = f"<{rule.event}@{rule.account.split('@')[1]}>"
    message.set_content(text, cte="quoted-printable")
    # smtplib.data dot-stuffs each line and appends the single end marker.
    body = re.sub(rb"(?m)^\.", b"..", message.as_bytes())
    envelope = f"mail from:<{rule.account}>\r\nrcpt to:<{rule.peer}>\r\ndata\r\n"
    return envelope.encode("ascii") + body + b".\r\n"


def check(request, wire):
    rule = request.rule
    require(type(wire) is Wire and type(wire.port) is int and type(wire.data) is bytes
            and all(type(value) is str for value in (wire.host, wire.account, wire.uidvalidity))
            and (wire.host, wire.port, wire.account) == (rule.host, rule.port, rule.account),
            "unexpected transport identity")
    if rule.action == "Email.receive":
        validity, uid = rule.event.split(":")
        require(wire.uidvalidity == validity, "unexpected UIDVALIDITY")
        # Fixed tags for this isolated session. No SEARCH, ranges or writable SELECT.
        expected = (f"C1 EXAMINE INBOX\r\nC2 UID FETCH {uid} (RFC822.SIZE)\r\n"
                    f"C3 UID FETCH {uid} (BODY.PEEK[])\r\n").encode("ascii")
    else:
        require(not wire.uidvalidity, "unexpected IMAP state")
        expected = _smtp(request) if rule.action == "Email.send" else qualification_https.expected(request)
    require(wire.data == expected, "unexpected request bytes")
