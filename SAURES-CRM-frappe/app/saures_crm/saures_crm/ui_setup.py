"""One-time native CRM UI settings on the designated site.

No upstream source replacement. Existing standard Help/About items, sections,
fields and customized settings remain intact. Role permissions stay server-side.
"""

import json
from copy import deepcopy

from .counterparty.install import allowed_site

FIELD = "custom_saures_counterparty"
LOGO = "/assets/saures_crm/images/saures.svg"
MARK = "/assets/saures_crm/images/saures-mark.webp"
OLD_LOGO = "/assets/saures_crm/images/saures-square.webp"
MENU = (("/saures", "Контрагенты", "users"), ("/desk/crm-product", "Каталог товаров", "package"))
MARKER = "saures_crm_ui_v1"


def append_counterparty_section(layout, layout_type):
    """Preserve pinned layout structure; append exactly one app-owned section.

    CRM v16.10.0 stores flat sections (Side Panel) or tabs/sections (Data
    Fields), with column fields saved as names. Never rewrite a whole layout.
    """
    if not isinstance(layout, list) or not layout or not all(isinstance(item, dict) for item in layout):
        raise ValueError("Unsupported CRM Fields Layout")
    result = deepcopy(layout)
    has_tabs = any("sections" in item for item in result)
    if has_tabs and (layout_type == "Side Panel" or not all(isinstance(item.get("sections"), list) for item in result)):
        raise ValueError("Unexpected native CRM tabs layout")
    sections = [section for tab in result for section in tab["sections"]] if has_tabs else result
    if not all(isinstance(section, dict) for section in sections):
        raise ValueError("Unexpected section format")
    for section in sections:
        for column in section.get("columns") or []:
            for field in column.get("fields") or []:
                if (field.get("fieldname") or field.get("name") if isinstance(field, dict) else field) == FIELD:
                    return result, False
    if any(section.get("name") == "saures_counterparty_section" for section in sections):
        raise ValueError("Conflicting SAURES layout section")
    new_section = {"name": "saures_counterparty_section", "label": "Контрагент", "opened": True,
                   "columns": [{"name": "saures_counterparty_column", "fields": [FIELD]}]}
    target = result[0]["sections"] if has_tabs else result
    # Keep the protected contact section first on deals as native UI expects.
    index = 1 if target and target[0].get("name") == "contacts_section" else 0
    target.insert(index, new_section)
    return result, True


def configure_ui():
    """Installer hook (not whitelisted); do not change preferences on migrations."""
    import frappe

    if not allowed_site():
        raise RuntimeError("SAURES UI setup is restricted to the designated site")
    if str(frappe.db.get_default(MARKER)) == "1":
        return
    settings = frappe.get_single("FCRM Settings")
    changed = False
    if not settings.brand_name or settings.brand_name == "Frappe CRM":
        settings.brand_name = "SAURES CRM"
        changed = True
    if not settings.brand_logo:
        settings.brand_logo = LOGO
        changed = True
    for route, label, icon in MENU:
        if not any(row.route == route for row in settings.dropdown_items):
            settings.append("dropdown_items", {"type": "Route", "label": label, "route": route,
                "icon": icon, "open_in_new_window": 0, "hidden": 0, "is_standard": 0})
            changed = True
    if changed:
        settings.save()
    for doctype in ("CRM Lead", "CRM Deal"):
        if not frappe.get_meta(doctype).get_field(FIELD):
            raise RuntimeError(f"Missing canonical counterparty link: {doctype}.{FIELD}")
        for layout_type in ("Quick Entry", "Side Panel", "Data Fields"):
            name = frappe.db.exists("CRM Fields Layout", {"dt": doctype, "type": layout_type})
            if not name:
                raise RuntimeError(f"Missing native layout: {doctype}/{layout_type}")
            doc = frappe.get_doc("CRM Fields Layout", name)
            layout, layout_changed = append_counterparty_section(json.loads(doc.layout), layout_type)
            if layout_changed:
                doc.layout = json.dumps(layout, ensure_ascii=False)
                doc.save()
    # Site language, not user preference. The Russian upstream catalog is incomplete.
    system = frappe.get_single("System Settings")
    if system.language == "en" and frappe.db.exists("Language", "ru"):
        system.language = "ru"
        system.save()
    frappe.db.set_default(MARKER, "1")

