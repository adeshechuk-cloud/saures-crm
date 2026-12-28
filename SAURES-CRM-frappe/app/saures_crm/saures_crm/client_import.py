"""Synthetic, manager-only batch. Frappe Data Import commits individual rows."""
from decimal import Decimal
from hashlib import sha256
import json
import re
from uuid import NAMESPACE_URL, uuid5

import frappe

from .counterparty import api, archive
from .counterparty.install import synthetic_site
from .fields import accepted_values, list_fields
from .counterparty.validation import counterparty_data, clean, multiline
from .catalog_import.tables import unique_keys
from .catalog_import.line_policy import TYPE
from .pipelines import PIPE, KEY, ARCHIVE, OPEN, admin
from .tasks import KEY as TASK_KEY, insert as insert_task

DEAL = "CRM Deal"
BATCH = "custom_saures_batch"
DEALER = re.compile(r"дилер|партн[её]р|dealer|partner|reseller", re.I)


def require(ok, message):
    if not ok:
        frappe.throw(message, frappe.ValidationError)


def identifier(value):
    require(isinstance(value, str) and re.fullmatch(r"DEMO-[A-Za-z0-9_-]{1,64}", value), "Synthetic ID required")
    return value


def key(*parts):
    return str(uuid5(NAMESPACE_URL, "saures:client:" + json.dumps(parts)))


def load(content):
    require(isinstance(content, str) and 0 < len(content.encode()) <= 512 * 1024, "Invalid file size")
    data = api.parse(json.loads, content, object_pairs_hook=unique_keys)
    require(isinstance(data, dict) and set(data) == {"mode", "clients"} and data["mode"] == "synthetic-demo"
            and isinstance(data["clients"], list) and 0 < len(data["clients"]) <= 100, "Invalid client batch")
    return data["clients"]


def field(obj, name):
    return api.parse(clean, obj.get(name), name, mandatory=True)


def identities(data, seen, ref):
    for fieldname in ("inn", "ogrn", "phone", "email", "legal_name"):
        value = data.get(fieldname, "").casefold()
        if not value:
            continue
        if fieldname == "phone":
            value = re.sub(r"\D", "", value)
            if len(value) == 11 and value.startswith("8"):
                value = "7" + value[1:]
        key = (fieldname, value)
        require(key not in seen or seen[key] == ref, "Duplicate client identifier")
        seen[key] = ref


def extra(doctype, row, schema):
    values = accepted_values(doctype, row.get("extra_values"))
    require(all(not spec["required"] or spec["fieldname"] in values for spec in schema[doctype]),
            "Missing required custom field")
    return values


