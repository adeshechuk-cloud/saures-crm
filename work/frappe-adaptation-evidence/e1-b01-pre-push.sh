#!/bin/bash
# B01 pre-push. Check only an explicitly marked dev/frappe-crm candidate.
set -euo pipefail
umask 077
export PATH="$HOME/.docker/bin:/usr/bin:/bin:/usr/sbin:/sbin"
origin=https://github.com/adeshechuk-cloud/saures-crm.git
[[ $1 == origin ]] || exit 0
case "${2%.git}" in
    https://github.com/adeshechuk-cloud/saures-crm|git@github.com:adeshechuk-cloud/saures-crm) ;;
    *) exit 0 ;;
esac
branch=dev/frappe-crm
while read -r localref sha dest previous; do
    [[ $dest == refs/heads/$branch && $sha != 0000000000000000000000000000000000000000 ]] || continue
    [[ $sha =~ ^[0-9a-f]{40}$ && $(git rev-parse --verify "$sha^{commit}") == "$sha" ]] || exit 1
    [[ $(git show -s --format=%B "$sha") == *'[frappe-ci]'* ]] || continue
    echo "B01 · local CI $sha" >&2
    tree=$(git rev-parse "$sha^{tree}")
    image=sha256:71c85d901ceb27bb15b7e70e8109dcbb304f29d8a6fdec66e88de2e22317d4c6
    engine=(docker --context desktop-linux)
    [[ $("${engine[@]}" context inspect desktop-linux --format '{{.Endpoints.docker.Host}}') == unix://* ]] || exit 1
    [[ $("${engine[@]}" image inspect --format '{{.Config.User}}:{{.Os}}:{{.Architecture}}' "$image") == runner:linux:arm64 ]] || exit 1
    # Export just this commit and its tree, without history, worktree or git config.
    # No host volumes, network, Docker socket or credentials are available to tests.
    {
        printf '%s\n' "$sha" "$tree"
        git ls-tree -r -t --format='%(objectname)' "$sha"
    } | git pack-objects --stdout --quiet --threads=1 --no-reuse-delta |
        "${engine[@]}" run -i --rm --init --pull never --network none --log-driver none \
            --cap-drop ALL --security-opt no-new-privileges --pids-limit 384 --memory 1g --cpus 1.5 \
            --user runner --entrypoint /usr/bin/timeout "$image" --kill-after=20s 600 /bin/bash -euc '
                umask 077
                mkdir /tmp/source
                cd /tmp/source
                git init -q -b dev/frappe-crm
                git remote add origin "$3"
                git index-pack --stdin >/dev/null
                printf "%s\n" "$1" > .git/shallow
                git update-ref refs/heads/dev/frappe-crm "$1"
                git checkout -q -f dev/frappe-crm
                test "$(git rev-parse HEAD^{tree})" = "$2"
                python -I -B -c "import sys,openpyxl,et_xmlfile;assert sys.version_info[:2]==(3,12) and openpyxl.__version__==\"3.1.5\" and et_xmlfile.__version__==\"2.0.0\""
                bash SAURES-CRM-frappe/gates/ci.sh "$1" /tmp/results
            ' b01 "$sha" "$tree" "$origin" >&2
    echo "B01 · local CI passed $sha" >&2
done
