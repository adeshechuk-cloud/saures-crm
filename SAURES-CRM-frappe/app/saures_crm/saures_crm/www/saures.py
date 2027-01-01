"""Authenticated counterparties bridge; the CRM itself stays at /crm."""

import frappe
from frappe.sessions import get_csrf_token
from crm.api import check_app_permission

no_cache = 1


def get_context(context):
    if frappe.session.user == "Guest":
        frappe.local.flags.redirect_location = "/login?redirect-to=%2Fsaures"
        redirect = frappe.Redirect()
        redirect.http_status_code = 302
        raise redirect
    if not frappe.has_permission("Saures Counterparty", "read"):
        frappe.throw("Нет доступа к реестру контрагентов.", frappe.PermissionError)
    context.no_cache = 1
    context.title = "Контрагенты — SAURES CRM"
    context.viewer_name = frappe.get_cached_value("User", frappe.session.user, "full_name") or frappe.session.user
    context.csrf = get_csrf_token()
    context.can_manage = "System Manager" in frappe.get_roles()
    context.can_crm = bool(check_app_permission())
    context.can_create = frappe.has_permission("Saures Counterparty", "create")
    context.can_catalog = frappe.has_permission("CRM Product", "read")
    context.can_transfer = False
    if context.can_manage:
        from saures_crm.task_transfer import transfer_enabled

        context.can_transfer = (
            transfer_enabled() and frappe.has_permission("User", "read")
            and frappe.has_permission("CRM Task", "read")
            and frappe.has_permission("CRM Task", "write")
        )
    return context
