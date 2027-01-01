#!/usr/bin/env bash
set -euo pipefail
umask 077
root=$(git rev-parse --show-toplevel)
d=${SAURES_DEVKIT:-"$HOME/.local/share/saures-devkit"}
d=$(realpath "$d")
case "$d/" in "$root/"*) echo 'Граф должен находиться вне репозитория' >&2; exit 1;; esac
test ! -L "$d/graph" && test ! -L "$d/checks" || exit 1
src=$root/SAURES-CRM-frappe
graph=$d/graph
checks=$d/checks/sources.sha
cli=$d/venv/bin/graphify
case ${1:-} in
  rebuild)
    files=(app/saures_crm/saures_crm/{gateway,hooks,pipelines,native_ui,users}.py
           app/saures_crm/saures_crm/counterparty/{api,conversion,guards,install,validation}.py
           infra/local.py)
    cd "$src"
    git diff --quiet HEAD -- "${files[@]}" || { echo 'Сначала проверьте локальный diff' >&2; exit 1; }
    mkdir -p "$d/checks"
    stage=$(mktemp -d "$d/graph-XXXXXXXX")
    for f in "${files[@]}"; do
        git ls-files --error-unmatch -- "$f" >/dev/null
        grep -Fxq "!/$f" .graphifyignore
        test "$(realpath "$f")" = "$src/$f"
        cp --parents -- "$f" "$stage/"
    done
    sha256sum "${files[@]}" > "$stage/inputs.sha256"
    (cd "$stage" && "$cli" extract . --code-only --no-viz --no-label && sha256sum --quiet -c inputs.sha256)
    if [[ -d "$graph" ]]; then
        test -f "$graph/inputs.sha256" || test -z "$(ls -A "$graph")"
        mv "$graph" "$stage.previous"
    fi
    if ! mv "$stage" "$graph"; then
        if [[ -d "$stage.previous" && ! -e "$graph" ]]; then mv "$stage.previous" "$graph"; fi
        exit 1
    fi
    (cd "$graph" && sha256sum graphify-out/graph.json > graph.sha256)
    cp "$graph/inputs.sha256" "$checks"
    ;;
  callers|path|outline|def|tests)
    for dir in "$src" "$graph"; do
        (cd "$dir" && sha256sum --quiet -c "$checks")
    done
    cd "$graph"
    sha256sum --quiet -c graph.sha256
    exec "$cli" "$@"
    ;;
  *) echo 'rebuild | callers | path | outline | def | tests' >&2; exit 2;;
esac
