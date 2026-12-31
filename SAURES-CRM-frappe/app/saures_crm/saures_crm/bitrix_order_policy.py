"""Pure, side-effect-free validation for a read-only Bitrix order mirror.

This is NOT a complete Bitrix connector. Verify field mapping with the
installed Bitrix API before enabling any live order ingestion.
"""
from datetime import datetime, timezone
import re


def _timestamp(value):
    if not isinstance(value, str):
        raise ValueError("A timezone-aware modification timestamp is required")
    try:
        result = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError("Invalid modification timestamp") from exc
    if result.tzinfo is None or result.utcoffset() is None:
        raise ValueError("Modification timestamp must include a timezone")
    return result.astimezone(timezone.utc)


def normalize_order(payload):
    """Validate minimal versioned identity; do not guess optional fields."""
    if not isinstance(payload, dict):
        raise ValueError("Order must be an object")
    value = payload.get("ID")
    if isinstance(value, bool) or not re.fullmatch(r"[1-9][0-9]{0,17}", str(value)):
        raise ValueError("Invalid Bitrix order ID")
    modified = _timestamp(payload.get("DATE_UPDATE"))
    number = payload.get("ACCOUNT_NUMBER")
    if number is not None and (not isinstance(number, str) or len(number) > 128):
        raise ValueError("Invalid order number")
    return {"source_key": f"bitrix:{value}", "order_id": str(value),
            "order_number": number, "modified_utc": modified.isoformat()}


def decide_revision(stored, incoming):
    """Never overwrite an equal or newer stored snapshot."""
    return "update" if _timestamp(incoming) > _timestamp(stored) else "ignore"
