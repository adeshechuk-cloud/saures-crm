"""Run with the pinned CRM environment and the SAURES app on PYTHONPATH."""

from datetime import date, datetime
from importlib.util import find_spec
from unittest import SkipTest, TestCase, main
from unittest.mock import patch

if not find_spec("frappe"):
    raise SkipTest("Run Dashboard tests in the Frappe CRM image")

import frappe
from saures_crm import dashboard


def deal(name, status, **fields):
    values = dict(name=name, status=status, currency="RUB", net_total=125, closed_date=None,
                  products=[frappe._dict(product_code="A", qty=1, rate=100),
                            frappe._dict(product_code="B", qty=1, rate=50)])
    return frappe._dict({**values, **fields})


class DashboardTests(TestCase):
    def setUp(self):
        self.today = date(2026, 12, 26)
        self.start = date(2026, 12, 1)
        self.end = self.today
        self.states = {"New": "Open", "Paused": "On Hold", "Sold": "Won", "Rejected": "Lost"}
        self.products = {key: frappe._dict({dashboard.SOURCE_ID: None}) for key in ("A", "B")}

    def metrics(self, leads=(), deals=(), tasks=()):
        return dashboard._metrics(leads, deals, tasks, self.states, self.states,
                                  self.products, self.start, self.end, self.today)[0]

    def test_cohorts(self):
        leads = [frappe._dict(status=status, creation=datetime(2026, month, day), converted=converted)
                 for status, month, day, converted in [
                     ("New", 12, 1, 0), ("Sold", 12, 26, 1), ("New", 12, 27, 0),
                     ("New", 11, 30, 0), ("Rejected", 12, 10, 0), ("Paused", 12, 10, 0)]]
        deals = [
            deal("A", "New"), deal("B", "Paused", currency="USD"),
            deal("C", "Sold", closed_date=self.start),
            deal("D", "Sold", closed_date=date(2026, 11, 30)),
            deal("E", "Rejected", status_change_log=[
                {"from": "New", "from_date": datetime(2026, 10, 20)},
                {"from": "Rejected", "from_date": datetime(2026, 12, 26, 23, 59)}]),
        ]
        tasks = [frappe._dict(due_date=due) for due in (
            datetime(2026, 12, 26), datetime(2026, 12, 26, 23, 59),
            datetime(2026, 12, 25, 23, 59), datetime(2026, 12, 27), None)]
        result = self.metrics(leads, deals, tasks)
        expected = {
            "new_leads": 4, "active_leads": 4, "active_deals": 2,
            "active_amount": "125,00 ₽", "won_deals": 1, "won_amount": "125,00 ₽",
            "lost_deals": 1, "conversion": "25,0%", "today_tasks": 2, "overdue_tasks": 1,
        }
        self.assertEqual({key: result[key]["value"] for key in expected}, expected)
        self.assertEqual(result["sales_trend"]["data"], [{"label": "2026-12-01", "Количество": 1}])
        self.assertEqual(result["lead_trend"]["data"][1]["Количество"], 2)
        self.assertEqual(len(dashboard._layout(result)), 14)

    def test_empty_and_unconfirmed(self):
        result = self.metrics()
        self.assertEqual(result["conversion"]["value"], "—")
        self.assertEqual(result["active_amount"]["value"], "—")
        self.assertEqual(len(dashboard._layout(result)), 10)
        self.products["B"][dashboard.SOURCE_ID] = "unconfirmed"
        result = self.metrics(deals=[deal("X", "New"), deal("Y", "New", products=[])])
        self.assertEqual(result["active_amount"]["value"], "—")
        self.assertEqual(result["active_deals"]["value"], 2)
        self.products["B"].update({dashboard.PRICE_HASH: "approved", dashboard.PRICE_CURRENCY: "RUB"})
        result = self.metrics(deals=[deal("Z", "New", net_total=0)])
        self.assertEqual(result["active_amount"]["value"], "0,00 ₽")

    def test_scope(self):
        pipes = [
            frappe._dict(name="lead", title="Лиды", kind="CRM Lead", is_default=1, stages=[]),
            frappe._dict(name="main", title="Основная", kind="CRM Deal", is_default=1,
                         stages=[frappe._dict(name="Draft", type="Open")]),
            frappe._dict(name="custom", title="Продажи", kind="CRM Deal", is_default=0,
                         stages=[frappe._dict(name="Next", type="Ongoing")]),
        ]
        with patch.object(dashboard, "_dashboard_scope", return_value=("rep", ["rep"])), \
                patch.object(dashboard, "catalog", return_value={"pipelines": pipes}), \
                patch.object(dashboard, "now_datetime", return_value=datetime(2026, 12, 26)), \
                patch.object(frappe, "has_permission", return_value=True), \
                patch.object(frappe, "get_list", return_value=[]) as query:
            result = dashboard._snapshot("2026-12-01", "2026-12-26", "other", True)
            self.assertEqual(result["selected_user"], "rep")
            for call, field in zip(query.call_args_list, ("lead_owner", "deal_owner", "assigned_to")):
                self.assertEqual(call.kwargs["filters"][field], "rep")
                self.assertNotIn("ignore_permissions", call.kwargs)
            self.assertEqual(query.call_args_list[2].kwargs["filters"]["status"], ["in", dashboard.TASK_STATES])
            self.assertEqual(result["active_names"], [])
            self.assertEqual(result["overdue_names"], [])
            self.assertEqual(result["active_statuses"], ["Draft"])
            self.assertEqual(result["active_filters"][dashboard.KEY], "main")
            self.assertEqual(result["pipelines"][2], {"name": "custom", "title": "Продажи", "kind": "CRM Deal"})
            query.reset_mock()
            result = dashboard._snapshot(None, None, "rep", True, "custom")
            self.assertEqual(result["active_statuses"], ["Next"])
            self.assertEqual(result["selected_pipeline"], "custom")
            self.assertNotIn(dashboard.KEY, query.call_args_list[0].kwargs["filters"])
            self.assertEqual(query.call_args_list[1].kwargs["filters"][dashboard.KEY], "custom")
            query.reset_mock()
            dashboard._snapshot(None, None, "rep", True, "lead")
            self.assertEqual(query.call_args_list[0].kwargs["filters"][dashboard.KEY], "lead")
            self.assertNotIn(dashboard.KEY, query.call_args_list[1].kwargs["filters"])
            with patch.object(frappe, "throw", side_effect=frappe.ValidationError):
                with self.assertRaises(frappe.ValidationError):
                    dashboard._snapshot(None, None, "rep", True, "invalid")


if __name__ == "__main__":
    main()
