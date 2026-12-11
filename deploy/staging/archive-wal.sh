#!/bin/sh
set -eu
source=$1
name=$2
case "$name" in
  *[!0-9A-Za-z.]* | .* | '') exit 1 ;;
esac
destination="/archive/$name"
if [ -f "$destination" ]; then
  cmp -s "$source" "$destination"
  exit $?
fi
temp="$(mktemp /archive/.incoming.XXXXXX)"
trap 'rm -f "$temp"' EXIT
cp "$source" "$temp"
sync -f "$temp"
ln "$temp" "$destination"
sync -f /archive
