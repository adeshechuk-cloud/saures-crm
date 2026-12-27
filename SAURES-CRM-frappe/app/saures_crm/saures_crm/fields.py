"""Restricted editor for native Custom Field and CRM Fields Layout records."""
from __future__ import annotations

from datetime import date
from decimal import Decimal, InvalidOperation
from hashlib import sha256
import json
import re
from urllib.parse import urlsplit
from uuid import uuid4

import frappe

from .counterparty.api import SauresConflict, internal_write, parse, require_permission, site_gate
from .counterparty.validation import clean, multiline

TARGETS = ("Saures Counterparty", "Contact", "CRM Lead", "CRM Deal")
TYPES = ("Data", "Small Text", "Int", "Float", "Date", "Select", "MultiSelect", "Check", "URL")
PREFIX = "custom_cfg_"
FIELD_NAME = re.compile(r"custom_cfg_[a-f0-9]{32}")
ATTRIBUTES = ("fieldname", "label", "fieldtype", "description", "section", "position",
              "required", "state", "options", "modified", "confirm_missing")
DEFAULT_SECTION = "Дополнительные поля"


def _admin(doctype):
    site_gate(True)
    if doctype not in TARGETS or "System Manager" not in frappe.get_roles():
        frappe.throw("Доступно только администратору CRM", frappe.PermissionError)
    require_permission("Custom Field", "read")


def protect(doc, method=None, *args, **kwargs):
    """Only the restricted editor and trusted installation hooks own these fields."""
    before = doc.get_doc_before_save()
    if doc.dt not in (*TARGETS, "CRM Lead Status", "CRM Deal Status", "Saures Pipeline") and not (before and before.dt in TARGETS):
        return
    if any(frappe.flags.get(flag) for flag in ("in_migrate", "in_install", "in_patch", "saures_field_editor")):
        return
    frappe.throw("Используйте Настройки → Поля CRM", frappe.PermissionError)


def protect_layout(doc, method=None, *args, **kwargs):
    before = doc.get_doc_before_save()
    if frappe.flags.in_install or frappe.flags.in_migrate or frappe.flags.in_patch:
        return
    if doc.dt not in TARGETS and not (before and before.dt in TARGETS):
        return
    if "System Manager" in frappe.get_roles():
        return
    # FCRM adds/removes this exact section while saving a sales record.
    if method == "validate" and before and doc.dt == before.dt and doc.type == before.type == "Side Panel":
        lost = {"name": "lost_reason_section", "label": "Lost Reason", "opened": True,
                "columns": [{"name": "lost_reason_column", "fields": ["lost_reason", "lost_notes"]}]}
        old, new = json.loads(before.layout), json.loads(doc.layout)
        if (frappe.flags.get("saures_sales_validation") == doc.dt and
                [s for s in old if s != lost] == [s for s in new if s != lost] and new.count(lost) <= 1):
            return
    frappe.throw("Изменять структуру карточек может только администратор", frappe.PermissionError)


def _lock_name(doctype):
    return "saures:" + sha256(f"{frappe.local.site}:{doctype}".encode()).hexdigest()[:48]


def _lock_schema(doctype):
    # MariaDB commits DDL implicitly. A connection lock survives those commits,
    # and is released when Frappe closes the request connection.
    if frappe.db.sql("SELECT GET_LOCK(%s, 5)", (_lock_name(doctype),))[0][0] != 1:
        frappe.throw("Изменение структуры уже выполняется", SauresConflict)
    frappe.db.get_value("DocType", doctype, "name", for_update=True)


