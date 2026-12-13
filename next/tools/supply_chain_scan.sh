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

mkdir "$work/source" "$work/secret-report" "$work/container" "$work/db" "$work/image-reports"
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
labels=(staged-api staged-postgres staged-nginx)
images=(saures-stage-api:local saures-stage-postgres:local saures-stage-nginx:local)
printf '{}\n' >"$output/container-scan-state.json"
scan_failed=0
for i in "${!images[@]}"; do
  label=${labels[$i]}
  image=${images[$i]}
  image_digest=$(docker image inspect "$image" --format '{{.Id}}')
  docker save -o "$work/container/image.tar" "$image"
  report_sha256=
  if run_local --tmpfs /tmp -v "$work/container:/input:ro" -v "$work/db:/cache" \
       -v "$work/image-reports:/output" "$trivy" image --input /input/image.tar --cache-dir /cache \
       --scanners vuln --list-all-pkgs --skip-db-update --skip-java-db-update --offline-scan \
       --format json --output "/output/$label.json" && [[ -s "$work/image-reports/$label.json" ]]; then
    mv "$work/image-reports/$label.json" "$output/$label.json"
    status=completed
    report_sha256=$(sha256sum "$output/$label.json")
    report_sha256=${report_sha256%% *}
  else
    status=failed
    scan_failed=1
  fi
  jq --arg label "$label" --arg status "$status" --arg image_digest "$image_digest" \
     --arg report_sha256 "$report_sha256" \
     '.[$label] = {status:$status, image_digest:$image_digest, report_sha256:$report_sha256}' \
     "$output/container-scan-state.json" >"$work/scan-state.json"
  mv "$work/scan-state.json" "$output/container-scan-state.json"
  rm "$work/container/image.tar"
done
exit "$scan_failed"
