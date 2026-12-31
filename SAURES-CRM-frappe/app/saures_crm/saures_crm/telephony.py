"""Frappe CRM Call Log integration. The local synthetic site refuses external traffic."""
from contextlib import closing, contextmanager
from contextvars import ContextVar
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
from http.client import HTTPSConnection
import json
from pathlib import Path
import re
from uuid import NAMESPACE_URL, uuid5
from zoneinfo import ZoneInfo

import frappe
from frappe.utils import get_datetime, get_system_timezone, now_datetime
from frappe.utils.password import encrypt, set_encrypted_password

from .integration_log import post
from . import mail_transport, westcall
from .counterparty import api
from .counterparty.archive import ensure_active
from .mail_accounts import _admin, _flag, _staff

CALL = "CRM Call Log"
SETTINGS = "Saures Telephony Settings"
CP = api.CP
SALES = ("CRM Lead", "CRM Deal")
_writing = ContextVar("telephony_write", default=None)
FLAGS = ("west_confirmed", "west_enabled", "auto_task", "auto_audio", "consent", "speech_enabled", "auto")
LIMITS = ("min_seconds", "max_seconds", "daily_count", "daily_seconds", "daily_limit", "monthly_limit")
JSON = ("mapping", "accounts", "auto_users", "auto_types")
PUBLIC = (*FLAGS, *LIMITS, "host", "interval", "retention", "tariff_until", "tariff_rate",
          "west_verified", "speech_verified", "west_checked", "speech_checked", "auto_since",
          "last_sync", "history", "cursor", "until_date", "error")
FIELDS = {
    "uid": "Data", "client": "Data", "account": "Data", "extension": "Data", "employee": "Link",
    "counterparty": "Link", "result": "Data", "duration": "Data", "handled": "Check",
    "task": "Link", "record": "Check", "audio": "Link", "sha": "Data", "seconds": "Int",
    "channels": "Int", "speech_status": "Data", "transcript": "Long Text", "cost": "Int",
    "start_utc": "Datetime", "received": "Datetime", "audio_error": "Data", "source": "Data", "match": "Data",
}
LINKS = {"employee": "User", "counterparty": CP, "task": "CRM Task", "audio": "File"}


class ProviderError(Exception):
    """Fixed messages only. Never include request data, links or response bodies."""

    def public_message(self):
        message = str(self)
        if message in ("Внешняя сеть отключена", "Ошибка авторизации", "Превышен лимит запросов",
                       "Сервис недоступен", "Превышен размер ответа", "Неполный или слишком большой ответ",
                       "Превышено время ожидания", "Ошибка TLS", "Недействительный сертификат",
                       "Имя сервера не найдено в DNS"):
            return message
        return "Ошибка соединения с провайдером"


def network():
    return bool(frappe.conf.get("saures_telephony_network") == 1
                and not mail_transport.offline_site(frappe.local.site, frappe.conf))


def https(host, path, method, headers, body, limit):
    if not network() or host not in ("stt.api.cloud.yandex.net", "operation.api.cloud.yandex.net",
                                     frappe.conf.get("saures_westcall_host")):
        raise ProviderError("Внешняя сеть отключена")
    try:
        with closing(HTTPSConnection(host, timeout=mail_transport.TIMEOUT)) as client:
            client.sock = mail_transport._connect(host, 443, mail_transport.TIMEOUT)
            client.request(method, path, body, headers)
            reply = client.getresponse()
            if reply.status in (401, 403):
                raise ProviderError("Ошибка авторизации")
            if reply.status == 429:
                raise ProviderError("Превышен лимит запросов")
            if reply.status != 200:
                raise ProviderError("Сервис недоступен")
            if reply.length is not None and reply.length > limit:
                raise ProviderError("Превышен размер ответа")
            raw = reply.read(limit + 1)
            if not raw or len(raw) > limit or reply.length:
                raise ProviderError("Неполный или слишком большой ответ")
            return raw
    except ProviderError:
        raise
    except Exception as exc:
        raise ProviderError(mail_transport.error_message(exc)) from None


