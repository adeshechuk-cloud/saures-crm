"""SpeechKit v3 async. A durable reservation precedes the only paid POST."""

from base64 import b64encode
from contextvars import ContextVar
from datetime import timedelta
from hashlib import sha256
import json
import re
import wave

import frappe
from frappe.utils import get_datetime, getdate, now_datetime

from . import telephony, westcall
from .mail_accounts import _admin

OP = "Saures Speech Operation"
PROFILE = "v3/async/general/ru-RU/WAV"
STT = "stt.api.cloud.yandex.net"
OPERATIONS = "operation.api.cloud.yandex.net"
RATE = 101  # RUB × 10000 per second per pair of channels (0.1515 RUB / 15s).
MAX_RESULT = 2 * 1024 * 1024
MAX_POLLS = 864
_saving = ContextVar("saures_speech_write", default=None)


def guard(doc, method=None, *args, **kwargs):
    if _saving.get() is not doc:
        raise frappe.PermissionError


def permission(*args, **kwargs):
    return False


def query(*args, **kwargs):
    return "1=0"


def _save(op):
    token = _saving.set(op)
    try:
        op.save()
    finally:
        _saving.reset(token)


def _network():
    return (frappe.conf.get("saures_telephony_network") == 1
            and not frappe.conf.get("saures_catalog_test_mode")
            and frappe.local.site != "saures-test.localhost")


