"""FR-03-01. Default is offline. Pass --b01 on stdin inside the verified B01 backend only."""
import os
from pathlib import Path
import re
import secrets
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

if not __debug__ or sys.argv[1:] not in ([], ["--b01"]):
    raise SystemExit("Assertions required. Expected no arguments or --b01")
if sys.argv[1:]:
    sys.path.insert(0, "/opt/saures")
import ops


def refuses_repeat():
    # Stop unconditionally before credentials, DB or installation if the guard regresses.
    with patch.object(ops, "dbroot", side_effect=AssertionError("Reached DB setup")) as root:
        try:
            ops.init_site(secrets.token_urlsafe(32))
        except RuntimeError as exc:
            assert str(exc) == "site exists; no reset/adoption"
        else:
            raise AssertionError("Repeated initialization accepted")
        root.assert_not_called()


def offline():
    import b01
    with TemporaryDirectory() as tmp:
        directory = Path(tmp)
        previous = os.umask(0o077)
        try:
            with (patch.object(b01.local, "port_free"), patch.object(b01, "certificate"),
                  patch.object(b01.local, "new_record", return_value={"project": "offline"}),
                  patch.object(b01.local, "bootstrap_db") as db, patch.object(b01.local, "ops") as install):
                issued = set()
                for run in ("one", "two"):
                    folder = directory / run
                    engine = SimpleNamespace(directory=folder)
                    b01.provision(engine, {})
                    value = (folder / "admin").read_bytes()
                    assert re.fullmatch(rb"[A-Za-z0-9_-]{43}", value)
                    assert (folder / "admin").stat().st_mode & 0o777 == 0o600
                    assert install.call_args.args[-2:] == ("init", value)
                    issued.add(value)
                    try:
                        b01.provision(engine, {})
                    except FileExistsError:
                        pass
                    else:
                        raise AssertionError("Existing B01 was adopted")
                    assert (folder / "admin").read_bytes() == value
                assert len(issued) == db.call_count == install.call_count == 2
        finally:
            os.umask(previous)
        with patch.object(ops, "SITE_DIR", directory / "one"):
            refuses_repeat()
        (directory / "link").symlink_to(directory / "absent")
        with patch.object(ops, "SITE_DIR", directory / "link"):
            refuses_repeat()
    print("PASS separate fresh credentials, private files, no repeat, dangling link refused")


def backend():
    cfg = ops.site_config()
    assert ops.SITE == "saures-test.localhost" and cfg["saures_local_owner"] == ops.owner()
    assert cfg["saures_b01"] == cfg["mute_emails"] == cfg["saures_catalog_test_mode"] == 1
    assert cfg["saures_messenger_network"] == cfg["saures_telephony_network"] == 0
    assert ops.SITE_DIR.is_dir() and not ops.SITE_DIR.is_symlink()
    refuses_repeat()
    assert ops.site_config() == cfg
    print("PASS existing B01 site refused before DB setup, configuration unchanged")


if sys.argv[1:]:
    backend()
else:
    offline()
