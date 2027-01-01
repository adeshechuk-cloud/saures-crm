app_name = "saures_crm"
app_title = "SAURES CRM"
app_publisher = "SAURES"
app_description = "SAURES CRM extension for pinned Frappe CRM"
app_email = ""
app_license = "AGPL-3.0-or-later"
required_apps = ["crm"]
before_request = ["saures_crm.gateway.guard"]
auth_hooks = ["saures_crm.counterparty.api.guard_qualification_request"]
after_request = ["saures_crm.native_ui.crm_assets"]
app_include_js = ["/assets/saures_crm/js/native.js"]
app_include_css = ["/assets/saures_crm/css/native.css", "/assets/saures_crm/css/brand.css"]
web_include_css = ["/assets/saures_crm/css/brand.css"]
web_include_js = ["/assets/saures_crm/js/login.js"]
before_install = "saures_crm.counterparty.install.before_install"
after_install = "saures_crm.install.after_install"
before_migrate = "saures_crm.gateway.protect_migration"
after_migrate = "saures_crm.install.after_migrate"

extend_doctype_class = {
    "CRM Call Log": ["saures_crm.telephony.CallViews"],
    "CRM Lead": ["saures_crm.sales_views.LeadViews"],
    "CRM Deal": ["saures_crm.sales_views.DealViews"],
    "CRM Task": ["saures_crm.sales_views.TaskViews"],
    "Email Account": ["saures_crm.mail.AccountGuard"],
    "Communication": ["saures_crm.mail.CommunicationGuard"],
    "Email Queue": ["saures_crm.mail.QueueGuard"],
    "File": ["saures_crm.mail.FileGuard"],
}

override_whitelisted_methods = {
    "crm.api.connector.return_to_connector": "saures_crm.gateway.deny",
    "crm.api.connector.continue_to_connector": "saures_crm.gateway.deny",
    "frappe.integrations.oauth2.authorize": "saures_crm.gateway.deny",
    "frappe.integrations.oauth2.approve": "saures_crm.gateway.deny",
    "frappe.integrations.oauth2.get_token": "saures_crm.gateway.deny",
    "frappe.integrations.oauth2.register_client": "saures_crm.gateway.deny",
    "frappe.integrations.oauth2.openid_profile": "saures_crm.gateway.deny",
    "frappe.integrations.oauth2.introspect_token": "saures_crm.gateway.deny",
    "crm.api.activities.get_activities": "saures_crm.telephony.activities",
    "crm.fcrm.doctype.crm_call_log.crm_call_log.get_call_log": "saures_crm.telephony.get_call_log",
    "frappe.client.insert": "saures_crm.tasks.insert",
    "frappe.client.get_password": "saures_crm.mail.block_native",
    "crm.api.settings.create_email_account": "saures_crm.mail.block_native",
    "frappe.email.doctype.email_queue.email_queue.retry_sending": "saures_crm.mail.block_native",
    "frappe.email.doctype.email_queue.email_queue.send_now": "saures_crm.mail.block_native",
    "frappe.email.doctype.email_account.email_account.pull_emails": "saures_crm.mail.block_native",
    "frappe.email.doctype.email_account.email_account.set_email_password": "saures_crm.mail.block_native",
    "frappe.core.doctype.communication.email.mark_email_as_seen": "saures_crm.mail.block_native",
    "frappe.core.doctype.communication.email.undo_email_send": "saures_crm.mail.block_native",
    "frappe.core.doctype.communication.email.make": "saures_crm.mail.block_native",
    "frappe.core.doctype.communication.scheduled_email.cancel_scheduled_email": "saures_crm.mail.block_native",
    "frappe.core.doctype.communication.scheduled_email.send_scheduled_email_now": "saures_crm.mail.block_native",
    "crm.api.email.cancel_scheduled_email": "saures_crm.mail.block_native",
    "crm.api.email.send_scheduled_email_now": "saures_crm.mail.block_native",
    "crm.api.dashboard.get_dashboard": "saures_crm.dashboard.get_dashboard",
    "crm.api.dashboard.get_chart": "saures_crm.dashboard.get_chart",
    "crm.fcrm.doctype.crm_fields_layout.crm_fields_layout.get_fields_layout": "saures_crm.native_ui.get_fields_layout",
    "crm.fcrm.doctype.crm_fields_layout.crm_fields_layout.get_sidepanel_sections": "saures_crm.native_ui.get_sidepanel_sections",
    "crm.api.doc.get_data": "saures_crm.pipelines.native_view",
    "crm.fcrm.doctype.crm_deal.crm_deal.create_deal": "saures_crm.counterparty.api.create_native_deal",
    "crm.fcrm.doctype.crm_lead.crm_lead.convert_to_deal": "saures_crm.counterparty.conversion.convert_to_deal",
}

