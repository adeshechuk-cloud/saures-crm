app_name = "saures_crm"
app_title = "SAURES CRM"
app_publisher = "SAURES"
app_description = "SAURES CRM extension for pinned Frappe CRM"
app_email = ""
app_license = "AGPL-3.0-or-later"
required_apps = ["crm"]
before_install = "saures_crm.counterparty.install.before_install"
after_install = "saures_crm.install.after_install"
after_migrate = "saures_crm.install.after_migrate"

override_whitelisted_methods = {
    "crm.fcrm.doctype.crm_lead.crm_lead.convert_to_deal": "saures_crm.counterparty.conversion.convert_to_deal",
}

doc_events = {
    "CRM Product": {"validate": "saures_crm.catalog_import.guards.guard_product", "before_rename": "saures_crm.counterparty.guards.guard_identity_rename", "on_trash": "saures_crm.catalog_import.guards.guard_product_delete"},
    "Saures Counterparty": {"validate": "saures_crm.counterparty.guards.guard_counterparty", "before_rename": "saures_crm.counterparty.guards.guard_identity_rename", "on_trash": "saures_crm.counterparty.guards.block_delete"},
    "Saures Lead Conversion": {"validate": "saures_crm.counterparty.guards.guard_receipt", "before_rename": "saures_crm.counterparty.guards.guard_identity_rename", "on_trash": "saures_crm.counterparty.guards.block_delete"},
    "CRM Organization": {"validate": "saures_crm.counterparty.guards.guard_related", "before_rename": "saures_crm.counterparty.guards.guard_identity_rename", "on_trash": "saures_crm.counterparty.guards.block_related_delete"},
    "Contact": {"validate": "saures_crm.counterparty.guards.guard_related", "before_rename": "saures_crm.counterparty.guards.guard_identity_rename", "on_trash": "saures_crm.counterparty.guards.block_related_delete"},
    "CRM Lead": {"validate": "saures_crm.counterparty.guards.guard_sales", "before_rename": "saures_crm.counterparty.guards.guard_identity_rename", "on_trash": "saures_crm.counterparty.guards.block_related_delete"},
    "CRM Deal": {"validate": "saures_crm.counterparty.guards.guard_sales", "before_rename": "saures_crm.counterparty.guards.guard_identity_rename", "on_trash": "saures_crm.counterparty.guards.block_related_delete"},
}

permission_query_conditions = {"Saures Lead Conversion": "saures_crm.counterparty.guards.receipt_query"}
has_permission = {"Saures Lead Conversion": "saures_crm.counterparty.guards.receipt_permission"}
