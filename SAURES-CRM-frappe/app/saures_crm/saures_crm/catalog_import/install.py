"""Idempotent custom field installer; no product data seeding."""
from .planner import SOURCE_ID, SKU, CATEGORY_ID, CATEGORY, SOURCE, REVISION, SNAPSHOT, SOURCE_DATE, PRICE_HASH, PRICE_CURRENCY, PRICE_ACTOR, PRICE_AT

PRODUCT = "CRM Product"
CUSTOM_FIELDS = [
    {"fieldname": SOURCE_ID, "label": "SAURES Offer ID (technical)", "fieldtype": "Data", "insert_after": "product_code", "read_only": 1, "no_copy": 1},
    {"fieldname": SKU, "label": "SAURES Vendor SKU (empty if missing)", "fieldtype": "Data", "insert_after": SOURCE_ID, "read_only": 1, "no_copy": 1, "in_list_view": 1},
    {"fieldname": CATEGORY_ID, "label": "SAURES Category ID", "fieldtype": "Data", "insert_after": SKU, "read_only": 1, "no_copy": 1},
    {"fieldname": CATEGORY, "label": "SAURES Category", "fieldtype": "Data", "insert_after": CATEGORY_ID, "read_only": 1, "no_copy": 1},
    {"fieldname": SOURCE, "label": "SAURES Catalog Source", "fieldtype": "Data", "insert_after": CATEGORY, "read_only": 1, "no_copy": 1},
    {"fieldname": REVISION, "label": "SAURES Record Revision SHA256", "fieldtype": "Data", "insert_after": SOURCE, "read_only": 1, "no_copy": 1},
    {"fieldname": SNAPSHOT, "label": "SAURES Imported File SHA256", "fieldtype": "Data", "insert_after": REVISION, "read_only": 1, "no_copy": 1},
    {"fieldname": SOURCE_DATE, "label": "SAURES Feed Date", "fieldtype": "Data", "insert_after": SNAPSHOT, "read_only": 1, "no_copy": 1},
    {"fieldname": PRICE_HASH, "label": "SAURES Approved Price File SHA256 (empty = unconfirmed)", "fieldtype": "Data", "insert_after": "standard_rate", "read_only": 1, "no_copy": 1},
    {"fieldname": PRICE_CURRENCY, "label": "SAURES Approved Price Currency", "fieldtype": "Data", "insert_after": PRICE_HASH, "read_only": 1, "no_copy": 1},
    {"fieldname": PRICE_ACTOR, "label": "SAURES Price Approved By", "fieldtype": "Link", "options": "User", "insert_after": PRICE_CURRENCY, "read_only": 1, "no_copy": 1},
    {"fieldname": PRICE_AT, "label": "SAURES Price Approved At", "fieldtype": "Datetime", "insert_after": PRICE_ACTOR, "read_only": 1, "no_copy": 1},
]


def ensure_schema():
    import frappe
    from frappe.custom.doctype.custom_field.custom_field import create_custom_fields
    from importlib.metadata import version
    if version("crm") != "16.10.0":
        raise RuntimeError("SAURES catalog requires exact CRM package 16.10.0")
    standard = frappe.get_meta(PRODUCT)
    for name, fieldtype in {"product_code": "Data", "product_name": "Data", "disabled": "Check", "standard_rate": "Currency"}.items():
        field = standard.get_field(name)
        if field is None or field.fieldtype != fieldtype or name == "product_code" and not field.unique:
            raise RuntimeError(f"Unexpected CRM Product schema: {name}")
    for spec in CUSTOM_FIELDS:
        found = standard.get_field(spec["fieldname"])
        if found is not None and (found.fieldtype != spec["fieldtype"] or (spec.get("options") and found.options != spec["options"])):
            raise RuntimeError(f"Conflicting custom field: {spec['fieldname']}")
    create_custom_fields({PRODUCT: CUSTOM_FIELDS}, update=True)
