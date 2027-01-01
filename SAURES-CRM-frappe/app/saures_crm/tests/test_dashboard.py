"""Run with the pinned CRM environment and the SAURES app on PYTHONPATH."""

from datetime import date, datetime
from importlib.util import find_spec
from unittest import SkipTest, TestCase, main
from unittest.mock import patch

if not find_spec("frappe"):
    raise SkipTest("Run Dashboard tests in the Frappe CRM image")

import frappe
from saures_crm import dashboard, pipelines


def deal(name, status, **fields):
    values = dict(name=name, status=status, currency="RUB", net_total=125, closed_date=None,
                  products=[frappe._dict(product_code="A", qty=1, rate=100),
                            frappe._dict(product_code="B", qty=1, rate=50)])
    return frappe._dict({**values, **fields})


class DashboardTests(TestCase):
    def test_chart_follows_stage_order_without_losing_unknown_or_duplicate_labels(self):
        chart = dashboard._chart("deal_stages", {"Договор": 3, "Предложение": 1, "Архив": 2},
                                 order=["Предложение", "Оплата", "Договор", "Договор"])
        self.assertEqual([row["label"] for row in chart["data"]], ["Предложение", "Договор", "Архив"])
        self.assertEqual([row["Количество"] for row in chart["data"]], [1, 3, 2])

    def test_daily_chart_keeps_iso_dates_and_chronological_order(self):
        chart = dashboard._chart("lead_trend", {"2027-01-01": 1, "2026-12-31": 3}, trend=True)
        self.assertEqual([row["label"] for row in chart["data"]], ["2026-12-31", "2027-01-01"])
        self.assertEqual(chart["series"][0]["type"], "line")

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

    def test_terminal_dates_precede_stage_history(self):
        for status, card in (("Sold", "won_deals"), ("Rejected", "lost_deals")):
            with self.subTest(status=status):
                history = [{"from": status, "from_date": datetime(2026, 12, 26, 23, 59)}]
                row = deal("X", status, closed_date=date(2026, 11, 30), status_change_log=history)
                self.assertEqual(self.metrics(deals=[row])[card]["value"], 0)
                row.closed_date = self.start
                row.status_change_log = []
                self.assertEqual(self.metrics(deals=[row])[card]["value"], 1)
                row.closed_date = None
                row.status_change_log = history
                self.assertEqual(self.metrics(deals=[row])[card]["value"], 1)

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

    def test_stage_labels_distinguish_pipelines(self):
        pipes = [
            frappe._dict(name="main", title="Основная", kind="CRM Deal",
                         stages=[frappe._dict(name="Won", type="Won")]),
            frappe._dict(name="other", title="Проекты", kind="CRM Deal",
                         stages=[frappe._dict(name="custom", type="Won", custom_saures_label="Успешная сделка")]),
        ]
        with patch.object(dashboard, "catalog", return_value={"pipelines": pipes}), \
                patch.object(frappe, "_", side_effect=lambda text: "Успешная сделка" if text == "Won" else text):
            _, _, _, labels = dashboard._pipeline_scope(None)
        self.assertEqual(labels["CRM Deal", "Won"], "Основная · Успешная сделка")
        self.assertEqual(labels["CRM Deal", "custom"], "Проекты · Успешная сделка")

    def test_scope(self):
        pipes = [
            frappe._dict(name="lead", title="Лиды", kind="CRM Lead", is_default=1, stages=[]),
            frappe._dict(name="main", title="Основная", kind="CRM Deal", is_default=1,
                         stages=[frappe._dict(name="Draft", type="Open")]),
            frappe._dict(name="custom", title="Продажи", kind="CRM Deal", is_default=0,
                         stages=[frappe._dict(name="Next", type="Ongoing")]),
        ]
        with patch.object(dashboard, "_dashboard_scope", return_value=("rep", ["rep"])), \
                patch.object(frappe, "_", side_effect=lambda text: text), \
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
            self.assertEqual(result["overdue_filters"]["due_date"], ["between", ["1000-01-01", "2026-12-25"]])
            self.assertEqual(result["active_statuses"], ["Draft", "Next"])
            self.assertNotIn(dashboard.KEY, result["active_filters"])
            self.assertEqual(result["pipelines"][2], {"name": "custom", "title": "Продажи", "kind": "CRM Deal"})
            query.reset_mock()
            result = dashboard._snapshot(None, None, "rep", True, "custom")
            self.assertEqual(result["active_statuses"], ["Next"])
            self.assertEqual(result["active_filters"][dashboard.KEY], "custom")
            self.assertEqual(result["selected_pipeline"], "custom")
            self.assertNotIn(dashboard.KEY, query.call_args_list[0].kwargs["filters"])
            self.assertEqual(query.call_args_list[1].kwargs["filters"][dashboard.KEY], "custom")
            query.reset_mock()
            result = dashboard._snapshot(None, None, "rep", True, "lead")
            self.assertEqual(result["active_statuses"], ["Draft", "Next"])
            self.assertNotIn(dashboard.KEY, result["active_filters"])
            self.assertEqual(query.call_args_list[0].kwargs["filters"][dashboard.KEY], "lead")
            self.assertNotIn(dashboard.KEY, query.call_args_list[1].kwargs["filters"])
            with patch.object(frappe, "throw", side_effect=frappe.ValidationError):
                with self.assertRaises(frappe.ValidationError):
                    dashboard._snapshot(None, None, "rep", True, "invalid")

    def test_native_list_only_all_active_deals(self):
        active = {"status": ["in", ["Next", "Draft"]]}
        with patch.object(pipelines, "site_gate"), patch.object(pipelines, "require_permission"), \
                patch.object(pipelines, "default_pipeline", return_value="main"), \
                patch.object(pipelines, "stages", return_value=[]), \
                patch.object(frappe, "get_list", return_value=["Draft", "Next"]), \
                patch.object(frappe.local, "db", create=True) as db, patch("crm.api.doc.get_data") as get_data:
            db.exists.return_value = True

            def request(defaults, doctype="CRM Deal", view_type="list", filters=None, view_name=""):
                pipelines.native_view(doctype, filters or {}, "creation desc", default_filters=defaults,
                                      view={"view_type": view_type, "custom_view_name": view_name},
                                      column_field="status")
                return get_data.call_args.args[-1]

            self.assertEqual(request(active.copy()), active)
            for options in ({"doctype": "CRM Lead"}, {"view_type": "kanban"},
                            {"view_type": "group_by"}, {"view_name": "saved"}):
                self.assertEqual(request(active.copy(), **options)[dashboard.KEY], "main")
            for names in ([], ["Draft"], ["Next", "Draft", "Won"], ["Next", "Draft", "Draft"]):
                self.assertEqual(request({"status": ["in", names]})[dashboard.KEY], "main")
            self.assertEqual(request({})[dashboard.KEY], "main")
            self.assertEqual(request(active.copy(), filters={dashboard.KEY: "custom"})[dashboard.KEY], "custom")
            with patch.object(frappe, "throw", side_effect=frappe.ValidationError):
                for doctype in ("CRM Lead", "CRM Deal"):
                    with self.assertRaises(frappe.ValidationError):
                        request({**active, dashboard.KEY: ["in", ["main", "custom"]]}, doctype=doctype)


if __name__ == "__main__":
    main()
