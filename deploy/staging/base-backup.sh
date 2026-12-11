#!/bin/sh
set -eu
umask 077
[ "$(id -u)" -ne 0 ] || exit 1
export PGPASSWORD="$(cat /run/secrets/db_backup)"
target="$(mktemp -d /archive/base/incoming.XXXXXXXX)"
trap 'rm -rf "$target"' EXIT
pg_basebackup -h 172.30.241.2 -U saures_stage_backup --no-password \
  --wal-method=stream --checkpoint=fast --pgdata="$target"
pg_verifybackup "$target"
name="$(date -u +%Y%m%dT%H%M%SZ)-${target##*.}"
mv "$target" "/archive/base/$name"
trap - EXIT
printf '%s\n' "$name"