def _spec(data):
    if isinstance(data, str):
        data = json.loads(data)
    if not isinstance(data, dict) or set(data) - set(ATTRIBUTES):
        raise ValueError("Недопустимые параметры поля")
    kind = data.get("fieldtype")
    state = data.get("state", "active")
    if kind not in TYPES or state not in ("active", "hidden", "archived"):
        raise ValueError("Недопустимый тип или состояние поля")
    required = data.get("required", False)
    if type(required) not in (int, bool) or required not in (0, 1) or required and state != "active":
        raise ValueError("Обязательным может быть только видимое поле")
    position = data.get("position", 0)
    if type(position) is not int or not 0 <= position <= 999999:
        raise ValueError("Порядок должен быть целым числом от 0 до 999999")
    options = data.get("options", [])
    if not isinstance(options, list) or bool(options) != (kind in ("Select", "MultiSelect")):
        raise ValueError("Для списков задайте допустимые значения")
    options = [clean(value, "Пункт списка", mandatory=True) for value in options]
    if len(set(options)) != len(options):
        raise ValueError("Значения списка должны быть уникальными")
    key = data.get("fieldname", "")
    if not isinstance(key, str) or key and not FIELD_NAME.fullmatch(key):
        raise ValueError("Системное поле защищено")
    if bool(key) != bool(data.get("modified")) or key and not isinstance(data.get("modified"), str):
        raise ValueError("Укажите версию редактируемого поля")
    return dict(fieldname=key, label=clean(data.get("label"), "Название", mandatory=True),
                fieldtype=kind, description=multiline(data.get("description", ""), "Описание"),
                section=clean(data.get("section", ""), "Раздел", maximum=80) or DEFAULT_SECTION,
                position=position, required=bool(required), state=state, options=options,
                modified=data.get("modified"), confirm_missing=data.get("confirm_missing") is True)


def _native(spec):
    kind = spec["fieldtype"]
    options = "\n".join(spec["options"])
    if kind == "URL":
        kind, options = "Data", "URL"
    elif kind == "MultiSelect":
        kind = "Small Text"
    elif kind == "Select":
        options = "\n" + options
    return dict(fieldtype=kind, options=options or None, label=spec["label"],
                description=spec["description"], placeholder=spec["section"], idx=spec["position"],
                reqd=int(spec["required"]), hidden=int(spec["state"] != "active"),
                read_only=int(spec["state"] == "archived"), no_copy=1, allow_in_quick_entry=1)


def _public(row):
    kind, options = row.fieldtype, row.options or ""
    if kind == "Data" and options == "URL":
        kind = "URL"
    elif kind == "Small Text" and options:
        kind = "MultiSelect"
    state = "archived" if row.read_only else "hidden" if row.hidden else "active"
    return dict(fieldname=row.fieldname, label=row.label, fieldtype=kind,
                description=row.description or "", section=row.placeholder or DEFAULT_SECTION,
                position=row.idx or 0, required=bool(row.reqd), state=state,
                options=options.strip().splitlines() if kind in ("Select", "MultiSelect") else [],
                modified=str(row.modified))


def _fields(doctype, lock=False):
    rows = frappe.db.get_values("Custom Field", {"dt": doctype, "fieldname": ["like", PREFIX + "%"]},
                                ["fieldname", "label", "fieldtype", "options", "description",
                                 "placeholder", "idx", "reqd", "hidden", "read_only", "modified"],
                                as_dict=True, order_by="idx asc, fieldname asc", for_update=lock)
    return [_public(row) for row in rows if FIELD_NAME.fullmatch(row.fieldname)]


@frappe.whitelist(methods=["GET", "POST"])
def list_fields(doctype: str):
    site_gate()
    if doctype not in TARGETS:
        frappe.throw("Недопустимый тип карточки", frappe.PermissionError)
    require_permission(doctype, "read")
    admin = "System Manager" in frappe.get_roles()
    return [spec for spec in _fields(doctype) if admin or spec["state"] == "active"]


def _value(spec, value):
    kind = spec["fieldtype"]
    if value in (None, ""):
        value = 0 if kind in ("Int", "Float", "Check") else ""
    elif kind == "Check":
        if type(value) not in (int, bool, str) or value not in (0, 1, "0", "1"):
            raise ValueError("Недопустимое значение флажка")
        value = int(value)
    elif kind == "Int":
        if type(value) not in (int, str) or not re.fullmatch(r"-?[0-9]{1,10}", str(value)):
            raise ValueError("Ожидается целое число")
        value = int(value)
        if not -(2**31) <= value < 2**31:
            raise ValueError("Целое число вне диапазона")
    elif kind == "Float":
        if type(value) not in (float, int, str):
            raise ValueError("Ожидается число")
        try:
            number = Decimal(str(value))
        except InvalidOperation as exc:
            raise ValueError("Ожидается число") from exc
        if (not number.is_finite() or abs(number) >= 10**12 or number.as_tuple().exponent < -9
                or Decimal(str(float(number))) != number):
            raise ValueError("Число нельзя сохранить без округления")
        value = float(number)
    elif kind == "Date":
        if not isinstance(value, (date, str)) or not re.fullmatch(r"[1-9][0-9]{3}-[0-9]{2}-[0-9]{2}", str(value)):
            raise ValueError("Дата должна иметь формат ГГГГ-ММ-ДД")
        value = date.fromisoformat(str(value)).isoformat()
    elif kind == "MultiSelect":
        if isinstance(value, str):
            value = json.loads(value)
        if not isinstance(value, list) or any(item not in spec["options"] for item in value):
            raise ValueError("Недопустимые значения списка")
        if len(set(value)) != len(value):
            raise ValueError("Повторяющиеся значения списка")
        value = json.dumps(value, ensure_ascii=False) if value else ""
    elif kind == "Small Text":
        value = multiline(value, "Текст", maximum=10000)
    else:
        value = clean(value, "Значение")
        if kind == "Select" and value and value not in spec["options"]:
            raise ValueError("Недопустимое значение списка")
        if kind == "URL" and value:
            url = urlsplit(value)
            if (url.scheme not in ("http", "https") or not url.hostname or url.username is not None
                    or url.port == 0 or re.search(r"""[\s\\"']""", value)):
                raise ValueError("Укажите адрес HTTP или HTTPS")
    if spec["required"] and not value:
        raise ValueError(f"Заполните поле «{spec['label']}»")
    return value


