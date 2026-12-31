"""Pure candidate selection for Bitrix imports; never merges or creates records.

Candidate rows must be scoped to the caller's permitted Frappe records. This
module is not an authorization boundary or a substitute for DB constraints.
"""
import re

KINDS = frozenset(("Физлицо", "ИП", "Организация"))


def normalize_inn(value):
    if not value:
        return ""
    if not isinstance(value, str):
        raise ValueError("Invalid INN")
    result = value.strip()
    if not re.fullmatch(r"[0-9]{10}|[0-9]{12}", result):
        raise ValueError("Invalid INN")
    return result


def normalize_phone(value):
    if not value:
        return ""
    if not isinstance(value, str) or re.search(r"[^+()\s\-0-9]", value):
        raise ValueError("Invalid phone")
    digits = re.sub(r"\D", "", value)
    if len(digits) == 11 and digits[0] in "78":
        return "+7" + digits[1:]
    if 8 <= len(digits) <= 15 and value.strip().startswith("+"):
        return "+" + digits
    raise ValueError("Invalid phone")


def _email(value):
    if not value:
        return ""
    if not isinstance(value, str):
        raise ValueError("Invalid email")
    result = value.strip().casefold()
    if len(result) > 254 or not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", result):
        raise ValueError("Invalid email")
    return result


def match_customer(incoming, candidates):
    """Return ('match', name), ('new', None), or ('review', None).

    INN takes precedence for legal entities. Conflicting contact signals are
    never automatically resolved. Callers must supply complete scoped matches.
    """
    kind = incoming.get("kind")
    if kind not in KINDS:
        raise ValueError("Invalid counterparty kind")
    inn = normalize_inn(incoming.get("inn")) if kind != "Физлицо" else ""
    phone = normalize_phone(incoming.get("phone"))
    email = _email(incoming.get("email"))
    scoped = [c for c in candidates if c.get("kind") == kind]
    if inn:
        found = {c["name"] for c in scoped if c.get("inn") and normalize_inn(c["inn"]) == inn}
        if len(found) > 1:
            return ("review", None)
        if len(found) == 1:
            return ("match", next(iter(found)))
    matches = set()
    for candidate in scoped:
        if ((phone and candidate.get("phone") and normalize_phone(candidate["phone"]) == phone)
                or (email and candidate.get("email") and _email(candidate["email"]) == email)):
            matches.add(candidate["name"])
    # A shared contact cannot override a conflicting legal INN.
    if inn and matches:
        for candidate in scoped:
            if candidate["name"] in matches and candidate.get("inn"):
                if normalize_inn(candidate["inn"]) != inn:
                    return ("review", None)
    if len(matches) > 1:
        return ("review", None)
    if len(matches) == 1:
        return ("match", next(iter(matches)))
    return ("new", None)
