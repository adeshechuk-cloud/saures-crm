#!/usr/bin/env bash
set -euo pipefail
cd "$(git rev-parse --show-toplevel)/SAURES-CRM-frappe/infra"
df -h . /tmp /dev/shm
docker version --format '{{.Server.Version}}'
docker buildx version
docker info --format '{{.Driver}}'
for file in build_image.py canonical_image.py local.py; do
    test -f "$file" || { echo "BLOCKED: отсутствует $file" >&2; exit 2; }
done
python3 -B -c 'import local; print(len(local.input_files()), local.source_hash())'
args=(--repeat)
if [[ ${SAURES_USE_FLAT_BASE:-0} == 1 ]]; then
    actual=$(docker image inspect saures-crm-base:c27868f8 --format '{{.Id}} {{len .RootFS.Layers}}')
    test "$actual" = 'sha256:23bff884d503dacde42036fee677c37dd20e6a427b58fa31d03d44bc881249f1 1'
    args+=(--flat)
fi
python3 -B build_image.py "${args[@]}"
