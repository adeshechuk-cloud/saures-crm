# SEC-01 · Пять библиотек Debian в 444630f

**Срез B01 на 29.12.2026.** У исходного кандидата `444630f1b3b7b11dc70555cec576687b1d1b6978` образ `sha256:0c2725cf14f0a26208054f58b4e32f4e8011673a1f6ebe8ebb2ed9a0e4881710`. Из 72 HIGH приложения 10 строк относятся к пяти пакетам из [debian-libs.lock](../../SAURES-CRM-frappe/infra/debian-libs.lock) этой ревизии. Это 9 уникальных CVE. В исходном отчёте у всех десяти строк статус `affected`, исправленная версия не указана.

Пакеты взяты из индекса forky от 29 декабря. Столбец Debian относится к исходному пакету в этой ветке. Для trixie Debian указывает уязвимую версию во всех девяти карточках. Восемь строк имеют статус fixed в forky. Две строки SQLite остаются vulnerable и там. Счётчик Trivy сохранён полностью. Статус forky сам по себе не подтверждает безопасность сборки B01 на основе trixie.

| Бинарный пакет и версия | Источник | Debian Security Tracker | Статус в forky |
|---|---|---|---|
| libacl1 2.4.0-2 | acl | [CVE-2026-54369](https://security-tracker.debian.org/tracker/CVE-2026-54369) | fixed |
| libnss3 2:3.134-1 | nss | [CVE-2026-149235](https://security-tracker.debian.org/tracker/CVE-2026-149235) по [сводке nss](https://security-tracker.debian.org/tracker/source-package/nss) | fixed |
| libsqlite3-0 3.55.0-1 | sqlite3 | [CVE-2026-119373](https://security-tracker.debian.org/tracker/CVE-2026-119373) | fixed |
| libsqlite3-0 3.55.0-1 | sqlite3 | [CVE-2026-119374](https://security-tracker.debian.org/tracker/CVE-2026-119374) | fixed |
| libsqlite3-0 3.55.0-1 | sqlite3 | [CVE-2026-119379](https://security-tracker.debian.org/tracker/CVE-2026-119379) | fixed |
| libsqlite3-0 3.55.0-1 | sqlite3 | [CVE-2026-119586](https://security-tracker.debian.org/tracker/CVE-2026-119586) | fixed |
| libsqlite3-0 3.55.0-1 | sqlite3 | [CVE-2026-154739](https://security-tracker.debian.org/tracker/CVE-2026-154739) | vulnerable |
| libsqlite3-0 3.55.0-1 | sqlite3 | [CVE-2026-154740](https://security-tracker.debian.org/tracker/CVE-2026-154740) | vulnerable |
| libsystemd0 262.2-1 | systemd | [CVE-2026-16742](https://security-tracker.debian.org/tracker/CVE-2026-16742) | fixed |
| libudev1 262.2-1 | systemd | [CVE-2026-16742](https://security-tracker.debian.org/tracker/CVE-2026-16742) | fixed |

## Возможность бэкпорта SQLite

[SQLite 3.55.0](https://www.sqlite.org/releaselog/3_55_0.html) выпущена 7 декабря. [В sid](https://packages.debian.org/sid/libsqlite3-0) и forky на момент проверки поставляется 3.55.0-1. Для обеих оставшихся CVE в Debian указано `unfixed`. В карточках есть ссылки на изменения SQLite от 16 декабря. В заголовках официального Fossil сверены ветка `trunk` и идентификаторы SHA3-256.

| CVE | Изменение SQLite | Полный идентификатор |
|---|---|---|
| 154739 | [bbbd431a20](https://sqlite.org/src/info/bbbd431a20) | `bbbd431a20ffcc90d52cffd1e35eff7eeaef507b686aba88b1374b610bfd6377` |
| 154740 | [89c3edfb3a](https://sqlite.org/src/info/89c3edfb3a) | `89c3edfb3a112e136e1d5e1fc5f15d2e46bd59b6ec8d066af217734ab075bc02` |

**Оценка.** Указатели на исправления доступны. Совместимость изменений из trunk с исходниками Debian 3.55.0-1, отсутствие дополнительных зависимых изменений и побайтная воспроизводимость DEB пока не установлены. При бюджете в 3 ГБ нет измерения пика использования места для полной проверки. Остаток на томе по `df -h .` менялся от 1,8 до 4,7 ГиБ в ходе параллельной работы. Эти данные не доказывают фиксированного минимума для сборки.

* В [метаданных Debian](https://deb.debian.org/debian/pool/main/s/sqlite3/sqlite3_3.55.0-1.dsc) указаны 9 112 588 байт для orig, 6 423 068 для orig-www и 33 096 для правил упаковки. Для сборки нужны в том числе tcl8.6-dev, tcl9.1-dev и libicu-dev. Прочитан только малый [архив Debian](https://deb.debian.org/debian/pool/main/s/sqlite3/sqlite3_3.55.0-1.debian.tar.xz), его SHA-256 `3e2dcb4472f49f0407e93cbfe2854972e5f8d261ac1923dfec18024388542e93` совпал с полем DSC. В debian/rules используются две версии Tcl. Запуска полной серии тестов SQLite в этих правилах не найдено.
* В [правилах SQLite 3.55.0](https://github.com/sqlite/sqlite/blob/version-3.55.0/main.mk#L1829-L1864) цели alltest и fulltest ссылаются на releasetest. Для изменённой копии xdevtest запускает ту же серию release без проверок srctree-check и verify-source. При таком запуске целостность исходной версии и точный набор локальных изменений требуется подтвердить отдельно. [Методика SQLite](https://www.sqlite.org/testing.html) также описывает закрытый [TH3](https://www.sqlite.org/th3.html). Результаты публичных тестов и TH3 нельзя отождествлять.
* Для проверяемого результата нужны закреплённые исходники, патчи и сборочные зависимости, полная общедоступная серия с протоколом и две чистые сборки с сопоставлением DEB и ELF. Затем нужны проверка загруженной библиотеки в B01 и повторный скан. Оценка ограничена доступностью входов. Сборка SQLite, тесты SQLite и проверка подписей DSC в этот срез не входили. В приложении пройдено 109 тестов без пропусков.

## Повтор сверки исходного отчёта

Из корня репозитория с локальным кешем сборки `444630f`. Скрипт проверяет совпадение образа, связь строк с идентификаторами установленных пакетов и все поля, на которых основан счётчик.

```sh
python3 -B - <<'PY'
from pathlib import Path
from hashlib import sha256
import json

p = Path("SAURES-CRM-frappe/infra/.runtime/follow-ed1f5fa")
def read(name, digest):
    raw = (p / name).read_bytes()
    assert sha256(raw).hexdigest() == digest
    return json.loads(raw)

if not __debug__:
    raise SystemExit("Assertions required")
b = read("build.json", "300bf470915c7735f823abce0d716eca0260741b43e4edabeecae2999a983524")
s = read("app-scan.json", "eac881e83c7bc5b3a00944e5bfbeced5297c1dc70d727bbc196764229322011b")
assert b["revision"] == "444630f1b3b7b11dc70555cec576687b1d1b6978"
assert b["local_build"]["image"] == s["Metadata"]["ImageID"]
names = {k.split("/")[2].split("_")[0] for k in b["inputs_sha256"] if k.startswith("infra/debian-libs/")}
assert names == {"libacl1", "libnss3", "libsqlite3-0", "libsystemd0", "libudev1"}
os_report, = [r for r in s["Results"] if r["Type"] == "debian"]
packages = {v["Name"]: v for v in os_report["Packages"]}
rows = []
for hit in os_report["Vulnerabilities"]:
    if hit["PkgName"] in names:
        package = packages[hit["PkgName"]]
        assert package["Identifier"] == hit["PkgIdentifier"]
        assert hit["Status"] == "affected" and not hit.get("FixedVersion")
        assert hit["Severity"] == "HIGH"
        rows.append((hit["PkgName"], hit["InstalledVersion"], package["SrcName"], hit["VulnerabilityID"]))
assert len(rows) == len(set(rows)) == 10 and len({row[-1] for row in rows}) == 9
print(*sorted(rows), sep="\n")
PY
```
