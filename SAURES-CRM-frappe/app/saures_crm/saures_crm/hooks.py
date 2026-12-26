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

extend_doctype_class = {
    "CRM Lead": ["saures_crm.sales_views.LeadViews"],
    "CRM Deal": ["saures_crm.sales_views.DealViews"],
}

override_whitelisted_methods = {
    "crm.fcrm.doctype.crm_deal.crm_deal.create_deal": "saures_crm.counterparty.api.create_native_deal",
    "crm.fcrm.doctype.crm_lead.crm_lead.convert_to_deal": "saures_crm.counterparty.conversion.convert_to_deal",
}

doc_events = {
    "CRM Task": {"before_validate": "saures_crm.counterparty.guards.guard_task"},
    "Comment": {"validate": "saures_crm.counterparty.guards.guard_comment"},
    "ToDo": {"validate": "saures_crm.counterparty.guards.guard_assignment"},
    "CRM Product": {"validate": "saures_crm.catalog_import.guards.guard_product", "before_rename": "saures_crm.counterparty.guards.guard_identity_rename", "on_trash": "saures_crm.catalog_import.guards.guard_product_delete"},
    "Saures Counterparty": {"validate": "saures_crm.counterparty.guards.guard_counterparty", "before_rename": "saures_crm.counterparty.guards.guard_identity_rename", "on_trash": "saures_crm.counterparty.guards.block_delete"},
    "Saures Creation Receipt": {"validate": "saures_crm.counterparty.guards.guard_creation_receipt", "on_trash": "saures_crm.counterparty.guards.block_delete"},
    "Saures Lead Conversion": {"validate": "saures_crm.counterparty.guards.guard_receipt", "before_rename": "saures_crm.counterparty.guards.guard_identity_rename", "on_trash": "saures_crm.counterparty.guards.block_delete"},
    "CRM Organization": {"validate": "saures_crm.counterparty.guards.guard_related", "before_rename": "saures_crm.counterparty.guards.guard_identity_rename", "on_trash": "saures_crm.counterparty.guards.block_related_delete"},
    "Contact": {"validate": "saures_crm.counterparty.guards.guard_related", "before_rename": "saures_crm.counterparty.guards.guard_identity_rename", "on_trash": "saures_crm.counterparty.guards.block_related_delete"},
    "CRM Lead": {"validate": "saures_crm.counterparty.guards.guard_sales", "before_validate": "saures_crm.counterparty.guards.guard_sales_identity", "before_rename": "saures_crm.counterparty.guards.guard_identity_rename", "on_trash": "saures_crm.counterparty.guards.block_related_delete"},
    "CRM Deal": {"validate": "saures_crm.counterparty.guards.guard_sales", "before_validate": "saures_crm.counterparty.guards.guard_sales_identity", "before_rename": "saures_crm.counterparty.guards.guard_identity_rename", "on_trash": "saures_crm.counterparty.guards.block_related_delete"},
}

permission_query_conditions = {"Saures Lead Conversion": "saures_crm.counterparty.guards.receipt_query"}
has_permission = {"Saures Lead Conversion": "saures_crm.counterparty.guards.receipt_permission"}
