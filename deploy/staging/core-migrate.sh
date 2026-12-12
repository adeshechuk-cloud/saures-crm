#!/bin/sh
set -eu
export PGPASSWORD="$(cat /run/secrets/db_migrator)"
export PGCONNECT_TIMEOUT=5 PGCLIENTENCODING=UTF8
exec psql -X --no-password -v ON_ERROR_STOP=1 -h 172.30.241.2 -p 5432 \
  -U saures_stage_migrator -d saures_demo -f /opt/saures/core-stage.sql