@contextmanager
def writing(doc):
    flag = _writing.set(doc)
    try:
        yield
    finally:
        _writing.reset(flag)


def save_call(doc):
    with writing(doc):
        doc.save()


def guard(doc, method=None):
    if _writing.get() is doc and method in ("before_insert", "before_validate"):
        return
    if doc.doctype == SETTINGS:
        raise frappe.PermissionError
    if doc.doctype == "DocShare" and doc.share_doctype in (SETTINGS, CALL, "Saures Speech Operation"):
        raise frappe.PermissionError
    if doc.doctype == CALL:
        for row in (doc, doc.get_doc_before_save()):
            if row and (str(row.name or "").startswith("WC-") or str(row.id or "").startswith("WC-") or any(
                    row.get("saures_" + k) for k in FIELDS)):
                raise frappe.PermissionError


def settings(lock=False):
    _admin()
    return frappe.get_doc(SETTINGS, "telephony", for_update=lock)


def save_settings(doc):
    with writing(doc):
        doc.save()


def ensure_schema():
    from frappe.custom.doctype.custom_field.custom_field import create_custom_fields
    from frappe.custom.doctype.property_setter.property_setter import make_property_setter

    fields = [dict(fieldname="saures_" + key, label="SAURES " + key, fieldtype=kind,
                   insert_after="medium", options=LINKS.get(key), read_only=1, no_copy=1,
                   hidden=int(key in ("transcript", "sha", "cost", "audio", "start_utc")),
                   in_standard_filter=int(key in ("result", "employee", "counterparty", "record",
                                                  "speech_status", "handled", "audio_error")))
              for key, kind in FIELDS.items()]
    create_custom_fields({CALL: fields}, update=True)
    options = frappe.get_meta(CALL).get_field("status").options
    if not frappe.get_meta(CALL).track_changes:
        make_property_setter(CALL, None, "track_changes", "1", "Check", for_doctype=True)
    if "Unspecified" not in options.splitlines():
        make_property_setter(CALL, "status", "options", options + "\nUnspecified", "Text")
    if not frappe.db.exists(SETTINGS, "telephony"):
        doc = frappe.get_doc(dict(doctype=SETTINGS, name="telephony", interval=15,
                                  min_seconds=1, max_seconds=1800, tariff_rate=101))
        with writing(doc):
            doc.insert()


def status(doc, provider, secret):
    if not doc.get(secret):
        return "unconfigured"
    if provider == "west" and doc.error:
        return "error"
    if doc.get(provider + "_verified") and not doc.get(provider + "_enabled"):
        return "disabled"
    if not doc.get(provider + "_verified") or provider == "speech":
        return "unchecked"
    return "connected" if doc.get(provider + "_enabled") else "disabled"


@post
def config():
    doc = settings()
    result = {k: doc.get(k) for k in PUBLIC}
    for key in JSON:
        result[key] = json.loads(doc.get(key) or ("{}" if key == "mapping" else "[]"))
    result.update(has_key=bool(doc.speech_key), has_token=bool(doc.token), network=network(),
                  west_status=status(doc, "west", "token"), speech_status=status(doc, "speech", "speech_key"))
    return result


def _credentials(doc, data):
    for key in ("token", "speech_key"):
        value = data.get(key)
        if not value:
            continue
        if not isinstance(value, str) or not re.fullmatch(r"[!-~]{1,200}", value) or "*" in value:
            raise ValueError
        set_encrypted_password(SETTINGS, doc.name, value, key)
        doc.set(key, "********")
        provider = "west" if key == "token" else "speech"
        doc.set(provider + "_verified", 0)
        doc.set(provider + "_enabled", 0)
        doc.set(provider + "_checked", None)
        if provider == "west":
            doc.error = None
        else:
            doc.auto = 0


def _validate(doc):
    if not 5 <= doc.interval <= 1440 or not 1 <= doc.min_seconds <= doc.max_seconds <= 14400:
        raise ValueError
    if doc.west_enabled and not (doc.west_confirmed and doc.west_verified and doc.token):
        raise ValueError
    if (doc.auto_audio or doc.speech_enabled) and not (doc.consent and doc.retention):
        raise ValueError
    if doc.speech_enabled and not (doc.speech_verified and doc.tariff_until
                                   and date.fromisoformat(str(doc.tariff_until)) >= date.today()):
        raise ValueError
    if doc.auto and not (doc.speech_enabled and json.loads(doc.auto_types or "[]")
                         and json.loads(doc.auto_users or "[]")):
        raise ValueError


