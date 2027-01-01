#!/usr/bin/env bash
# Run from a clean dev/frappe-crm checkout. The output path belongs outside the repo.
set -euo pipefail
rev=${1:?exact revision required}
out=${2:?output directory required}
export PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$PWD/SAURES-CRM-frappe/app/saures_crm"
gates=SAURES-CRM-frappe/gates
test "$(git rev-parse HEAD)" = "$rev"
test "$(git branch --show-current)" = dev/frappe-crm
mkdir -p "$out"
python -m unittest discover -s "$gates"
python -m unittest discover -s SAURES-CRM-frappe/infra -p test_runtime.py
python -m unittest discover -s SAURES-CRM-frappe/infra -p test_b01.py
python -m unittest discover -s SAURES-CRM-frappe/infra -p test_build_image.py
python -m unittest discover -s tools/codex -p test_inputs.py
for file in test_catalog.py test_price_merge.py test_interactions.py test_gateway.py; do
    python -m unittest discover -s "$PYTHONPATH/tests" -p "$file"
done
python "$gates/check.py" --revision "$rev" > "$out/frappe-candidate.json"
python "$gates/e1.py" --revision "$rev" > "$out/frappe-e1-plan.json"
python "$gates/environment.py" --revision "$rev" > "$out/frappe-environment.json"
for gate in G-E0-FOUNDATION G-E1; do
    rc=0
    python "$gates/check.py" --revision "$rev" --require-gate "$gate" > "$out/refusal.json" || rc=$?
    test "$rc" = 2
    cmp "$out/frappe-candidate.json" "$out/refusal.json"
done
cd "$out"
python - "$rev" <<'PY'
import hashlib
import json
from pathlib import Path
import sys
from zipfile import ZipFile, ZipInfo

def verify(ok):
    if not ok:
        raise SystemExit("Invalid Frappe evidence")

files = [Path("frappe-candidate.json"), Path("frappe-environment.json")]
candidate, environment = (json.loads(p.read_bytes()) for p in files)
plan = json.loads(Path("frappe-e1-plan.json").read_bytes())
verify(plan["revision"] == sys.argv[1] and plan["tree"] == candidate["tree"])
verify(plan["G-E1"] == "OPEN" and plan["foundation"]["status"] == "UNVERIFIED")
verify(set(plan["outstanding"]) == set(candidate["G-E1"]["blockers"]))
verify(not any(plan[name] for name in ("import_allowed", "promotion_allowed", "deployment_allowed")))
print("E1 inventory SHA256", hashlib.sha256(Path("frappe-e1-plan.json").read_bytes()).hexdigest())
verify(candidate["revision"] == environment["revision"] == sys.argv[1])
verify(candidate["tree"] == environment["tree"])
verify(candidate["controls_sha256"]["SAURES-CRM-frappe/infra/compose.yaml"] == environment["compose_sha256"])
verify(candidate["import_allowed"] is False and candidate["promotion_allowed"] is False)
verify(all(candidate[g]["status"] == "OPEN" for g in ("G-E0-FOUNDATION", "G-E1")))
print("E0 revision", candidate["revision"], "tree", candidate["tree"])
archive = Path("frappe-offline.zip")
with ZipFile(archive, "w") as z:
    for path in files:
        z.writestr(ZipInfo(path.name), path.read_bytes())
for path in [*files, archive]:
    print("E0 SHA256", hashlib.sha256(path.read_bytes()).hexdigest(), path.name)
PY
