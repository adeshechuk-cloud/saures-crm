"""QA-only Gunicorn config. Telethon client with no socket connections."""
import os
import secrets
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace as Row

import telethon
from telethon import TelegramClient, errors, functions, types
from telethon.crypto import AuthKey
from telethon.sessions import StringSession
from saures_crm import personal_telegram as personal

assert telethon.__version__ == "1.46.0"
assert os.environ["SAURES_SITE"] == "saures-test.localhost"


class OfflineClient(TelegramClient):
    profiles = {"Тест 1 · 2FA": 7001, "Тест 2": 7002}
    proofs = {"code": ("00000", "11111"), "password": ("demo-ok", "demo-error")}
    authorized = set()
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
        self.key = (self.uid, memory.auth_key.key_id)
        self.me = types.User(id=self.uid, is_self=True, bot=False, first_name="QA")

    async def connect(self):
        assert personal.available()

    async def disconnect(self):
        pass

    async def get_me(self):
        return self.me if self.key in self.authorized else None

    async def __call__(self, request, *args, **kwargs):
        if isinstance(request, functions.auth.SendCodeRequest):
            return types.auth.SentCode(types.auth.SentCodeTypeApp(5), str(self.key))
        if isinstance(request, functions.auth.SignInRequest):
            assert request.phone_code_hash == str(self.key)
            if request.phone_code != "00000":
                raise errors.PhoneCodeInvalidError(request)
            if self.uid == 7001:
                raise errors.SessionPasswordNeededError(request)
            self.authorized.add(self.key)
            return types.auth.Authorization(user=self.me)
        if isinstance(request, functions.updates.GetStateRequest):
            return types.updates.State(1, 1, datetime.now(timezone.utc), 1, 0)
        if isinstance(request, functions.updates.GetDifferenceRequest):
            return types.updates.DifferenceEmpty(datetime.now(timezone.utc), 1)
        if isinstance(request, functions.auth.LogOutRequest):
            self.authorized.discard(self.key)
            return True
        raise AssertionError(type(request).__name__)

    async def sign_in(self, **kwargs):
        if "password" not in kwargs:
            return await super().sign_in(**kwargs)
        if kwargs["password"] != "demo-ok":
            raise errors.PasswordHashInvalidError(None)
        self.authorized.add(self.key)
        return self.me

    async def get_dialogs(self, limit):
        assert limit == 50 and await self.get_me()
        return [Row(id=i, name=name, is_user=i != 99, entity=types.User(id=i, bot=i == 98),
                    input_entity=types.InputPeerUser(i, 0))
                for i, name in [(81, "Отдел закупок"), (82, "Другой диалог"),
                                (98, "Бот"), (99, "Группа"), (self.uid, "Избранное")]]

    async def get_messages(self, entity, limit):
        assert limit == 50 and await self.get_me()
        peer = entity.user_id
        self.reads.append((self.uid, peer))
        return [Row(id=i, chat_id=peer, sender_id=self.uid if i == 4 else peer, out=i == 4,
                    date=datetime.now(timezone.utc) - timedelta(hours=h), edit_date=None,
                    raw_text=f"Тест {peer}/{i} <b>текст</b>")
                for i, h in [(5, 1), (4, 3), (3, 48), (2, 300), (1, 800)]]

    async def send_message(self, entity, body, *, parse_mode, link_preview, reply_to):
        assert await self.get_me() and parse_mode is None and not link_preview
        self.sends.append((self.uid, entity.user_id, reply_to))
        return Row(out=True, id=secrets.randbelow(1000000000) + 100, chat_id=entity.user_id)


personal.simulator = OfflineClient
