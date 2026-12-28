"""Extend only the default CRM views. Saved user views take precedence."""
import json

from .counterparty.install import LINK


class TaskViews:
    @classmethod
    def default_list_data(cls):
        data = super().default_list_data()
        widths = {"status": "10rem", "modified": "14rem"}
        for column in data["columns"]:
            if column["key"] in widths:
                column["width"] = widths[column["key"]]
        return data


class SalesViews:
    def validate_lost_reason(self):
        import frappe
        previous = frappe.flags.get("saures_sales_validation")
        frappe.flags.saures_sales_validation = self.doctype
        try:
            return super().validate_lost_reason()
        finally:
            frappe.flags.saures_sales_validation = previous

    @classmethod
    def default_list_data(cls):
        data = super().default_list_data()
        fields = [
            {"label": "Контрагент", "type": "Link", "key": LINK,
             "options": "Saures Counterparty", "width": "12rem"},
            {"label": "Ответственный", "type": "Link", "key": cls.owner_field,
             "options": "User", "width": "12rem"},
        ]
        data["columns"][1:1] = fields
        data["rows"].append(LINK)
        return data

    @classmethod
    def default_kanban_settings(cls):
        data = super().default_kanban_settings()
        fields = json.loads(data["kanban_fields"])
        data["kanban_fields"] = json.dumps([LINK, cls.owner_field, *fields])
        return data


class LeadViews(SalesViews):
    owner_field = "lead_owner"

    @classmethod
    def default_list_data(cls):
        data = super().default_list_data()
        data["columns"].insert(3, {"label": "Предполагаемая сумма", "type": "Currency",
                                   "key": "custom_saures_estimate", "align": "right", "width": "10rem"})
        data["rows"].append("custom_saures_estimate")
        return data


class DealViews(SalesViews):
    owner_field = "deal_owner"

    @classmethod
    def default_list_data(cls):
        data = super().default_list_data()
        data["columns"] = [c for c in data["columns"] if c["key"] != "annual_revenue"]
        data["columns"].insert(0, {"label": "Название сделки", "type": "Data",
                                   "key": "custom_saures_project", "width": "13rem"})
        data["columns"].insert(3, {"label": "Сумма", "type": "Currency", "key": "net_total",
                                   "align": "right", "width": "10rem"})
        data["rows"].extend(["custom_saures_project", "net_total"])
        return data

    @classmethod
    def default_kanban_settings(cls):
        data = super().default_kanban_settings()
        fields = json.loads(data["kanban_fields"])
        data["title_field"] = "custom_saures_project"
        data["kanban_fields"] = json.dumps(["net_total", "currency",
                                            *[f for f in fields if f != "annual_revenue"]])
        return data
