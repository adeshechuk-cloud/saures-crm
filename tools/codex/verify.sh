#!/usr/bin/env bash
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"
git status -sb
git rev-parse HEAD
git diff --check HEAD
app=SAURES-CRM-frappe/app/saures_crm
infra=SAURES-CRM-frappe/infra
test -f "$app/pyproject.toml"
test -f "$app/saures_crm/hooks.py"
test -f "$app/saures_crm/gateway.py"
export PYTHONPATH=$PWD/$app
python3 -B -m unittest discover -s "$app/tests" -p test_gateway.py -v
python3 -B -m unittest discover -s "$infra" -v
python3 -B -m unittest discover -s tools/codex -p test_inputs.py -v
if [[ ! -f "$infra/test_build_image.py" ]]; then
    echo "BLOCKED: отсутствует test_build_image.py" >&2
    exit 2
fi
