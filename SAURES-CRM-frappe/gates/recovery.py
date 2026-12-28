"""RES-02 DB-only synthetic PITR drill. No CRM, volume reuse, ports or image pulls."""
import json
import os
from pathlib import Path
import re
import subprocess

DOCKER = ["docker", "--context", "desktop-linux"]
LOCK = Path(__file__).resolve().parents[1] / "infra/.runtime/images.json"

DRILL = r"""
set -euo pipefail
cd /var/lib/mysql
sql() { mariadb --no-defaults --socket=/tmp/db.sock -uroot -NB "$@"; }
start_db() {
    local dir=$1
    shift
    echo "initializing=$dir"
    mkdir "$dir"
    mariadb-install-db --no-defaults --basedir=/usr --datadir="$PWD/$dir" \
        --auth-root-authentication-method=normal --skip-test-db >init.log 2>&1 || {
        cat init.log >&2
        exit 1
    }
    echo "starting=$dir"
    mariadbd --no-defaults --datadir="$PWD/$dir" --socket=/tmp/db.sock \
        --pid-file=/tmp/db.pid --skip-networking --innodb-buffer-pool-size=32M \
        --innodb-log-file-size=16M "$@" >server.log 2>&1 &
    pid=$!
    for i in {1..200}; do
        if sql -e 'SELECT 1' >/dev/null 2>&1; then return; fi
        kill -0 "$pid" 2>/dev/null || break
        sleep 0.1
    done
    cat server.log >&2
    exit 1
}
rows() { sql -e 'SELECT id, amount FROM lab.orders ORDER BY id'; }
start_db source --server-id=1 --log-bin=events --binlog-format=ROW --sync-binlog=1
version=$(sql -e 'SELECT VERSION()')
echo "version=$version"
[[ $version == 11.8.*MariaDB* ]]
sql -e 'CREATE DATABASE lab;
        CREATE TABLE lab.orders(id INT PRIMARY KEY, amount INT NOT NULL) ENGINE=InnoDB;
        INSERT INTO lab.orders VALUES (1,10)'
mariadb-dump --no-defaults --socket=/tmp/db.sock -uroot --single-transaction \
    --master-data=2 --databases lab >full.sql
read -r first from_pos _ < <(sql -e 'SHOW MASTER STATUS')
grep -F "MASTER_LOG_FILE='$first', MASTER_LOG_POS=$from_pos" full.sql
sql -e 'INSERT INTO lab.orders VALUES (2,20); FLUSH BINARY LOGS'
read -r cut _ </proc/uptime
sql -e 'START TRANSACTION; UPDATE lab.orders SET amount=15 WHERE id=1;
        INSERT INTO lab.orders VALUES (3,30); COMMIT'
read -r last stop_pos _ < <(sql -e 'SHOW MASTER STATUS')
[[ $first == events.000001 && $last == events.000002 ]]
echo "target=$last:$stop_pos utc=$(date -u +%FT%T.%NZ)"
rows >target.tsv
[[ $(cat target.tsv) == $'1\t15\n2\t20\n3\t30' ]]
sql -e 'INSERT INTO lab.orders VALUES (4,999); FLUSH BINARY LOGS'
[[ $(sql -e 'SELECT amount FROM lab.orders WHERE id=4') == 999 ]]
cp "source/$first" "source/$last" .
sha256sum full.sql "$first" "$last" target.tsv | tee checksums
# The same integrity check must reject both a gap and a changed byte stream.
mv "$last" intact
if sha256sum -c checksums >/dev/null 2>&1; then exit 1; fi
cp intact "$last"
printf X >>"$last"
if sha256sum -c checksums >/dev/null 2>&1; then exit 1; fi
mv intact "$last"
echo 'missing_segment=rejected damaged_segment=rejected'
read -r outage _ </proc/uptime
sql -e 'SHUTDOWN'
wait "$pid"
sha256sum -c checksums
start_db restored --server-id=2
sql <full.sql
[[ $(rows) == $'1\t10' ]]
mariadb-binlog --no-defaults --verify-binlog-checksum --start-position="$from_pos" \
    --stop-position="$stop_pos" "$first" "$last" | sql
rows >actual.tsv
[[ $(cat actual.tsv) == "$(cat target.tsv)" ]]
read -r ready _ </proc/uptime
sha256sum actual.tsv
echo 'rows=3 excluded_id_4=absent'
awk -v cut="$cut" -v outage="$outage" -v ready="$ready" 'BEGIN {
    printf "db_only_rpo_upper_seconds=%.2f db_only_rto_seconds=%.2f\n", outage-cut, ready-outage
    if (outage < cut || ready < outage || outage-cut > 900 || ready-outage > 7200) exit 1
}'
sql -e 'SHUTDOWN'
wait "$pid"
"""


def main():
    pin = json.loads(LOCK.read_text())["images"]["db"]
    if not re.fullmatch(r"(?:docker.io/library/)?mariadb@sha256:[a-f0-9]{64}", pin):
        raise SystemExit("Expected pinned MariaDB image")
    host = subprocess.check_output(
        DOCKER + ["context", "inspect", "desktop-linux", "--format", "{{.Endpoints.docker.Host}}"],
        text=True, timeout=10).strip()
    sock = Path.home() / ".docker/run/docker.sock"
    if host != f"unix://{sock}" or sock.is_symlink() or not sock.is_socket():
        raise SystemExit("Local macOS Docker Desktop socket required")
    print(f"db_only image={pin} cpus=1 memory=768m network=none", flush=True)
    env = {k: v for k, v in os.environ.items() if not k.startswith("DOCKER_")}
    subprocess.run(["docker", "--host", host,
        "run", "--rm", "--pull", "never", "--network", "none", "--read-only",
        "--cpus", "1", "--memory", "768m", "--memory-swap", "768m", "--pids-limit", "128",
        "--user", "mysql", "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
        "--tmpfs", "/var/lib/mysql:rw,nosuid,nodev,noexec,size=512m,mode=1777",
        "--tmpfs", "/tmp:rw,nosuid,nodev,noexec,size=64m,mode=1777",
        "--entrypoint", "/usr/bin/timeout", pin, "-k", "5", "160", "bash", "-c", DRILL,
    ], env=env, timeout=320, check=True)


if __name__ == "__main__":
    try:
        main()
    except subprocess.TimeoutExpired as error:
        raise SystemExit(f"Docker {error.cmd[3]} timeout after {error.timeout:.0f}s")
    except subprocess.CalledProcessError as error:
        raise SystemExit(f"Docker {error.cmd[3]} failed ({error.returncode})")
