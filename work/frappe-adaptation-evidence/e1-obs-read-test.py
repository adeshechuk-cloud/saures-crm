"""Offline regression for the B01 read-only outbox probe. No site or database required."""
from contextlib import redirect_stdout
from datetime import datetime, timedelta
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
import runpy
import sys
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from zoneinfo import ZoneInfo

SOURCE = Path(__file__).with_name("e1-outbox.py")
OWNER = "a" * 64
DB = "saures_test_" + OWNER[:12]
CONFIG = dict(saures_b01=1, mute_emails=1, saures_catalog_test_mode=1, saures_messenger_network=0,
              saures_telephony_network=0, saures_messenger_scheduler=0, saures_local_owner=OWNER,
              db_host="db", db_port=3306, db_name=DB, db_user=DB, db_type="mariadb", db_password="")


def case(label, rows, zone="UTC", expected=0, deny=False, **overrides):
    ops = SimpleNamespace(site_config=lambda: CONFIG | overrides, owner=lambda: OWNER,
                          SITE="saures-test.localhost")
    driver = MagicMock()
    cursor = driver.connect.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value
    cursor.fetchall.side_effect = [rows, [] if zone is None else [(zone,)]]
    log = StringIO()
    with patch.dict(sys.modules, ops=ops, pymysql=driver), patch.object(sys, "argv", [str(SOURCE)]), \
         patch.object(sys, "path", sys.path.copy()), redirect_stdout(log):
        try:
            runpy.run_path(str(SOURCE))
        except (SystemExit, RuntimeError) as exc:
            if expected is None:
                assert str(exc) == "Not a synthetic B01" or str(exc).startswith("Outbox read failed:")
                assert log.getvalue() == ""
            else:
                assert isinstance(exc, SystemExit) and exc.code == 0
                assert expected <= int(log.getvalue()) <= expected + 1
        else:
            raise AssertionError(label)
    if deny:
        driver.connect.assert_not_called()
    else:
        assert driver.connect.call_count == 1
        args = driver.connect.call_args.kwargs
        assert (args["host"], args["database"], args["user"], args["port"]) == ("db", DB, DB, 3306)
        assert (args["connect_timeout"], args["read_timeout"], args["write_timeout"]) == (5, 6, 5)
        commands = [c.args for c in cursor.execute.call_args_list]
        assert commands[0] == ("START TRANSACTION READ ONLY",)
        assert commands[1] == ("SELECT stamp FROM `tabSaures Messenger Message` "
                               "WHERE direction='out' AND status=%s ORDER BY stamp LIMIT 1", ("Отправляется",))
        assert all(sql[0].startswith("SELECT ") for sql in commands[1:])
        assert 2 <= len(commands) <= 3 and (rows or len(commands) == 2)
    return label


def pending(zone, seconds):
    return [(datetime.now(ZoneInfo(zone)).replace(tzinfo=None) - timedelta(seconds=seconds),)]


if __name__ == "__main__":
    if not __debug__ or sys.argv[1:]:
        raise SystemExit("Run without arguments, with assertions")
    checks = [
        case("empty", []),
        case("local_305s", pending("Europe/Moscow", 305), "Europe/Moscow", 305),
        case("fallback_305s", pending("Asia/Kolkata", 305), None, 305),
        case("invalid_zone", pending("UTC", 305), "Invalid/Local", None),
        case("future", pending("UTC", -100), expected=None),
        case("missing_stamp", [(None,)], expected=None),
    ]
    for key, value in dict(db_host="other", db_user="other", db_type="other", saures_messenger_network=1,
                           saures_local_owner="other", saures_b01=0).items():
        checks.append(case("deny_" + key, [], expected=None, deny=True, **{key: value}))
    print(json.dumps(dict(probe_sha256=sha256(SOURCE.read_bytes()).hexdigest(),
                          mode="offline mock database cursor and synthetic site settings",
                          passed=checks, network=False), indent=2))
