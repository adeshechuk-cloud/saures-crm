#!/usr/bin/env bash
set -euo pipefail
d=${SAURES_DEVKIT:-"$HOME/.local/share/saures-devkit"}
export PATH="$d/bin:$PATH" PRE_COMMIT_HOME="$d/pre-commit-cache" RUFF_CACHE_DIR="$d/ruff-cache"
exec "$d/bin/pre-commit" run --config "$(dirname "$0")/pre-commit.yaml" "$@"