def accepted_values(doctype, extra_values):
    if extra_values is None:
        return {}
    if isinstance(extra_values, str):
        extra_values = parse(json.loads, extra_values)
    specs = {s["fieldname"]: s for s in _fields(doctype) if s["state"] == "active"}
    if not isinstance(extra_values, dict) or not extra_values.keys() <= specs.keys():
        frappe.throw("Недопустимое поле карточки", frappe.PermissionError)
    return {key: parse(_value, specs[key], value) for key, value in extra_values.items()}


def card_values(doc):
    specs = [spec for spec in _fields(doc.doctype) if spec["state"] == "active"]
    values = {}
    for spec in specs:
        key = spec["fieldname"]
        value = doc.get(key)
        if spec["fieldtype"] == "MultiSelect":
            value = json.loads(value or "[]")
        values[key] = value
    return {"extra_fields": specs, "extra_values": values}


def validate(doc, method=None):
    if doc.doctype not in TARGETS:
        return
    # Shared lock allows concurrent business writes while schema updates run exclusively.
    frappe.db.sql("SELECT name FROM tabDocType WHERE name=%s LOCK IN SHARE MODE", (doc.doctype,))
    if frappe.db.sql("SELECT IS_USED_LOCK(%s)", (_lock_name(doc.doctype),))[0][0]:
        frappe.throw("Структура карточки изменяется. Повторите сохранение", SauresConflict)
    before = doc.get_doc_before_save()
    for spec in _fields(doc.doctype, lock=True):
        key = spec["fieldname"]
        df = doc.meta.get_field(key)
        native = _native(spec)
        if not df or df.fieldtype != native["fieldtype"] or (df.options or "") != (native["options"] or ""):
            frappe.throw("Структура карточки изменилась. Обновите страницу", SauresConflict)
        value = parse(_value, spec, doc.get(key))
        if spec["state"] != "active" and value != parse(_value, spec, before.get(key) if before else None):
            frappe.throw("Скрытое поле защищено от изменения", frappe.PermissionError)
        doc.set(key, value)


def _existing(doctype, spec, lock=False):
    key = spec["fieldname"]
    if not key:
        return None
    name = f"{doctype}-{key}"
    old = frappe.get_doc("Custom Field", name, for_update=lock)
    if old.dt != doctype or old.fieldname != key or str(old.modified) != spec["modified"]:
        frappe.throw("Поле изменилось. Обновите настройки", SauresConflict)
    return old


def _preview(doctype, spec, old):
    current = _public(old) if old else None
    if current and current["fieldtype"] != spec["fieldtype"]:
        allowed = {("Data", "Small Text"), ("Data", "Select"), ("Select", "Data"),
                   ("Data", "URL"), ("URL", "Data")}
        if (current["fieldtype"], spec["fieldtype"]) not in allowed:
            frappe.throw("Риск потери данных. Создайте новое поле или выполните отдельную миграцию",
                         frappe.ValidationError)
    if not old:
        total = frappe.db.count(doctype)
        return dict(total=total, missing=total, used=0)
    rows = frappe.db.get_values(doctype, {}, old.fieldname, pluck=True, order_by=None, for_update=True)
    used = 0
    optional = {**spec, "required": False}
    for value in rows:
        if value in (None, "", 0):
            continue
        if parse(_value, optional, value) != value:
            frappe.throw("Изменение исказит сохранённое значение. Создайте новое поле", frappe.ValidationError)
        used += 1
    return dict(total=len(rows), missing=len(rows) - used, used=used)


