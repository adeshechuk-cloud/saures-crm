#!/bin/bash
# Run only on the Linux candidate runner after the local staging images are built.
set -euo pipefail
umask 077
output=${1:?Pass evidence directory}
mkdir -p "$output"
output=$(realpath "$output")
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT

gitleaks=zricethezav/gitleaks:v8.28.0@sha256:cdbb7c955abce02001a9f6c9f602fb195b7fadc1e812065883f695d1eeaba854
trivy=aquasec/trivy:0.69.3@sha256:bcc376de8d77cfe086a917230e818dc9f8528e3c852f7b1aff648949b6258d1c
run_local() {
  docker run --rm --pull=never --network none --security-opt no-new-privileges     --cap-drop ALL --read-only --user "$(id -u):$(id -g)" "$@"
}

mkdir "$work/source" "$work/secret-report" "$work/container" "$work/db"
git archive HEAD | tar -x -C "$work/source"
docker pull "$gitleaks"
status=0
run_local -v "$work/source:/source:ro" -v "$work/secret-report:/report" "$gitleaks"   dir /source --redact=100 --no-banner --exit-code=17 --report-format=json   --report-path=/report/findings.json >"$work/gitleaks.log" 2>&1 || status=$?
if [[ "$status" != 0 && "$status" != 17 ]]; then
  echo 'Secret scanner did not complete'
  exit 1
fi
if [[ "$status" == 0 && ! -f "$work/secret-report/findings.json" ]]; then
  printf '[]\n' > "$work/secret-report/findings.json"
fi
python next/tools/supply_chain.py secrets "$work/source" "$work/secret-report/findings.json" "$output/gitleaks-summary.json"
if [[ "$status" == 17 && ! -s "$work/secret-report/findings.json" ]]; then exit 1; fi

docker pull "$trivy"
# Only the vulnerability database download has networking. It sees no checkout
# or image archive. Scans use a locally pinned tool and isolated image inputs.
docker run --rm --pull=never --security-opt no-new-privileges --cap-drop ALL   --user "$(id -u):$(id -g)" -v "$work/db:/cache" "$trivy" image --cache-dir /cache --download-db-only
nginx=$(SAURES_STAGE_SECRETS="$work" docker compose -f deploy/staging/compose.yaml config --images | grep '^nginxinc/nginx-unprivileged:')
labels=(staged-api staged-postgres staged-nginx)
images=(saures-stage-api:local saures-stage-postgres:local "$nginx")
scans=()
for i in "${!images[@]}"; do
  label=${labels[$i]}
  image=${images[$i]}
  docker image inspect "$image" --format '{{.Id}}' >"$work/container/$label.id"
  docker save -o "$work/container/image.tar" "$image"
  run_local --tmpfs /tmp -v "$work/container:/input:ro" -v "$work/db:/cache"     -v "$output:/output" "$trivy" image --input /input/image.tar --cache-dir /cache       --scanners vuln --skip-db-update --skip-java-db-update --offline-scan       --format json --output "/output/$label.json"
  jq -e --arg image_id "$(cat "$work/container/$label.id")"     '.Metadata.ImageID == $image_id' "$output/$label.json" >/dev/null
  rm "$work/container/image.tar"
  scans+=("$output/$label.json")
done
python next/tools/supply_chain.py images "$output/container-summary.json" "${scans[@]}"
