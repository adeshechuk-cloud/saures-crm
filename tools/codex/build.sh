#!/usr/bin/env bash
set -euo pipefail
cd "$(git rev-parse --show-toplevel)/SAURES-CRM-frappe/infra"
df -h . /tmp /dev/shm
args=(--repeat)
case "${1:-}" in
    --prepare-base|--verify-base) args=("$1") ;;
    '') if [[ ${SAURES_USE_FLAT_BASE:-0} == 1 ]]; then args+=(--flat); fi ;;
    *) echo "Usage: $0 [--prepare-base|--verify-base]" >&2; exit 2 ;;
esac
(( $# <= 1 )) || exit 2
# The cloud HOME is read-only. Use an empty local CLI configuration for Buildx.
if [[ ${BUILDX_CONFIG:-} == /workspace/.cache/docker-buildx && -z ${DOCKER_CONFIG:-} ]]; then
    unset BUILDX_CONFIG
    HOME=$(mktemp -d)
    export HOME
    trap 'python3 -B -c "import shutil,sys; shutil.rmtree(sys.argv[1])" "$HOME"' EXIT
fi
python3 -B build_image.py "${args[@]}"
