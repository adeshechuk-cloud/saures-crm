"""Run on the isolated QA backend using stage6-qa.py as a fixture.

python3 stage10-smtp-race.py | docker exec -i <QA backend> env/bin/python -
"""
from pathlib import Path

if __name__ == "__main__":
    fixture = Path(__file__).with_name("stage6-qa.py").read_text()
    print(fixture.split('if __name__ == "__main__":', 1)[0])
    print(Path(__file__).read_text().split("# SMTP race\n", 1)[1])
    raise SystemExit(0)

# SMTP race
import frappe
from saures_crm import mail, mail_accounts as accounts, mail_transport as transport
from saures_crm.counterparty import api

connect()
try:
    assert not frappe.db.exists("Communication", {"saures_phase": ["in", ["Queued", "Sending"]]})
    main = create_account()["name"]
    person = cp("known" + TAG + DOMAIN, "A")
    with peers() as trust, trust:
        accounts.check(main)
        accounts.toggle(main, 1)
        name = make_draft()["name"]
        mail.send(name)
        frappe.db.commit()
        sent = threading.Event()
        release = threading.Event()
        results = []
        transmit = mail.transmit

        def wait_for_competitor(*args):
            phase = transmit(*args)
            sent.set()
            assert release.wait(30)
            return phase

        def sender():
            connect()
            try:
                results.append(mail.process_queue())
            finally:
                frappe.destroy()

        with patch.object(mail, "transmit", wait_for_competitor):
            thread = threading.Thread(target=sender)
            thread.start()
            try:
                assert sent.wait(30)
                assert frappe.db.get_value("Communication", name, "saures_phase") == "Sending"
                assert mail.process_queue() == 0
                assert len(delivered) == 1
            finally:
                release.set()
                thread.join(30)
        assert not thread.is_alive() and results == [1]
        frappe.db.rollback()
        assert mail.process_queue() == 0
        assert len(delivered) == 1
        assert frappe.db.get_value("Communication", name, "saures_phase") == "Sent"
        assert frappe.db.count("Email Queue", {"communication": name, "status": "Sent"}) == 1
        print("PASS SMTP race: concurrent recovery skipped, one DATA, one Sent")
finally:
    frappe.destroy()
