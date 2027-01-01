"""SAURES metrics for the native Frappe CRM Dashboard (v16.10.0)."""

from collections import Counter
from calendar import monthrange
from datetime import date, timedelta
from decimal import Decimal

import frappe
from crm.api.dashboard import _dashboard_scope
from crm.utils import sales_user_only
from frappe.utils import now_datetime

from saures_crm.catalog_import.planner import PRICE_CURRENCY, PRICE_HASH, SOURCE_ID
from saures_crm.pipelines import KEY, LABEL, OPEN, catalog

TASK_STATES = ["Backlog", "Todo", "In Progress"]
MODULES = ("CRM Lead", "CRM Deal", "CRM Task", "CRM Product", "Saures Counterparty")
CARDS = {
    "new_leads": "Новые лиды",
    "active_leads": "Активные лиды",
    "active_deals": "Активные сделки",
    "active_amount": "Сумма активных сделок",
    "won_deals": "Успешные сделки",
    "won_amount": "Сумма успешных сделок",
    "lost_deals": "Проигранные сделки",
    "conversion": "Конверсия лидов",
    "today_tasks": "Задачи на сегодня",
    "overdue_tasks": "Просроченные задачи",
}
CHARTS = {
    "lead_stages": "Лиды по этапам",
    "deal_stages": "Сделки по этапам",
    "lead_trend": "Поступление лидов",
    "sales_trend": "Успешные продажи",
}


def _period(start, end, today):
    try:
        start = date.fromisoformat(start) if start else today.replace(day=1)
        end = date.fromisoformat(end) if end else start.replace(day=monthrange(start.year, start.month)[1])
        if start > end:
            raise ValueError
        return start, end
    except (TypeError, ValueError):
        frappe.throw("Укажите корректный период", frappe.ValidationError)


def _scope(field, user, allowed):
    if user:
        return {field: user}
    if allowed is not None:
        return {field: ["in", allowed]}
    return {}


def _rows(doctype, fields, filters):
    # Parent permissions, user permissions and CRM query hooks apply before
    # the framework retrieves the two child tables for the visible deals.
    frappe.has_permission(doctype, "read", throw=True)
    rows = frappe.get_list(doctype, fields=fields, filters=filters, limit=0)
    if any(not all(key in row for key in fields if isinstance(key, str)) for row in rows):
        raise frappe.PermissionError
    return rows


def _pipeline_scope(pipeline):
    pipes = catalog()["pipelines"]
    selected = next((pipe for pipe in pipes if pipe.name == pipeline), None)
    if pipeline and not selected:
        frappe.throw("Недоступная воронка", frappe.ValidationError)
    filters = {"CRM Lead": {}, "CRM Deal": {}}
    if selected:
        filters[selected.kind][KEY] = selected.name
    stages = {"CRM Lead": {}, "CRM Deal": {}}
    labels = {}
    for pipe in pipes:
        for stage in pipe.stages:
            stages[pipe.kind][stage.name] = stage.type
            label = frappe._(stage.get(LABEL) or stage.name)
            labels[pipe.kind, stage.name] = (label, pipe.title)
    counts = Counter((kind, label) for (kind, _), (label, _) in labels.items())
    labels = {
        key: f"{title} · {label}" if counts[key[0], label] > 1 else label
        for key, (label, title) in labels.items()
    }
    return pipes, filters, stages, labels


def _products(deals):
    codes = {line["product_code"] for deal in deals for line in deal.get("products", []) if line.get("product_code")}
    if not codes or not frappe.has_permission("CRM Product", "read"):
        return {}
    fields = ["name", SOURCE_ID, PRICE_HASH, PRICE_CURRENCY]
    return {row.name: row for row in _rows("CRM Product", fields, {"name": ["in", sorted(codes)]})}


