#!/usr/bin/env bash
set -Eeuo pipefail
umask 077

script_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
repo_root=$(git -C "$script_dir" rev-parse --show-toplevel)
backup_root=${SAURES_BACKUP_DIR:-"$HOME/saures-backups"}
backup_root=$(realpath -m "$backup_root")
case "$backup_root/" in "$repo_root/"*) echo 'Храните копию вне Git' >&2; exit 1;; esac
mkdir -p -- "$backup_root"

backup_dir=$(mktemp -d -- "$backup_root/saures-crm-XXXXXXXX")
chmod 700 -- "$backup_dir"

cleanup_on_error() {
  rc=$?
  if (( rc != 0 )); then
    printf 'Backup failed; partial output remains at %s\n' "$backup_dir" >&2
  fi
  exit "$rc"
}
trap cleanup_on_error EXIT

head=$(git -C "$repo_root" rev-parse --verify HEAD)
branch=$(git -C "$repo_root" symbolic-ref --quiet --short HEAD || printf 'DETACHED\n')
printf '%s\n' "$head" > "$backup_dir/HEAD.txt"
printf '%s\n' "$branch" > "$backup_dir/BRANCH.txt"
test "$branch" = dev/frappe-crm
git -C "$repo_root" status --porcelain=v1 > "$backup_dir/status.txt"
git -C "$repo_root" log -30 --format="%H %s" "$head" > "$backup_dir/commits.txt"
git -C "$repo_root" bundle create "$backup_dir/saures-crm.bundle" --all
git -C "$repo_root" bundle verify "$backup_dir/saures-crm.bundle"
paths=(SAURES-CRM-frappe docs tools/codex .codex AGENTS.md)
git -C "$repo_root" diff --quiet "$head" -- . "${paths[@]/#/:(exclude)}" || {
    echo 'Есть изменения вне разрешённой области копирования' >&2
    exit 1
}
git -C "$repo_root" diff "$head" --binary -- "${paths[@]}" > "$backup_dir/uncommitted.patch"
git -C "$repo_root" ls-files --others --exclude-standard > "$backup_dir/untracked-files.txt"
git -C "$repo_root" archive --format=tar "$head" | gzip -n > "$backup_dir/source-code.tar.gz"
(
  cd -- "$backup_dir"
  sha256sum HEAD.txt BRANCH.txt status.txt commits.txt saures-crm.bundle uncommitted.patch untracked-files.txt source-code.tar.gz > SHA256SUMS
  sha256sum --check SHA256SUMS
)
git -C "$repo_root" diff "$head" --binary -- "${paths[@]}" | cmp - "$backup_dir/uncommitted.patch"
git -C "$repo_root" status --porcelain=v1 | cmp - "$backup_dir/status.txt"
test "$head" = "$(git -C "$repo_root" rev-parse HEAD)"
test "$branch" = "$(git -C "$repo_root" branch --show-current)"
if [[ -s "$backup_dir/status.txt" ]]; then
    echo 'Копия содержит только выбранный отслеживаемый diff. Новые файлы перечислены без содержимого.' >&2
fi
printf 'Backup created: %s\n' "$backup_dir"
