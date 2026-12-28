import os,frappe
frappe.init('saures-test.localhost',sites_path='sites')
frappe.connect()
assert frappe.conf.saures_local_owner==os.environ['SAURES_OWNER']
assert frappe.conf.saures_catalog_test_mode and not frappe.conf.saures_messenger_network
frappe.set_user("Administrator")
from saures_crm import messenger as m
account=frappe.db.get_value(m.ACCOUNT,{"business_id":"business-ui-synthetic-2"},"name")
assert account
doc=m._account(account)
assert doc.channel=="Telegram" and doc.employee=="business-ui@example.test"
assert doc.external_id=="780012" and doc.business_user=="803"
assert not doc.enabled and not doc.verified and not doc.business_reply and not doc.token
assert not frappe.db.exists("__Auth",{"doctype":m.ACCOUNT,"name":account,"fieldname":"token"})
assert doc.cursor=="12" and doc.synced
assert frappe.db.count(m.DIALOG,{"account":account})==1
rows=frappe.get_all(m.MESSAGE,filters={"account":account},fields=["direction","external_id","body"], order_by="external_id")
assert [(row.direction,row.external_id,row.body) for row in rows]==[("in",str(i),"Synthetic Business "+str(i)) for i in (10,11)]
frappe.set_user("business-ui@example.test")
public=m.accounts()
assert len(public)>=1 and all(p["channel"]==m.BUSINESS and "business_id" not in p and "token" not in p for p in public)
try:
    m.check(account)
except frappe.PermissionError:
    pass
else:
    raise AssertionError("Missing admin gate")
print("PASS database: cursor 12, 2 incoming, 1 dialog, token removed, staff denied")
frappe.destroy()