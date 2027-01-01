"""Pipeline ownership of native FCRM status links and their historical IDs."""
import json
from datetime import date, timedelta
from uuid import uuid4

import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

from .counterparty.api import CP, SauresConflict, internal_write, parse, require_permission, site_gate
from .counterparty.validation import clean, multiline

PIPE = "Saures Pipeline"
KEY = "custom_saures_pipeline"
LABEL = "custom_saures_label"
ARCHIVE = "custom_saures_archived"
SALES = ("CRM Lead", "CRM Deal")
OPEN = ("Open", "Ongoing", "On Hold")
COLORS = "black gray blue green red pink orange amber yellow cyan teal violet purple".split()
DICTIONARIES = {"Saures Counterparty Category": "category_name", "CRM Lead Source": "source_name",
                "CRM Lost Reason": "lost_reason"}


def reject(message):
    frappe.throw(message, frappe.ValidationError)


def admin():
    site_gate(True)
    if "System Manager" not in frappe.get_roles():
        frappe.throw("Настройка доступна системному администратору", frappe.PermissionError)


def protect(doc, method, *args):
    if method != "validate" or not frappe.flags.get("saures_pipeline_write"):
        frappe.throw("Используйте настройки воронок", frappe.PermissionError)


def protect_dictionary(doc, method, *args):
    admin()
    if method != "validate":
        reject("Справочник сохраняет исторические ссылки")
    value = parse(clean, doc.get(DICTIONARIES[doc.doctype]), "Название", mandatory=True)
    if not doc.is_new() and value != doc.name:
        reject("Идентификатор справочника фиксирован")


def migrate():
    specs = {}
    for dt in SALES:
        specs[dt] = [dict(fieldname=KEY, label="Воронка", fieldtype="Link", options=PIPE,
                          insert_after="status", in_standard_filter=1, no_copy=1, search_index=1)]
        specs[dt + " Status"] = [
            dict(fieldname=KEY, label="Воронка", fieldtype="Link", options=PIPE, insert_after="type"),
            dict(fieldname=LABEL, label="Этап", fieldtype="Data", insert_after=KEY),
            dict(fieldname=ARCHIVE, label="В архиве", fieldtype="Check", insert_after=LABEL),
        ]
    create_custom_fields(specs, update=False)
    with internal_write("saures_pipeline_write"):
        for dt in SALES:
            if frappe.db.exists(PIPE, {"kind": dt}):
                continue
            pipe = frappe.get_doc(doctype=PIPE, title="Основная", kind=dt, active=1, is_default=1).insert()
            status = dt + " Status"
            names = frappe.get_all(status, pluck="name")
            for name in names:
                frappe.db.set_value(status, name, {KEY: pipe.name, LABEL: name}, update_modified=False)
            first_stage(dt, pipe.name, ("Open",))
            # Preserve timestamps, Version, original status and all monetary fields.
            for row in frappe.get_all(dt, fields=["name", "status"]):
                if row.status not in names:
                    reject("Неизвестный этап у " + row.name)
                frappe.db.set_value(dt, row.name, KEY, pipe.name, update_modified=False)
    settings = frappe.get_single("FCRM Settings")
    routes = {"pipelines": "Воронки CRM", "fields": "Поля CRM", "leads": "Воронки лидов",
              "deals": "Воронки сделок", "dashboard": "Статистика воронок"}
    changed = False
    for tab, label in routes.items():
        route = "/saures?tab=" + tab
        if not any(row.route == route for row in settings.dropdown_items):
            settings.append("dropdown_items", dict(type="Route", label=label, route=route, icon="users",
                                                   open_in_new_window=0, hidden=0, is_standard=0))
            changed = True
    if changed:
        settings.save()


def stages(dt, pipeline):
    fields = ["name", LABEL, "position", "type", "color", ARCHIVE]
    if dt == "CRM Deal":
        fields.append("probability")
    return frappe.get_list(dt + " Status", filters={KEY: pipeline}, fields=fields,
                           order_by="position asc, name asc", limit_page_length=0)


@frappe.whitelist(methods=["GET"])
def catalog():
    site_gate()
    result = []
    for dt in SALES:
        if not frappe.has_permission(dt, "read"):
            continue
        for pipe in frappe.get_list(PIPE, filters={"kind": dt}, fields=[
            "name", "title", "kind", "description", "active", "is_default", "position",
            "creation", "modified", "target_pipeline", "target_status"
        ], order_by="position asc, name asc", limit_page_length=0):
            pipe.stages = stages(dt, pipe.name)
            result.append(pipe)
    return {"pipelines": result, "manage": "System Manager" in frappe.get_roles(), "colors": COLORS,
            "can_create": [dt for dt in SALES if frappe.has_permission(dt, "create")]}