@post
def save(data, token="", speech_key=""):
    doc = settings(lock=True)
    before = doc.as_dict()
    try:
        data = frappe.parse_json(data)
        if not isinstance(data, dict) or not data.keys() <= {
                *FLAGS, *LIMITS, "host", "interval", "retention",
                "mapping", "auto_types", "auto_users", "tariff_until"}:
            raise ValueError
        for key in FLAGS:
            if key in data:
                doc.set(key, _flag(data[key]))
        for key in (*LIMITS, "interval"):
            if key in data:
                if not re.fullmatch(r"[0-9]{1,9}", str(data[key])):
                    raise ValueError
                doc.set(key, int(data[key]))
        if "host" in data:
            host = data["host"].strip().lower()
            if host:
                mail_transport.validate_host(host, 443, "HTTPS")
            if host != (doc.host or ""):
                if doc.cursor or (doc.token and not token):
                    raise ValueError
                doc.host = host
                doc.west_verified = doc.west_enabled = 0
                doc.accounts = doc.mapping = doc.error = None
                doc.west_checked = None
        if "retention" in data:
            doc.retention = api.clean(data["retention"], "retention")
        if "tariff_until" in data:
            doc.tariff_until = date.fromisoformat(data["tariff_until"]) if data["tariff_until"] else None
        if "mapping" in data:
            mapping = data["mapping"]
            if not isinstance(mapping, dict) or not mapping.keys() <= {
                    row["name"] for row in json.loads(doc.accounts or "[]")}:
                raise ValueError
            for user in mapping.values():
                _staff(user)
            doc.mapping = json.dumps(mapping)
        for key in ("auto_types", "auto_users"):
            if key in data:
                values = data[key]
                if not isinstance(values, list) or len(values) > 100:
                    raise ValueError
                if key == "auto_types" and not set(values) <= {"Incoming", "Outgoing"}:
                    raise ValueError
                if key == "auto_users":
                    for user in values:
                        _staff(user)
                doc.set(key, json.dumps(values))
        if not doc.west_confirmed:
            doc.west_verified = doc.west_enabled = 0
        if not doc.consent:
            doc.auto_audio = doc.speech_enabled = doc.auto = 0
        if not doc.speech_enabled:
            doc.auto = 0
        _credentials(doc, {"token": token, "speech_key": speech_key})
        if doc.token and not doc.host:
            raise ValueError
        _validate(doc)
        for field, since in (("auto", "auto_since"), ("auto_task", "task_since"),
                             ("auto_audio", "audio_since")):
            if doc.get(field) != before.get(field):
                doc.set(since, now_datetime() if doc.get(field) else None)
        if doc.speech_verified and any(doc.get(key) != before.get(key) for key in (
                *LIMITS, "speech_enabled", "auto", "auto_types", "auto_users", "tariff_until",
                "retention", "consent")):
            doc.speech_checked = now_datetime()
        save_settings(doc)
    except (TypeError, ValueError, AttributeError, mail_transport.MailError):
        raise frappe.ValidationError("Проверьте параметры и разрешения интеграции") from None
    return config()


def utc_now():
    return datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)


def site_time(utc):
    return utc.replace(tzinfo=timezone.utc).astimezone(ZoneInfo(get_system_timezone())).replace(tzinfo=None)