doc_events = {
    "OAuth Client": {"validate": "saures_crm.gateway.reject_gateway_client"},
    "Version": {"before_insert": "saures_crm.integration_log.redact_version"},
    "CRM Invitation": {
        "before_insert": "saures_crm.users.set_invitation_role",
        "validate": "saures_crm.users.check_invitation_role",
    },
    "User": {
        "before_insert": "saures_crm.users.set_staff_roles",
        "validate": "saures_crm.users.check_staff_roles",
        "on_update": "saures_crm.personal_telegram.revoke_on_access_loss",
    },
    "CRM Task": {"before_validate": "saures_crm.counterparty.guards.guard_task",
                 "on_trash": "saures_crm.tasks.protect_request"},
    "Comment": {"validate": "saures_crm.counterparty.guards.guard_comment",
                "on_trash": "saures_crm.counterparty.guards.guard_comment"},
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

for dt in ("CRM Lead", "CRM Deal"):
    doc_events[dt]["before_validate"] = [
        doc_events[dt]["before_validate"], "saures_crm.pipelines.check_stage"
    ]
    doc_events[dt]["validate"] = [
        doc_events[dt]["validate"], "saures_crm.pipelines.check_stage"
    ]
    doc_events[dt]["on_update"] = "saures_crm.pipelines.log_move"

for dt in ("Saures Pipeline", "CRM Lead Status", "CRM Deal Status"):
    doc_events[dt] = {
        event: "saures_crm.pipelines.protect"
        for event in ("validate", "on_trash", "before_rename")
    }

for dt in ("Saures Counterparty Category", "CRM Lead Source", "CRM Lost Reason"):
    doc_events[dt] = {
        event: "saures_crm.pipelines.protect_dictionary"
        for event in ("validate", "on_trash", "before_rename")
    }

for dt in ("CRM Lead", "CRM Deal", "Saures Counterparty", "Contact"):
    handlers = doc_events[dt]["validate"]
    if isinstance(handlers, str):
        handlers = [handlers]
    doc_events[dt]["validate"] = [*handlers, "saures_crm.fields.validate"]

doc_events["Custom Field"] = {
    event: "saures_crm.fields.protect" for event in ("validate", "on_trash", "before_rename")
}
doc_events["CRM Fields Layout"] = {
    event: "saures_crm.fields.protect_layout" for event in ("validate", "on_trash", "before_rename")
}


scheduler_events = {"cron": {"*/5 * * * *": ["saures_crm.tasks.send_reminders",
                                            "saures_crm.mail.background_tick"]}}

doctype_js = {
    "CRM Product": "public/js/product.js",
    "CRM Lead": "public/js/product_lines.js",
    "CRM Deal": "public/js/product_lines.js",
    "CRM Task": "public/js/task.js",
}
doctype_list_js = {"CRM Product": "public/js/product_list.js"}

# Compensation preserves native records and original history. Keep the CRM's
# own permission hooks and add a condition for ordinary operational lists.
for dt in ("Saures Counterparty", "CRM Deal", "CRM Task", "Contact", "CRM Organization", "ToDo"):
    permission_query_conditions[dt] = "saures_crm.counterparty.archive.active_query"

for dt in ("Saures Counterparty", "CRM Deal", "CRM Task", "Contact", "CRM Organization",
           "ToDo", "Comment", "DocShare", "File", "Communication", "FCRM Note", "CRM Call Log", "CRM Notification", "Address"):
    events = doc_events.setdefault(dt, {})
    previous = events.get("before_validate", [])
    if isinstance(previous, str):
        previous = [previous]
    events["before_validate"] = ["saures_crm.counterparty.archive.protect", *previous]

for dt in ("Email Account", "Email Domain", "Communication", "Email Queue", "File"):
    events = doc_events.setdefault(dt, {})
    handler = ("saures_crm.mail_accounts.guard" if dt in ("Email Account", "Email Domain")
               else "saures_crm.mail.protect")
    for event in ("before_insert", "before_validate", "on_trash", "before_rename"):
        previous = events.get(event, [])
        events[event] = [handler, *previous]
    has_permission[dt] = "saures_crm.mail.native_permission"
    permission_query_conditions[dt] = "saures_crm.mail.native_query"

doc_events["DocShare"]["before_validate"].append("saures_crm.mail.protect_share")
doc_events["DocShare"]["before_validate"].append("saures_crm.telephony.guard")

for dt, module in (("CRM Call Log", "telephony"), ("Saures Telephony Settings", "telephony"),
                   ("Saures Speech Operation", "speech")):
    events = doc_events.setdefault(dt, {})
    for event in ("before_insert", "before_validate", "on_trash", "before_rename"):
        events.setdefault(event, []).append(f"saures_crm.{module}.guard")
    has_permission[dt] = f"saures_crm.{module}.permission"
    permission_query_conditions[dt] = f"saures_crm.{module}.query"

scheduler_events["cron"]["*/5 * * * *"].extend([
    "saures_crm.telephony.tick", "saures_crm.speech.tick", "saures_crm.messenger.tick"
])

doc_events["DocShare"]["before_validate"].append("saures_crm.messenger.guard")
for dt in ("Saures Messenger Account", "Saures Messenger Dialog", "Saures Messenger Message"):
    doc_events[dt] = {event: "saures_crm.messenger.guard" for event in
                      ("before_insert", "before_validate", "on_trash", "before_rename")}
    has_permission[dt] = "saures_crm.messenger.deny"
    permission_query_conditions[dt] = "saures_crm.messenger.hidden"

qualification_request = "Saures Qualification Request"
doc_events[qualification_request] = {
    event: "saures_crm.qualification_journal.guard"
    for event in ("before_insert", "before_validate", "on_trash", "before_rename", "before_change", "on_change")
}
doc_events["DocShare"]["before_validate"].append("saures_crm.qualification_journal.guard")
has_permission[qualification_request] = "saures_crm.messenger.deny"
permission_query_conditions[qualification_request] = "saures_crm.messenger.hidden"
