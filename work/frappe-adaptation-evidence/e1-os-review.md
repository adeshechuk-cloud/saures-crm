# Debian · Проверка исправлений G-E1

29.12.2026, 08:37–08:40 МСК. Исходная ревизия 95732381de114ad4c684144d9ae69103021a42a3. Проверен этап обновления системных пакетов приложения в одноразовом контейнере на базе ghcr.io/frappe/crm@sha256:c27868f8d1e9974247452f52839791835121c8984b1c9e3ba70fa968f7511a55, linux/amd64, Debian 13.8. Сайты, образы служб БД и Redis не изменялись.

**Установка восьми пакетов PASS. Общая квалификация SEC-01 PARTIAL.** До обновления [Trivy](e1-8478ddd/trivy.tsv) показывал 164 вхождения Debian уровней HIGH и CRITICAL. Обновлённые пакеты относятся к 52 строкам, из них две CRITICAL. Сколько открытых вхождений осталось в итоговом образе, определяет его собственный скан.

| Пакеты | Исходная версия | Проверенная версия trixie-security | Основание |
|---|---|---|---|
| chromium-common, chromium-headless-shell | 156.0.8078.149-1~deb13u1 | 156.0.8078.159-1~deb13u1 | 38 строк с указанной исправленной версией, включая [CVE-2026-153128](https://security-tracker.debian.org/tracker/CVE-2026-153128) |
| passwd, login.defs | 1:4.17.4-2 | 1:4.17.5-0+deb13u1 | 2 строки [CVE-2026-150246](https://security-tracker.debian.org/tracker/CVE-2026-150246) |
| libmariadb3, mariadb-common, mariadb-client, mariadb-client-core | 1:11.8.9+ds-0+deb13u1 | 1:11.8.10+ds-0+deb13u1 | У 12 строк в прежней базе Trivy отсутствовала версия исправления. Debian помечает данный релиз как исправленный для [CVE-2026-101679](https://security-tracker.debian.org/tracker/CVE-2026-101679), [CVE-2026-101775](https://security-tracker.debian.org/tracker/CVE-2026-101775), [CVE-2026-101796](https://security-tracker.debian.org/tracker/CVE-2026-101796) |

**Открыто.** В базовом образе libxml2 версии 2.12.7+dfsg+really2.9.14-2.1+deb13u3. [Debian отмечает CVE-2026-6653 как уязвимость trixie](https://security-tracker.debian.org/tracker/CVE-2026-6653). При проверке подписанных индексов обновления для этого пакета не было. Не добавлялись другие ветки Debian, исключения и принудительные замены библиотеки. Открытые риски требуют повторной проверки с обновлённой совместимой основой.

## Воспроизведение

Из корня репозитория на машине с закешированной базой. [Сценарий](../../SAURES-CRM-frappe/infra/os-patches.sh) загружает зафиксированные версии через APT с проверкой подписанных индексов. Проверены контрольные суммы всех восьми файлов, суммарно 107 МБ по APT. SHA-256 InRelease для trixie-security при загрузке 4cb641b1a26b98d51c25d4a55ddbb502efe89c1abb94b3180deb19a576ddabd5. SHA-256 [os-patches.lock](../../SAURES-CRM-frappe/infra/os-patches.lock) e0ed8b16f928dbf2d4311e6ee13f583280bc42b54e3af0ece211d96394fa9faf. При совпадении локального набора загрузка пропускается. При исчезновении версии с зеркала следует использовать ранее проверенные файлы либо проверить и зафиксировать новый набор.

```sh
cd SAURES-CRM-frappe/infra
sh os-patches.sh
base=ghcr.io/frappe/crm@sha256:c27868f8d1e9974247452f52839791835121c8984b1c9e3ba70fa968f7511a55
docker run --rm -i --platform linux/amd64 --pull never --network none --cpus 1 --memory 512m \
  --user root --entrypoint /bin/sh \
  --mount "type=bind,src=$PWD/.runtime/os-patches,dst=/patches,ro" \
  --mount "type=bind,src=$PWD/os-patches.lock,dst=/patches.lock,ro" "$base" -s <<'TEST'
set -eu
cd /patches
sha256sum -c /patches.lock
DEBIAN_FRONTEND=noninteractive dpkg -i /patches/*.deb
apt-get check
test -z "$(dpkg --audit)"
dpkg-query -W chromium-common chromium-headless-shell libmariadb3 login.defs mariadb-client mariadb-client-core mariadb-common passwd libxml2
mariadb --version
mariadb-dump --version
getent passwd frappe | cut -d: -f1,3,4
/usr/lib/chromium/chromium-headless-shell --version
TEST
```

Первая попытка установки локальных файлов с apt-get --no-download завершилась кодом 100 при обработке пути к login.defs. Приведённый повтор через dpkg в новом контейнере завершился кодом 0. Зависимости согласованы, dpkg --audit пуст, dpkg-query подтвердил восемь версий из таблицы. Chromium вывел 156.0.8078.159, mariadb и mariadb-dump вывели 11.8.10, идентификаторы frappe сохранились 1000:0. Для проверки сборки, приложения, подключения к БД и восстановления нужны отдельные прогоны на итоговом образе.

## Повторная проверка образа c6ed0189

Код c6ed0189585bcf7cb626612a251f726399029e7a. Проверен локальный image ID sha256:b8c8ecd0b5503f52cd727a11953cf8d81d3acfc35fce417c4df8bacc6f45edf0. В операторском finalscan.json (SHA-256 f9145bd5d8cc792c1e85752ba69b1a062df34f9c91c4fd5ec9823def3232af4f) совпал Metadata.ImageID. Проверены готовые результаты сканера и файловая система образа. Второй запуск Trivy не выполнялся.

| Область | CRITICAL | HIGH | Предел проверки |
|---|---:|---:|---|
| Debian | 1 | 123 | 40 прежних строк Chromium и shadow отсутствуют. Сохранились 12 строк MariaDB для 11.8.10 при статусе fixed в Debian по ссылкам выше. Нужны свежая база Trivy и независимая сверка расхождения. |
| Python | 1 | 4 | orjson, pdfkit, pypdf, setuptools. Расхождение SBOM и исполняемого состава разобрано ниже. |
| Всего | 2 | 127 | Без исключений или изменения уровня риска. |

**setuptools, CVE-2025-47273.** У Trivy две записи AnalyzedBy=sbom с PURL pkg:pypi/setuptools@70.3.0, одна строка HIGH. Обе найдены в pip/_vendor/bom.cdx.json и pip/_vendor/vendor.txt у pip 26.3 в /usr/local и 26.3.1 в bench/env. Поставляется pkg_resources. В 275 и 277 исходных файлах Python двух каталогов pip/_vendor нет package_index.py и определения class PackageIndex, к которому относится описание CVE в отчёте. Глобально установлен setuptools 84.2.1, в окружении bench importlib.util.find_spec("setuptools") дал None. Это обоснование для независимой проверки применимости. Сохранён исходный вердикт сканера. Обновление только глобального setuptools не меняет состав pip. Для снятия находки нужны проверенный релиз pip с соответствующим составом в обеих средах либо подтверждённое заключение о неприменимости по действующим критериям. SBOM и правила сканера сохранены.

**libxml2, CVE-2026-6653, CRITICAL.** Системное libxml2 остаётся зависимостью libllvm19. В режиме моделирования APT удаление этой библиотеки затронуло бы 11 пакетов, включая Chromium и Mesa. У Python lxml 6.2.1 версия libxml при компиляции и выполнении 2.14.6, в /proc/self/maps после импорта lxml.etree путь к системной libxml2 отсутствует. Эта проверка не охватывает другие процессы образа. Следующий шаг — проверить исправленный пакет Debian для trixie либо поддерживаемый backport в отдельном образе с регрессией XML и печати.

**orjson, CVE-2026-120506 CRITICAL и CVE-2026-111182 HIGH.** В bench/env установлен 3.11.9. Зависимость Framework 16.67.1 остаётся orjson~=3.11.5. При импорте frappe.app, frappe.utils.data, frappe.utils.response и frappe.utils.safe_exec в одноразовом процессе отсутствует orjson в sys.modules. В frappe и frappe.utils.data фактически выбран frappe.saures_json. Это ограниченная проверка смягчения риска. Динамические импорты и сторонние приложения не охвачены. Обе строки остаются открытыми до совместимого исправления библиотеки или официальной смены зависимости Framework. Удаление пакета с сохранением требования нарушит проверку зависимостей.

Для выборочной сверки изолированного образа использовать команды ниже. У приложений не подключаются сайты и тома CRM. Моделирование APT следует выполнять только с --simulate.

```sh
image=sha256:b8c8ecd0b5503f52cd727a11953cf8d81d3acfc35fce417c4df8bacc6f45edf0
docker run --rm -i --pull never --platform linux/amd64 --read-only --network none \
  --cpus=0.5 --memory 512m --entrypoint /bin/sh "$image" -s <<'SH'
set -eu
for python in /usr/local/bin/python env/bin/python; do
  "$python" -B -c 'from importlib.util import find_spec; print(find_spec("setuptools"))'
done
env/bin/python -B - <<'PY'
from pathlib import Path
import json, sys
for site in (Path("/usr/local/lib/python3.14/site-packages"), Path("env/lib/python3.14/site-packages")):
    vendor = site / "pip/_vendor"
    bom = json.loads((vendor / "bom.cdx.json").read_bytes())
    assert any(c.get("purl") == "pkg:pypi/setuptools@70.3.0" for c in bom["components"])
    assert (vendor / "pkg_resources/__init__.py").exists() and not (vendor / "setuptools").exists()
    files = list(vendor.rglob("*.py"))
    assert not any(p.name == "package_index.py" or b"class PackageIndex" in p.read_bytes() for p in files)
    print(site, len(files))
from lxml import etree
print(etree.LIBXML_VERSION, etree.LIBXML_COMPILED_VERSION)
import frappe.app, frappe.utils.data, frappe.utils.response, frappe.utils.safe_exec
print(frappe.orjson.__name__, frappe.utils.data.orjson.__name__, "orjson" in sys.modules)
print([s.split()[-1] for s in open("/proc/self/maps") if "libxml" in s])
PY
dpkg-query -W libxml2
apt-get --simulate remove libxml2
SH
```
