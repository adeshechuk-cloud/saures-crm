#!/bin/sh
set -eu
test "$(id -un)" = redis
test ! -e /data/dump.rdb
for phase in first second; do
    redis-server --dir /data --bind 127.0.0.1 >/dev/null &
    pid=$!
    for tick in $(seq 1 30); do
        kill -0 "$pid"
        if test "$(redis-cli ping 2>/dev/null)" = PONG; then break; fi
        sleep 1
    done
    if test "$phase" = first; then
        test "$(redis-cli rpush synthetic:queue task)" = 1
    fi
    test "$(redis-cli lindex synthetic:queue 0)" = task
    redis-cli shutdown save
    wait "$pid"
    test -s /data/dump.rdb
    echo "Redis $phase ping, pending item, RDB and clean shutdown OK"
done
