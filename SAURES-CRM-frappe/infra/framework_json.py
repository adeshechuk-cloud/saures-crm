"""Strict stdlib JSON for the audited Frappe 16.67.1 call sites only."""
import json
import math
from datetime import date, time
from uuid import UUID

JSONDecodeError = json.JSONDecodeError
JSONEncodeError = TypeError
# Only these two flags are used in frappe.utils.data.orjson_dumps.
OPT_NON_STR_KEYS = 4
OPT_PASSTHROUGH_DATETIME = 512


def _invalid_constant(value):
    raise JSONDecodeError("Invalid JSON constant", "", 0)


def _finite(token):
    number = float(token)
    if not math.isfinite(number):
        raise JSONDecodeError("Number outside finite range", "", 0)
    return number


def _check_unicode(value):
    if isinstance(value, str):
        value.encode("utf-8")
    elif isinstance(value, list):
        for item in value:
            _check_unicode(item)
    elif isinstance(value, dict):
        for key, item in value.items():
            key.encode("utf-8")
            _check_unicode(item)


def loads(data):
    if isinstance(data, (bytes, bytearray, memoryview)):
        try:
            data = bytes(data).decode("utf-8")
        except UnicodeDecodeError as exc:
            raise JSONDecodeError("Invalid UTF-8", "", 0) from exc
    if not isinstance(data, str):
        raise JSONDecodeError("JSON text required", "", 0)
    try:
        data.encode("utf-8")
        result = json.loads(data, parse_float=_finite, parse_constant=_invalid_constant)
        if "\\u" in data:
            _check_unicode(result)
        return result
    except JSONDecodeError:
        raise
    except (ValueError, RecursionError) as exc:
        raise JSONDecodeError("Invalid JSON input", "", 0) from exc


def dumps(obj, default=None, option=None):
    flags = option or 0
    if flags & ~(OPT_NON_STR_KEYS | OPT_PASSTHROUGH_DATETIME):
        raise ValueError("Unsupported Frappe JSON options")

    def encode(value):
        if isinstance(value, UUID):
            return str(value)
        if isinstance(value, (date, time)) and not flags & OPT_PASSTHROUGH_DATETIME:
            return value.isoformat()
        if default is None:
            raise TypeError("Not JSON serializable")
        return default(value)

    return json.dumps(obj, default=encode, ensure_ascii=False, allow_nan=False,
                      separators=(",", ":")).encode("utf-8")
