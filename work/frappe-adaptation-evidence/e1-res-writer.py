"""RES-02. Test MariaDB write revocation only on a fresh, disconnected tmpfs."""
import json
from pathlib import Path
import sys

PROFILE = Path(__file__).resolve().parents[2] / "SAURES-CRM-frappe"
sys.path[:0] = [str(PROFILE / "infra"), str(PROFILE / "gates")]
import b01
import local
import recovery


# Reuse the DB-only PITR drill's setup. No mounts, accounts or data from the site.
SETUP, marker, _ = recovery.DRILL.partition("rows() {")
if not marker or "start_db()" not in SETUP:
    raise RuntimeError("Review DB test setup after changes to the PITR drill")

PROBE = r"""
set -euo pipefail
writer() { mariadb --no-defaults --socket=/tmp/db.sock --skip-reconnect -NB -u"$1" -e "$2"; }
check_old() {
    [[ $(writer retired 'SELECT COUNT(*) FROM lab.events') == "$1" ]] || exit 1
    if writer retired 'INSERT INTO lab.events VALUES (9)' 2>denial; then exit 1; fi
    grep -q '^ERROR 1142 .*INSERT command denied' denial
}
start_db generation
sql -e "CREATE DATABASE lab;
    CREATE TABLE lab.events(id INT PRIMARY KEY) ENGINE=InnoDB;
    CREATE USER retired@localhost, active@localhost;
    GRANT SELECT, INSERT ON lab.events TO retired@localhost;
    GRANT SELECT ON lab.events TO active@localhost"
writer retired 'INSERT INTO lab.events VALUES (1)'
# Leave an uncommitted write in flight. A privilege change alone cannot undo it.
mkfifo pending
mariadb --no-defaults --socket=/tmp/db.sock --skip-reconnect -NB -uretired \
    <pending >session.log 2>&1 &
client=$!
exec 3>pending
echo "START TRANSACTION; INSERT INTO lab.events VALUES (2); SELECT GET_LOCK('held',0);" >&3
for i in {1..100}; do
    id=$(sql -e "SELECT IS_USED_LOCK('held')")
    if [[ $id =~ ^[1-9][0-9]*$ ]]; then break; fi
    sleep 0.1
done
[[ $id =~ ^[1-9][0-9]*$ ]] || exit 1
[[ $(sql -e "SELECT USER FROM information_schema.PROCESSLIST WHERE ID=$id") == retired ]] || exit 1
# GET_LOCK only establishes ordering. Verify the live transaction separately.
for i in {1..50}; do
    modified=$(sql -e "SELECT trx_rows_modified FROM information_schema.INNODB_TRX
        WHERE trx_mysql_thread_id=$id AND trx_state='RUNNING'")
    if [[ $modified == 1 ]]; then break; fi
    sleep 0.1
done
[[ $modified == 1 ]] || exit 1
[[ $(sql -e 'SELECT GROUP_CONCAT(id ORDER BY id) FROM lab.events') == 1 ]] || exit 1
sql -e "REVOKE INSERT ON lab.events FROM retired@localhost; KILL CONNECTION $id"
# Keep the client input open until the server has actually fenced the session.
for i in {1..50}; do
    closed=$(sql -e "SELECT IS_USED_LOCK('held') IS NULL AND
        NOT EXISTS (SELECT 1 FROM information_schema.PROCESSLIST WHERE ID=$id)")
    if [[ $closed == 1 ]]; then break; fi
    sleep 0.1
done
[[ $closed == 1 ]] || exit 1
exec 3>&-
wait "$client" || true
[[ $(sql -e "SELECT COUNT(*) FROM information_schema.PROCESSLIST WHERE USER='retired'") == 0 ]] || exit 1
check_old 1
sql -e 'GRANT INSERT ON lab.events TO active@localhost'
writer active 'INSERT INTO lab.events VALUES (3)'
check_old 2
sql -e 'SHUTDOWN'
wait "$pid"
mariadbd --no-defaults --datadir="$PWD/generation" --socket=/tmp/db.sock \
    --pid-file=/tmp/db.pid --skip-networking --innodb-buffer-pool-size=32M \
    --innodb-log-file-size=16M >restart.log 2>&1 &
pid=$!
for i in {1..200}; do
    if sql -e 'SELECT 1' >/dev/null 2>&1; then break; fi
    sleep 0.1
done
check_old 2
writer active 'INSERT INTO lab.events VALUES (4)'
[[ $(sql -e 'SELECT GROUP_CONCAT(id ORDER BY id) FROM lab.events') == 1,3,4 ]] || exit 1
sql -e 'SHUTDOWN'
wait "$pid"
echo 'write test complete'
"""


def main():
    engine = local.Docker()
    out = engine.call(
        "run", "--rm", "--pull", "never", "--platform", "linux/amd64", "--network", "none",
        "--read-only", "--cpus", "1", "--memory", "768m", "--memory-swap", "768m",
        "--pids-limit", "128", "--user", "mysql", "--cap-drop", "ALL",
        "--security-opt", "no-new-privileges",
        "--tmpfs", "/var/lib/mysql:rw,nosuid,nodev,noexec,size=512m,mode=1777",
        "--tmpfs", "/tmp:rw,nosuid,nodev,noexec,size=64m,mode=1777",
        "--entrypoint", "/usr/bin/timeout", b01.DB, "-k", "5", "160", "bash", "-c",
        SETUP + PROBE, timeout=320)
    if out.splitlines()[-1:] != ["write test complete"]:
        raise ValueError("Incomplete write test")
    print(json.dumps(dict(image=b01.DB, network="none", storage="tmpfs", old_session_terminated=True,
                          uncommitted_insert_rolled_back=True, old_read_allowed=True,
                          modified_rows_in_flight=1, visible_before_kill=[1], closed_before_eof=True,
                          insert_denied_1142=["before_grant", "after_grant", "after_restart"],
                          final_ids=[1, 3, 4], scope="two local accounts on one disposable DB"), indent=2))


if __name__ == "__main__":
    main()