@post
def check(provider):
    doc = settings(lock=True)
    if provider == "speech":
        doc.speech_verified = int(bool(doc.get_password("speech_key", raise_exception=False)
                                       and doc.tariff_rate == 101 and doc.tariff_until
                                       and date.fromisoformat(str(doc.tariff_until)) >= date.today()
                                       and all(doc.get(key) > 0 for key in LIMITS[1:])))
        doc.speech_checked = now_datetime()
        if not doc.speech_verified:
            doc.speech_enabled = doc.auto = 0
    elif provider == "west":
        if not (doc.host and doc.token and doc.west_confirmed):
            raise frappe.ValidationError("Подтвердите продукт и параметры подключения")
        doc.west_checked = now_datetime()
        try:
            accounts = westcall.accounts(https, doc)
            now = utc_now()
            westcall.history(https, doc, now - timedelta(minutes=1), now)
            doc.accounts = json.dumps(accounts, ensure_ascii=False)
            doc.west_verified = 1
            doc.error = None
        except Exception as exc:
            doc.west_enabled = doc.west_verified = 0
            doc.error = exc.public_message() if isinstance(exc, ProviderError) else "Не подтверждён формат ответа АТС"
    else:
        raise frappe.ValidationError("Неизвестный сервис")
    save_settings(doc)
    return config()


def permission(doc, ptype=None, user=None, **kwargs):
    if doc.doctype == SETTINGS:
        return False
    if not doc.saures_uid:
        return True
    user = user or frappe.session.user
    if ptype == "read" and user == doc.saures_employee:
        return True
    return False


def query(user=None, doctype=None):
    if doctype == SETTINGS:
        return "1=0"
    user = user or frappe.session.user
    if user == "Administrator":
        return ""
    return ("(COALESCE(`tabCRM Call Log`.saures_uid, '') = '' OR "
            "`tabCRM Call Log`.saures_employee = " + frappe.db.escape(user) + ")")


def call_doc(name, lock=False):
    api.site_gate(True)
    if lock:
        _admin()
    doc = frappe.get_doc(CALL, name, for_update=lock)
    doc.check_permission("read")
    if not doc.saures_uid:
        raise frappe.PermissionError
    if doc.saures_counterparty:
        api.get_cp(doc.saures_counterparty)
    for link in doc.links:
        if not frappe.has_permission(link.link_doctype, "read", link.link_name):
            raise frappe.PermissionError
    return doc


class CallViews:
    @classmethod
    def default_list_data(cls):
        native = super().default_list_data()
        columns = [
            ("start_time", "Дата", "Datetime", None), ("type", "Направление", "Select", None),
            ("saures_client", "Номер", "Data", None),
            ("saures_counterparty", "Контрагент", "Link", CP),
            ("saures_employee", "Сотрудник", "Link", "User"),
            ("saures_duration", "Секунды", "Data", None), ("saures_result", "Результат", "Data", None),
            ("saures_record", "Запись", "Check", None), ("saures_speech_status", "Расшифровка", "Data", None),
        ]
        native["columns"] = [dict(key=k, label=label, type=kind, options=options, width="10rem")
                             for k, label, kind, options in columns]
        native["rows"] += ["start_time", *("saures_" + k for k in FIELDS if k not in
                           ("transcript", "cost", "sha", "audio", "start_utc"))]
        return native


def _matches(phone):
    number = westcall.normalize(phone)
    if not number:
        return []
    # Owner sync sees all canonical records. A second match must prevent a guess.
    rows = frappe.get_list(CP, fields=["name", "phone"], filters={"phone": ["is", "set"]}, limit=0)
    return [r.name for r in rows if westcall.normalize(r.phone) == number]


def _key(host, uid):
    return "WC-" + sha256(json.dumps([host, uid]).encode()).hexdigest()


def source_start(doc):
    """WestCall sends naive UTC. A legacy site-local Datetime alone is insufficient."""
    value = doc.get("saures_start_utc")
    return get_datetime(value) if value else None


def _same_start(doc, utc):
    stored = source_start(doc)
    if stored is not None:
        return stored == utc
    # Learn a legacy instant only from a matching provider event. Reject both
    # occurrences of a repeated local hour when the original fold is unknown.
    wall = get_datetime(doc.start_time)
    if wall != site_time(utc):
        return False
    local = wall.replace(tzinfo=ZoneInfo(get_system_timezone()))
    return local.replace(fold=0).utcoffset() == local.replace(fold=1).utcoffset()


