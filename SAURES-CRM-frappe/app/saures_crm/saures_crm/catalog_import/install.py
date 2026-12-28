"""Idempotent custom field installer; no product data seeding."""
from .planner import SOURCE_ID, SKU, CATEGORY_ID, CATEGORY, SOURCE, REVISION, SNAPSHOT, SOURCE_DATE, PRICE_HASH, PRICE_CURRENCY, PRICE_ACTOR, PRICE_AT

from .planner import DISCONTINUED, RATES, MASK, ORIGINS, PRICE_DATE, PRICE_SOURCE, PRICE_LABELS, VAT, MANUFACTURER, PICTURE, PARAMETERS
from .tables import LABELS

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


def price_fields():
    fields = []
    after = PRICE_AT
    for key, label, kind in [(DISCONTINUED, "Выведен из ассортимента", "Check"), (MASK, "Наличие цен", "Data"), (PRICE_DATE, "Дата прайса", "Data"),
                             (PRICE_SOURCE, "Источник цены", "Data"), (PRICE_LABELS, "Колонки прайса", "Small Text"),
                             (VAT, "НДС", "Data"), (MANUFACTURER, "Производитель", "Data"),
                             (PICTURE, "Изображение источника", "Small Text"), (PARAMETERS, "Характеристики", "Small Text"),
                             *((key, label, "Currency") for key, label in zip(RATES, LABELS))]:
        field = dict(fieldname=key, label=label, fieldtype=kind, insert_after=after, no_copy=1, read_only=1)
        if kind == "Currency":
            field.update(precision="2", depends_on=f"eval:doc.{MASK} && doc.{MASK}[{RATES.index(key)}]=='1'")
        fields.append(field)
        after = key
    fields.append(dict(fieldname=ORIGINS, label="Источники сохранённых цен", fieldtype="Long Text",
                       insert_after=after, no_copy=1, read_only=1, hidden=1))
    return fields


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
    for field in CUSTOM_FIELDS:
        if field["fieldname"] in (CATEGORY, SKU):
            field["in_standard_filter"] = 1
    create_custom_fields({
        PRODUCT: [*CUSTOM_FIELDS, *price_fields()],
        "CRM Products": [
            dict(fieldname="custom_saures_price_type", label="Тип цены", fieldtype="Select",
                 options="\nИндивидуальная\n" + "\n".join(LABELS), insert_after="product_name", in_list_view=1),
            dict(fieldname=PRICE_HASH, label="Снимок цены", fieldtype="Data", insert_after="custom_saures_price_type",
                 hidden=1, read_only=1),
        ],
        "Saures Creation Receipt": [
            dict(fieldname="custom_saures_batch", label="Операция импорта", fieldtype="Long Text",
                 insert_after="target_name", hidden=1, read_only=1, no_copy=1),
        ],
    }, update=True)
