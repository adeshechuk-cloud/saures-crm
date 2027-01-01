"""Least-privilege defaults for new SAURES CRM staff."""
import frappe

from .counterparty.install import synthetic_site


def set_invitation_role(doc, method=None):
    # CRM validates the inviter's authority after before_insert and applies
    # the complete role set when the recipient accepts the invitation.
    if not synthetic_site(frappe.local.site, frappe.conf):
        frappe.throw("Invitations require the synthetic site", frappe.PermissionError)
    doc.role = "Sales User"


def check_invitation_role(doc, method=None):
    # Old pending invitations may still carry the previous administrator default.
    if doc.status == "Accepted" and doc.role != "Sales User" and doc.has_value_changed("status"):
        frappe.throw("Отзовите старое приглашение и пригласите сотрудника заново.", frappe.PermissionError)


def set_staff_roles(doc, method=None):
    if doc.user_type != "System User" or doc.name in ("Administrator", "Guest"):
        return
    # Public registration and guest acceptance must never grant roles directly.
    if not synthetic_site(frappe.local.site, frappe.conf) or "System Manager" not in frappe.get_roles():
        return
    doc.append_roles("Sales User")
    doc.flags.saures_new_staff = True


def check_staff_roles(doc, method=None):
    # Frappe rebuilds roles from profiles during validation.
    # Also cover role additions to existing accounts and outstanding invitations
    # that save a User without going through the new staff hook.
    if not synthetic_site(frappe.local.site, frappe.conf):
        if doc.name != "Administrator" and any(r.role == "System Manager" for r in doc.roles):
            previous = None if doc.is_new() else doc.get_doc_before_save()
            if not previous or not any(r.role == "System Manager" for r in previous.roles):
                frappe.throw("New administrator grants require the synthetic site", frappe.PermissionError)
        return
    if doc.is_new() and doc.flags.get("saures_new_staff"):
        roles = {row.role for row in doc.roles}
        if "Sales User" not in roles or roles & {"System Manager", "Sales Manager"}:
            frappe.throw("Новому сотруднику нужна роль Sales User. Повышенные права назначаются отдельно.")
