"""QA-only Gunicorn config. Telethon client with no socket connections."""
from base64 import b64decode
from hashlib import sha256
import json
import os
from pathlib import Path
import time

import frappe
from saures_crm import messenger_files as files
import secrets
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace as Row

import telethon
from telethon import TelegramClient, errors, functions, types
from telethon.crypto import AuthKey
from telethon.sessions import StringSession
from telethon.tl.custom.file import File
from saures_crm import personal_telegram as personal

assert telethon.__version__ == "1.46.0"
assert os.environ["SAURES_SITE"] == "saures-test.localhost"


class OfflineClient(TelegramClient):
    profiles = {"Тест 1 · 2FA": 7001, "Тест 2": 7002}
    proofs = {"code": ("00000", "11111"), "password": ("demo-ok", "demo-error")}
    downloads = []
    uploads = []
    reads = []
    sends = []
    phone_number = "+9996600000"

    def __init__(self, profile, session):
        self.uid = self.profiles[profile]
        memory = StringSession(session)
        if not session:
            memory.set_dc(2, "127.0.0.1", 1)
            memory.auth_key = AuthKey(secrets.token_bytes(256))
        super().__init__(memory, 1, "0" * 32, receive_updates=False, auto_reconnect=False,
                         request_retries=0, connection_retries=0, flood_sleep_threshold=0)
        self.key = self.cache_key(profile, memory.save())
        self.me = types.User(id=self.uid, is_self=True, bot=False, first_name="QA")

    @classmethod
    def cache_key(cls, profile, session):
        assert personal.available()
        digest = personal.m._key(os.environ["SAURES_OWNER"], [profile, session, frappe.session.user])
        return "qa:personal:" + digest

    @classmethod
    def inject(cls, account, peer, extensions):
        """Only the fixture label, timestamp and synthetic ID cross processes."""
        state = personal._read(personal.m._account(account))
        key = cls.cache_key(state["profile"], state["session"]) + ":" + peer
        assert peer in ("81", "82")
        for ext in extensions:
            assert ext == "text" or "." + ext in files.MIME
            mid = 1100000000 + frappe.cache.incr(frappe.cache.make_key("qa:personal:sequence"))
            frappe.cache.rpush(key, json.dumps([mid, time.time(), ext, 0 if ext == "text" else len(sample(ext))]))
            frappe.cache.expire_key(key, 3600)

    async def connect(self):
        assert personal.available()

    async def disconnect(self):
        pass

    async def get_me(self):
        return self.me if frappe.cache.get(self.key) else None

    async def __call__(self, request, *args, **kwargs):
        if isinstance(request, functions.auth.SendCodeRequest):
            return types.auth.SentCode(types.auth.SentCodeTypeApp(5), str(self.key))
        if isinstance(request, functions.auth.SignInRequest):
            assert request.phone_code_hash == str(self.key)
            if request.phone_code != "00000":
                raise errors.PhoneCodeInvalidError(request)
            if self.uid == 7001:
                raise errors.SessionPasswordNeededError(request)
            frappe.cache.set(self.key, "active", ex=3600)
            return types.auth.Authorization(user=self.me)
        if isinstance(request, functions.updates.GetStateRequest):
            return types.updates.State(1, 1, datetime.now(timezone.utc), 1, 0)
        if isinstance(request, functions.updates.GetDifferenceRequest):
            return types.updates.DifferenceEmpty(datetime.now(timezone.utc), 1)
        if isinstance(request, functions.auth.LogOutRequest):
            frappe.cache.delete(self.key)
            return True
        raise AssertionError(type(request).__name__)

    async def sign_in(self, **kwargs):
        if "password" not in kwargs:
            return await super().sign_in(**kwargs)
        if kwargs["password"] != "demo-ok":
            raise errors.PasswordHashInvalidError(None)
        frappe.cache.set(self.key, "active", ex=3600)
        return self.me

    async def get_dialogs(self, limit):
        assert limit == 50 and await self.get_me()
        return [Row(id=i, name=name, is_user=i != 99, entity=types.User(id=i, bot=i == 98),
                    input_entity=types.InputPeerUser(i, 0))
                for i, name in [(81, "Отдел закупок"), (82, "Другой диалог"),
                                (98, "Бот"), (99, "Группа"), (self.uid, "Избранное")]]

    @staticmethod
    def document(mid, name, size, mime):
        doc = types.Document(id=mid, access_hash=1, file_reference=b"", date=datetime.now(timezone.utc),
                             mime_type=mime, size=size, dc_id=2, attributes=[types.DocumentAttributeFilename(name)])
        return dict(document=doc, photo=None, media=types.MessageMediaDocument(document=doc),
                    file=File(doc))

    async def get_messages(self, entity, limit=None, *, ids=None, min_id=0, reverse=False):
        assert await self.get_me() and (limit in (1, 50) or ids)
        peer = entity.user_id
        self.reads.append((self.uid, peer))
        rows = [Row(id=i, chat_id=peer, sender_id=self.uid if i == 4 else peer, out=i == 4,
                    date=datetime.now(timezone.utc) - timedelta(hours=h), edit_date=None,
                    raw_text=f"Тест {peer}/{i} <b>текст</b>", document=None, photo=None)
                for i, h in [(5, 1), (4, 3), (3, 48), (2, 300), (1, 800)]]
        for data in frappe.cache.lrange(self.key + ":" + str(peer), 0, -1):
            mid, stamp, ext, size = json.loads(data)
            metadata = dict(document=None, photo=None)
            if ext != "text":
                metadata = self.document(mid, "in." + ext, size, files.MIME["." + ext])
            rows.append(Row(id=mid, chat_id=peer, sender_id=peer, out=False, edit_date=None,
                            date=datetime.fromtimestamp(stamp, timezone.utc),
                            raw_text="Новое сообщение" if ext == "text" else "", **metadata))
        if ids:
            return next((row for row in rows if row.id == ids), None)
        return sorted((row for row in rows if row.id > min_id), key=lambda row: row.id,
                      reverse=not reverse)[:limit]

    def iter_download(self, media):
        self.downloads.append(media.document.id)
        ext = media.document.attributes[0].file_name.split(".")[-1]
        return Chunks(sample(ext))

    async def send_file(self, entity, file, *, caption, force_document, mime_type, parse_mode, reply_to):
        assert await self.get_me() and force_document and parse_mode is None
        raw = file.read()
        assert 0 < len(raw) <= 5 * 1024 * 1024
        self.uploads.append((self.uid, entity.user_id, file.name, sha256(raw).hexdigest(), reply_to))
        mid = secrets.randbelow(1000000000) + 100
        return Row(out=True, id=mid, chat_id=entity.user_id,
                   **self.document(mid, file.name, len(raw), mime_type))

    async def send_message(self, entity, body, *, parse_mode, link_preview, reply_to):
        assert await self.get_me() and parse_mode is None and not link_preview
        self.sends.append((self.uid, entity.user_id, reply_to))
        return Row(out=True, id=secrets.randbelow(1000000000) + 100, chat_id=entity.user_id)


