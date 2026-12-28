"""Personal Telegram on the isolated simulator. No network client is installed by default."""
import asyncio
from datetime import datetime, timedelta, timezone
from io import BytesIO
import json
import os

import frappe
from frappe.utils import now_datetime
from frappe.utils.password import decrypt, remove_encrypted_password, set_encrypted_password

from . import bots, messenger as m
from .counterparty.install import allowed_site
from .integration_log import post

CHANNEL = "Telegram · личный (имитатор)"
# Only the QA process supplies this factory. No client class or endpoint from RPC/config.
simulator = None


def available():
    owner = os.environ.get("SAURES_OWNER")
    return bool(simulator and owner and frappe.conf.get("saures_local_owner") == owner
                and os.environ.get("SAURES_SITE") == frappe.local.site == "saures-test.localhost"
                and allowed_site()
                and frappe.conf.get("saures_messenger_network") == 0
                and frappe.conf.get("disable_scheduler") == 1 and frappe.conf.get("mute_emails") == 1)


@post
def profiles():
    m._user()
    return list(simulator.profiles) if available() else []


def _save(doc, state):
    doc.token = "********"
    m._store(doc)
    state.update(account=doc.name, employee=doc.employee)
    set_encrypted_password(m.ACCOUNT, doc.name, json.dumps(state), "token")


def _clear(doc, error=None):
    doc.update(dict(token=None, enabled=0, verified=0, cursor=None, retry_at=None, error=error))
    m._store(doc)
    remove_encrypted_password(m.ACCOUNT, doc.name, "token")
    return m._public(doc)


def _read(doc, *, lock=True):
    if not available() or doc.channel != CHANNEL or doc.employee != frappe.session.user or not doc.token:
        raise frappe.PermissionError
    if lock:
        # A consistent read before the account lock may still see an older consent map.
        encrypted = frappe.db.get_value("__Auth", {"doctype": m.ACCOUNT, "name": doc.name,
            "fieldname": "token", "encrypted": 1}, "password", order_by="name", for_update=True)
        if not encrypted:
            raise frappe.PermissionError
        state = json.loads(decrypt(encrypted))
    else:
        state = json.loads(doc.get_password("token"))
    if ((state["account"], state["employee"]) != (doc.name, doc.employee)
            or (doc.verified and state.get("identity") != doc.external_id)):
        raise frappe.PermissionError
    return state


def _restricted(msg):
    return (getattr(msg, "ttl_period", None) or getattr(msg, "noforwards", False)
            or getattr(getattr(msg, "media", None), "ttl_seconds", None))


def _metadata(msg):
    result = dict(attachment="", source=None, filename=None, size=0, mime=None)
    media = msg.document or msg.photo
    if _restricted(msg) or not media or not msg.file:
        return result
    kind = "photo" if msg.photo else "document"
    info = msg.file
    result.update(attachment=kind, filename=info.name or ("photo.jpg" if msg.photo else ""),
                  size=info.size, mime=info.mime_type)
    if type(info.size) is int and 0 < info.size <= bots.MAX_FILE and media.id:
        result["source"] = m._key(msg.chat_id, [msg.id, kind, media.id, info.size, info.mime_type, info.name])
    return result


async def _download(client, dialog, me, target):
    mid, direction, source, size = target
    msg = await client.get_messages(dialog.input_entity, ids=int(mid))
    if (not msg or str(msg.id) != mid or msg.chat_id != dialog.id or bool(msg.out) != (direction == "out")
            or msg.sender_id != (me.id if msg.out else dialog.id)
            or not source or _metadata(msg)["source"] != source):
        raise bots.Failure("Вложение недоступно")
    data = bytearray()
    stream = client.iter_download(msg.media)
    try:
        async for chunk in stream:
            if not chunk or len(data) + len(chunk) > min(size, bots.MAX_FILE):
                raise bots.Failure("Неполный или слишком большой ответ")
            data.extend(chunk)
    finally:
        await stream.close()
    if len(data) != size:
        raise bots.Failure("Неполный или слишком большой ответ")
    return bytes(data)


