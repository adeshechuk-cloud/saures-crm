#!/usr/bin/env bash
set -euo pipefail
command -v apt-get
run=()
if (( EUID != 0 )); then run=(sudo); fi
"${run[@]}" apt-get update
"${run[@]}" apt-get install -y --no-remove --no-upgrade git curl ca-certificates build-essential python3 python3-venv python3-pip ripgrep jq unzip zip tar rsync file
