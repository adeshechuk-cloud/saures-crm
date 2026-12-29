#!/bin/sh
# Only inside a disposable, networkless instance with an empty tmpfs.
set -eu
test "$(id -un)" = mysql
! command -v gosu
test ! -e /var/lib/mysql/mysql
umask 077
private=$(mktemp -d /dev/shm/b01.XXXXXXXX)
export MARIADB_ROOT_PASSWORD_FILE="$private/db-root"
head -c 36 /dev/urandom | base64 > "$MARIADB_ROOT_PASSWORD_FILE"
printf '[client]\nuser=root\npassword=%s\n' "$(cat "$MARIADB_ROOT_PASSWORD_FILE")" > "$private/client"
sql() { mariadb --defaults-extra-file="$private/client" -NB -e "$1"; }
for phase in first second; do
    docker-entrypoint.sh mariadbd --character-set-server=utf8mb4 --collation-server=utf8mb4_unicode_ci \
        --skip-character-set-client-handshake --innodb-snapshot-isolation=OFF \
        --log-bin=b01-bin --binlog-format=ROW --sync-binlog=1 --server-id=11 >"$private/$phase" 2>&1 &
    pid=$!
    for tick in $(seq 1 140); do
        kill -0 "$pid"
        if grep -q 'ready for connections.*' "$private/$phase" && \
            grep -q 'port: 3306' "$private/$phase" && healthcheck.sh --connect --innodb_initialized >/dev/null 2>&1; then break; fi
        sleep 1
    done
    test "$tick" -lt 140
    if test "$phase" = first; then
        sql 'CREATE DATABASE synthetic; CREATE TABLE synthetic.probe(id INT PRIMARY KEY); INSERT INTO synthetic.probe VALUES(1); FLUSH BINARY LOGS;'
    fi
    test "$(sql 'SELECT id FROM synthetic.probe')" = 1
    test "$(sql 'SELECT @@log_bin,@@server_id,@@binlog_format' | tr '\t' ' ')" = '1 11 ROW'
    sql 'SHUTDOWN'
    wait "$pid"
    echo "MariaDB $phase health, committed row, binlog and clean shutdown OK"
done
