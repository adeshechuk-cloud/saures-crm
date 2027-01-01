"""Проверка локального GreenMail с синтетическим вложением на Linux."""

import imaplib
import smtplib
import subprocess
import time
from email import message_from_bytes, policy
from email.message import EmailMessage

HOST = "127.0.0.1"


def check_mail():
    msg = EmailMessage()
    msg["From"] = "sender@example.invalid"
    msg["To"] = "qa@example.invalid"
    msg["Subject"] = "SAURES"
    msg.set_content("Test")
    msg.add_attachment(b"sample", maintype="text", subtype="plain", filename="test.txt")
    with smtplib.SMTP(HOST, 3025, timeout=5) as smtp:
        smtp.send_message(msg)
    with imaplib.IMAP4(HOST, 3143, timeout=5) as mailbox:
        mailbox.login(msg["To"], "synthetic")
        if mailbox.select("INBOX")[1] != [b"1"]:
            raise RuntimeError("Ожидалось одно письмо")
        data = mailbox.fetch("1", "(RFC822)")[1][0][1]
        received = message_from_bytes(data, policy=policy.default)
        attachment, = received.iter_attachments()
        if received["Subject"] != msg["Subject"] or attachment.get_payload(decode=True) != b"sample":
            raise RuntimeError("Содержимое письма изменилось")


if __name__ == "__main__":
    with subprocess.Popen(["greenmail"]) as server:
        try:
            for _ in range(50):
                if server.poll() is not None:
                    raise RuntimeError("GreenMail завершился до проверки")
                lines = subprocess.check_output(["ss", "-Hltnp"], text=True).splitlines()
                addresses = [s.split()[3] for s in lines if f"pid={server.pid}," in s]
                if sorted(a.replace("[::ffff:127.0.0.1]", HOST) for a in addresses) == [
                    f"{HOST}:3025", f"{HOST}:3143"
                ]:
                    check_mail()
                    print("SMTP → IMAP и вложение проверены")
                    break
                time.sleep(0.2)
            else:
                raise RuntimeError("Не подтверждены локальные порты GreenMail")
        finally:
            server.terminate()
            try:
                server.wait(timeout=5)
            except subprocess.TimeoutExpired:
                server.kill()