def _amount(deal, products):
    # Saved net_total is calculated from line amounts after discounts.
    # Only a confirmed price snapshot can carry a zero rate.
    if deal.currency != "RUB" or not deal.get("products") or deal.net_total is None:
        return None
    for line in deal.products:
        product = products.get(line.get("product_code"))
        rate = line.get("rate")
        if not product or rate is None or rate < 0 or rate == 0 and not line.get(PRICE_HASH) or not line.get("qty") or line["qty"] <= 0:
            return None
        if product.get(SOURCE_ID) and (not product.get(PRICE_HASH) or product.get(PRICE_CURRENCY) != "RUB"):
            return None
    return Decimal(str(deal.net_total))


def _amount_card(deals, products):
    amounts = [_amount(deal, products) for deal in deals]
    known = [amount for amount in amounts if amount is not None]
    missing = len(amounts) - len(known)
    text = f"{sum(known):,.2f} ₽".translate(str.maketrans({",": "\u00a0", ".": ","})) if known else "—"
    note = f"Сумма позиций после скидок в рублях. Без подтверждённой суммы: {missing}."
    return text, note


def _closing_day(deal):
    if deal.closed_date:
        return deal.closed_date
    # Legacy deals may lack closed_date. Fall back to the current stage entry.
    history = deal.get("status_change_log")
    if history:
        last = history[-1]
        if last.get("from") == deal.status and last.get("from_date"):
            return last["from_date"].date()
    return None


def _chart(key, counts, trend=False, order=()):
    # Follow the configured funnel, keeping any unknown labels and the original totals.
    labels = sorted(counts) if trend else dict.fromkeys([*order, *counts])
    rows = [{"label": label, "Количество": counts[label]} for label in labels if label in counts]
    text_style = {"fontFamily": "InterVar, Arial, sans-serif", "fontSize": 10}
    axis_style = {"axisLabel": text_style}
    return {
        "title": CHARTS[key],
        "data": rows,
        "xAxis": {"key": "label", "type": "category", "echartOptions": {
            "axisLabel": {**text_style, "rotate": 0, **({"interval": 0} if len(rows) <= 8 else {})}
        }},
        "yAxis": {"echartOptions": {**axis_style, "minInterval": 1, "splitNumber": 4,
                                    "splitLine": {"lineStyle": {"type": "solid", "color": "#e6edf6"}}}},
        "echartOptions": {"textStyle": text_style},
        "series": [{"name": "Количество", "type": "line" if trend else "bar",
                    "showDataPoints": True, "color": "#1873cf",
                    "echartOptions": ({"areaStyle": {"opacity": 0.09}, "symbolSize": 6}
                                      if trend else {"barMaxWidth": 36})}],
    }


