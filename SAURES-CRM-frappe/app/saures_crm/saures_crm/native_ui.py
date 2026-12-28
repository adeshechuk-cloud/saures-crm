"""SAURES controls for the standalone CRM shell and its native field layouts."""
import frappe

from .counterparty.api import CP, SauresConflict, get_cp, internal_write, site_gate
from .fields import FIELD_NAME, accepted_values, list_fields


def crm_assets(request, response):
    # CRM serves its own HTML shell, without the Desk asset hooks.
    if (request.method != "GET" or not (request.path == "/crm" or request.path.startswith("/crm/"))
            or response.status_code != 200 or response.mimetype != "text/html"
            or response.is_streamed or frappe.session.user == "Guest"):
        return
    body = response.get_data()
    if b'<div id="app"' not in body or b"</body>" not in body:
        return
    assets = (b'<link rel="stylesheet" href="/assets/saures_crm/css/native.css">'
              b'<link rel="stylesheet" href="/assets/saures_crm/css/timeline.css">'
              b'<script data-loaded="true" src="/assets/saures_crm/js/messengers.js"></script><script src="/assets/saures_crm/js/timeline.js"></script>'
              b'<script defer src="/assets/saures_crm/js/pipelines.js"></script>'
              b'<script defer src="/assets/saures_crm/js/native.js"></script>')
    response.set_data(body.replace(b"</body>", assets + b"</body>", 1))
    response.headers.pop("ETag", None)


def mark_choices(doctype, sections):
    # The two CRM layout components forward placeholder to their native textarea.
    # Keep the field's type, stored data, options and original layout intact.
    for section in sections:
        for column in section.get("columns", []):
            for field in column.get("fields", []):
                if (isinstance(field, dict) and FIELD_NAME.fullmatch(field.get("fieldname", ""))
                        and field.get("fieldtype") == "Small Text" and field.get("options")
                        and not field.get("hidden")):
                    field["placeholder"] = f"saures-choice:{doctype}:{field['fieldname']}"


@frappe.whitelist()
def get_fields_layout(doctype: str, type: str, parent_doctype: str | None = None):
    from crm.fcrm.doctype.crm_fields_layout.crm_fields_layout import get_fields_layout as native

    tabs = native(doctype, type, parent_doctype)
    for tab in tabs:
        mark_choices(doctype, tab.get("sections", []))
    return tabs


@frappe.whitelist()
def get_sidepanel_sections(doctype: str):
    from crm.fcrm.doctype.crm_fields_layout.crm_fields_layout import get_sidepanel_sections as native

    sections = native(doctype)
    mark_choices(doctype, sections)
    return sections


@frappe.whitelist(methods=["POST"])
def save_counterparty_choice(name: str, modified: str, fieldname: str, values: list | str):
    # Desk cannot save a canonical counterparty through the generic document API.
    site_gate(True)
    doc = get_cp(name, write=True, lock=True)
    if str(doc.modified) != modified:
        frappe.throw("Карточка изменилась. Обновите её перед сохранением.", SauresConflict)
    if not any(spec["fieldname"] == fieldname and spec["fieldtype"] == "MultiSelect"
               and spec["state"] == "active" for spec in list_fields(CP)):
        frappe.throw("Недоступное поле", frappe.PermissionError)
    with internal_write("saures_cp_write"):
        doc.update(accepted_values(CP, {fieldname: values}))
        doc.save()
    return {"modified": str(doc.modified)}
