"""B01-only two-client import. Verify archive conflicts, then roll back the transaction."""
import json
from secrets import token_hex
import sys

sys.path.insert(0, "/opt/saures")
import ops

cfg = ops.site_config()
if not (__debug__ and ops.SITE == "saures-test.localhost" and cfg.get("saures_b01") == 1
        and cfg.get("saures_local_owner") == ops.owner() and cfg.get("mute_emails") == 1
        and cfg.get("saures_catalog_test_mode") == 1 and cfg.get("saures_messenger_network") == 0):
    raise RuntimeError("Require synthetic B01")

frappe = ops.connect()
from saures_crm import client_import as imp, pipelines

prefix = "DEMO-QA11" + token_hex(6)


def synthetic(index):
    ref = prefix + str(index)
    pipe = pipelines.default_pipeline(imp.DEAL)
    source = ref + "src"
    data = dict(display_name=ref, kind="Организация", legal_name=ref, inn="", kpp="", ogrn="",
                city="", phone="", email="")
    deal = dict(id=ref, source=source, project=ref, pipeline=pipe, status=pipelines.first_stage(imp.DEAL, pipe))
    return dict(id=ref, dealer=False, data=data, deals=[deal], contact=dict(first_name=ref))


try:
    inputs = [synthetic(i) for i in range(2)]
    payload = json.dumps(dict(mode="synthetic-demo", clients=inputs))
    preview = imp.preview_import(payload)
    assert [r["action"] for r in preview["rows"]] == ["create"] * 2
    result = imp.apply_import(payload, preview["preview_sha256"])
    first, second = result["created"]
    assert [r["action"] for r in imp.preview_import(payload)["rows"]] == ["unchanged"] * 2
    for batch in (first, second):
        assert {imp.api.CP, "Contact", imp.DEAL} <= {row[0] for row in batch["records"]}
    name, = [name for dt, name, stamp in first["records"] if dt == imp.DEAL]
    deal = frappe.get_doc(imp.DEAL, name)
    deal.custom_saures_description = "QA changed after import"
    deal.save()
    conflict = imp.rollback_import(first["source"])
    assert not conflict["rolled_back"] and conflict["conflicts"]
    assert not imp.archive.archived(imp.DEAL, name)
    assert imp.rollback_import(second["source"])["rolled_back"]
    assert imp.rollback_import(second["source"])["replayed"]
    assert [r["action"] for r in imp.preview_import(payload)["rows"]] == ["unchanged", "rolled_back"]
    print("PASS two-client import, replay, changed deal protected, second archive and replay")
finally:
    frappe.db.rollback()
    assert not frappe.db.count(imp.api.CP, {"display_name": ["like", prefix + "%"]})
    frappe.destroy()