@frappe.whitelist(methods=["GET", "POST"])
def preview_field(doctype: str, data: dict | str):
    _admin(doctype)
    spec = parse(_spec, data)
    return _preview(doctype, spec, _existing(doctype, spec))


def _layouts(doctype):
    if doctype == "Saures Counterparty":
        return
    specs = [spec for spec in _fields(doctype) if spec["state"] == "active"]
    for kind in ("Quick Entry", "Side Panel", "Data Fields"):
        name = frappe.db.exists("CRM Fields Layout", {"dt": doctype, "type": kind})
        if not name:
            continue
        layout = frappe.get_doc("CRM Fields Layout", name, for_update=True)
        tabs = json.loads(layout.layout)
        groups = [tab["sections"] for tab in tabs] if "sections" in tabs[0] else [tabs]
        for sections in groups:
            sections[:] = [s for s in sections if not s.get("name", "").startswith("saures_cfg_")]
            for section in sections:
                for column in section.get("columns", []):
                    column["fields"] = [f for f in column.get("fields", []) if not (
                        isinstance(f, str) and FIELD_NAME.fullmatch(f))]
        grouped = {}
        for spec in specs:
            grouped.setdefault(spec["section"], []).append(spec["fieldname"])
        for label, keys in grouped.items():
            section_id = "saures_cfg_" + sha256(label.encode()).hexdigest()[:16]
            groups[0].append({"name": section_id, "label": label, "opened": True,
                              "columns": [{"name": section_id + "_col", "fields": keys}]})
        updated = json.dumps(tabs, ensure_ascii=False)
        if updated != layout.layout:
            layout.layout = updated
            layout.save()


@frappe.whitelist(methods=["POST"])
def save_field(doctype: str, data: dict | str):
    _admin(doctype)
    spec = parse(_spec, data)
    _lock_schema(doctype)
    old = _existing(doctype, spec, lock=True)
    stats = _preview(doctype, spec, old)
    if spec["required"] and stats["missing"] and not spec["confirm_missing"] and not (old and old.reqd):
        frappe.throw(f"У {stats['missing']} записей нет значения. Подтвердите обязательность", SauresConflict)
    if any(row["fieldname"] != spec["fieldname"] and row["label"].casefold() == spec["label"].casefold()
           for row in _fields(doctype, lock=True)):
        frappe.throw("Такое поле уже существует", SauresConflict)
    if not old:
        old = frappe.new_doc("Custom Field")
        old.dt = doctype
        old.is_system_generated = 1
        old.fieldname = PREFIX + uuid4().hex
    old.update(_native(spec))
    with internal_write("saures_field_editor"):
        old.save()
    _layouts(doctype)
    return _public(old)


@frappe.whitelist(methods=["POST"])
def delete_field(doctype: str, fieldname: str, modified: str):
    _admin(doctype)
    _lock_schema(doctype)
    old = None
    if FIELD_NAME.fullmatch(fieldname):
        old = _existing(doctype, {"fieldname": fieldname, "modified": modified}, lock=True)
    if not old or not old.read_only:
        frappe.throw("Удалять можно только архивные пользовательские поля", frappe.PermissionError)
    stats = _preview(doctype, _public(old), old)
    if (stats["used"] or (stats["total"] and old.fieldtype in ("Int", "Float", "Check"))
            or any(frappe.db.exists("CRM View Settings", {"dt": doctype, key: ["like", f"%{fieldname}%"]})
                   for key in ("columns", "rows", "filters", "order_by", "kanban_fields", "group_by_settings",
                               "group_by_field", "column_field", "title_field"))
            or frappe.db.exists("CRM Fields Layout", {"dt": doctype, "layout": ["like", f"%{fieldname}%"]})
            or frappe.db.exists("Version", {"ref_doctype": doctype, "data": ["like", f"%{fieldname}%"]})
            or frappe.db.exists("Property Setter", {"doc_type": doctype, "field_name": fieldname})
            or frappe.db.exists("Custom Field", {"dt": doctype, "insert_after": fieldname})):
        frappe.throw("Поле используется. Сохраните его в архиве", SauresConflict)
    with internal_write("saures_field_editor"):
        old.delete()
    _layouts(doctype)