def default_pipeline(dt, lock=False):
    return frappe.db.get_value(PIPE, {"kind": dt, "active": 1, "is_default": 1}, "name", for_update=lock)


def first_stage(dt, pipeline, types=OPEN):
    name = frappe.db.get_value(dt + " Status", {KEY: pipeline, ARCHIVE: 0, "type": ["in", types]},
                               "name", order_by="position asc, name asc")
    if not name:
        reject("В воронке отсутствует подходящий этап")
    return name


def check_stage(doc, method):
    before = doc.get_doc_before_save()
    dt = doc.doctype
    if method == "before_validate" and not before and doc.status_change_log:
        reject("История этапов формируется сервером")
    if method == "before_validate" and before:
        names = ("name", "from", "to", "from_type", "to_type", "from_date", "to_date", "log_owner", "duration")
        def history(record):
            return [tuple(str(r.get(k) or "") for k in names) for r in record.status_change_log]
        if history(doc) != history(before):
            reject("История этапов защищена")
    if not doc.status and not before:
        doc.status = first_stage(dt, doc.get(KEY) or default_pipeline(dt))
    if not doc.status:
        reject("Выберите этап")
    # Take the pipeline lock before the stage lock, in the same order as configuration.
    pipe = frappe.db.get_value(dt + " Status", doc.status, KEY)
    active = pipe and frappe.db.get_value(PIPE, pipe, "active", for_update=True)
    stage = frappe.db.get_value(dt + " Status", doc.status, [KEY, ARCHIVE, "type"],
                                as_dict=True, for_update=True)
    if not stage or not pipe or stage.get(KEY) != pipe:
        reject("Неизвестный этап")
    if not before and not doc.get(KEY):
        doc.set(KEY, pipe)
    if doc.get(KEY) != pipe:
        reject("Этап принадлежит другой воронке")
    if before and before.status == doc.status and before.get(KEY) == pipe:
        return
    if stage.get(ARCHIVE) or not active:
        reject("Воронка или этап в архиве")
    if before and before.get(KEY) != pipe:
        if not frappe.flags.get("saures_move") or stage.type not in OPEN:
            reject("Для переноса выберите открытый этап в целевой воронке")
        if frappe.db.get_value(dt + " Status", before.status, "type") not in OPEN:
            reject("Закрытую запись нельзя переносить")
    if dt == "CRM Lead" and stage.type == "Won" and not frappe.flags.get("saures_conversion"):
        reject("Для завершения лида используйте конвертацию")
    if dt == "CRM Deal" and method == "before_validate":
        doc.probability = frappe.db.get_value(dt + " Status", doc.status, "probability", for_update=True)
    if not before and stage.type not in OPEN:
        reject("Начальный этап должен быть открытым")


def log_move(doc, method):
    before = doc.get_doc_before_save()
    if not before or before.status == doc.status:
        return

    def snapshot(record):
        pipe = record.get(KEY)
        title = frappe.db.get_value(PIPE, pipe, "title")
        label = frappe.db.get_value(doc.doctype + " Status", record.status, LABEL)
        return f"{title} [{pipe}] / {label} [{record.status}]"

    operation = "Конвертация" if frappe.flags.get("saures_conversion") else (
        "Перенос" if before.get(KEY) != doc.get(KEY) else "Смена этапа")
    with internal_write("saures_history"):
        doc.add_comment("Info", f"{operation} · {snapshot(before)} → {snapshot(doc)}")


@frappe.whitelist(methods=["POST"])
def move(doctype: str, name: str, modified: str, pipeline: str, status: str):
    site_gate(True)
    if doctype not in SALES:
        reject("Неизвестная сущность")
    doc = frappe.get_doc(doctype, name, for_update=True)
    doc.check_permission("write")
    if str(doc.modified) != modified:
        frappe.throw("Запись изменилась", SauresConflict)
    doc.set(KEY, pipeline)
    doc.status = status
    with internal_write("saures_move"):
        doc.save()
    return {"name": doc.name, "modified": str(doc.modified)}


def position(value):
    if type(value) is not int or not 0 <= value <= 2147483647:
        reject("Укажите целый неотрицательный порядок")
    return value


def flag(value):
    if type(value) not in (int, bool) or value not in (0, 1):
        reject("Недопустимый переключатель")
    return int(value)


