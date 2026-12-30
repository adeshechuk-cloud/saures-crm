"""One private attachment per message, downloaded only on explicit request."""
from base64 import b64decode, b64encode
from hashlib import sha256
import os
from pathlib import Path
import re
import subprocess
import sys
from threading import BoundedSemaphore

from cryptography.fernet import Fernet
import frappe
from frappe.utils.password import decrypt, encrypt, get_encryption_key

from . import antivirus, bots
from .telephony import writing

MIME = {
    ".txt": "text/plain", ".pdf": "application/pdf",
    ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png",
    ".ogg": "audio/ogg", ".mp3": "audio/mpeg", ".wav": "audio/wav",
    ".mp4": "video/mp4", ".webm": "video/webm",
}
FALLBACK = {"photo": "photo.jpg", "image": "image.jpg", "audio": "audio.mp3",
            "voice": "voice.ogg", "video": "video.mp4", "document": "document.bin", "file": "file.bin"}


def _mime(filename):
    if (not isinstance(filename, str) or not re.fullmatch(r"[\w .()-]{1,120}", filename)
            or filename.startswith((".", " ")) or filename.endswith((" ", "."))):
        raise frappe.ValidationError("Недопустимое имя вложения")
    ext = Path(filename).suffix.lower()
    if ext not in MIME:
        raise frappe.ValidationError("Формат вложения не поддерживается")
    return MIME[ext]


_preview_slots = BoundedSemaphore(2)


def _process(raw, mime, page=None):
    # Pass only the bytes and format to the resource-limited decoder.
    command = [sys.executable, "-I", str(Path(__file__).with_name("attachment_validation.py")), mime]
    options = dict(input=raw, timeout=10, check=True, env={}, cwd="/", stderr=subprocess.DEVNULL)
    if page is None:
        subprocess.run(command, stdout=subprocess.DEVNULL, **options)
        return
    command.append(str(page))
    # A bounded, anonymous Linux file keeps the raster off disk and avoids an unbounded pipe.
    with os.fdopen(os.memfd_create("saures-preview"), "w+b") as output:
        subprocess.run(command, stdout=output, **options)
        output.seek(0)
        return output.read(bots.MAX_FILE + 16)


def validate(filename, raw):
    mime = _mime(filename)
    if not isinstance(raw, bytes) or not 0 < len(raw) <= bots.MAX_FILE:
        raise frappe.ValidationError("Размер файла должен быть от 1 байта до 5 МиБ")
    try:
        if mime == "text/plain":
            if "\x00" in raw.decode("utf-8"):
                raise ValueError
        else:
            _process(raw, mime)
    except Exception:
        raise frappe.ValidationError("Содержимое не соответствует формату файла") from None
    return filename, raw, mime


def preview(doc, page):
    raw = read(doc)
    if not _preview_slots.acquire(blocking=False):
        raise frappe.ValidationError("Предпросмотр занят. Повторите попытку позже.")
    try:
        count, data = _process(raw, doc.mime, page).split(b"\n", 1)
        if not page <= int(count) <= 500 or not 0 < len(data) <= bots.MAX_FILE:
            raise ValueError
    except Exception:
        raise frappe.ValidationError("Предпросмотр недоступен") from None
    finally:
        _preview_slots.release()
    return dict(filename=doc.filename, mime=doc.mime, size=doc.size, sha=doc.sha,
                page=page, pages=int(count), preview_sha=sha256(data).hexdigest(),
                content=b64encode(data).decode())


def outgoing(filename, content):
    if not filename and not content:
        return None
    if not isinstance(content, str) or len(content) > 4 * ((bots.MAX_FILE + 2) // 3):
        raise frappe.ValidationError("Слишком большой файл")
    try:
        raw = b64decode(content, validate=True)
    except ValueError:
        raise frappe.ValidationError("Некорректное вложение") from None
    antivirus.scan(raw)
    return validate(filename, raw)


def incoming(event, channel):
    source = event.pop("source")
    filename = event.pop("filename") or FALLBACK.get(event["attachment"], "")
    size = event.pop("size")
    declared = event.pop("mime")
    if not source or not isinstance(source, str) or len(source) > 4096:
        return
    if type(size) is not int or not 0 <= size <= bots.MAX_FILE:
        return
    try:
        mime = _mime(filename)
        if declared == "audio/x-wav":
            declared = "audio/wav"
        if declared and declared not in (mime, "application/octet-stream"):
            return
        if channel == "MAX":
            bots._target(channel, source)
        elif not re.fullmatch(r"[a-zA-Z0-9_-]+", source):
            return
    except (frappe.ValidationError, bots.Failure, ValueError):
        return
    event.update(filename=filename, size=size, mime=mime, available=1, source=encrypt(source))


def save(doc, file):
    filename, raw, mime = file
    item = frappe.get_doc(dict(doctype="File", is_private=1, file_name=doc.name + ".bin",
                               attached_to_doctype=doc.doctype, attached_to_name=doc.name,
                               content=encrypt(raw).encode()))
    with writing(item):
        item.insert(ignore_permissions=True)
    doc.update(dict(blob=item.name, filename=filename, mime=mime, sha=sha256(raw).hexdigest(),
                    size=len(raw), available=1, source=None))


def read(doc):
    item = frappe.get_doc("File", doc.blob)
    if (item.attached_to_doctype != doc.doctype or item.attached_to_name != doc.name
            or not item.is_private or not item.file_url.startswith("/private/files/")
            or item.file_size > 8 * 1024 * 1024):
        raise frappe.PermissionError
    item.validate_file_path()
    try:
        with Path(item.get_full_path()).open("rb") as stream:
            encrypted = stream.read(8 * 1024 * 1024 + 1)
        if len(encrypted) != item.file_size:
            raise ValueError
        raw = Fernet(get_encryption_key()).decrypt(encrypted)
        if len(raw) != doc.size or sha256(raw).hexdigest() != doc.sha:
            raise ValueError
    except Exception:
        raise frappe.ValidationError("Вложение повреждено или недоступно") from None
    antivirus.scan(raw)
    return raw


def fetch(doc, channel, token):
    if not doc.source or not doc.available:
        raise frappe.ValidationError("Вложение недоступно")
    try:
        source = decrypt(doc.source)
        if channel == "Telegram":
            raw = bots.request(channel, token, "getFile", {"file_id": source})
        else:
            bots._target(channel, source)
            raw = bots.media(channel, source, token)
    except Exception:
        raise frappe.ValidationError("Не удалось получить вложение") from None
    if doc.size and doc.size != len(raw):
        raise frappe.ValidationError("Размер вложения изменился")
    antivirus.scan(raw)
    return validate(doc.filename, raw)


def response(doc):
    return dict(filename=doc.filename, mime=doc.mime, size=doc.size, sha=doc.sha,
                content=b64encode(read(doc)).decode())