async def _exchange(state, action, *, proof="", peer="", days=0, body="", reply="", file=None, cursor=0):
    from telethon import errors
    client = simulator(state["profile"], state.get("session"))
    try:
        await client.connect()
        if action == "start":
            sent = await client.send_code_request(client.phone_number)
            return dict(session=client.session.save(), challenge=sent.phone_code_hash)
        if action in ("code", "password"):
            try:
                if action == "code":
                    me = await client.sign_in(phone=client.phone_number, code=proof,
                                              phone_code_hash=state["challenge"])
                else:
                    me = await client.sign_in(password=proof)
            except errors.SessionPasswordNeededError:
                return "password"
            except (errors.PhoneCodeInvalidError, errors.PasswordHashInvalidError):
                return "invalid"
            if not me or me.bot or not me.id:
                raise bots.Failure("Ошибка авторизации", revoked=True)
            return dict(session=client.session.save(), identity=str(me.id))
        if action == "revoke":
            return await client.log_out()
        me = await client.get_me()
        if not me or me.bot or str(me.id) != state["identity"]:
            raise bots.Failure("Ошибка авторизации", revoked=True)
        dialogs = {str(d.id): d for d in await client.get_dialogs(limit=50)
                   if d.is_user and not d.entity.bot and not d.entity.deleted and d.id != me.id}
        if action == "dialogs":
            return [dict(peer=k, title=d.name[:120]) for k, d in dialogs.items()]
        if peer not in dialogs:
            raise frappe.PermissionError
        dialog = dialogs[peer]
        if action == "download":
            return await _download(client, dialog, me, file)
        if action == "send":
            parent = int(reply) if reply else None
            if file:
                filename, raw, mime = file
                stream = BytesIO(raw)
                stream.name = filename
                result = await client.send_file(dialog.input_entity, stream, caption=body,
                    force_document=True, mime_type=mime, parse_mode=None, reply_to=parent)
                if (not result.document or result.file.name != filename or result.file.size != len(raw)
                        or result.file.mime_type != mime):
                    raise bots.Failure("Не подтверждено вложение")
            else:
                result = await client.send_message(dialog.input_entity, body, parse_mode=None,
                                                   link_preview=False, reply_to=parent)
            if not result.out or result.chat_id != dialog.id or type(result.id) is not int or result.id <= 0:
                raise bots.Failure("Не подтверждён адресат")
            return str(result.id)
        if action == "latest":
            latest = await client.get_messages(dialog.input_entity, limit=1)
            if (not latest or latest[0].chat_id != dialog.id or type(latest[0].id) is not int
                    or latest[0].id <= 0 or latest[0].sender_id != (me.id if latest[0].out else dialog.id)):
                raise bots.Failure("Не подтверждён адресат")
            return latest[0].id
        incremental = action == "updates"
        options = dict(min_id=cursor, reverse=True) if incremental else {}
        messages = await client.get_messages(dialog.input_entity, limit=50, **options)
        end = datetime.now(timezone.utc)
        start = end - timedelta(days=days)
        events = []
        for msg in messages:
            if msg.chat_id != dialog.id or msg.sender_id != (me.id if msg.out else dialog.id):
                raise frappe.PermissionError
            if incremental:
                if type(msg.id) is not int or msg.id <= cursor:
                    raise bots.Failure("Неверный формат обновления")
                cursor = msg.id
            elif not start <= msg.date <= end or not msg.id:
                continue
            if _restricted(msg):
                continue
            metadata = _metadata(msg)
            if not msg.raw_text and not metadata["attachment"]:
                continue
            events.append(dict(peer=peer, title=dialog.name[:120], sender=str(msg.sender_id),
                               external_id=str(msg.id), stamp=msg.date, edited=msg.edit_date,
                               body=msg.raw_text or "", **metadata))
        return (events, cursor) if incremental else events
    except errors.FloodWaitError as exc:
        raise bots.Failure("Ограничение частоты", retry=exc.seconds, rejected=True) from None
    except (errors.UnauthorizedError, errors.PhoneCodeExpiredError):
        raise bots.Failure("Ошибка авторизации", revoked=True, rejected=True) from None
    finally:
        await client.disconnect()


def _run(state, action, **kwargs):
    try:
        return asyncio.run(_exchange(state, action, **kwargs))
    except (bots.Failure, frappe.PermissionError):
        raise
    except Exception:
        raise bots.Failure("Ошибка соединения") from None


