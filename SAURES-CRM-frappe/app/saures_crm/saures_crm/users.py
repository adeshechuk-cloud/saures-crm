"""Administrator defaults for new SAURES CRM staff."""
import frappe

from .counterparty.install import synthetic_site


def set_invitation_role(doc, method=None):
    # CRM validates the inviter's authority after before_insert and applies
    # the complete role set when the recipient accepts the invitation.
    if not synthetic_site(frappe.local.site, frappe.conf):
        frappe.throw("Invitations require the synthetic site", frappe.PermissionError)
    if not frappe.db.exists("User", doc.email):
        doc.role = "System Manager"


def set_staff_roles(doc, method=None):
    if doc.user_type != "System User" or doc.name in ("Administrator", "Guest"):
        return
    # Public registration and guest acceptance must never grant roles directly.
    if not synthetic_site(frappe.local.site, frappe.conf) or "System Manager" not in frappe.get_roles():
        return
    doc.append_roles("System Manager", "Sales Manager", "Sales User")
    doc.flags.saures_new_staff = True


def check_staff_roles(doc, method=None):
    # Frappe rebuilds roles from profiles during validation.
    # Also cover role additions to existing accounts and outstanding invitations
    # that save a User without going through the new staff hook.
    if not synthetic_site(frappe.local.site, frappe.conf):
        if doc.name not in ("Administrator", "Guest") and any(r.role == "System Manager" for r in doc.roles):
            previous = None if doc.is_new() else doc.get_doc_before_save()
            if not previous or not any(r.role == "System Manager" for r in previous.roles):
                frappe.throw("New administrator grants require the synthetic site", frappe.PermissionError)
        return
    if doc.is_new() and doc.flags.get("saures_new_staff"):
        roles = {row.role for row in doc.roles}
        if not {"System Manager", "Sales Manager", "Sales User"} <= roles:
            frappe.throw("Профиль ролей нового сотрудника должен включать System Manager, Sales Manager и Sales User.")
