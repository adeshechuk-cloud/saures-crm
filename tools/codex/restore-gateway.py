"""Reapply only the verified gateway delta from the transfer kit."""
from hashlib import sha256
from pathlib import Path
import subprocess

root = Path(subprocess.check_output(["git", "rev-parse", "--show-toplevel"], text=True).strip())
gateway = root / "SAURES-CRM-frappe/app/saures_crm/saures_crm/gateway.py"
before = "8847ea291d4410c9697a42b66f17187d18b8764380ec3f673c6de88e00400bf2"
after = "f992e8904589d5eb3ce9a288b5e4b391a54f42360958d2a1192a2891d12754af"
obsolete = b"    if frappe.local.site not in _SITES:\n        return\n"

if gateway.resolve() != gateway:
    raise SystemExit("Отказ от записи через ссылку")
original = gateway.read_bytes()
if sha256(original).hexdigest() == after:
    print("Шлюз уже восстановлен")
    raise SystemExit(0)
if sha256(original).hexdigest() != before or original.count(obsolete) != 1:
    raise SystemExit("Неизвестная версия gateway.py, нужна ручная сверка")
updated = original.replace(obsolete, b"", 1)
if sha256(updated).hexdigest() != after:
    raise SystemExit("Не совпала контрольная сумма результата")
gateway.write_bytes(updated)
print(after)