@post
def start(profile):
    user = m._user()
    if not available() or not isinstance(profile, str) or profile not in simulator.profiles:
        raise frappe.PermissionError
    key = m._key(CHANNEL, [user, profile])
    name = frappe.db.get_value(m.ACCOUNT, {"provider_key": key}, "name", for_update=True)
    doc = m._account(name, True) if name else frappe.new_doc(m.ACCOUNT)
    if doc.verified or (doc.token and doc.cursor == "revoke"):
        raise frappe.ValidationError("Сначала отзовите сессию")
    if doc.retry_at and doc.retry_at > now_datetime():
        raise frappe.ValidationError("Дождитесь окончания ограничения частоты")
    doc.update(dict(title=profile, employee=user, channel=CHANNEL, provider_key=key, cursor="code",
                    checked=now_datetime(), verified=0, enabled=0, error=None, retry_at=None))
    state = dict(profile=profile, attempts=0)
    try:
        state.update(_run(state, "start"))
    except bots.Failure as exc:
        doc.cursor = None
        doc.token = None
        if name:
            remove_encrypted_password(m.ACCOUNT, name, "token")
        return m._failure(doc, exc)
    _save(doc, state)
    return m._public(doc)


@post
def manage(name, action, proof="", peer="", days=""):
    doc = m._account(name, True)
    state = _read(doc)
    if action == "cancel" and doc.cursor in ("code", "password"):
        return _clear(doc)
    if doc.retry_at and doc.retry_at > now_datetime():
        if action == "revoke" and doc.cursor in ("ready", "revoke"):
            doc.enabled = doc.verified = 0
            doc.cursor, doc.error = "revoke", "Повторите отзыв после ограничения частоты"
            m._store(doc)
            return m._public(doc)
        raise frappe.ValidationError("Дождитесь окончания ограничения частоты")
    try:
        if action == "revoke" and doc.cursor in ("ready", "revoke"):
            if _run(state, action):
                return _clear(doc)
            doc.enabled = doc.verified = 0
            doc.cursor = "revoke"
            return m._failure(doc, bots.Failure("Ошибка соединения"))
        if action in ("code", "password") and doc.cursor == action:
            if now_datetime() >= doc.checked + timedelta(minutes=5):
                return _clear(doc, "Время входа истекло")
            if proof not in simulator.proofs[action]:
                raise frappe.ValidationError("Требуется тестовое подтверждение")
            result = _run(state, action, proof=proof)
            if result == "invalid":
                state["attempts"] += 1
                if state["attempts"] >= 3:
                    return _clear(doc, "Начните вход заново")
                doc.error = "Неверное подтверждение"
            elif result == "password":
                doc.cursor, doc.error = "password", None
            else:
                if doc.external_id and doc.external_id != result["identity"]:
                    return _clear(doc, "Аккаунт изменился")
                state = dict(profile=doc.title, **result)
                doc.external_id = result["identity"]
                doc.cursor, doc.error, doc.verified, doc.enabled = "ready", None, 1, 1
            _save(doc, state)
            return m._public(doc)
        if doc.cursor != "ready" or not doc.enabled or not doc.verified:
            raise frappe.PermissionError
        if action == "dialogs":
            return dict(dialogs=_run(state, action))
        if action != "history" or str(days) not in ("1", "7", "30") or not isinstance(peer, str):
            raise frappe.ValidationError("Укажите диалог и период")
        existing = frappe.db.get_value(m.DIALOG, {"account": name, "peer": peer}, "name", for_update=True)
        if existing:
            m._dialog(existing, True)
        events = _run(state, action, peer=peer, days=int(days))
        for event in reversed(events):
            m._apply(doc, event)
        doc.synced, doc.error, doc.retry_at = now_datetime(), None, None
        m._store(doc)
        return dict(m._public(doc), matched=len(events))
    except bots.Failure as exc:
        if exc.revoked:
            return _clear(doc, "Ошибка авторизации")
        if action == "revoke":
            doc.enabled = doc.verified = 0
            doc.cursor = "revoke"
        return m._failure(doc, exc)


def transmit(doc, peer, body, reply, file):
    state = _read(doc)
    return _run(state, "send", peer=peer, body=body, reply=reply, file=file)


def fetch(account, dialog, message):
    target = (message.external_id, message.direction, decrypt(message.source), message.size)
    try:
        raw = _run(_read(account), "download", peer=dialog.peer, file=target)
    except bots.Failure as exc:
        # Download/preview have made no file or message writes. Preserve denial on HTTP rollback.
        if exc.revoked or exc.retry:
            if exc.revoked:
                _clear(account, "Ошибка авторизации")
            else:
                m._failure(account, exc)
            frappe.db.commit()
        raise frappe.ValidationError("Не удалось получить вложение") from None
    return m.messenger_files.validate(message.filename, raw)