def sample(ext):
    return b64decode(json.loads(Path("/tmp/personal-samples.json").read_text())[ext], validate=True)


class Chunks:
    def __init__(self, data):
        self.data = data

    async def __aiter__(self):
        for pos in range(0, len(self.data), 512):
            yield self.data[pos:pos + 512]

    async def close(self):
        self.data = None


personal.simulator = OfflineClient


def cycle():
    """Only consume the dedicated synthetic job. General scheduler stays disabled."""
    from frappe.utils.background_jobs import get_job, get_queue
    from rq import Worker

    frappe.init("saures-test.localhost")
    frappe.connect()
    frappe.set_user("Administrator")
    try:
        if not personal._worker_allowed():
            raise RuntimeError("Synthetic worker disabled")
        queue = get_queue(personal.m.SYNC_QUEUE)
        personal.tick()
        job = get_job("saures-personal-telegram")
        if not job or queue.get_job_ids() != [job.id]:
            raise RuntimeError("Unexpected queue contents")
        if (job.func_name != "frappe.utils.background_jobs.execute_job" or job.args
                or job.kwargs["site"] != frappe.local.site or job.kwargs["user"] != "Administrator"
                or job.kwargs["method"] != "saures_crm.personal_telegram.process_sync"
                or job.kwargs["kwargs"] != {"site_id": personal.m._site_id()}):
            raise RuntimeError("Unexpected job arguments")
    finally:
        frappe.destroy()
    Worker([queue], connection=queue.connection).work(
        burst=True, max_jobs=1, logging_level="WARNING", with_scheduler=False)
    if not job.is_finished:
        raise RuntimeError("Synthetic poll failed")


if __name__ == "__main__":
    os.chdir("sites")
    while True:
        cycle()
        print("Personal Telegram poll complete", flush=True)
        time.sleep(30)