def _display_time(data):
    """Project the time for a response without rewriting the native record."""
    instant = source_start(data)
    data.pop("saures_start_utc", None)
    if instant is not None:
        data["start_time"] = site_time(instant)
    return data


def _apply(cfg, row, mapping, accounts, historical):
    name = _key(cfg.host, row["UID"])
    existing = frappe.db.get_value(CALL, name, "name", for_update=True)
    doc = frappe.get_doc(CALL, name, for_update=True) if existing else frappe.new_doc(CALL)
    if existing and (doc.saures_uid != row["UID"] or doc.saures_source != cfg.host):
        raise frappe.ValidationError("Конфликт идентификатора звонка")
    employee = mapping.get(row["account"])
    if employee:
        _staff(employee)
    out = row["type"] == "out"
    if not existing:
        doc.start_time = site_time(row["start"])
        doc.id = name
        doc.saures_uid = row["UID"]
        doc.saures_client = row["client"]
        doc.saures_source = cfg.host
        doc.saures_received = now_datetime()
        doc.medium = "WestCall"
        matches = _matches(row["client"])
        doc.saures_match = "ambiguous" if len(matches) > 1 else "unknown"
        if len(matches) == 1:
            _bind(doc, CP, matches[0])
            doc.saures_match = "matched"
    elif (not _same_start(doc, row["start"])
          or doc.get("to" if doc.type == "Outgoing" else "from") != row["client"]):
        raise frappe.ValidationError("Изменились исходные данные звонка")
    doc.type = "Outgoing" if out else "Incoming"
    doc.status = "No Answer" if row["type"] == "missed" else "Unspecified"
    doc.set("from", row["via"] if out else row["client"])
    doc.to = row["client"] if out else row["via"]
    doc.saures_start_utc = row["start"]
    # Preserve the original wall time used by the existing automation cutoffs.
    start = get_datetime(doc.start_time)
    doc.saures_duration = row["duration"]
    doc.duration = int(row["duration"]) if row["duration"] else None
    doc.saures_result = row["type"]
    doc.saures_account = row["account"]
    doc.saures_extension = accounts.get(row["account"], {}).get("ext")
    doc.saures_employee = employee
    doc.receiver, doc.caller = (None, employee) if out else (employee, None)
    doc.saures_record = int(bool(row["record"] or doc.saures_audio))
    save_call(doc)
    if historical:
        return
    if (cfg.auto_task and cfg.task_since and start > get_datetime(cfg.task_since)
            and doc.saures_result == "missed" and not doc.saures_handled and not doc.saures_task):
        _callback(doc)
    if (cfg.auto_audio and cfg.audio_since and start > get_datetime(cfg.audio_since)
            and row["record"] and not doc.saures_audio):
        _record(cfg, doc, row["record"])


def _period(cfg, period, start, end, confirm_all, now):
    if period == "new":
        first = now
    elif period in ("7", "30", "90"):
        first = now - timedelta(days=int(period))
    elif period == "date":
        first = datetime.fromisoformat(date.fromisoformat(start).isoformat())
        now = min(now, datetime.combine(date.fromisoformat(end), datetime.max.time()).replace(microsecond=0))
    elif period == "all" and _flag(confirm_all):
        first = datetime(1970, 1, 1)
    else:
        raise ValueError
    if first > now:
        raise ValueError
    cfg.history = period
    cfg.history_floor = first
    cfg.last_sync = None
    cfg.cursor = first
    cfg.until_date = now if period != "new" else None