def validate(client, seen, lock, schema):
    require(isinstance(client, dict) and set(client) <= {"id", "dealer", "data", "contact", "deals", "extra_values", "contact_values"}
            and client.get("dealer") is False and not DEALER.search(json.dumps({k: v for k, v in client.items() if k != "dealer"}, ensure_ascii=False)),
            "Dealer or unclassified project")
    ref = identifier(client.get("id"))
    cp = api.parse(counterparty_data, client.get("data"))
    require(cp["display_name"].startswith("DEMO-") and not cp.get("primary_contact")
            and not cp.get("website") and not cp.get("responsible"), "Synthetic client only")
    api.check_links(cp)
    extra(api.CP, client, schema)
    if cp["kind"] == "Физлицо":
        extra("Contact", {"extra_values": client.get("contact_values")}, schema)
    else:
        require(not client.get("contact_values"), "Use the contact record")
    require(ref not in seen, "Duplicate source")
    seen[ref] = ref
    identities(cp, seen, ref)
    contact = client.get("contact")
    if contact is not None:
        require(cp["kind"] != "Физлицо" and isinstance(contact, dict)
                and set(contact) <= {"first_name", "last_name", "phone", "email", "designation", "extra_values"}
                and field(contact, "first_name").startswith("DEMO-"), "Invalid contact")
        extra("Contact", contact, schema)
        for k, value in contact.items():
            if k == "extra_values":
                continue
            api.parse(clean, value, k)
        identities(contact, seen, ref)
    deals = client.get("deals")
    require(isinstance(deals, list) and 0 < len(deals) <= 20, "Missing projects")
    for deal in deals:
        require(isinstance(deal, dict) and set(deal) <= {"id", "source", "project", "status", "pipeline",
                "description", "tasks", "products", "extra_values"}, "Invalid deal")
        extra(DEAL, deal, schema)
        project = identifier(deal.get("id"))
        # Normalize the comparison key only. Receipts and exact replay hash the original input.
        source = identifier(deal.get("source")).casefold()
        require(("source", source) not in seen and ref in seen.get(("existing_source", source), {ref}),
                "Duplicate project source")
        seen["source", source] = ref
        require((ref, project) not in seen and field(deal, "project").startswith("DEMO-"), "Duplicate project")
        seen[ref, project] = ref
        api.parse(multiline, deal.get("description", ""), "description")
        pipeline = frappe.get_doc(PIPE, field(deal, "pipeline"), for_update=lock)
        pipeline.check_permission("read")
        status = frappe.get_doc(DEAL + " Status", field(deal, "status"), for_update=lock)
        status.check_permission("read")
        require(pipeline.active and pipeline.kind == DEAL and not DEALER.search(pipeline.title)
                and status.get(KEY) == pipeline.name and status.type in OPEN and not status.get(ARCHIVE),
                "Invalid pipeline or stage")
        yield (pipeline.modified, status.modified)
        products = deal.get("products", [])
        require(isinstance(products, list) and len(products) <= 50, "Invalid products")
        for item in products:
            require(isinstance(item, dict) and set(item) == {"product_code", "qty", "rate", "discount_percentage"}
                    and all(type(item[k]) in (float, int) for k in ("qty", "rate", "discount_percentage"))
                    and 0 < item["qty"] <= 100000 and 0 < item["rate"] <= 10**9
                    and 0 <= item["discount_percentage"] <= 100, "Invalid product line")
            require(all(Decimal(str(item[k])) == round(Decimal(str(item[k])), 2)
                        for k in ("qty", "rate", "discount_percentage")), "Product precision")
            product = frappe.get_doc("CRM Product", field(item, "product_code"), for_update=lock)
            product.check_permission("read")
            require(not product.disabled, "Inactive product")
            yield product.modified
        tasks = deal.get("tasks", [])
        require(isinstance(tasks, list) and len(tasks) <= 20, "Invalid tasks")
        for task in tasks:
            require(isinstance(task, dict) and set(task) <= {"id", "title", "assigned_to", "due_date", "pending"}
                    and task.get("pending") is True and field(task, "title").startswith("DEMO-"), "Unconfirmed task")
            action = (ref, project, identifier(task.get("id")))
            require(action not in seen, "Duplicate action")
            seen[action] = ref
            if "assigned_to" in task:
                user = field(task, "assigned_to")
                api.check_staff(user)
                yield frappe.db.get_value("User", user, "modified", for_update=lock)
            if "due_date" in task:
                from datetime import date
                day = field(task, "due_date")
                require(api.parse(date.fromisoformat, day).isoformat() == day, "Invalid due date")


def require_import_admin():
    if not synthetic_site(frappe.local.site, frappe.conf):
        frappe.throw("Client import requires the synthetic site", frappe.PermissionError)
    admin()


