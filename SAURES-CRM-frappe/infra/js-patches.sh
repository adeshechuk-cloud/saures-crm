#!/bin/sh
# Recreate only the pinned npm tarballs, without executing lifecycle scripts.
set -eu
cd "$(dirname "$0")"
umask 077
for group in js-patches runtime-patches; do
    out=.runtime/$group
    test ! -L .runtime && test ! -L "$out" || exit 1
    mkdir -p "$out"
    stage=$(mktemp -d "$out/fetch.XXXXXXXX")
    while read -r sha file; do
        name=${file%-[0-9]*}
        curl --fail --silent --show-error --proto '=https' --retry 2 \
            "https://registry.npmjs.org/$name/-/$file" -o "$stage/$file"
    done < "$group.lock"
    (cd "$stage" && shasum -a 256 -c "../../../$group.lock")
    mv "$stage"/*.tgz "$out/"
    rmdir "$stage"
done
