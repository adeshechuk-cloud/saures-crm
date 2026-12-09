#!/bin/sh
# Existing demo only. Never provisions or deletes the database.
set -eu
cd "$(dirname "$0")"
: "${DATABASE_URL:?Set DATABASE_URL for dedicated local demo database}"
[ -f dist/web/index.html ] && [ -f dist/api/apps/api/src/main.js ] || { echo 'Run npm run build first' >&2; exit 1; }
export SAURES_PILOT_DEMO=1 SAURES_PILOT_WEB=1 SAURES_OLLAMA_ENABLED=0
exec node dist/api/apps/api/src/main.js