def plan(content, lock=False):
    require_import_admin()
    # Creation receipts are owner-scoped for managers. Only the administrator
    # can check every existing source before committing a linked batch.
    if frappe.session.user != "Administrator":
        frappe.throw("Administrator required for cross-owner duplicate checks", frappe.PermissionError)
    clients = load(content)
    if lock:
        frappe.db.get_value("DocType", api.CP, "name", for_update=True)
    for dt in (api.CP, DEAL, "Contact", "CRM Task", api.CREATION_RECEIPT):
        api.require_permission(dt, "read")
        api.require_permission(dt, "create")
    schema = {dt: list_fields(dt) for dt in (api.CP, DEAL, "Contact")}
    seen, rows = {}, []
    currency = frappe.db.get_single_value("FCRM Settings", "currency")
    for dt, fieldname in (("Contact Email", "email_id"), ("Contact Phone", "phone")):
        for entry in frappe.get_list(dt, fields=[fieldname], parent_doctype="Contact", limit_page_length=0):
            value = entry.get(fieldname)
            if value:
                if fieldname == "phone":
                    value = re.sub(r"\D", "", value)
                    if len(value) == 11 and value.startswith("8"):
                        value = "7" + value[1:]
                seen["existing", "phone" if fieldname == "phone" else "email", value.casefold()] = True

    # A consistent read may predate the wait on the DocType lock. Apply must read
    # the latest committed receipts, including the originals of rolled-back batches.
    filters = {"target_doctype": api.CP, BATCH: ["is", "set"]}
    if lock:
        receipts = frappe.db.get_values(api.CREATION_RECEIPT, filters, [BATCH], as_dict=True,
                                        order_by="name asc", for_update=True)
    else:
        receipts = frappe.get_list(api.CREATION_RECEIPT, filters=filters, fields=[BATCH], limit_page_length=0)
    for existing in receipts:
        batch = json.loads(existing[BATCH])
        if "rollback" in batch:
            continue
        for _, source in batch["projects"]:
            seen.setdefault(("existing_source", source.casefold()), set()).add(batch["source"])
    for client in clients:
        state = list(validate(client, seen, lock, schema))
        ref = client["id"]
        digest = sha256(json.dumps(client, sort_keys=True).encode()).hexdigest()
        receipt = frappe.db.get_value(api.CREATION_RECEIPT, key(ref), "name", for_update=lock)
        if receipt:
            doc = frappe.get_doc(api.CREATION_RECEIPT, receipt, for_update=lock)
            doc.check_permission("read")
            require(doc.intent_hash == digest and doc.target_doctype == api.CP, "Changed source")
            if archive.archived(api.CP, doc.target_name, lock=lock):
                action = "rolled_back"
            else:
                api.get_cp(doc.target_name, lock=lock)
                action = "unchanged"
        else:
            duplicate = any(owner == ref and isinstance(k, tuple) and ("existing", *k) in seen
                            for k, owner in seen.items())
            action = "conflict" if duplicate or api.duplicates(counterparty_data(client["data"]), 0) else "create"
        rows.append(dict(id=ref, action=action, digest=digest, revisions=list(map(str, state))))
    preview = sha256(json.dumps([frappe.session.user, currency, schema, rows], sort_keys=True).encode()).hexdigest()
    return clients, {"rows": rows, "preview_sha256": preview}


@frappe.whitelist(methods=["POST"])
def preview_import(content: str):
    return plan(content)[1]


def create(client, digest):
    ref = client["id"]
    require(not frappe.db.get_value(api.CREATION_RECEIPT, key(ref, "cp"), "name", for_update=True),
            "Existing counterparty receipt")
    cp = api.create_counterparty(client["data"], request_id=key(ref, "cp"), extra_values=client.get("extra_values"),
                                 contact_values=client.get("contact_values"))
    require(not cp.get("conflict"), "Concurrent duplicate")
    contact = cp.get("native_contact")
    if client.get("contact"):
        person = client["contact"]
        contact = api.create_contact(cp["name"], request_id=key(ref, "contact"), extra_values=person.get("extra_values"),
                                     **{k: person.get(k, "") for k in ("first_name", "last_name", "phone", "email", "designation")})["name"]
    records = [(api.CP, cp["name"])]
    if contact:
        records.append(("Contact", contact))
    if cp.get("native_organization"):
        records.append(("CRM Organization", cp["native_organization"]))
    for deal in client["deals"]:
        fields = api.deal_fields(api.get_cp(cp["name"], write=True), deal["status"], frappe.session.user, contact)
        fields.update(accepted_values(DEAL, deal.get("extra_values")))
        products = []
        for item in deal.get("products", []):
            product = frappe.get_doc("CRM Product", item["product_code"], for_update=True)
            product.check_permission("read")
            products.append(dict(item, product_name=product.product_name, **{TYPE: "Индивидуальная"}))
        fields.update(custom_saures_project=deal["project"], custom_saures_description=deal.get("description", ""),
                      custom_saures_pipeline=deal["pipeline"], currency=frappe.db.get_single_value("FCRM Settings", "currency"),
                      source=cp.get("source"), products=products)
        doc = frappe.get_doc(fields).insert()
        for row, source in zip(doc.products, deal.get("products", []), strict=True):
            require(all(Decimal(str(row.get(k))) == Decimal(str(source[k]))
                        for k in ("qty", "rate", "discount_percentage")), "Stored product differs from source")
        records.append((DEAL, doc.name))
        for task in deal.get("tasks", []):
            result = insert_task(dict(doctype="CRM Task", title=task["title"], reference_doctype=DEAL,
                                      reference_docname=doc.name, assigned_to=task.get("assigned_to"),
                                      due_date=task.get("due_date"), all_day=int(bool(task.get("due_date"))),
                                      status="Todo", priority="Medium", **{TASK_KEY: key(ref, deal["id"], task["id"])}))
            records.append(("CRM Task", result["name"]))
    batch = {"version": 2, "source": ref, "projects": [(d["id"], d["source"]) for d in client["deals"]],
             "records": [(dt, name, str(frappe.db.get_value(dt, name, "modified"))) for dt, name in records]}
    batch["snapshot"] = archive.snapshot(batch["records"])
    with api.internal_write("saures_creation"):
        frappe.get_doc(dict(doctype=api.CREATION_RECEIPT, request_id=key(ref), intent_hash=digest,
                            target_doctype=api.CP, target_name=cp["name"], **{BATCH: json.dumps(batch)})).insert()
    return batch


