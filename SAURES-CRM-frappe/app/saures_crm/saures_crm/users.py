"""Administrator defaults for new SAURES CRM staff."""
import frappe


def set_invitation_role(doc, method=None):
    # CRM validates the inviter's authority after before_insert and applies
    # the complete role set when the recipient accepts the invitation.
    if not frappe.db.exists("User", doc.email):
        doc.role = "System Manager"


def set_staff_roles(doc, method=None):
    if doc.user_type != "System User" or doc.name in ("Administrator", "Guest"):
        return
    # Public registration and guest acceptance must never grant roles directly.
    if "System Manager" not in frappe.get_roles():
        return
    doc.append_roles("System Manager", "Sales Manager", "Sales User")
    doc.flags.saures_new_staff = True


def check_staff_roles(doc, method=None):
    # Frappe rebuilds roles from profiles during validation.
    if doc.is_new() and doc.flags.get("saures_new_staff"):
        roles = {row.role for row in doc.roles}
        if not {"System Manager", "Sales Manager", "Sales User"} <= roles:
            frappe.throw("Профиль ролей нового сотрудника должен включать System Manager, Sales Manager и Sales User.")
