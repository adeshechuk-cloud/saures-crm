#!/usr/bin/env bash
set -Eeuo pipefail
umask 077

script_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
repo_root=$(git -C "$script_dir" rev-parse --show-toplevel)
cd -- "$repo_root"

revisions=(
  232b1a00422cda9a8f9b95f1ab5767179d6b0e20
  91813e9b2b19a39c4bca88a0f93edb9dfb9375b7
  5f7031bc99fb8af53768fa953203e4f72de0743a
  13d0a57ed01900763193c82aa1f4497cf29487ca
  0f27b726524e1817be09002899d45262b6c8f80a
  f6cfd3ff3f0fa74fa750282b8202f08d30927172
)

printf '%s\n' '== Working tree =='
git status -sb
printf 'HEAD: '
git rev-parse HEAD
printf '%s\n' '== Branches =='
git branch -avv
printf '%s\n' '== Origin dev/frappe-crm =='
if git remote get-url origin >/dev/null 2>&1; then
  git ls-remote origin refs/heads/dev/frappe-crm || printf '%s\n' 'ls-remote failed' >&2
else
  printf '%s\n' 'origin remote is not configured'
fi
printf '%s\n' '== Recovery commit checks =='
head=$(git rev-parse HEAD)
for rev in "${revisions[@]}"; do
  if git cat-file -e "$rev^{commit}" 2>/dev/null; then
    printf 'PRESENT %s ' "$rev"
    if git merge-base --is-ancestor "$rev" "$head"; then
      printf '%s\n' 'ancestor of HEAD'
    else
      printf '%s\n' 'not an ancestor of HEAD'
    fi
    printf 'diff stat %s^..%s: ' "$rev" "$rev"
    git diff --stat "$rev^" "$rev" || true
  else
    printf 'MISSING_LOCALLY %s\n' "$rev"
  fi
done
printf '%s\n' '== Current diff stats =='
git diff --stat
git diff --cached --stat
printf '%s\n' '== Recent history (15) =='
git log -15 --oneline --decorate
