#!/bin/sh
# Run only against a locally available, trusted image with shell, tar and sha256sum.
set -eu
if [ "$#" -ne 2 ]; then
  printf 'Usage: %s PACKAGE_DIRECTORY LOCAL_IMAGE\n' "$0" >&2
  exit 2
fi
package=$(cd -- "$1" && pwd -P)
image=$2
docker run --rm --pull=never --network none --read-only --user 65534:65534 \
  --cap-drop ALL --security-opt no-new-privileges \
  --mount "type=bind,src=$package,dst=/review,readonly" \
  --entrypoint /bin/sh "$image" -ceu '
    test "$(id -u)" = 65534
    test "$(ls /sys/class/net)" = lo
    test ! -e /workspace/saures-crm
    test ! -e /run/docker.sock
    test -z "${GH_TOKEN:-}${GITHUB_TOKEN:-}${SSH_AUTH_SOCK:-}"
    cd /review
    test ! -w .
    for file in source.tar source.patch evidence-085912b.json evidence-085912b-e0.json; do
      test -r "$file"
      test ! -w "$file"
    done
    sha256sum -c SHA256SUMS
    sha256sum -c evidence-085912b.json.sha256
    sha256sum -c evidence-085912b-e0.json.sha256
    tar -xOf source.tar .github/workflows/release-validation.yml >/dev/null
    tar -xOf source.tar next/tests/core_role_upgrade_pg.py >/dev/null
    printf "Read-only process and input checks passed. Reviewer identity remains external.\n"
  '