def _metrics(leads, deals, tasks, lead_types, deal_types, products, start, end, today, labels=None):
    labels = labels or {}
    new = [row for row in leads if start <= row.creation.date() <= end]
    active_leads = [row for row in leads if not row.converted and lead_types.get(row.status) in OPEN]
    active = [row for row in deals if deal_types.get(row.status) in OPEN]
    closed = {"Won": [], "Lost": []}
    sales = Counter()
    for deal in deals:
        stage = deal_types.get(deal.status)
        if stage not in closed:
            continue
        day = _closing_day(deal)
        if day and start <= day <= end:
            closed[stage].append(deal)
            if stage == "Won":
                sales[day] += 1
    won = closed["Won"]
    due = [row for row in tasks if row.due_date and row.due_date.date() == today]
    overdue = [row for row in tasks if row.due_date and row.due_date.date() < today]
    conversion = f"{100 * sum(bool(row.converted) for row in new) / len(new):.1f}%".replace(".", ",") if new else "—"
    numbers = {
        "new_leads": (len(new), "Лиды, созданные за выбранный период"),
        "active_leads": (len(active_leads), "Незавершённые лиды на текущую дату"),
        "active_deals": (len(active), "Незавершённые сделки на текущую дату"),
        "active_amount": _amount_card(active, products),
        "won_deals": (len(won), "Сделки, успешно закрытые за выбранный период"),
        "won_amount": _amount_card(won, products),
        "lost_deals": (len(closed["Lost"]), "Сделки, проигранные за выбранный период"),
        "conversion": (conversion, "Доля конвертированных среди лидов, созданных за выбранный период"),
        "today_tasks": (len(due), "Незавершённые задачи со сроком сегодня"),
        "overdue_tasks": (len(overdue), "Незавершённые задачи со сроком до начала сегодняшнего дня"),
    }
    data = {key: {"title": CARDS[key], "value": value, "tooltip": tooltip}
            for key, (value, tooltip) in numbers.items()}
    data["lead_stages"] = _chart("lead_stages", Counter(
        labels.get(("CRM Lead", row.status), row.status) for row in new),
        order=[label for (kind, _), label in labels.items() if kind == "CRM Lead"])
    data["deal_stages"] = _chart("deal_stages", Counter(
        labels.get(("CRM Deal", row.status), row.status) for row in active + won + closed["Lost"]),
        order=[label for (kind, _), label in labels.items() if kind == "CRM Deal"])
    daily = Counter(row.creation.date() for row in new)
    for key, dates in (("lead_trend", daily), ("sales_trend", sales)):
        fmt = "%Y-%m" if (end - start).days > 90 else "%Y-%m-%d"
        buckets = Counter()
        for day, count in dates.items():
            buckets[day.strftime(fmt)] += count
        data[key] = _chart(key, buckets, trend=True)
    return data, active, overdue


