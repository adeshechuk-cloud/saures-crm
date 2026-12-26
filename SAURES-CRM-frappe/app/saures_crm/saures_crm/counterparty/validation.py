"""Pure validation of canonical CP data; does not infer a person or legal identity."""
from __future__ import annotations
import re
import math
from hashlib import sha256
import json
from urllib.parse import urlsplit
from uuid import UUID

KINDS = ("Физлицо", "ИП", "Организация")
BASE_FIELDS = ("display_name", "kind", "legal_name", "inn", "kpp", "ogrn", "city", "phone", "email")
FIELDS = (*BASE_FIELDS, "category", "responsible", "website", "legal_address", "actual_address",
          "source", "description", "primary_contact")


def clean(value, label, maximum=140, mandatory=False):
    if not isinstance(value, str):
        raise ValueError(f"Invalid {label}")
    value = value.strip()
    if len(value) > maximum or mandatory and not value or any(ord(c) < 32 or ord(c) == 127 for c in value) or "<" in value or ">" in value:
        raise ValueError(f"Invalid {label}")
    return value


def multiline(value, label, maximum=2000, mandatory=False):
    if not isinstance(value, str):
        raise ValueError(f"Invalid {label}")
    value = value.replace("\r\n", "\n").replace("\r", "\n").strip()
    clean(value.replace("\n", " "), label, maximum, mandatory)
    return value


def request_key(value):
    value = clean(value, "request_id", maximum=36, mandatory=True)
    key = UUID(value)
    if str(key) != value.lower() or not key.int:
        raise ValueError("Invalid request_id")
    return str(key)


def counterparty_data(data):
    if isinstance(data, str):
        try: data = json.loads(data)
        except (ValueError, TypeError) as exc: raise ValueError("Invalid counterparty data") from exc
    if not isinstance(data, dict) or not set(BASE_FIELDS) <= data.keys() <= set(FIELDS):
        raise ValueError("Counterparty fields must be explicit")
    result = {k: clean(data[k], k, mandatory=k in ("display_name", "kind")) for k in BASE_FIELDS}
    for key in ("category", "responsible", "website", "source", "primary_contact"):
        if key in data:
            result[key] = clean(data[key], key)
    for key in ("legal_address", "actual_address", "description"):
        if key in data:
            result[key] = multiline(data[key], key, 2000 if key == "description" else 500)
    website = result.get("website")
    if website:
        url = urlsplit(website if "://" in website else "https://" + website)
        if (url.scheme not in ("http", "https") or not url.hostname or url.username is not None
                or url.password is not None or url.port == 0 or any(c.isspace() or c in ('\\', '"', "'") for c in website)):
            raise ValueError("Invalid website")
    kind = result["kind"]
    if kind not in KINDS:
        raise ValueError("Invalid counterparty type")
    if kind == KINDS[0] and result.get("primary_contact"):
        raise ValueError("A person uses their own native contact")
    if kind != KINDS[0] and not result["legal_name"]:
        raise ValueError("Legal name is required for IP and organization")
    sizes = {"inn": 10 if kind == "Организация" else 12, "kpp": 9 if kind == "Организация" else 0, "ogrn": 13 if kind == "Организация" else 15 if kind == "ИП" else 0}
    for key, n in sizes.items():
        if result[key] and (not n or re.fullmatch(r"[0-9]{%s}" % n, result[key]) is None):
            raise ValueError(f"Invalid {key} for counterparty type")
    if result["email"] and re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", result["email"]) is None:
        raise ValueError("Invalid email format")
    if result["phone"] and (re.fullmatch(r"[+0-9() .-]{5,32}", result["phone"]) is None or not 5 <= len(re.sub(r"\D", "", result["phone"])) <= 15):
        raise ValueError("Invalid phone format")
    return result


def intent_hash(lead, counterparty, owner, status, contact, organization):
    return sha256(json.dumps(["saures-convert-v1", lead, counterparty, owner, status, contact, organization], ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()


def native_deal_patch(deal, *, counterparty, owner, organization, contact):
    """Normalize the exact pinned CRM conversion modal envelope.

    CRM v16.10.0 ConvertToDealModal resets deal.doc to __newDocument and
    doctype before adding the required status. Any prefilled identity field
    must agree with the server-resolved lead/counterparty, and is never copied.
    Only the requested status and native status-probability echo are returned. Additional configured
    required fields remain blocked until explicitly specified and validated.
    """
    def reject_duplicate_keys(pairs):
        data = {}
        for key, value in pairs:
            if key in data:
                raise ValueError("Duplicate conversion field")
            data[key] = value
        return data

    if isinstance(deal, str):
        try:
            deal = json.loads(deal, object_pairs_hook=reject_duplicate_keys)
        except (ValueError, TypeError) as exc:
            raise ValueError("Invalid conversion request") from exc
    if deal is None:
        deal = {}
    if not isinstance(deal, dict):
        raise ValueError("Invalid conversion request")
    exact = {"deal_owner": owner, "custom_saures_counterparty": counterparty,
             "organization": organization, "contact": contact}
    allowed = {"status", "probability", "doctype", "__newDocument", *exact}
    if set(deal) - allowed:
        raise ValueError("Unsupported guarded conversion field")
    if "doctype" in deal and deal["doctype"] != "CRM Deal":
        raise ValueError("Invalid conversion DocType")
    if "__newDocument" in deal and deal["__newDocument"] is not True:
        raise ValueError("Invalid conversion document marker")
    for key, expected in exact.items():
        if key in deal:
            value = deal[key]
            # Native optional link controls may serialize absence as null or ''.
            if value is not None and not isinstance(value, str):
                raise ValueError("Invalid conversion relation")
            if (value or None) != (expected or None):
                raise ValueError("Conversion identity differs from authorized source")
    if "probability" in deal:
        value = deal["probability"]
        if "status" not in deal or type(value) not in (int, float) or not math.isfinite(value) or not 0 <= value <= 100:
            raise ValueError("Invalid conversion status probability")
    if "status" not in deal:
        return None, None
    return clean(deal["status"], "status", mandatory=True), deal.get("probability")
