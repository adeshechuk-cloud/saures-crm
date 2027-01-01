#!/usr/bin/env bash
set -euo pipefail
umask 077
root=$(git rev-parse --show-toplevel)
cd "$root"
git status -sb
test "$(git branch --show-current)" = dev/frappe-crm
test -f SAURES-CRM-frappe/app/saures_crm/pyproject.toml
for tool in git python3.12 node npm docker uv curl rg jq chromium java; do
    command -v "$tool"
done
docker version --format '{{.Server.Version}}'
docker compose version
docker buildx version
df -h .
d=${SAURES_DEVKIT:-"$HOME/.local/share/saures-devkit"}
d=$(realpath -m "$d")
case "$d/" in "$root/"*) echo 'Комплект должен находиться вне репозитория' >&2; exit 1;; esac
mkdir -p "$d"/{bin,config,logs,graph,checks,backups,reports}
export UV_CACHE_DIR="$d/uv-cache" npm_config_cache="$d/npm-cache"
kit=$root/tools/codex/devkit
cd "$d"
test -x venv/bin/python || python3.12 -m venv venv
uv pip install --python venv/bin/python --only-binary=:all: -r "$kit/devkit.lock"
uv pip install --python venv/bin/python --only-binary=:all: openpyxl==3.1.5 et-xmlfile==2.0.0
if [ ! -d ponytail ]; then
    git clone --quiet --depth 1 --branch v5.4.0 https://github.com/DietrichGebert/ponytail.git ponytail
fi
test "$(git -C ponytail rev-parse HEAD)" = 4b36f09c2754e7663f93afe1ee8b79b684e59356
git -C ponytail diff --quiet HEAD -- skills/ponytail/SKILL.md
test -f ponytail/skills/ponytail/SKILL.md
if [[ ${1:-} == --full ]]; then
    test -x python/bin/python3 || bash "$kit/python.sh"
    test "$(python/bin/python3 -V)" = 'Python 3.14.11'
    uv pip install --python python/bin/python3 --only-binary=:all: openpyxl==3.1.5 et-xmlfile==2.0.0
    test -x serena-env/bin/python || uv venv --python 3.12 serena-env
    uv pip install --python serena-env/bin/python -r "$kit/serena.lock"
    mkdir -p cli
    cp "$kit"/package*.json cli/
    npm ci --prefix cli --ignore-scripts --no-audit --no-fund
    if ! sha256sum --quiet -c "$kit/bin.sha256"; then bash "$kit/binaries.sh"; fi
    sha256sum -c "$kit/bin.sha256"
    bash "$kit/nginx.sh"
    SAURES_DEVKIT="$d" bash "$kit/quality.sh"
    test -f wiremock.jar || curl -fsSLo wiremock.jar https://repo.maven.apache.org/maven2/org/wiremock/wiremock-standalone/3.13.1/wiremock-standalone-3.13.1.jar
    echo 'bdf4c705e7fd61c778e59a19f75396eac4520efeabfac97643a53979bd4d5716  wiremock.jar' | sha256sum -c -
fi
{
    git -C "$root" rev-parse HEAD
    git --version
    venv/bin/python -V
    venv/bin/graphify --version
    git -C ponytail rev-parse HEAD
    node -v
    docker --version
} > config/environment.txt
cat config/environment.txt