def watched(account):
    if not available() or not account["enabled"] or not account["verified"]:
        return ()
    return _read(m._account(account["name"]), lock=False).get("watch", {})


@post
def watch(name, enabled):
    """Start at the current head. Never backfill the interval before consent."""
    account, dialog = m._dialog(name, True)
    state = _read(account)
    if account.cursor != "ready" or not account.enabled or not account.verified:
        raise frappe.PermissionError
    cursors = state.setdefault("watch", {})
    if m._flag(enabled):
        m._ready(account)
        if dialog.peer not in cursors:
            try:
                cursors[dialog.peer] = _run(state, "latest", peer=dialog.peer)
            except bots.Failure as exc:
                if exc.revoked:
                    return _clear(account, "Ошибка авторизации")
                return m._failure(account, exc)
    else:
        cursors.pop(dialog.peer, None)
    _save(account, state)
    return {"watching": dialog.peer in cursors}


def _poll(name):
    account = m._account(name, True)
    if (account.channel != CHANNEL or account.cursor != "ready" or not account.enabled
            or not account.verified or (account.retry_at and account.retry_at > now_datetime())):
        return
    state = _read(account)
    cursors = state.get("watch")
    if not cursors:
        return
    for peer, cursor in list(cursors.items()):
        dialog = frappe.db.get_value(m.DIALOG, {"account": name, "peer": peer}, "name", for_update=True)
        try:
            if not dialog or type(cursor) is not int or cursor <= 0:
                raise frappe.PermissionError
            m._dialog(dialog, True)
            events, updated = _run(state, "updates", peer=peer, cursor=cursor)
        except (frappe.PermissionError, frappe.DoesNotExistError):
            # Loss of access requires a fresh opt-in, even after permissions return.
            del cursors[peer]
            continue
        except bots.Failure as exc:
            if exc.revoked:
                return _clear(account, "Ошибка авторизации")
            if not exc.retry:
                account.retry_at = now_datetime() + timedelta(minutes=5)
            _save(account, state)
            return m._failure(account, exc)
        for event in events:
            m._apply(account, event)
        cursors[peer] = updated
    account.synced, account.error, account.retry_at = now_datetime(), None, None
    _save(account, state)


def revoke_on_access_loss(doc, method=None):
    """Invalidate opt-ins in the User transaction, even if no worker ran during revocation."""
    previous = doc.get_doc_before_save()
    if not previous or not allowed_site() or doc.name in ("Guest", "Administrator"):
        return
    lost = {r.role for r in previous.roles} - {r.role for r in doc.roles}
    if doc.enabled and doc.user_type == "System User" and not lost.intersection(m.api.STAFF):
        return
    # Persist the existing revoke-only state. The encrypted session remains available
    # for explicit provider logout. Fresh login creates a state with no watched peers.
    filters = {"employee": doc.name, "channel": CHANNEL, "cursor": "ready"}
    for (name,) in frappe.db.get_values(m.ACCOUNT, filters, ["name"], order_by="name asc", for_update=True):
        frappe.db.set_value(m.ACCOUNT, name, dict(enabled=0, verified=0, cursor="revoke",
                            error="Доступ отозван. Отзовите сессию и подключитесь заново."))


def _worker_allowed():
    return (available() and frappe.session.user == "Administrator"
            and not frappe.conf.get("maintenance_mode") and frappe.conf.get("pause_scheduler") == 1
            and not frappe.db.get_single_value("System Settings", "enable_scheduler"))


def tick():
    if _worker_allowed():
        frappe.enqueue("saures_crm.personal_telegram.process_sync", queue=m.SYNC_QUEUE,
                       job_id="saures-personal-telegram", deduplicate=True, site_id=m._site_id())


def process_sync(site_id):
    """One isolated RQ job. Never accept an employee or peer from a queue payload."""
    if not _worker_allowed() or not site_id or site_id != m._site_id():
        return
    rows = frappe.get_all(m.ACCOUNT, filters={"channel": CHANNEL, "enabled": 1, "verified": 1},
                          fields=["name", "employee"], order_by="modified asc")
    for row in rows:
        try:
            frappe.set_user(row.employee)
            _poll(row.name)
            frappe.db.commit()
        except Exception:
            frappe.db.rollback()
            frappe.logger("saures_messenger").warning("Personal Telegram poll failed")
        finally:
            frappe.set_user("Administrator")