def save_stages(pipe, items):
    dt = pipe.kind
    status = dt + " Status"
    rows = frappe.db.get_values(status, {KEY: pipe.name}, ["name", LABEL, "type", ARCHIVE,
                                "position", "color"] + (["probability"] if dt == "CRM Deal" else []),
                                as_dict=True, for_update=True)
    current = {s.name: s for s in rows}
    if not isinstance(items, list) or not all(isinstance(item, dict) for item in items):
        reject("Ожидается список этапов")
    labels, types, seen = set(), set(), set()
    for item in items:
        key = item.get("name")
        label = parse(clean, item.get(LABEL), "Этап", mandatory=True)
        if label.casefold() in labels:
            reject("Названия этапов в одной воронке должны различаться")
        labels.add(label.casefold())
        kind = item.get("type")
        if kind not in (*OPEN, "Won", "Lost") or item.get("color") not in COLORS:
            reject("Недопустимый тип или цвет")
        archived = flag(item.get(ARCHIVE))
        if not archived:
            types.add(kind)
        if key:
            if not isinstance(key, str) or key not in current or key in seen or current[key].type != kind:
                reject("Проверьте идентификатор и семантику этапа")
            seen.add(key)
            doc = frappe.get_doc(status, key, for_update=True)
            if archived and not doc.get(ARCHIVE) and frappe.db.get_value(dt, {"status": key}, "name", for_update=True):
                reject("Сначала перенесите записи с этапа")
        else:
            field = "lead_status" if dt == "CRM Lead" else "deal_status"
            doc = frappe.get_doc({"doctype": status, field: uuid4().hex, KEY: pipe.name, "type": kind})
        doc.update({LABEL: label, ARCHIVE: archived, "position": position(item.get("position")),
                    "color": item["color"]})
        if dt == "CRM Deal":
            chance = item.get("probability")
            if type(chance) not in (int, float) or not 0 <= chance <= 100:
                reject("Вероятность должна быть от 0 до 100")
            doc.probability = chance
        if not key or any(doc.get(k) != current[key].get(k)
                               for k in (LABEL, ARCHIVE, "position", "color", "probability")):
            doc.save()
    if seen != current.keys():
        reject("Для исключения этапа используйте архивирование")
    if not types.intersection(OPEN) or not {"Won", "Lost"} <= types:
        reject("Нужны открытый этап и оба варианта завершения")


@frappe.whitelist(methods=["POST"])
def save_pipeline(data: dict):
    admin()
    kind = data.get("kind")
    if kind not in SALES:
        reject("Выберите тип воронки")
    frappe.db.sql("select name from `tabSaures Pipeline` order by name for update")
    name = data.get("name")
    if name:
        doc = frappe.get_doc(PIPE, name, for_update=True)
        if doc.kind != kind or str(doc.modified) != data.get("modified"):
            frappe.throw("Настройки изменились. Обновите страницу", SauresConflict)
    else:
        doc = frappe.get_doc(doctype=PIPE, kind=kind)
    doc.title = parse(clean, data.get("title"), "Воронка", mandatory=True)
    doc.description = parse(multiline, data.get("description") or "", "Описание")
    doc.position = position(data.get("position"))
    doc.active = flag(data.get("active"))
    doc.is_default = flag(data.get("is_default"))
    if not doc.active and (doc.is_default or (name and (frappe.db.get_value(kind, {KEY: name}, "name", for_update=True)
                           or frappe.db.get_value(PIPE, {"target_pipeline": name}, "name", for_update=True)))):
        reject("Сначала смените воронку по умолчанию, перенесите записи и измените правила конвертации")
    if not doc.is_default and name and default_pipeline(kind, lock=True) == name:
        reject("Сначала назначьте другую воронку по умолчанию")
    if kind == "CRM Lead":
        target = data.get("target_pipeline") or None
        stage = data.get("target_status") or None
        if target and not frappe.db.get_value(PIPE, {"kind": "CRM Deal", "active": 1, "name": target}, "name", for_update=True):
            reject("Выберите активную воронку сделок")
        if stage and not frappe.db.get_value("CRM Deal Status", {"name": stage, KEY: target, ARCHIVE: 0,
                                                               "type": ["in", OPEN]}, "name", for_update=True):
            reject("Проверьте начальный этап конвертации")
        doc.target_pipeline, doc.target_status = target, stage
    with internal_write("saures_pipeline_write"):
        if doc.is_default:
            other = default_pipeline(kind, lock=True)
            if other and other != doc.name:
                old = frappe.get_doc(PIPE, other, for_update=True)
                old.is_default = 0
                old.save()
        doc.save()
        save_stages(doc, data.get("stages"))
        if kind == "CRM Deal":
            for rule in frappe.db.get_values(PIPE, {"target_pipeline": doc.name}, "target_status", pluck=True, for_update=True):
                if rule and frappe.db.get_value("CRM Deal Status", rule, ARCHIVE):
                    reject("Этап используется в правилах конвертации")
    return doc.name