@post
def sync(period="", start="", end="", confirm_all=0):
    cfg = settings(lock=True)
    if not (cfg.west_enabled and cfg.west_verified and cfg.west_confirmed):
        raise frappe.ValidationError("Включите проверенное подключение WestCall")
    now = utc_now()
    if period:
        try:
            _period(cfg, period, start, end, confirm_all, now)
        except (TypeError, ValueError):
            raise frappe.ValidationError("Укажите период и подтвердите загрузку всей истории") from None
    if not cfg.cursor or (cfg.history == "date" and not cfg.until_date):
        raise frappe.ValidationError("Выберите начальный период")
    if cfg.last_poll and (now - get_datetime(cfg.last_poll)).total_seconds() < 5:
        raise frappe.ValidationError("Повторите через 5 секунд")
    cfg.last_poll = now
    historical = bool(cfg.until_date)
    first = get_datetime(cfg.cursor)
    if not historical and cfg.last_sync:
        first = max(get_datetime(cfg.history_floor), first - timedelta(minutes=10))
    last = min(get_datetime(cfg.until_date) if historical else now, first + timedelta(days=1))
    try:
        rows, stop = westcall.page(https, cfg, first, last)
    except Exception as exc:
        cfg.error = exc.public_message() if isinstance(exc, ProviderError) else "Ошибка формата или переполнение периода"
        save_settings(cfg)
        return config()
    mapping = json.loads(cfg.mapping or "{}")
    accounts = {r["name"]: r for r in json.loads(cfg.accounts or "[]")}
    for row in rows:
        _apply(cfg, row, mapping, accounts, historical)
    cfg.cursor = stop + timedelta(seconds=1)
    if historical and stop >= get_datetime(cfg.until_date):
        cfg.until_date = None
    cfg.error = None
    cfg.last_sync = now
    save_settings(cfg)
    return config()


def tick():
    if not network() or frappe.conf.get("disable_scheduler") or frappe.conf.get("pause_scheduler"):
        return
    cfg = settings()
    if (cfg.west_enabled and cfg.cursor and (cfg.history != "date" or cfg.until_date)
            and (not cfg.last_poll or
            utc_now() - get_datetime(cfg.last_poll) >= timedelta(minutes=cfg.interval))):
        sync()


def _bind(doc, doctype, target):
    if doctype not in (CP, *SALES, "Contact"):
        raise frappe.PermissionError
    if doctype == CP:
        if doc.saures_counterparty != target:
            if doc.saures_task or any(link.link_doctype in (*SALES, "Contact") for link in doc.links):
                raise frappe.ValidationError("Сначала проверьте связанные карточки и задачу")
            if target:
                api.get_cp(target, write=True)
            doc.saures_counterparty = target or None
            doc.saures_match = "manual"
    elif target:
        cp = api.get_cp(doc.saures_counterparty, write=True)
        api.native_match(doctype, target, cp, write=True)
        ensure_active(doctype, target)
    doc.set("links", [link for link in doc.links if link.link_doctype != doctype])
    if target:
        doc.link_with_reference_doc(doctype, target)


@post
def link(name, doctype, target):
    doc = call_doc(name, lock=True)
    if doc.saures_counterparty:
        api.get_cp(doc.saures_counterparty, write=True)
    _bind(doc, doctype, target)
    save_call(doc)
    return detail(name)


@post
def contacts(name):
    doc = call_doc(name)
    if not doc.saures_counterparty:
        return []
    return frappe.get_list("Contact", filters={api.LINK: doc.saures_counterparty},
                           fields=["name", "full_name as title"], limit=50)


def _callback(doc):
    if doc.saures_task:
        frappe.get_doc("CRM Task", doc.saures_task).check_permission("read")
        return str(doc.saures_task)
    key = str(uuid5(NAMESPACE_URL, "saures:callback:" + doc.name))
    title = "Обратный звонок"
    if doc.saures_counterparty:
        task = api.create_task(doc.saures_counterparty, title, assigned_to=doc.saures_employee or "",
                               request_id=key)
    else:
        from .tasks import insert
        task = insert(dict(doctype="CRM Task", title=title, assigned_to=doc.saures_employee,
                           status="Todo", priority="Medium", custom_saures_request_id=key))
    doc.saures_task = str(task["name"])
    doc.link_with_reference_doc("CRM Task", doc.saures_task)
    save_call(doc)
    return str(doc.saures_task)


@post
def callback(name):
    return _callback(call_doc(name, lock=True))


@post
def handled(name):
    doc = call_doc(name, lock=True)
    if doc.saures_result != "missed":
        raise frappe.ValidationError("Отметка доступна для пропущенных звонков")
    doc.saures_handled = 1
    save_call(doc)
    return detail(name)