def _cost(seconds, channels):
    if not (1 <= seconds <= 14400 and 1 <= channels <= 2):
        raise frappe.ValidationError("Недопустимая длительность или число каналов")
    return max(15, seconds) * ((channels + 1) // 2) * RATE


def _validate_wav(data, doc):
    try:
        if westcall.wav(data) != (doc.saures_seconds, doc.saures_channels):
            raise ValueError
    except (ValueError, EOFError, wave.Error, OverflowError):
        raise frappe.ValidationError("Требуется корректный WAV PCM 16 бит") from None


def _configured(cfg, doc, automatic=False):
    if not (cfg.speech_enabled and cfg.speech_verified and cfg.speech_checked and cfg.consent
            and cfg.tariff_rate == RATE and cfg.tariff_until
            and getdate(cfg.tariff_until) >= now_datetime().date()
            and cfg.min_seconds <= doc.saures_seconds <= cfg.max_seconds
            and cfg.daily_limit > 0 and cfg.monthly_limit > 0
            and cfg.daily_count > 0 and cfg.daily_seconds > 0):
        return False
    if automatic:
        return bool(cfg.auto and cfg.auto_since and doc.start_time
                    and get_datetime(doc.start_time) > get_datetime(cfg.auto_since)
                    and doc.saures_employee in json.loads(cfg.auto_users or "[]")
                    and doc.type in json.loads(cfg.auto_types or "[]"))
    return True


def _usage(today, lock=False):
    # Locking reads see the latest committed reservations after a concurrent request.
    # Unknown and unfinished operations remain reserved even across calendar boundaries.
    rows = frappe.db.sql("""
        SELECT creation, status, seconds, estimate
        FROM `tabSaures Speech Operation`
        WHERE status != 'cancelled' AND (creation >= %s
            OR status IN ('queued', 'sending', 'processing', 'unknown'))
    """ + (" FOR UPDATE" if lock else ""), today.replace(day=1), as_dict=True)
    usage = dict(daily=0, monthly=0, count=0, seconds=0, confirmed=None)
    for row in rows:
        usage["monthly"] += row.estimate
        if row.creation.date() >= today or row.status in ("queued", "sending", "processing", "unknown"):
            usage["daily"] += row.estimate
            usage["count"] += 1
            usage["seconds"] += row.seconds
    return usage


def _fits(cfg, usage, seconds, cost):
    return (usage["daily"] + cost <= cfg.daily_limit
            and usage["monthly"] + cost <= cfg.monthly_limit
            and usage["count"] + 1 <= cfg.daily_count
            and usage["seconds"] + seconds <= cfg.daily_seconds)


def _identity(doc):
    return sha256(f"{doc.saures_sha}:{PROFILE}".encode()).hexdigest()


def detail(doc):
    """Only called after checking permission to the call and recording."""
    admin = frappe.session.user == "Administrator"
    history = []
    for op in frappe.get_all(OP, filters={"call_log": doc.name}, order_by="creation desc",
                             fields=["status", "creation", "started", "finished", "operation_id",
                                     "estimate", "error", "transcript", "segments", "profile"]):
        history.append(dict(status=op.status, created=op.creation, started=op.started,
                            finished=op.finished, operation_id=op.operation_id if admin else None,
                            estimate=op.estimate if admin else None, error=op.error, text=op.transcript,
                            profile=op.profile, segments=json.loads(op.segments or "[]")))
    result = dict(status=doc.saures_speech_status or "none", estimate=None, history=history,
                  usage=None, can_request=False, model="general", language="ru-RU", mode="async")
    if admin:
        result["usage"] = _usage(now_datetime().date())
    if admin and doc.saures_audio:
        cfg = telephony.settings()
        if _configured(cfg, doc):
            result["estimate"] = _cost(doc.saures_seconds, doc.saures_channels)
            result["can_request"] = bool(_network() and not history and _fits(
                cfg, result["usage"], doc.saures_seconds, result["estimate"]))
    return result


def _reserve(cfg, doc, automatic):
    if not doc.saures_audio or not _configured(cfg, doc, automatic) or not _network():
        if automatic:
            return
        raise frappe.ValidationError("Проверьте разрешение, запись, тариф и доступ к SpeechKit")
    key = _identity(doc)
    previous = frappe.db.get_value(OP, key, "call_log", for_update=True)
    if previous:
        if previous != doc.name and not automatic:
            raise frappe.ValidationError("Эта запись уже зарегистрирована для распознавания")
        return
    _validate_wav(telephony.audio_bytes(doc), doc)
    cost = _cost(doc.saures_seconds, doc.saures_channels)
    usage = _usage(now_datetime().date(), lock=True)
    if not _fits(cfg, usage, doc.saures_seconds, cost):
        doc.saures_speech_status = "blocked"
        telephony.save_call(doc)
        return
    op = frappe.new_doc(OP)
    op.update(dict(request_key=key, call_log=doc.name, audio=doc.saures_audio,
                   audio_sha=doc.saures_sha, profile=PROFILE, status="queued", automatic=int(automatic),
                   seconds=doc.saures_seconds, channels=doc.saures_channels, estimate=cost,
                   settings_revision=str(cfg.speech_checked)))
    _save(op)
    doc.saures_cost = (doc.saures_cost or 0) + cost
    doc.saures_speech_status = op.status
    telephony.save_call(doc)


@frappe.whitelist(methods=["POST"])
def request(name: str, confirm=0):
    _admin()
    if str(confirm) != "1":
        raise frappe.ValidationError("Подтвердите платную обработку")
    cfg = telephony.settings(lock=True)
    doc = telephony.call_doc(name, lock=True)
    _reserve(cfg, doc, False)
    return detail(doc)


def automatic(doc):
    """Called once on receipt of new audio, while settings and call remain locked."""
    _reserve(telephony.settings(lock=True), doc, True)


def _payload(data):
    return json.dumps({
        "content": b64encode(data).decode("ascii"),
        "recognitionModel": {
            "model": "general",
            "audioFormat": {"containerAudio": {"containerAudioType": "WAV"}},
            "languageRestriction": {"restrictionType": "WHITELIST", "languageCode": ["ru-RU"]},
        },
    }).encode()


def _parse_result(data):
    # REST returns consecutive JSON envelopes, possibly pretty-printed.
    decoder = json.JSONDecoder()
    stream = data.decode("utf-8")
    pos = 0
    finals = {}
    refinements = {}
    while pos < len(stream):
        if stream[pos].isspace():
            pos += 1
            continue
        envelope, pos = decoder.raw_decode(stream, pos)
        if "error" in envelope:
            raise ValueError
        event = envelope["result"]
        if "final" in event:
            update = event["final"]
            index = int(event["audioCursors"]["finalIndex"])
            destination = finals
        elif "finalRefinement" in event:
            update = event["finalRefinement"]["normalizedText"]
            index = int(event["finalRefinement"]["finalIndex"])
            destination = refinements
        elif any(k in event for k in ("partial", "eouUpdate", "statusCode")):
            continue
        else:
            raise ValueError
        channel = str(event.get("channelTag", update.get("channelTag", "")))
        if index < 0 or len(channel) > 16 or (channel, index) in destination:
            raise ValueError
        alt = update["alternatives"][0]
        text = alt["text"]
        if not isinstance(text, str) or not text.strip() or re.search(r"[<>\x00]", text):
            raise ValueError
        segment = dict(text=text, channel=channel)
        if "startTimeMs" in alt and "endTimeMs" in alt:
            start, end = int(alt["startTimeMs"]), int(alt["endTimeMs"])
            if not 0 <= start <= end <= 14400000:
                raise ValueError
            segment.update(start_ms=start, end_ms=end)
        if "confidence" in alt:
            confidence = float(alt["confidence"])
            if not 0 <= confidence <= 1:
                raise ValueError
            segment["confidence"] = confidence
        destination[channel, index] = segment
    if not finals or refinements.keys() - finals.keys():
        raise ValueError
    for key, refinement in refinements.items():
        finals[key].update(refinement)
    return list(finals.values())


def _headers(cfg):
    key = cfg.get_password("speech_key")
    if not re.fullmatch(r"[A-Za-z0-9_\-.]{8,256}", key or ""):
        raise frappe.ValidationError("Проверьте ключ SpeechKit")
    return {"Authorization": "Api-Key " + key, "Content-Type": "application/json",
            "x-data-logging-enabled": "false"}


def _submit(headers, body):
    data = telephony.https(STT, "/stt/v3/recognizeFileAsync", "POST", headers, body, 65536)
    response = json.loads(data)
    operation_id = response["id"]
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", operation_id):
        raise ValueError
    return operation_id


def _poll(headers, operation_id):
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", operation_id):
        raise ValueError
    path = "/operations/" + operation_id
    response = json.loads(telephony.https(OPERATIONS, path, "GET", headers, None, 65536))
    if response["id"] != operation_id or not isinstance(response["done"], bool):
        raise ValueError
    if not response["done"]:
        return None
    if "error" in response:
        return []
    path = "/stt/v3/getRecognition?operationId=" + operation_id
    return _parse_result(telephony.https(STT, path, "GET", headers, None, MAX_RESULT))


def _finish(op, doc, status, error=None):
    op.status = status
    op.error = error
    if status in ("completed", "failed", "unknown", "cancelled"):
        op.finished = now_datetime()
    if status == "cancelled":
        doc.saures_cost -= op.estimate
    doc.saures_speech_status = status
    _save(op)
    telephony.save_call(doc)


def _current(op, doc):
    return (op.audio == doc.saures_audio and op.audio_sha == doc.saures_sha
            and op.profile == PROFILE and op.seconds == doc.saures_seconds
            and op.channels == doc.saures_channels and not doc.saures_transcript)


def _intact(doc):
    try:
        _validate_wav(telephony.audio_bytes(doc), doc)
    except (frappe.ValidationError, frappe.PermissionError, frappe.DoesNotExistError):
        return False
    return True


def _step(name):
    cfg = telephony.settings(lock=True)
    op = frappe.get_doc(OP, name, for_update=True)
    doc = telephony.call_doc(op.call_log, lock=True)
    if op.status == "sending":
        if get_datetime(op.started) < now_datetime() - timedelta(minutes=2):
            _finish(op, doc, "unknown", "Проверьте операцию в Yandex Cloud")
        return
    if op.status not in ("queued", "processing"):
        return
    if op.status == "queued":
        if (op.attempts or not _current(op, doc) or str(cfg.speech_checked) != op.settings_revision
                or getdate(op.creation) != now_datetime().date()
                or not _configured(cfg, doc, op.automatic)):
            _finish(op, doc, "cancelled", "Изменились настройки, запись или период")
            return
        data = telephony.audio_bytes(doc)
        _validate_wav(data, doc)
        body = _payload(data)
        headers = _headers(cfg)
        op.started = now_datetime()
        op.attempts = 1
        _finish(op, doc, "sending")
        frappe.db.commit()
        try:
            operation_id = _submit(headers, body)
        except Exception:
            operation_id = None
        finally:
            del headers, body, data
        telephony.settings(lock=True)
        op = frappe.get_doc(OP, name, for_update=True)
        doc = telephony.call_doc(op.call_log, lock=True)
        if op.status not in ("sending", "unknown"):
            return
        if operation_id:
            op.operation_id = operation_id
            _finish(op, doc, "processing")
        else:
            _finish(op, doc, "unknown", "Проверьте операцию в Yandex Cloud")
        return

    if op.polls >= MAX_POLLS or get_datetime(op.started) < now_datetime() - timedelta(days=3):
        _finish(op, doc, "unknown", "Требуется проверка результата в Yandex Cloud")
        return
    op.polls += 1
    _save(op)
    frappe.db.commit()
    try:
        result = _poll(_headers(cfg), op.operation_id)
    except Exception:
        result = None
        error = "Ошибка получения результата"
    else:
        error = None
    telephony.settings(lock=True)
    op = frappe.get_doc(OP, name, for_update=True)
    doc = telephony.call_doc(op.call_log, lock=True)
    if op.status != "processing":
        return
    if result is None:
        _finish(op, doc, "processing", error)
    elif not result:
        _finish(op, doc, "failed", "Провайдер сообщил об ошибке")
    elif not _current(op, doc) or not _intact(doc):
        _finish(op, doc, "unknown", "Запись или текст изменены")
    else:
        op.segments = json.dumps(result, ensure_ascii=False)
        op.transcript = "\n".join(segment["text"] for segment in result)
        doc.saures_transcript = op.transcript
        _finish(op, doc, "completed")


def tick():
    """Bounded scheduler pass. No paid retries, including after a worker crash."""
    _admin()
    if not _network() or frappe.conf.get("disable_scheduler") or frappe.conf.get("pause_scheduler"):
        return
    jobs = frappe.get_all(OP, filters={"status": ["in", ["queued", "sending", "processing"]]},
                          order_by="modified asc", limit=5, pluck="name")
    for name in jobs:
        try:
            _step(name)
            frappe.db.commit()
        except Exception:
            frappe.db.rollback()
            frappe.logger("saures_speech").warning("Scheduled recognition step failed")
            # Keep the paid-operation state intact and move the failing row behind other jobs.
            frappe.db.set_value(OP, name, "modified", now_datetime())
            frappe.db.commit()