@frappe.whitelist(methods=["POST"])
def add_option(doctype: str, value: str):
    admin()
    if doctype not in DICTIONARIES:
        reject("Неизвестный справочник")
    return frappe.get_doc({"doctype": doctype, DICTIONARIES[doctype]: parse(clean, value, "Название",
                                                                          mandatory=True)}).insert().name


@frappe.whitelist(methods=["GET"])
def options():
    admin()
    return {dt: frappe.get_list(dt, pluck="name", order_by="name asc", limit_page_length=0)
            for dt in DICTIONARIES}


def query_filters(dt, pipeline, owner, start, end):
    if dt not in SALES:
        reject("Неизвестный тип")
    require_permission(dt, "read")
    filters = {}
    if pipeline:
        if not frappe.db.exists(PIPE, {"name": pipeline, "kind": dt}):
            reject("Неизвестная воронка")
        filters[KEY] = pipeline
    if owner:
        filters["lead_owner" if dt == "CRM Lead" else "deal_owner"] = owner
    dates = []
    if start:
        dates.append(["creation", ">=", date.fromisoformat(start)])
    if end:
        dates.append(["creation", "<", date.fromisoformat(end) + timedelta(days=1)])
    return [[k, "=", v] for k, v in filters.items()] + dates


def totals(dt, filters, search=None):
    group = [KEY, "status", "currency" if dt == "CRM Deal" else "converted"]
    sums = [{"SUM": "net_total", "as": "amount"}] if dt == "CRM Deal" else []
    return frappe.get_list(dt, fields=[*group, {"COUNT": "name", "as": "count"}, *sums],
                           filters=filters, or_filters=search, group_by=", ".join(group),
                           order_by="status asc", limit_page_length=0)


@frappe.whitelist(methods=["GET"])
def dashboard(pipeline: str = "", owner: str = "", start: str = "", end: str = ""):
    site_gate()
    data = {}
    for dt in SALES:
        if not frappe.has_permission(dt, "read"):
            continue
        if pipeline and not frappe.db.exists(PIPE, {"kind": dt, "name": pipeline}):
            continue
        data[dt] = totals(dt, query_filters(dt, pipeline, owner, start, end))
    return data


@frappe.whitelist(methods=["GET"])
def board(doctype: str, pipeline: str, status: str = "", q: str = "", owner: str = "",
          sort: str = "modified", direction: str = "desc", page: int = 1,
          field: str = "", value: str = "", upper: str = ""):
    site_gate()
    if not pipeline or page < 1 or direction not in ("asc", "desc"):
        reject("Проверьте параметры списка")
    filters = query_filters(doctype, pipeline, owner, "", "")
    if status:
        if not frappe.db.exists(doctype + " Status", {"name":status, KEY:pipeline}):
            reject("Этап принадлежит другой воронке")
        filters.append(["status", "=", status])
    lead = doctype == "CRM Lead"
    title = "lead_name" if lead else "custom_saures_project"
    responsible = "lead_owner" if lead else "deal_owner"
    fields = ["name", "modified", "creation", title, "custom_saures_counterparty", "status", responsible]
    fields += ["converted"] if lead else ["net_total", "currency"]
    allowed = {"name", "modified", "creation", title, responsible}
    if not lead:
        allowed.add("net_total")
    from .fields import list_fields
    extra = {f["fieldname"]: f for f in list_fields(doctype) if f["state"] == "active"}
    allowed.update(k for k, f in extra.items() if f["fieldtype"] not in ("MultiSelect", "Small Text"))
    if sort not in allowed:
        reject("Недопустимая сортировка")
    search = []
    if q:
        literal = parse(clean, q, "Поиск").replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        term = "%" + literal + "%"
        searchable = ["name", title, "custom_saures_counterparty"]
        searchable.extend(k for k, f in extra.items() if f["fieldtype"] in ("Data", "Small Text", "URL"))
        search = [[key, "like", term] for key in searchable]
    if field:
        if field not in extra:
            reject("Недопустимый фильтр")
        kind = extra[field]["fieldtype"]
        if kind in ("Date", "Int", "Float"):
            if value:
                filters.append([field, ">=", value])
            if upper:
                filters.append([field, "<=", upper])
        elif kind in ("Data", "Small Text", "URL"):
            filters.append([field, "like", "%" + value + "%"])
        elif kind == "MultiSelect":
            if value not in extra[field]["options"]:
                reject("Проверьте значение списка")
            filters.append([field, "like", "%" + json.dumps(value, ensure_ascii=False) + "%"])
        else:
            filters.append([field, "=", value])
    records = frappe.get_list(doctype, fields=[*fields, *extra], filters=filters, or_filters=search,
                              order_by=f"{sort} {direction}, name asc", start=(page - 1) * 50,
                              limit_page_length=50)
    # Resolve only links from the current page, respecting counterparty list permissions.
    links = {row.get("custom_saures_counterparty") for row in records} - {None, ""}
    names = {}
    if links and frappe.has_permission(CP, "read"):
        visible = frappe.get_list(CP, filters={"name": ["in", sorted(links)]},
                                  fields=["name", "display_name"], limit_page_length=len(links))
        names = {cp.name: cp.display_name for cp in visible}
    for row in records:
        row["counterparty_name"] = names.get(row.get("custom_saures_counterparty"))
        for name, spec in extra.items():
            if spec["fieldtype"] == "MultiSelect":
                row[name] = json.loads(row.get(name) or "[]")
    return {"rows": records, "totals": totals(doctype, filters, search), "fields": list(extra.values())}


