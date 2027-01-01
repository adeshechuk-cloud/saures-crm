#!/usr/bin/env bash
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"
git status -sb
git rev-parse HEAD
df -h .
for tool in git python3 docker node graphify codex; do
    command -v "$tool" || echo "Не найден в PATH: $tool"
done
if command -v docker >/dev/null; then
    docker ps --format '{{.Names}} {{.Status}}'
    docker system df
fi
git diff --check HEAD