@post
def lead(name, first_name, status, pipeline=None, extra_values=None):
    doc = call_doc(name, lock=True)
    if doc.get_crm_references().get("CRM Lead"):
        raise frappe.ValidationError("Лид уже связан")
    result = api.create_lead(doc.saures_counterparty, first_name, status, pipeline=pipeline,
                             extra_values=extra_values, request_id=str(uuid5(NAMESPACE_URL, "lead:" + name)))
    _bind(doc, "CRM Lead", result["name"])
    save_call(doc)
    return result


@post
def comment(name, content):
    doc = call_doc(name, lock=True)
    doc.add_comment("Comment", api.parse(api.multiline, content, "comment", mandatory=True))
    return detail(name)


def _record(cfg, doc, url):
    from . import speech
    if doc.saures_audio:
        return
    try:
        raw = westcall.recording(https, cfg.host, url)
        seconds, channels = westcall.wav(raw)
    except Exception:
        doc.saures_audio_error = "Запись недоступна или формат не поддерживается"
        save_call(doc)
        return
    item = frappe.get_doc(dict(doctype="File", is_private=1, file_name=doc.name + ".bin",
                               attached_to_doctype=CALL, attached_to_name=doc.name,
                               content=encrypt(raw).encode()))
    with writing(item):
        item.insert()
    doc.saures_audio = item.name
    doc.saures_sha = sha256(raw).hexdigest()
    doc.saures_seconds, doc.saures_channels = seconds, channels
    doc.saures_audio_error = None
    save_call(doc)
    speech.automatic(doc)


@post
def download(name):
    cfg = settings(lock=True)
    doc = call_doc(name, lock=True)
    if doc.saures_audio:
        return detail(name)
    if not (cfg.consent and cfg.retention and cfg.west_enabled and cfg.west_verified
            and cfg.west_confirmed and cfg.host == doc.saures_source and doc.saures_record):
        raise frappe.PermissionError
    start = source_start(doc)
    if start is None:
        raise frappe.ValidationError("Сначала подтвердите время звонка повторной синхронизацией с WestCall")
    try:
        rows, full = westcall.history(https, cfg, start, start + timedelta(seconds=1))
        url = next(row["record"] for row in rows if row["UID"] == doc.saures_uid and row["start"] == start)
    except Exception:
        url = ""
    _record(cfg, doc, url)
    return detail(name)


def audio_bytes(doc):
    doc.check_permission("read")
    if not doc.saures_audio:
        raise frappe.ValidationError("Запись отсутствует")
    item = frappe.get_doc("File", doc.saures_audio)
    if (item.attached_to_doctype != CALL or item.attached_to_name != doc.name
            or not item.is_private or not item.file_url.startswith("/private/files/")
            or item.file_size > 8 * 1024 * 1024):
        raise frappe.PermissionError
    item.validate_file_path()
    try:
        # Frappe's password decrypt returns text, so use its site key for binary Fernet.
        from cryptography.fernet import Fernet
        from frappe.utils.password import get_encryption_key
        data = Fernet(get_encryption_key()).decrypt(Path(item.get_full_path()).read_bytes())
        if sha256(data).hexdigest() != doc.saures_sha:
            raise ValueError
    except Exception:
        raise frappe.ValidationError("Запись повреждена или недоступна") from None
    return data


@frappe.whitelist(methods=["GET"])
def audio(name):
    from werkzeug.wrappers import Response
    data = audio_bytes(call_doc(name))
    response = Response(data, mimetype="audio/wav", headers={"Cache-Control": "private, no-store",
                                                            "X-Content-Type-Options": "nosniff"})
    if frappe.request:
        response.make_conditional(frappe.request, accept_ranges=True, complete_length=len(data))
    return response


