"""WestCall Cloud PBX CRM REST, sections 5.1 and 5.4. No inbound endpoint."""
import csv
from datetime import datetime, timedelta
import io
import json
import re
from urllib.parse import urlencode, urlsplit
import wave

LIMIT = 100
STAMP = "%Y%m%dT%H%M%SZ"
HEADER = ["UID", "type", "client", "account", "via", "start", "wait", "duration", "record"]
MAX_AUDIO = 5 * 1024 * 1024


def request(https, settings, command, **params):
    body = urlencode(dict(cmd=command, token=settings.get_password("token"), **params)).encode()
    return https(settings.host, "/sys/crm_api.wcgp", "POST",
                 {"Content-Type": "application/x-www-form-urlencoded"}, body, 1024 * 1024)


def accounts(https, settings):
    rows = json.loads(request(https, settings, "accounts"))
    if not isinstance(rows, list) or not rows or len(rows) > 1000:
        raise ValueError
    result = {}
    for row in rows:
        login = row["name"]
        ext = str(row["ext"])
        label = row["realName"]
        if (not isinstance(login, str) or not re.fullmatch(r"[\w.@-]{1,100}", login)
                or login in result or not re.fullmatch(r"[0-9]{1,20}", ext)
                or not isinstance(label, str) or len(label) > 140 or re.search(r"[<>\x00-\x1f]", label)):
            raise ValueError
        result[login] = dict(name=login, ext=ext, realName=label)
    return list(result.values())


def history(https, settings, start, end):
    data = request(https, settings, "history", start=start.strftime(STAMP),
                   end=end.strftime(STAMP), type="all", limit=LIMIT)
    rows = csv.reader(io.StringIO(data.decode("utf-8-sig")), strict=True)
    if next(rows, None) != HEADER:
        raise ValueError
    by_uid = {}
    count = 0
    for values in rows:
        count += 1
        if count > LIMIT or len(values) != len(HEADER):
            raise ValueError
        row = dict(zip(HEADER, values))
        uid = row["UID"]
        if (not re.fullmatch(r"[\w.@:-]{1,140}", uid) or row["type"] not in ("in", "out", "missed")
                or not re.fullmatch(r"[\w.@-]{0,100}", row["account"])
                or any(not re.fullmatch(r"[+0-9() .-]{0,32}", row[k]) for k in ("client", "via"))
                or any(not re.fullmatch(r"[0-9]{0,8}", row[k]) for k in ("wait", "duration"))):
            raise ValueError
        row["start"] = datetime.strptime(row["start"], STAMP)
        if not start <= row["start"] <= end or (uid in by_uid and by_uid[uid] != row):
            raise ValueError
        by_uid[uid] = row
    return list(by_uid.values()), count == LIMIT


def page(https, settings, start, end):
    # No offset in the contract. Never checkpoint a possibly truncated time slice.
    for _ in range(18):
        rows, full = history(https, settings, start, end)
        if not full:
            return rows, end
        span = int((end - start).total_seconds())
        if not span:
            raise ValueError
        end = start + timedelta(seconds=span // 2)
    raise ValueError


def recording(https, host, url):
    link = urlsplit(url)
    if (link.scheme != "https" or link.netloc != host or link.fragment
            or not re.fullmatch(r"/[a-zA-Z0-9_./+-]+", link.path)
            or ".." in link.path or link.path.startswith("//")
            or not re.fullmatch(r"[a-zA-Z0-9_./%+=&:-]*", link.query)):
        raise ValueError
    path = link.path + ("?" + link.query if link.query else "")
    return https(host, path, "GET", {}, None, MAX_AUDIO)


def wav(data):
    if not 44 <= len(data) <= MAX_AUDIO or int.from_bytes(data[4:8], "little") != len(data) - 8:
        raise ValueError
    with wave.open(io.BytesIO(data)) as src:
        rate = src.getframerate()
        channels = src.getnchannels()
        frames = src.getnframes()
        if (channels not in (1, 2) or src.getsampwidth() != 2 or rate not in (8000, 16000, 44100, 48000)
                or not frames or len(src.readframes(frames)) != frames * channels * 2):
            raise ValueError
        return (frames + rate - 1) // rate, channels


def normalize(phone):
    """Only unambiguous Russian country/trunk prefixes, never infer the area code."""
    digits = re.sub(r"[ ().-]", "", phone)
    if re.fullmatch(r"(?:\+?7|8)[0-9]{10}", digits):
        return "+7" + digits[-10:]
    return None
