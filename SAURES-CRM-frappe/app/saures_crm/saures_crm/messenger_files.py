"""One private attachment per message, downloaded only on explicit request."""
from base64 import b64decode, b64encode
from hashlib import sha256
from io import BytesIO
from pathlib import Path
import re
import wave

from cryptography.fernet import Fernet
from PIL import Image
import frappe
from frappe.utils.password import decrypt, encrypt, get_encryption_key

from . import bots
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


def validate(filename, raw):
    mime = _mime(filename)
    if not isinstance(raw, bytes) or not 0 < len(raw) <= bots.MAX_FILE:
        raise frappe.ValidationError("Размер файла должен быть от 1 байта до 5 МиБ")
    try:
        if mime == "text/plain":
            if "\x00" in raw.decode("utf-8"):
                raise ValueError
        elif mime in ("image/jpeg", "image/png"):
            with Image.open(BytesIO(raw), formats=["JPEG", "PNG"]) as image:
                if Image.MIME[image.format] != mime or image.width * image.height > 16000000:
                    raise ValueError
                image.verify()
        elif mime == "audio/wav":
            with wave.open(BytesIO(raw), "rb") as audio:
                frames = audio.getnframes()
                expected = frames * audio.getnchannels() * audio.getsampwidth()
                if not 0 < expected <= len(raw) or len(audio.readframes(frames)) != expected:
                    raise ValueError
        elif mime == "application/pdf":
            if not raw.startswith(b"%PDF-") or b"startxref" not in raw[-1024:] or not raw.rstrip().endswith(b"%%EOF"):
                raise ValueError
        elif mime == "video/mp4":
            if raw[4:8] != b"ftyp" or not 12 <= int.from_bytes(raw[:4], "big") <= len(raw):
                raise ValueError
            if b"moov" not in raw or b"mdat" not in raw:
                raise ValueError
        elif mime == "audio/ogg":
            if not raw.startswith(b"OggS") or len(raw) < 28 or raw[4] != 0:
                raise ValueError
            segments = raw[26]
            if not segments or len(raw) < 27 + segments + sum(raw[27:27 + segments]):
                raise ValueError
        elif mime == "audio/mpeg":
            if len(raw) < 128 or not raw.startswith((b"ID3", b"\xff\xfb", b"\xff\xf3", b"\xff\xf2")):
                raise ValueError
        elif mime == "video/webm":
            if not raw.startswith(b"\x1a\x45\xdf\xa3") or b"webm" not in raw[:64] or b"\x18\x53\x80\x67" not in raw:
                raise ValueError
    except Exception:
        raise frappe.ValidationError("Содержимое не соответствует формату файла") from None
    return filename, raw, mime


def outgoing(filename, content):
    if not filename and not content:
        return None
    if not isinstance(content, str) or len(content) > 4 * ((bots.MAX_FILE + 2) // 3):
        raise frappe.ValidationError("Слишком большой файл")
    try:
        raw = b64decode(content, validate=True)
    except ValueError:
        raise frappe.ValidationError("Некорректное вложение") from None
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
    return validate(doc.filename, raw)


def response(doc):
    return dict(filename=doc.filename, mime=doc.mime, size=doc.size, sha=doc.sha,
                content=b64encode(read(doc)).decode())