@post
def detail(name):
    from frappe.desk.form.load import get_versions
    from . import speech
    doc = call_doc(name)
    history = []
    for row in get_versions(doc):
        delta = json.loads(row.data)
        names = [k for k, _, _ in delta.get("changed", []) if k != "saures_transcript"]
        if delta.get("added") or delta.get("removed"):
            names.append("Связи")
        if names:
            history.append(dict(content=", ".join(names), owner=row.owner, creation=row.creation))
    comments = api.get_document_comments(CALL, name, ["content", "owner", "creation"], ["Comment"],
                                         order_by="creation desc", limit=50)
    for item in comments:
        item.content = api.unescape(api.strip_html(item.content or ""))
    return dict(call=_display_time(doc.as_dict()), speech=speech.detail(doc), changes=history, comments=comments,
                can_edit=frappe.session.user == "Administrator",
                can_download=bool(frappe.session.user == "Administrator" and network() and doc.saures_record
                                  and not doc.saures_audio and source_start(doc) is not None and settings().consent))


def history(doctype, name):
    if doctype == CP:
        api.get_cp(name)
        filters = {"saures_counterparty": name}
    elif doctype in SALES:
        frappe.get_doc(doctype, name).check_permission("read")
        parents = frappe.get_all("Dynamic Link", filters=dict(parenttype=CALL, link_doctype=doctype,
                                 link_name=name), pluck="parent")
        if not parents:
            return []
        filters = {"name": ["in", parents]}
    else:
        raise frappe.PermissionError
    if not frappe.has_permission(CALL, "read"):
        return []
    filters["saures_uid"] = ["is", "set"]
    fields = ["name", "start_time", "type", "from", "to", "status", "creation", "caller", "receiver",
              "duration", "saures_uid", "saures_client", "saures_result", "saures_duration", "saures_employee",
              "saures_record", "saures_speech_status", "saures_counterparty", "saures_audio"]
    fields.append("saures_start_utc")
    rows = frappe.get_list(CALL, filters=filters, fields=fields, order_by="start_time desc", limit=50)
    return [_display_time(row) for row in rows]


@frappe.whitelist()
def get_call_log(name: str):
    from crm.fcrm.doctype.crm_call_log.crm_call_log import get_call_log as native
    doc = frappe.get_doc(CALL, name)
    doc.check_permission("read")
    if not doc.saures_uid:
        return native(name)
    doc = call_doc(name)
    return dict(name=doc.name, saures_uid=doc.saures_uid)


@frappe.whitelist()
def activities(name: str):
    from crm.api.activities import get_activities, group_note_activities, ungroup_note_activities
    activities, calls, notes, tasks, attachments = get_activities(name)
    doctype = "CRM Deal" if frappe.db.exists("CRM Deal", name) else "CRM Lead"
    visible = {}
    for row in calls:
        if (not row["name"].startswith("WC-") and frappe.has_permission(CALL, "read", row["name"])
                and (row.get("link_doctype") or row.get("reference_doctype")) == doctype
                and (row.get("link_name") or row.get("reference_docname")) == name):
            visible[row["name"]] = row
    for row in history(doctype, name):
        row["activity_type"] = "incoming_call" if row.type == "Incoming" else "outgoing_call"
        visible[row.name] = row
    # Native activity queries also return indirect children of unreadable calls
    # and references sharing a name across different DocTypes.
    targets = {(doctype, name)}
    if doctype == "CRM Deal":
        lead = frappe.db.get_value(doctype, name, "lead")
        if lead and frappe.has_permission("CRM Lead", "read", lead):
            targets.add(("CRM Lead", lead))
    indirect = set()
    for call_name in visible:
        call = frappe.get_doc(CALL, call_name)
        if not call.has_permission("read"):
            continue
        indirect.update((row.link_doctype, str(row.link_name)) for row in call.links)
        if call.note:
            indirect.add(("FCRM Note", str(call.note)))

    def permitted(dt, rows):
        result = {}
        for row in rows:
            key = str(row["name"])
            if key in result or not frappe.has_permission(dt, "read", key):
                continue
            reference = frappe.db.get_value(dt, key, ["reference_doctype", "reference_docname"])
            if (dt, key) in indirect or (reference and tuple(reference) in targets):
                result[key] = row
        return result

    notes = permitted("FCRM Note", notes)
    tasks = permitted("CRM Task", tasks)
    events = [event for event in ungroup_note_activities(activities)
              if event["activity_type"] != "note" or str(event["data"]["note"]) in notes]
    return group_note_activities(events), list(visible.values()), list(notes.values()), list(tasks.values()), attachments
