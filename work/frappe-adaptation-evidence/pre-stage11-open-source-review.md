# Компоненты и SEC-01 · 8478ddd5

**30.12.2026 · Итерация после 4fc378e.** Проверена [цепочка libxml2 и LLVM на пяти службах](e1-4fc378e/observed.json). В [изолированной пробе](e1-4fc378e/client.json) использован Debian mariadb-client с исходной версией, сохранённым copyright и новым учитываемым dpkg-пакетом инструментов. По Debian отдельно HIGH 71 → 68, CRITICAL 1 → 1. Вне пробы остаётся pdfkit. Число CVE не изменилось. [Независимая проверка](e1-client-qa-4fc378e.md) · [протокол](e1-4fc378e.md). В установленном приложении сохраняются 1 CRITICAL и 72 HIGH.

**30.12.2026 · ebb25f7.** [Сопоставление образов](e1-444630f.md) · [73 строки и 38 CVE](e1-444630f/trivy.tsv) · [исходные пакеты Debian](e1-debian-444630f.md) · [совместимость LLVM и libxml2](e1-llvm-444630f.md) · [применимость util-linux](e1-sec-ed1f5fa.md). Из runtime удалены две установки pip, ensurepip сохранён. Изменение пяти пакетов из forky не устранило десять строк сканера в образе trixie. Вне чистого тестового профиля такой состав остаётся неподтверждённым. Для pdfkit 1.0.0 проверен путь печати Frappe с отключением JavaScript и доступа к локальным файлам. Замена библиотеки отдельно требует проверки всех режимов печати и изоляции.

**Обновление 29.12.2026 для dda140a.** [Проверка образа и ограничений](e1-lastlog.md) · [версии 35 системных пакетов и их потребители](e1-dda140a/dependencies.tsv) · [сканирование](e1-dda140a/scans.json). Пакет liblastlog2-2 исключён после проверки установки. У семи компонентов util-linux остаются 28 HIGH. В составе приложения всего 1 CRITICAL и 73 HIGH. Для libxml2 проверен набор testrecurse с подготовленными исходниками и данными GNOME 2.9.14. Состав тестов не добавлен в рабочий образ. Историческая инвентаризация ниже сохранена.

**PARTIAL · REVIEW_PENDING**. Срез для локальной синтетики. Ссылки указывают на исходники проектов. Фактические версии взяты из [сборки](e1-8478ddd/build.json), [инвентаря образа](e1-8478ddd/native.txt), [загруженных библиотек](e1-8478ddd/runtime.txt) и [аудита](pre-stage11-audit.md). Хеши зафиксированы в [messenger.lock](../../SAURES-CRM-frappe/infra/messenger.lock), [media.lock](../../SAURES-CRM-frappe/infra/media.lock) и [decoder.lock](../../SAURES-CRM-frappe/infra/decoder.lock). Проверка распространения всего образа остаётся открытой.