@frappe.whitelist(methods=["POST"])
def apply_import(content: str, preview_sha256: str):
    clients, result = plan(content, lock=True)
    require(result["preview_sha256"] == preview_sha256, "Stale preview")
    require(not any(row["action"] == "conflict" for row in result["rows"]), "Resolve duplicates first")
    result["created"] = [create(client, row["digest"]) for client, row in zip(clients, result["rows"])
                         if row["action"] == "create"]
    return result


@frappe.whitelist(methods=["POST"])
def rollback_import(source_id: str):
    require_import_admin()
    if frappe.session.user != "Administrator":
        frappe.throw("Administrator required", frappe.PermissionError)
    ref = identifier(source_id)
    frappe.db.get_value("DocType", api.CP, "name", for_update=True)
    receipt = frappe.get_doc(api.CREATION_RECEIPT, key(ref), for_update=True)
    receipt.check_permission("read")
    require(receipt.owner == frappe.session.user and receipt.target_doctype == api.CP and receipt.get(BATCH),
            "Invalid batch")
    batch = json.loads(receipt.get(BATCH))
    require(batch.get("source") == ref and batch["records"][0][:2] == [api.CP, receipt.target_name], "Invalid receipt")
    operation = archive.marker(api.CP, receipt.target_name)
    if archive.archived(api.CP, receipt.target_name, lock=True):
        return {"rolled_back": True, "conflicts": [], "operation_id": operation, "replayed": True}
    if batch.get("version") != 2:
        return {"rolled_back": False, "conflicts": [{"reason": "legacy"}]}
    records = batch["records"]
    conflicts = []
    for dt, name, modified in records:
        doc = frappe.get_doc(dt, name, for_update=True)
        doc.check_permission("write")
        if str(doc.modified) != modified:
            conflicts.append({"doctype": dt, "name": name, "reason": "modified"})
    current = archive.snapshot(records)
    for field in sorted(current.keys() | batch["snapshot"].keys()):
        if current.get(field) != batch["snapshot"].get(field):
            conflicts.append({"record": field, "reason": "changed" if field.split("/")[0] in archive.RECORDS else "linked"})
    if conflicts:
        return {"rolled_back": False, "conflicts": conflicts}
    for dt, name, _ in records:
        if dt == "CRM Task":
            task = frappe.get_doc(dt, name, for_update=True)
            task.status = "Canceled"
            task.save()
    with api.internal_write("saures_creation"):
        for dt, name, _ in records:
            note = {"rollback": operation, "source": ref, "receipt": receipt.name}
            frappe.get_doc(dict(doctype=api.CREATION_RECEIPT, request_id=archive.marker(dt, name),
                                intent_hash=receipt.intent_hash, target_doctype=dt, target_name=str(name),
                                **{BATCH: json.dumps(note)})).insert()
    return {"rolled_back": True, "conflicts": [], "operation_id": operation, "replayed": False}
