#!/usr/bin/env bash
# Compare synthetic API load across fresh, equivalent PostgreSQL fixtures.
set -euo pipefail
umask 077

if [[ ${SAURES_LOAD_REHEARSAL:-} != 1 ]]; then
  echo 'Explicit opt-in for a disposable PostgreSQL rehearsal is required' >&2
  exit 1
fi

cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."
test -f dist/api/apps/api/src/main.js
version=$(postgres --version)
[[ $version == 'postgres (PostgreSQL) 16.'* ]]
revision=$(git rev-parse HEAD)
node_version=$(node --version)
work=$(mktemp -d)
cluster=
api=
stop_run() {
  if [[ -n $api ]]; then
    kill -TERM "$api" 2>/dev/null || true
    wait "$api" || true
    api=
  fi
  if [[ -n $cluster ]]; then
    local status
    if pg_ctl -D "$cluster" status >/dev/null 2>&1; then
      pg_ctl -D "$cluster" -m fast -w stop >&2 || return
    else
      status=$?
      [[ $status == 3 ]] || return "$status"
    fi
    cluster=
  fi
}
cleanup() {
  stop_run && rm -rf -- "$work"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
export SAURES_PILOT_DEMO=1 SAURES_MIXED_LOAD=1 SAURES_LOAD_ROUNDS=50
export PILOT_LOAD_PASSWORD
PILOT_LOAD_PASSWORD=$(openssl rand -hex 18)

(cd .. && python -c 'import sys, server; from pathlib import Path; server.DB=Path(sys.argv[1]); server.init(True)' "$work/demo.sqlite3")
python migration/export_demo.py "$work/demo.sqlite3" "$work/demo.sql" >&2
python migration/export_profiles.py "$work/demo.sqlite3" "$work/profiles.sql" >&2
PYTHONPATH=tools python - "$work" <<'PY'
from pathlib import Path
import sys
from build_gate import prepare_atomic_import

work = Path(sys.argv[1])
migrations = Path('migration')
prepare_atomic_import(
    work / 'import.sql', migrations / 'initialize_guard.sql', work / 'demo.sql',
    migrations / 'core.sql', work / 'profiles.sql',
)
PY
python - <<'PY' > "$work/accounts.sql"
from hashlib import scrypt
import os

password = os.environ['PILOT_LOAD_PASSWORD'].encode()
for i in range(1, 26):
    salt = os.urandom(16)
    digest = scrypt(password, salt=salt, n=16384, r=8, p=1).hex()
    actor = 80000 + i
    print(f"INSERT INTO saures_pilot.users(id,name,role,active) VALUES ({actor},'Load manager {i}','manager',1);")
    print(f"INSERT INTO saures_pilot.pilot_credentials(user_id,login,digest) "
          f"VALUES ({actor},'load-manager-{i:02}','{salt.hex()}:{digest}');")
PY

db() {
  env -i PATH="$PATH" LD_LIBRARY_PATH="${LD_LIBRARY_PATH:-}" PGPASSWORD="$PGPASSWORD" PGCONNECT_TIMEOUT=5 \
    psql -X -qAt -h 127.0.0.1 -p 55432 -U saures_demo --no-password -v ON_ERROR_STOP=1 "$@"
}
db_stats() {
  db -d saures_demo -c "SELECT json_build_array(xact_commit,xact_rollback,blks_read,blks_hit)
    FROM pg_stat_database WHERE datname=current_database();"
}
api_stats() {
  python - "$api" <<'PY'
import os
from pathlib import Path
import json
import sys

fields = Path(f'/proc/{sys.argv[1]}/stat').read_text().rsplit(')', 1)[1].split()
print(json.dumps([int(fields[19]), (int(fields[11]) + int(fields[12])) / os.sysconf('SC_CLK_TCK'),
                  int(fields[21]) * os.sysconf('SC_PAGE_SIZE')]))
PY
}

for mode in baseline queue queue baseline; do
  run=$(mktemp -d "$work/run.XXXXXXXX")
  export PGPASSWORD DATABASE_URL
  PGPASSWORD=$(openssl rand -hex 18)
  DATABASE_URL="postgresql://saures_demo:$PGPASSWORD@127.0.0.1:55432/saures_demo?schema=saures_pilot"
  printf '%s\n' "$PGPASSWORD" > "$run/pw"
  initdb -D "$run/data" -U saures_demo --pwfile="$run/pw" --auth=scram-sha-256 --no-locale -E UTF8 > "$run/init.log"
  rm -- "$run/pw"
  cluster="$run/data"
  pg_ctl -D "$cluster" -l "$run/pg.log" -o "-h 127.0.0.1 -p 55432 -c unix_socket_directories=" -w start >&2
  db -d postgres -c 'CREATE DATABASE saures_demo'
  db -d saures_demo --single-transaction -f "$work/import.sql" > "$run/import.log"
  for file in 002_rate_limits.sql 003_restore_fence.sql; do
    db -d saures_demo -f "migration/auth-dev/$file"
  done
  # The initial Auth fence requires an untouched credential inventory.
  db -d saures_demo --single-transaction -f "$work/accounts.sql"
  env -i PATH="$PATH" LD_LIBRARY_PATH="${LD_LIBRARY_PATH:-}" DATABASE_URL="$DATABASE_URL" PYTHONPATH=tools \
    python -c 'import os; from core_migrate import apply; apply(os.environ["DATABASE_URL"])' > "$run/core.log"

  env -i PATH="$PATH" LD_LIBRARY_PATH="${LD_LIBRARY_PATH:-}" LANG=C.UTF-8 TMPDIR="$run" DATABASE_URL="$DATABASE_URL" \
    SAURES_PILOT_DEMO=1 SAURES_SYNTHETIC_OUTBOX=1 node dist/api/apps/api/src/main.js > "$run/api.log" 2>&1 &
  api=$!
  ready=0
  for ((attempt=0; attempt<50; attempt++)); do
    if ! kill -0 "$api" 2>/dev/null; then
      echo 'Synthetic API exited before readiness' >&2
      exit 1
    fi
    if curl --noproxy '*' -fsS --max-time 1 http://127.0.0.1:8790/api/v1/ready > /dev/null 2>&1; then
      ready=1
      break
    fi
    sleep .2
  done
  test "$ready" = 1

  db_stats > "$run/db-before.json"
  api_stats > "$run/api-before.json"
  queue=0
  if [[ $mode == queue ]]; then queue=1; fi
  SAURES_LOAD_OUTBOX=$queue python tests/load_mixed.py > "$run/load.json"
  api_stats > "$run/api-after.json"
  db_stats > "$run/db-after.json"

  prefix=$(python -c 'import json,sys; print(json.load(open(sys.argv[1]))["task_prefix"])' "$run/load.json")
  tally=$(db -d saures_demo -v prefix="$prefix" <<'SQL'
WITH task_counts AS (
  SELECT t.id, t.owner_id, count(a.entity_id) AS audit_rows
  FROM saures_pilot.tasks t LEFT JOIN saures_pilot.pilot_audit a
    ON a.entity_id=t.id AND a.actor_id=t.owner_id AND a.action='task.create'
  WHERE t.title LIKE :'prefix' || '-%'
  GROUP BY t.id,t.owner_id
)
SELECT count(*), count(DISTINCT owner_id), count(*) FILTER (WHERE audit_rows=1)
FROM task_counts;
SQL
)
  test "$tally" = '1250|25|1250'

  python - "$run" "$mode" "$revision" "$version" "$node_version" <<'PY'
import json
from pathlib import Path
import sys

run = Path(sys.argv[1])
read = lambda name: json.loads((run / (name + '.json')).read_text())
result = read('load')
assert result['requests'] == 3750 and result['errors'] == 0
assert ('outbox' in result) == (sys.argv[2] == 'queue')
if 'outbox' in result:
    assert result['outbox']['complete']
api_before, api_after = read('api-before'), read('api-after')
assert api_before[0] == api_after[0] and api_after[1] >= api_before[1]
db_delta = [b - a for a, b in zip(read('db-before'), read('db-after'), strict=True)]
assert min(db_delta) >= 0
result.update(
    mode=sys.argv[2], revision=sys.argv[3], postgres_version=sys.argv[4], node_version=sys.argv[5],
    verified_tasks=1250, verified_owners=25, verified_audit_rows=1250,
    api_cpu_seconds=round(api_after[1] - api_before[1], 3),
    api_rss_bytes_before=api_before[2], api_rss_bytes_after=api_after[2],
    postgres_counters_delta=dict(zip(('commits', 'rollbacks', 'blocks_read', 'blocks_hit'), db_delta)),
)
print(json.dumps(result, sort_keys=True))
PY
  stop_run
done
