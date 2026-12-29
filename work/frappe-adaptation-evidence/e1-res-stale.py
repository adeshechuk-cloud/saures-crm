"""Offline B01 restore generation and launcher checks. Python 3.11+."""
from contextlib import chdir
from datetime import datetime, timedelta
import io
import json
from pathlib import Path
import runpy
import subprocess
import sys
import tarfile
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parents[1] / "SAURES-CRM-frappe/infra")]
import b01
import local

fixture = runpy.run_path(str(HERE / "e1-res-interrupt.py"))
recovery = runpy.run_path(str(HERE / "pre-stage11-recovery.py"))


def restore(folder, config):
    payload = io.BytesIO()
    data = json.dumps(config).encode()
    info = tarfile.TarInfo(recovery["CONFIG"])
    info.size = len(data)
    with tarfile.open(fileobj=payload, mode="w:gz") as tar:
        tar.addfile(info, io.BytesIO(data))
    payload.seek(0)
    path = folder / info.name
    ops = SimpleNamespace(SITES=folder, SITE_DIR=path.parent, dbroot=lambda: None,
                          owner=lambda: "b"*64, site_config=lambda: json.loads(path.read_text()),
                          write_json=lambda p, value: p.write_text(json.dumps(value)))
    with chdir(folder), patch.dict(sys.modules, ops=ops), patch.object(sys, "path", list(sys.path)), \
            patch.object(sys, "stdin", SimpleNamespace(buffer=payload)):
        exec(recovery["RESTORE"], {})
    return ops.site_config()


class RestoreTest(unittest.TestCase):
    def test_stale_messenger_job(self):
        m = fixture["messenger"]()
        m.frappe.conf = dict(saures_local_owner="a"*64, saures_b01=1, saures_messenger_scheduler=1)
        m.frappe.db.get_single_value.return_value = 1
        m.tick()
        old = m.frappe.enqueue.call_args.kwargs["site_id"]
        with TemporaryDirectory() as tmp:
            m.frappe.conf = restore(Path(tmp), m.frappe.conf)
            with self.assertRaisesRegex(RuntimeError, "New destination only"):
                restore(Path(tmp), m.frappe.conf)
        self.assertEqual(m.frappe.conf["saures_local_owner"], "b"*64)
        m.tick()
        new = m.frappe.enqueue.call_args.kwargs["site_id"]
        self.assertNotEqual(new, old)
        # The snapshot contains a reservation but predates the delivery result.
        Doc = fixture["Doc"]
        row = Doc(name="message", direction="out", operation="op-1", status=m.PENDING,
                  stamp=datetime(2026, 12, 29, 10), dialog="dialog", account="account",
                  actor="operator", body="synthetic")
        staged = {}
        m.frappe.session.user = row.actor
        m._dialog = lambda *args: (Doc(name=row.account, channel="Telegram"), Doc(name=row.dialog))
        m.api.parse = lambda fn, value: value
        m.messenger_files.outgoing = lambda *args: None
        m.now_datetime = lambda: row.stamp + timedelta(minutes=6)
        m.frappe.get_all.side_effect = lambda dt, **kw: [row.name] if dt == m.MESSAGE else []
        m._message = lambda name: (None, None, Doc(row))
        m._store = lambda doc: staged.update(doc)
        m.frappe.db.commit.side_effect = lambda: row.update(staged)
        m.process_sync(old)
        m.frappe.get_all.assert_not_called()
        self.assertEqual(staged, {})
        m.frappe.db.commit.assert_not_called()
        m.process_sync(new)
        self.assertEqual(row.status, m.UNKNOWN)
        m.frappe.db.commit.assert_called_once()
        m.frappe.db.rollback.assert_not_called()
        def lookup(dt, filters, field, **kw):
            if not all(row.get(k) == v for k, v in filters.items()):
                return None
            return Doc(row) if kw.get("as_dict") else row.name

        m.frappe.db.get_value = lookup
        m.frappe.get_doc = lambda *args, **kw: Doc(row)
        self.assertEqual(m.send(row.dialog, row.body, row.operation)["status"], m.UNKNOWN)
        self.assertEqual(m.send_status(row.dialog, "missing")["status"], "not_found")
        m.bots.transmit.assert_not_called()
        m.personal.transmit.assert_not_called()

    def test_concurrent_start(self):
        with TemporaryDirectory() as tmp, patch.object(local, "INFRA", Path(tmp).resolve()), \
                patch.object(local, "STATE", Path(tmp).resolve() / "state"):
            def contender():
                return subprocess.check_output([sys.executable, "-B", str(Path(__file__).resolve()),
                                                "--contender", tmp], text=True, timeout=10).strip()

            with local.operation_lock():
                self.assertEqual(contender(), "another local operation is active")
            self.assertEqual(contender(), "reached engine boundary")


if __name__ == "__main__":
    if sys.argv[1:2] == ["--contender"]:
        local.INFRA = Path(sys.argv[2]).resolve()
        local.STATE = local.INFRA / "state"
        sys.argv = ["b01.py", "start", "--image", "sha256:" + "a"*64]
        with patch.object(b01, "Docker", side_effect=local.Blocked("reached engine boundary")):
            try:
                b01.main()
            except local.Blocked as exc:
                print(exc)
    else:
        unittest.main()
