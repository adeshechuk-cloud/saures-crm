"""Gunicorn configuration for the isolated Telegram Business settings check."""
import os
from time import time

import frappe
from saures_crm import bots

assert os.environ["SAURES_SITE"] == "saures-test.localhost"
BOT = 780012
CID = "business-ui-synthetic-2"
TOKEN = str(BOT) + ":" + "T" * 32
USER = "business-ui@example.test"


def exchange(channel, token, method, params):
    if (frappe.local.site != "saures-test.localhost"
            or frappe.conf.saures_local_owner != os.environ["SAURES_OWNER"]
            or frappe.conf.get("saures_catalog_test_mode") != 1
            or not frappe.conf.get("mute_emails") or not frappe.conf.get("disable_scheduler")
            or frappe.conf.get("saures_messenger_network") != 0
            or channel != "Telegram" or token != TOKEN):
        raise bots.Failure("Запрос отклонён", rejected=True)
    if method == "getMe":
        result = dict(id=BOT, is_bot=True, first_name="Synthetic", can_connect_to_business=True)
    elif method == "getBusinessConnection" and params == {"business_connection_id": CID}:
        cursor = frappe.db.get_value("Saures Messenger Account", {"business_id": CID}, "cursor")
        result = dict(id=CID, user=dict(id=803, first_name="Owner", is_bot=False),
                      user_chat_id=803, date=int(time()), is_enabled=cursor != "12",
                      rights=dict(can_reply=cursor != "11"))
    elif method == "getUpdates" and params.get("allowed_updates") == [
            "business_connection", "business_message", "edited_business_message", "deleted_business_messages"]:
        offset = params.get("offset", 10)
        assert offset in (10, 11)
        message = dict(message_id=offset, business_connection_id=CID, date=int(time()),
                       chat=dict(id=901, type="private", first_name="Peer"),
                       text="Synthetic Business " + str(offset),
                       **{"from": dict(id=901, is_bot=False, first_name="Peer")})
        result = [dict(update_id=offset, business_message=message)]
    else:
        raise bots.Failure("Запрос отклонён", rejected=True)
    print("BUSINESS_SIM", method, flush=True)
    return dict(ok=True, result=result)


bots.exchange = exchange