| Компонент и релиз | Лицензия | Применение, риски и обновление |
|---|---|---|
| [Frappe 16.67.1](https://github.com/frappe/frappe/tree/v16.67.1), [CRM 16.10.0](https://github.com/frappe/crm/tree/v16.10.0) | MIT, AGPL-3.0 | Базовый образ по digest. CRM 3f710ff8f656032a52e9ba7a582d760d78df0d2a. User, Version, Comment, Communication, File и Activity сохранены. При обновлении повторить применение frontend.patch и проверить права и вход. |
| [RQ 2.6.1](https://github.com/rq/rq/tree/v2.6.1), [redis-py 7.1.1](https://github.com/redis/redis-py), [PyMySQL 1.1.2](https://github.com/PyMySQL/PyMySQL) | BSD, MIT, MIT | Из базового образа. Нужны scheduler, worker, транзакции. При обновлении проверить зависшие операции, повтор и блокировки. |
| [python-telegram-bot 22.8](https://github.com/python-telegram-bot/python-telegram-bot/tree/v22.8), [maxapi 1.2.5](https://github.com/love-apples/maxapi/tree/v1.2.5) | LGPL-3.0-only, MIT | Оставлены модели и ограниченный транспорт. Для нового релиза перепроверить cursor, callback, загрузку, очистку журналов. SDK MAX отличается от [альтернативного клиента](https://github.com/max-messenger/max-botapi-python). |
| [backoff 2.2.1](https://github.com/litl/backoff), [magic-filter 1.0.12](https://github.com/aiogram/magic-filter), [puremagic 1.30](https://github.com/cdgriffith/puremagic), [aiofiles 25.1.0](https://github.com/Tinche/aiofiles) | MIT, MIT, MIT, Apache-2.0 | Существующий набор для SDK и файлов. Повторять проверку форматов, ошибок и зависимостей вместе с SDK. |
| [Telethon 1.46.0](https://github.com/LonamiWebs/Telethon) | MIT | Сохранён [отдельный имитатор](stage8-max-telegram-2026-12-28.md). В обычном B01 сетевой клиент не установлен. Риск возврата доступа проверяется отдельно. TDLib не добавлен. |
| [PyAV 19.1.0](https://github.com/PyAV-Org/PyAV), [FFmpeg 9.1](https://github.com/FFmpeg/FFmpeg), [Pillow 13.0.0](https://github.com/python-pillow/Pillow) | BSD-3-Clause, LGPL-2.1+, HPND | Переиспользована локальная сборка. Фактически libavcodec 63.24.100 из /opt/saures/ffmpeg, shared, отключены GPL, nonfree, сеть и autodetect. Повторять проверку ABI, исходников, лицензий, прав на кодеки, лимитов CPU, памяти и файлов. |
| [pypdf 7.4.2](https://github.com/py-pdf/pypdf) | BSD-3-Clause | Единственный новый пакет декодера в отдельном каталоге с контролем версии. Глобальный pin Framework 6.21.4 сохранён. Перед обновлением базы пересобрать и проверить обе области. |
| [Playwright](https://github.com/microsoft/playwright) 1.66.1 в browser-tools | Apache-2.0 | Только тестовая машина. Нативные [config](https://github.com/frappe/crm/blob/v16.10.0/playwright.config.ts) и [auth](https://github.com/frappe/crm/blob/v16.10.0/e2e/tests/auth.setup.ts) найдены в образе, по умолчанию crm.test:8000 и запись storageState. Использован подход с /crm и изолированными браузерными контекстами B01. Не запускали изменяющую настройки установку и полную [Framework suite](https://github.com/frappe/frappe/tree/v16.67.1/frappe/tests). |
| [Trivy 0.77.0](https://github.com/aquasecurity/trivy), [Gitleaks 8.30.1](https://github.com/gitleaks/gitleaks), [pip-audit 2.10.1](https://github.com/pypa/pip-audit) | Apache-2.0, MIT, Apache-2.0 | Внешние локальные инструменты проверки. Не входят в образ. Зависимость выводов от актуальности баз и полноты сканирования. |

Существующие имитаторы проверяют запросы и отказы. Нет новых Helpdesk, GreenMail, WireMock, Toxiproxy, Locust и второго сканера OSV. Для FILE-06 минимальное решение на следующей проверке — изолированный [ClamAV](https://github.com/Cisco-Talos/clamav) с локальным потоком до выдачи, карантином, запретом скачивания при сбое или устаревших сигнатурах и безопасным тестовым образцом. На Mac с 8 ГБ и VM 3,825 GiB при swap 7925 MiB дополнительное потребление не измеряли. Сервиса и действующих проверенных сигнатур нет. FILE-06 NOT_TESTED. Файлы внешним сканерам не передавали.

## Разбор HIGH и CRITICAL

[Все 363 вхождения](e1-8478ddd/trivy.tsv) в образе приложения связаны с пакетом, путём, установленной версией, исправлением по базе и категорией ниже. 348 HIGH и 15 CRITICAL включают повторы по путям. База Trivy от 28.12.2026 07:15:49 UTC. Первый запуск прерван из-за отсутствия Java DB, повтор без JAR и WAR. Отсутствующая версия исправления в выдаче обозначена прочерком. Это результаты сопоставления пакетов. Достижимость из запроса CRM и отсутствие других уязвимостей не установлены. Все строки остаются открыты для независимой проверки.

| Категория | Вхождения | Решение |
|---|---:|---|
| PARSE | 11 | Приоритет проверки серверной обработки данных. orjson 3.11.9 (CVE-2026-120506 CRITICAL, CVE-2026-111182 HIGH), libxml2 (включая CVE-2026-6653), pdfkit, глобальный pypdf 6.21.4 (CVE-2026-150312). Изоляция декодера не распространяется на обработчики Framework. Нужна совместимая база и повтор регрессии JSON, XML, печати и PDF. |
| RENDER | 38 | Chromium common и headless-shell 156.0.8078.149, включая две строки CVE-2026-153128. Trivy указывает 156.0.8078.159 для этого ID. Отдельно сверить применимость к headless, запуск печати и версию в новой базе. |
| BUILD_JS | 12 | loader-utils, shell-quote, vite и другие средства сборки. Dev-сервер на B01 не опубликован. Проверить цепочку сборки, исключить ненужные пакеты из будущего runtime и перепроверить патч CRM. |
| WINDOWS | 3 | cross-spawn 7.0.6 CVE-2026-137199 в трёх каталогах. Указанная в описании Windows отсутствует в linux/amd64. Пакет остаётся в инвентаре. |
| BUILD_GO | 55 | stdlib Go в esbuild, включая четыре CRITICAL. Проверить замену бинарного инструмента сборки через совместимое обновление frontend. Применимость отдельных функций Go не подтверждена. |
| JS | 124 | Включены зависимости интерфейса и сокетов. Нужны сверка конечных бандлов и runtime worker, обновление upstream, повтор UI, HTML и websocket. |
| OS | 119 | Debian 13.8, включая системные библиотеки, curl и клиент MariaDB. Перепроверить патчи дистрибутива, обновлённую основу, восстановление и изоляцию. |
| PY | 1 | setuptools 70.3.0. Проверить путь упаковки и совместимость с указанным исправлением. |

[Семь прямых зависимостей](e1-8478ddd/pip-audit.json) не дали совпадений pip-audit. Это ограниченный список. Динамическая достижимость, JAR/WAR, отдельные сервисные образы и транзитивная лицензионная проверка открыты. Автоматическое обновление базы не проводилось. Скрипт [проверки журналов](pre-stage11-logs.py) считал совпадения четырёх шаблонов без вывода содержимого. В [22170 строках](e1-8478ddd/logs.json) открытых файлов и журналов восьми сервисов совпадений нет. Охват ограничен доступной синтетикой, без архивов gzip, полного исторического SDK, логов провайдеров и гарантии по произвольным секретам. [Предыдущие проверки](stage10-log-reload-2026-12-27.md) сохранены. ACL-06 PARTIAL.

Gitleaks при проверке подготовленного diff отметил четыре значения generic-api-key. Это SHA-256 файла gates/access.md в двух манифестах и двух файлов api.py в inputs_sha256. Сверка с git show кандидата включена в [автономную проверку](pre-stage11-check.py). Значения не редактировались и правила сканера не менялись.

Команда для локального образа с уже загруженной базой Trivy и переменной IMAGE из [инструкции](pre-stage11-ops.md).

```sh
trivy image --image-src docker --offline-scan --skip-db-update --skip-java-db-update \
  --skip-files "**/*.jar" --skip-files "**/*.war" --timeout 25m --parallel 2 --no-progress \
  --scanners vuln --severity HIGH,CRITICAL -f json -o "$PRIVATE/image.json" "$IMAGE"
gitleaks git --redact --log-opts=e06ca9ce..8478ddd5
```
