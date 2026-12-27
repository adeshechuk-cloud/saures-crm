"""One-shot attachment check in a disposable container, without a CRM site or database."""
from base64 import b64encode
from getpass import GetPassWarning, getpass
from hashlib import sha256
import logging
from pathlib import Path
import re
import secrets
import sys
import tempfile
import warnings
from types import SimpleNamespace

if __name__ == "__main__" and sys.argv[1:] == ["--sample"]:
    nonce = secrets.token_hex(8)
    sample = Path(tempfile.mkdtemp(prefix="saures-bot-")) / f"SAURES-{nonce}.txt"
    sample.write_bytes(f"SAURES {nonce}\n".encode())
    print("Sample:", sample, "SHA256:", sha256(sample.read_bytes()).hexdigest())
    raise SystemExit(0)

from cryptography.fernet import Fernet
import frappe
from saures_crm import bots, messenger_files as files


def receive(channel, token, peer, sender, expected, hosts, *, expected_bot):
    if not all(value.isdecimal() and int(value) > 0 for value in (peer, sender, expected_bot)):
        raise ValueError("Invalid private chat ID")
    bots.validate_token(channel, token)
    frappe.local.site = "saures-bot-probe.localhost"
    frappe.local.conf = frappe._dict(
        encryption_key=Fernet.generate_key().decode(), saures_messenger_network=1,
        saures_max_media_hosts=list(hosts),
    )
    bot_id = bots.identity(channel, token)
    if bot_id != expected_bot or bot_id == sender:
        raise ValueError("Unexpected bot identity")
    print(channel, "bot identity checked", flush=True)
    # No cursor advance or acknowledgement. Inspect only this one batch.
    updates, _ = bots.batch(channel, token, "")
    matches = []
    for update in updates:
        event = bots.event(channel, update)
        if not event or event["peer"] != peer or event["sender"] != sender:
            continue
        if channel == "Telegram" and "message" not in update:
            continue
        if channel == "MAX" and update["update_type"] != "message_created":
            continue
        actor = update["message"]["sender" if channel == "MAX" else "from"]
        if actor.get("is_bot") is not False:
            continue
        kind = "document" if channel == "Telegram" else "file"
        if event["filename"] == expected and event["attachment"] == kind:
            matches.append(event)
    if len(matches) != 1:
        raise ValueError("Expected one matching attachment")
    event = matches[0]
    files.incoming(event, channel)
    if not event.get("available"):
        raise ValueError("Unavailable or unapproved attachment")
    attachment = files.fetch(SimpleNamespace(**event), channel, token)
    return event["external_id"], attachment


def probe(channel, token, peer, sender, nonce, hosts=(), *, expected_bot):
    mid, (_, raw, _) = receive(channel, token, peer, sender, f"SAURES-{nonce}.txt", hosts,
                             expected_bot=expected_bot)
    if raw != f"SAURES {nonce}\n".encode():
        raise ValueError("Unexpected content")
    print(channel, "received SHA256", sha256(raw).hexdigest(), flush=True)
    result = f"SAURES reply {nonce}\n".encode()
    file = files.outgoing(f"reply-{nonce}.txt", b64encode(result).decode())
    print(channel, "sending one reply", flush=True)
    bots.transmit(channel, token, peer, "SAURES attachment check", mid, file)
    print(channel, "provider accepted, compare received SHA256", sha256(result).hexdigest(), flush=True)


def live(channel):
    if not sys.stdin.isatty() or channel not in bots.HOSTS:
        raise ValueError("Interactive terminal required")
    with warnings.catch_warnings():
        warnings.simplefilter("error", GetPassWarning)
        token = getpass("Dedicated test bot token: ")
    expected_bot = input("Dedicated test bot ID: ").strip()
    peer = input("Private test chat_id: ").strip()
    sender = peer
    hosts = []
    if channel == "MAX":
        sender = input("Test sender user_id: ").strip()
        hosts = input("Approved MAX download hosts, space separated: ").split()
    filename = input("Sample filename: ").strip()
    match = re.fullmatch(r"SAURES-([0-9a-f]{16})\.txt", filename)
    if not match:
        raise ValueError("Invalid sample name")
    if input("Dedicated test bot, no webhook, one reply only. Type TEST: ") != "TEST":
        raise ValueError("Cancelled")
    print("Send the sample as a document from the test chat to the bot.")
    input("Press Enter after sending: ")
    probe(channel, token, peer, sender, match[1], hosts, expected_bot=expected_bot)


if __name__ == "__main__":
    logging.disable(logging.CRITICAL)
    try:
        if len(sys.argv) != 3 or sys.argv[1] != "--live":
            raise ValueError("Explicit live mode required")
        live(sys.argv[2])
    except Exception:
        sys.exit("Probe stopped. Check the last completed step. Do not retry an uncertain send.")