def _all_active_deals(doctype, view, filters, defaults):
    """Only the dashboard's exact open-stage list may span deal pipelines."""
    if (doctype != "CRM Deal" or not isinstance(view, dict) or view.get("view_type") != "list"
            or view.get("custom_view_name") or KEY in filters or KEY in defaults):
        return False
    status = defaults.get("status")
    if (not isinstance(status, list) or len(status) != 2 or status[0] != "in"
            or not isinstance(status[1], list) or not status[1]
            or not all(isinstance(name, str) for name in status[1])
            or ("status" in filters and filters["status"] != status)):
        return False
    current = frappe.get_list("CRM Deal Status", filters={"type": ["in", OPEN]}, pluck="name", limit=0)
    return sorted(current) == sorted(status[1])


@frappe.whitelist()
def native_view(doctype: str, filters: dict, order_by: str, page_length: int = 20, page_length_count: int = 20,
                column_field: str | None = None, title_field: str | None = None, columns=None, rows=None,
                kanban_columns=None, kanban_fields=None, view=None, default_filters=None):
    """Keep native saved views and kanban ordering inside one pipeline."""
    from crm.api.doc import get_data

    if doctype == "CRM Task":
        defaults = frappe.parse_json(default_filters or {})
        period = defaults.pop("custom_saures_period", None)
        if period:
            from .tasks import period_condition
            site_gate()
            require_permission(doctype, "read")
            names = frappe.get_list(doctype, filters=period_condition(period), pluck="name", limit=0)
            defaults["name"] = ["in", names]
            default_filters = defaults

    if doctype in SALES:
        site_gate()
        require_permission(doctype, "read")
        defaults = frappe.parse_json(default_filters or {})
        if _all_active_deals(doctype, view, filters, defaults):
            return get_data(doctype, filters, order_by, page_length, page_length_count, column_field,
                            title_field, columns, rows, kanban_columns, kanban_fields, view, defaults)
        effective = {**filters, **defaults}
        pipeline = effective.get(KEY)
        if not pipeline and isinstance(effective.get("status"), str):
            pipeline = frappe.db.get_value(doctype + " Status", effective["status"], KEY)
        if not pipeline:
            pipeline = default_pipeline(doctype)
        if isinstance(pipeline, list) and len(pipeline) == 2 and pipeline[0] == "=":
            pipeline = pipeline[1]
        if not isinstance(pipeline, str) or not frappe.db.exists(PIPE, {"kind": doctype, "name": pipeline}):
            reject("Выберите одну воронку")
        defaults[KEY] = pipeline
        default_filters = defaults
        if view and view.get("view_type") == "kanban" and column_field == "status":
            saved = {c["name"]: c for c in frappe.parse_json(kanban_columns or [])}
            kanban_columns = []
            for row in stages(doctype, pipeline):
                if not row.get(ARCHIVE):
                    column = saved.get(row.name, {"name": row.name})
                    column["label"] = row.get(LABEL)
                    kanban_columns.append(column)
    return get_data(doctype, filters, order_by, page_length, page_length_count, column_field,
                    title_field, columns, rows, kanban_columns, kanban_fields, view, default_filters)