SALES_FIELDS = {
    "CRM Lead": ["custom_saures_contact", "custom_saures_need", "custom_saures_estimate",
                 "custom_saures_next_step", "source", "lead_owner"],
    "CRM Deal": ["custom_saures_project", "custom_saures_description", "lead", "currency",
                 "expected_closure_date", "custom_saures_estimate", "expected_deal_value", "deal_owner", "net_total"],
}


def add_sales_fields(layout, doctype, layout_type):
    result, changed = append_counterparty_section(layout, layout_type)
    sections = result[0]["sections"] if "sections" in result[0] else result
    all_sections = [s for tab in result for s in tab["sections"]] if "sections" in result[0] else result
    existing = {
        (f.get("fieldname") or f.get("name")) if isinstance(f, dict) else f
        for section in all_sections for column in section.get("columns", [])
        for f in column.get("fields", [])
    }
    fields = list(SALES_FIELDS[doctype])
    if layout_type == "Data Fields":
        fields += ["products", "total", "net_total"]
    if layout_type == "Quick Entry":
        fields = fields[:2]
    missing = [f for f in dict.fromkeys(fields) if f not in existing]
    if missing:
        target = next((s for s in sections if s.get("name") == "saures_sales_fields"), None)
        if target:
            target["columns"][0]["fields"].extend(missing)
            return result, True
        sections.append({"name": "saures_sales_fields", "label": "Продажи", "opened": True,
                         "columns": [{"name": "saures_sales_column", "fields": missing}]})
    return result, changed or bool(missing)


def configure_sales_layouts():
    import frappe

    marker = "saures_crm_sales_v2"
    if str(frappe.db.get_default(marker)) == "1":
        return
    if not allowed_site():
        raise RuntimeError("SAURES UI setup is restricted to the designated site")
    for dt in SALES_FIELDS:
        for kind in ("Side Panel", "Quick Entry", "Data Fields"):
            doc = frappe.get_doc("CRM Fields Layout", {"dt": dt, "type": kind})
            layout, changed = add_sales_fields(json.loads(doc.layout), dt, kind)
            if changed:
                doc.layout = json.dumps(layout, ensure_ascii=False)
                doc.save()
    frappe.db.set_default(marker, "1")


def configure_stage2():
    """Apply Russian defaults once on the designated site, including restored sites."""
    import frappe

    if not allowed_site():
        raise RuntimeError("SAURES UI setup requires the designated site")
    marker = "saures_crm_ui_v2"
    if str(frappe.db.get_default(marker)) == "1":
        return
    if not frappe.db.exists("Language", "ru"):
        raise RuntimeError("Russian language pack is missing")

    system = frappe.get_single("System Settings")
    if not system.time_zone:
        system.time_zone = "Europe/Moscow"
    system.update(dict(language="ru", date_format="dd.mm.yyyy", time_format="HH:mm",
                       number_format="# ###,##", app_name="SAURES CRM"))
    system.save()
    website = frappe.get_single("Website Settings")
    website.update(dict(app_name="SAURES CRM", app_logo=LOGO, favicon=MARK))
    website.save()
    crm = frappe.get_single("FCRM Settings")
    crm.update(dict(brand_name="SAURES CRM", brand_logo=LOGO, favicon=MARK))
    crm.save()
    for user in frappe.get_all("User", filters={"language": "en"}, pluck="name"):
        if user.startswith("qa-") and user.endswith("@example.org"):
            frappe.db.set_value("User", user, "language", "ru")
            frappe.clear_document_cache("User", user)
    frappe.db.set_default(marker, "1")
    frappe.clear_cache()


def configure_brand():
    """Upgrade SAURES defaults once, preserving site-specific artwork."""
    import frappe

    if not allowed_site():
        raise RuntimeError("SAURES branding requires the designated site")
    marker = "saures_crm_brand_v1"
    if str(frappe.db.get_default(marker)) == "1":
        return
    for doctype, field in (("Website Settings", "app_logo"), ("FCRM Settings", "brand_logo")):
        settings = frappe.get_single(doctype)
        changes = {}
        if settings.get(field) == OLD_LOGO:
            changes[field] = LOGO
        if settings.favicon == OLD_LOGO:
            changes["favicon"] = MARK
        if changes:
            settings.update(changes)
            settings.save()
    frappe.db.set_default(marker, "1")
