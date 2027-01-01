#!/usr/bin/env bash
set -Eeuo pipefail
umask 077

usage() {
  printf 'Usage: %s BACKUP_DIRECTORY TARGET_DIRECTORY\n' "${0##*/}" >&2
  exit 2
}
(( $# == 2 )) || usage
backup_dir=$(cd -- "$1" && pwd -P)
target_dir=$2

[[ -f "$backup_dir/SHA256SUMS" ]] || { printf 'Missing SHA256SUMS in backup\n' >&2; exit 1; }
(
  cd -- "$backup_dir"
  files=(HEAD.txt BRANCH.txt status.txt commits.txt saures-crm.bundle uncommitted.patch untracked-files.txt source-code.tar.gz)
  for f in "${files[@]}"; do test -f "$f" && test ! -L "$f" || exit 1; done
  sha256sum "${files[@]}" | cmp - SHA256SUMS
)
[[ -f "$backup_dir/saures-crm.bundle" && -f "$backup_dir/HEAD.txt" && -f "$backup_dir/BRANCH.txt" && -f "$backup_dir/uncommitted.patch" ]] || {
  printf 'Backup is incomplete\n' >&2
  exit 1
}
branch=$(<"$backup_dir/BRANCH.txt")
expected_head=$(<"$backup_dir/HEAD.txt")
[[ "$branch" == 'dev/frappe-crm' ]] || { printf 'Refusing restore: expected branch dev/frappe-crm, got %s\n' "$branch" >&2; exit 1; }
[[ ! -e "$target_dir" && ! -L "$target_dir" ]] || { printf 'Target must be a new, nonexistent directory: %s\n' "$target_dir" >&2; exit 1; }
target_parent=$(dirname -- "$target_dir")
mkdir -p -- "$target_parent"
target_parent=$(cd -- "$target_parent" && pwd -P)
target_dir="$target_parent/$(basename -- "$target_dir")"

# Verify the self-contained bundle in a temporary bare repository before cloning.
destination=$target_dir
verify_dir=$(mktemp -d "$target_parent/.saures-restore-XXXXXXXX")
target_dir=$verify_dir/restored
trap 'if [[ -n ${verify_dir:-} && -d ${verify_dir:-} ]]; then rm -rf -- "$verify_dir"; fi' EXIT
git init --bare --quiet "$verify_dir"
git -C "$verify_dir" bundle verify "$backup_dir/saures-crm.bundle"
git clone --quiet --branch "$branch" "$backup_dir/saures-crm.bundle" "$target_dir"
[[ "$(git -C "$target_dir" rev-parse HEAD)" == "$expected_head" ]] || { printf 'Restored HEAD does not match HEAD.txt\n' >&2; exit 1; }
git -C "$target_dir" bundle verify "$backup_dir/saures-crm.bundle"
if [[ -s "$backup_dir/uncommitted.patch" ]]; then
  git -C "$target_dir" apply --check "$backup_dir/uncommitted.patch"
  git -C "$target_dir" apply "$backup_dir/uncommitted.patch"
fi
git -C "$target_dir" diff --check
mv -Tn -- "$target_dir" "$destination"
test ! -e "$target_dir"
target_dir=$destination
printf 'Restored status:\n'
git -C "$target_dir" status --short --branch
if [[ -s "$backup_dir/untracked-files.txt" ]]; then
  printf 'Warning: untracked files were recorded by name only and were not restored:\n' >&2
  cat -- "$backup_dir/untracked-files.txt" >&2
fi
printf 'Restored origin: ' >&2
git -C "$target_dir" remote -v >&2
printf 'Warning: origin points to the backup bundle, not the original repository; review it before fetch or push.\n' >&2
printf 'Restore complete: %s\n' "$target_dir"
