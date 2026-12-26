"""App-owned links. Install only on designated synthetic site."""
LINK = "custom_saures_counterparty"


def before_install():
    import frappe
    if frappe.local.site != "saures-test.localhost" or frappe.conf.get("saures_catalog_test_mode") != 1:
        raise RuntimeError("SAURES app installation is restricted to the explicit synthetic site")
    if not frappe.db.exists("Role", "SAURES Viewer"):
        # Installer only, not a whitelisted operation. No user assignment.
        frappe.get_doc({"doctype": "Role", "role_name": "SAURES Viewer", "desk_access": 1}).insert()


def ensure_links():
    import frappe
    from frappe.custom.doctype.custom_field.custom_field import create_custom_fields
    specs = {}
    for dt, after in (("CRM Lead", "lead_owner"), ("CRM Deal", "deal_owner"), ("CRM Organization", "organization_name"), ("Contact", "first_name")):
        meta = frappe.get_meta(dt)
        if not meta.get_field(after):
            raise RuntimeError(f"Unexpected native schema: {dt}.{after}")
        found = meta.get_field(LINK)
        if found and (found.fieldtype != "Link" or found.options != "Saures Counterparty"):
            raise RuntimeError(f"Conflicting native link field: {dt}")
        specs[dt] = [{"fieldname": LINK, "label": "Контрагент SAURES", "fieldtype": "Link", "options": "Saures Counterparty", "insert_after": after, "no_copy": 1, "read_only": 1 if dt in ("CRM Organization", "Contact") else 0}]
    extra = {
        "CRM Lead": [
            ("custom_saures_contact", "Контактное лицо", "Link", "Contact"),
            ("custom_saures_need", "Потребность", "Small Text", None),
            ("custom_saures_estimate", "Предполагаемая сумма", "Currency", None),
            ("custom_saures_next_step", "Следующее действие", "Data", None),
        ],
        "CRM Deal": [
            ("custom_saures_estimate", "Прогноз по лиду", "Currency", None),
            ("custom_saures_project", "Название сделки", "Data", None),
            ("custom_saures_description", "Описание проекта", "Small Text", None),
        ],
    }
    for dt, fields in extra.items():
        after = LINK
        for field, label, fieldtype, options in fields:
            found = frappe.get_meta(dt).get_field(field)
            if found and (found.fieldtype != fieldtype or (found.options or None) != options):
                raise RuntimeError(f"Conflicting native field: {dt}.{field}")
            specs[dt].append({"fieldname": field, "label": label, "fieldtype": fieldtype,
                              "options": options, "insert_after": after, "no_copy": 1})
            after = field
    create_custom_fields(specs, update=True)