def _layout(data):
    layout = []
    for idx, key in enumerate(CARDS):
        layout.append({"name": key, "type": "number_chart", "data": data[key],
                       "layout": {"i": key, "x": 4 * (idx % 5), "y": 3 * (idx // 5), "w": 4, "h": 3}})
    for idx, key in enumerate(CHARTS):
        if data[key]["data"]:
            layout.append({"name": key, "type": "axis_chart", "data": data[key],
                           "layout": {"i": key, "x": 10 * (idx % 2), "y": 6 + 8 * (idx // 2), "w": 10, "h": 8}})
    return layout


def _interactions(leads, deals, start, end):
    if not frappe.has_permission("Communication", "read"):
        return []
    items = []
    for doctype, rows in (("CRM Lead", leads), ("CRM Deal", deals)):
        if not rows:
            continue
        filters = {
            "reference_doctype": doctype,
            "reference_name": ["in", [row.name for row in rows]],
            "communication_type": "Communication",
            "communication_date": ["between", [start, end]],
        }
        fields = ["name", "reference_doctype", "reference_name", "communication_date", "communication_medium"]
        recent = frappe.get_list("Communication", filters=filters, fields=fields,
                                 order_by="communication_date desc", limit=5)
        for row in recent:
            if frappe.has_permission("Communication", "read", doc=row.name):
                items.append({key: row[key] for key in fields if key != "name"})
    return sorted(items, key=lambda row: row["communication_date"], reverse=True)[:5]


def _telephony(start, end, user, allowed, pipeline):
    dt = "CRM Call Log"
    if pipeline or not frappe.has_permission(dt, "read"):
        return None
    filters = {**_scope("saures_employee", user, allowed), "saures_uid": ["is", "set"],
               "start_time": ["between", [start, end + timedelta(days=1)]]}
    calls = _rows(dt, ["start_time", "type", "saures_employee", "saures_result", "saures_handled",
                       "saures_speech_status", "saures_audio_error", "saures_cost"], filters)
    calls = [row for row in calls if row.start_time and row.start_time.date() <= end]
    if not calls:
        return None
    missed = [r for r in calls if r.saures_result == "missed"]
    return dict(incoming=sum(r.type == "Incoming" for r in calls),
                outgoing=sum(r.type == "Outgoing" for r in calls), missed=len(missed),
                unhandled=sum(not r.saures_handled for r in missed),
                completed=sum(r.saures_speech_status == "completed" for r in calls),
                errors=sum(bool(r.saures_audio_error or r.saures_speech_status in
                                ("failed", "unknown", "blocked")) for r in calls),
                estimated=sum(r.saures_cost or 0 for r in calls),
                employees=dict(Counter(r.saures_employee for r in calls if r.saures_employee)))


def _snapshot(from_date, to_date, user, details, pipeline=None):
    today = now_datetime().date()
    start, end = _period(from_date, to_date, today)
    user, allowed = _dashboard_scope(user or None)
    pipes, filters, stages, labels = _pipeline_scope(pipeline)
    lead_filter = {**_scope("lead_owner", user, allowed), **filters["CRM Lead"]}
    leads = _rows("CRM Lead", ["name", "creation", "status", "converted"], lead_filter)
    deal_filter = {**_scope("deal_owner", user, allowed), **filters["CRM Deal"]}
    deals = _rows("CRM Deal", ["name", "status", "closed_date", "currency", "net_total",
                              {"products": ["product_code", "rate", "qty", PRICE_HASH]},
                              {"status_change_log": ["from", "from_date"]}], deal_filter)
    task_filter = {**_scope("assigned_to", user, allowed), "status": ["in", TASK_STATES]}
    tasks = _rows("CRM Task", ["name", "title", "due_date"], task_filter)
    data, active, overdue = _metrics(leads, deals, tasks, stages["CRM Lead"], stages["CRM Deal"],
                                     _products(deals), start, end, today, labels)
    if not details:
        return data
    active_statuses = [stage.name for pipe in pipes if pipe.kind == "CRM Deal"
                       and (not deal_filter.get(KEY) or pipe.name == deal_filter[KEY])
                       for stage in pipe.stages if stage.type in OPEN]
    active_filters = {**deal_filter, "status": ["in", active_statuses]}
    upcoming = sorted((row for row in tasks if row.due_date and row.due_date.date() >= today),
                      key=lambda row: row.due_date)[:5]
    return {
        "layout": _layout(data),
        "users": allowed,
        "pipelines": [{"name": pipe.name, "kind": pipe.kind, "title": pipe.title} for pipe in pipes],
        "selected_pipeline": pipeline or None,
        "selected_user": user,
        "today": today.isoformat(),
        "active_statuses": active_statuses,
        "active_filters": active_filters,
        "today_filters": {**task_filter, "due_date": ["between", [today.isoformat(), today.isoformat()]]},
        # Frappe's less-than filter substitutes a minimum date for NULL.
        "overdue_filters": {**task_filter, "due_date": ["between", ["1000-01-01",
                                                                    (today - timedelta(days=1)).isoformat()]]},
        "active_names": [row.name for row in active] if len(active) <= 100 else None,
        "overdue_names": [row.name for row in overdue] if len(overdue) <= 100 else None,
        "upcoming_tasks": upcoming,
        "interactions": _interactions(leads, deals, start, end),
        "telephony": _telephony(start, end, user, allowed, pipeline),
        "permissions": {dt: {action: bool(frappe.has_permission(dt, action)) for action in ("read", "create")}
                        for dt in MODULES},
    }


@frappe.whitelist()
@sales_user_only
def get_dashboard(from_date: str | None = None, to_date: str | None = None,
                  user: str | None = None, include_users: bool = False, pipeline: str | None = None):
    result = _snapshot(from_date, to_date, user, include_users, pipeline)
    return result if include_users else _layout(result)


@frappe.whitelist()
@sales_user_only
def get_chart(name: str, type: str, from_date: str | None = None,
              to_date: str | None = None, user: str | None = None, pipeline: str | None = None):
    if name not in CARDS and name not in CHARTS:
        return {"error": "Недоступный показатель"}
    return _snapshot(from_date, to_date, user, False, pipeline)[name]
