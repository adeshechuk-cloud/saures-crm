"""Synthetic Frappe integration test. Run through stdin in the isolated lab only."""

import json
import sys
from uuid import uuid4

if not __debug__:
    raise RuntimeError("Enable assertions")
sys.path.insert(0, "/isolated")
import ops

ops.verify()
f = ops.connect()
from saures_crm.counterparty import api
from saures_crm.counterparty.conversion import convert_to_deal
from saures_crm.counterparty.validation import BASE_FIELDS
from saures_crm.pipelines import KEY, default_pipeline, first_stage, move

try:
    assert f.local.site == "saures-test.localhost" and f.conf.mute_emails
    tag = uuid4().hex[:6]
    f.set_user("Administrator")
    product = f.get_doc(
        {
            "doctype": "CRM Product",
            "product_code": "QA-" + tag,
            "product_name": "Контроллер " + tag,
            "standard_rate": 6200,
        }
    ).insert()
    assert f.db.get_value("User", "seller@example.com", "enabled")
    roles = f.get_roles("seller@example.com")
    assert (
        "Sales User" in roles
        and "System Manager" not in roles
        and "Sales Manager" not in roles
    )
    f.set_user("seller@example.com")
    payload = dict.fromkeys(BASE_FIELDS, "")
    payload.update(
        display_name="Датчики " + tag,
        legal_name="ООО Датчики " + tag,
        kind="Организация",
        email=tag + "@example.com",
    )
    cp = api.create_counterparty(payload, request_id=str(uuid4()))
    contact = api.create_contact(
        cp["name"],
        "Иван",
        "Тестов",
        "+7000" + str(int(tag, 16)).zfill(8)[-7:],
        tag + "user@example.com",
        request_id=str(uuid4()),
    )
    pipe = default_pipeline("CRM Lead")
    lead = api.create_lead(
        cp["name"],
        "Поставка с учётом скидки",
        first_stage("CRM Lead", pipe),
        contact=contact["name"],
        pipeline=pipe,
        request_id=str(uuid4()),
    )
    l = f.get_doc("CRM Lead", lead["name"])
    l.append(
        "products",
        {
            "product_code": product.name,
            "product_name": product.product_name,
            "qty": 2,
            "rate": 6200,
            "discount_percentage": 10,
        },
    )
    l.save()
    assert l.net_total == 11160, l.net_total
    move(
        "CRM Lead",
        l.name,
        str(l.modified),
        pipe,
        first_stage("CRM Lead", pipe, ("Ongoing",)),
    )
    d = convert_to_deal(l.name)
    assert d == convert_to_deal(l.name, if_converted="Return Existing")
    deal = f.get_doc("CRM Deal", d)
    assert deal.net_total == deal.deal_value == 11160, (deal.net_total, deal.deal_value)
    dest = deal.get(KEY)
    move(
        "CRM Deal", d, str(deal.modified), dest, first_stage("CRM Deal", dest, ("Won",))
    )
    deal.reload()
    assert (
        deal.status == "Won"
        and deal.contact == contact["name"]
        and deal.closed_date
        and deal.lead == l.name
    )
    assert (
        len(deal.products) == 1
        and deal.products[0].qty == 2
        and deal.products[0].rate == 6200
    )
    assert deal.net_total == deal.deal_value == 11160
    result = {
        "deal": d,
        "lead": l.name,
        "amount": deal.net_total,
        "currency": deal.currency,
        "duplicate": False,
        "closed": str(deal.closed_date),
    }
    f.db.savepoint("locked")
    try:
        move("CRM Deal", d, str(deal.modified), dest, first_stage("CRM Deal", dest))
    except api.SauresConflict as e:
        print(type(e).__name__, str(e)[:100])
        f.db.rollback(save_point="locked")
    else:
        raise AssertionError("Closed deal was changed")
    assert f.db.count("CRM Deal", {"lead": l.name}) == 1
    assert (
        deal.custom_saures_counterparty == cp["name"]
        and deal.deal_owner == f.session.user
    )
    deal.reload()
    assert deal.status == "Won" and deal.net_total == 11160
    f.db.rollback()
    assert not f.db.exists("CRM Deal", d)
    print("PASS (rolled back)", json.dumps(result, default=str))
finally:
    f.db.rollback()
    f.destroy()
