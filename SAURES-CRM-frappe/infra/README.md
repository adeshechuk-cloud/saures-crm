# SAURES Frappe CRM 16.10.0 — отдельный локальный контур

Скрипты запуска поддерживают Windows и macOS с локальным Docker Desktop. Контейнеры, сайт, резервирование и восстановление необходимо проверять на каждой машине; наличие скриптов не означает установленную CRM.

Для новой изолированной сборки в `SAURES-CRM-frappe/infra` подготовьте локальный кеш SDK. Используйте Python с pip, на Windows замените `python3` на `py -3`. Для повторной сборки достаточно готового кеша.

```sh
python3 -m pip download --platform manylinux_2_28_x86_64 --python-version 3.14 --implementation cp --abi cp314 --only-binary=:all: --no-deps --require-hashes --dest .runtime/sdk -r messenger.lock -r decoder.lock -r renderer.lock
```

В `messenger.lock` зафиксированы шесть универсальных пакетов. Для проверки PDF в изолированном процессе используется pypdf из decoder.lock. В локальной сборке Framework установлен тот же проверенный pypdf 7.4.2. Сборка сверяет SHA-256 и устанавливает пакеты без сети. Зависимости httpx, httpcore, aiohttp и pydantic входят в базовый образ.

## Подготовка исправлений для B01

В каталоге `infra` на локальном Docker Desktop с зафиксированной базой linux/amd64 выполните

```sh
sh os-patches.sh
sh js-patches.sh
sh libxml2-prepare.sh
```

Для локального B01 скрипт os-patches.sh отдельно загружает семь [закреплённых пакетов X11](x11-patches.lock) и [пять библиотек ACL, NSS, SQLite, systemd и udev](debian-libs.lock) по контрольным суммам из подписанного индекса Debian forky. База остаётся trixie. Источники APT образа не меняются. Это смешанный комплект для синтетической проверки. [Пробная установка](../../work/frappe-adaptation-evidence/e1-x11/trial.json) не даёт допуска в эксплуатацию. После обновления пакетов trixie нужно проверить возможность возврата к одному выпуску.

После установки зависимостей сборка удаляет pip из окружений Bench и системного Python. В стандартной библиотеке остаётся ensurepip. В одноразовом контейнере без сети gates/build.py создаёт временный venv и запускает из него pip check с явным указанием интерпретатора Bench.

Для libexpat1 используйте [рецепт Expat](../../work/frappe-adaptation-evidence/e1-55dd8d5/expat-build.sh) и [контрольные суммы](../../work/frappe-adaptation-evidence/e1-55dd8d5/expat-inputs.sha256). К исходникам Debian 2.11.0-2 добавлен [патч разработчиков](https://github.com/libexpat/libexpat/pull/1537). Сохраните ответ API по полям patch_api и header из [протокола](../../work/frappe-adaptation-evidence/e1-55dd8d5/expat-package.json) как upstream.patch и проверьте суммы всех четырёх файлов перед сборкой без сети. Список для скрипта должен называться inputs.sha256. Из каталога infra установите EXPAT_DEBS в путь к результату проверенной сборки.

```sh
set -eu
lock="$PWD/expat-patches.lock"
test -f "$lock" && test ! -L "$lock" || exit 1
read -r checksum deb extra < "$lock"
test -z "$extra" && test "${deb##*/}" = "$deb" || exit 1
case "$deb" in libexpat1_*_amd64.deb) ;; *) exit 1 ;; esac
test ! -L .runtime && test ! -L .runtime/expat-patches || exit 1
test -f "${EXPAT_DEBS:?}/$deb" && test ! -L "$EXPAT_DEBS/$deb" || exit 1
(cd "$EXPAT_DEBS" && shasum -a 256 -c "$lock")
mkdir -p .runtime/expat-patches
test ! -e ".runtime/expat-patches/$deb" && test ! -L ".runtime/expat-patches/$deb" || exit 1
cp "$EXPAT_DEBS/$deb" ".runtime/expat-patches/$deb"
(cd .runtime/expat-patches && shasum -a 256 -c "$lock")
```

Восемь пакетов util-linux для B01 собираются отдельно из [закреплённых исходников и инструментов](../../work/frappe-adaptation-evidence/e1-continuation/util-inputs.sha256). [Автономный рецепт](../../work/frappe-adaptation-evidence/e1-continuation/util-build.sh) запускается в изолированном контейнере по [инструкции](../../work/frappe-adaptation-evidence/e1-continuation.md). Папка с результатами сборки содержит и другие пакеты. Для импорта проверенного комплекта задайте `UTIL_DEBS` как абсолютный путь к папке с результатами и из `infra` выполните

```sh
set -eu
test -n "${UTIL_DEBS:?}"
lock="$PWD/util-patches.lock"
(cd "$UTIL_DEBS" && shasum -a 256 -c "$lock")
test ! -L .runtime && test ! -L .runtime/util-patches || exit 1
mkdir -p .runtime/util-patches
while read -r hash name; do
    test ! -L "$UTIL_DEBS/$name" && test ! -e ".runtime/util-patches/$name" && test ! -L ".runtime/util-patches/$name" || exit 1
    cp "$UTIL_DEBS/$name" ".runtime/util-patches/$name"
done < "$lock"
(cd .runtime/util-patches && shasum -a 256 -c "$lock")
```

При повторном использовании уже заполненного каталога достаточно последней проверки с абсолютным путём к lock. Несовпадение хешей блокирует сборку. Сохраняются запрет внешней сети, нулевой набор полномочий и запрет получения привилегий в B01. Открытые результаты сканера остаются в SEC-01.

Сборка сверяет все восемь пакетов util-linux. После проверки версий dpkg удаляет неиспользуемую библиотеку `liblastlog2-2` без принудительного снятия зависимостей. В итоговом образе остаются семь пакетов комплекта, включая защищённый `login`. При проверке образа контролируется отсутствие `liblastlog2.so`.

Каталог `.runtime` остаётся за пределами Git. Скрипт для XML сверяет 79 файлов с `libxml2-inputs.sha256` до распаковки и сборки. Debian APT проверяет подписанные индексы. SHA-256 исходного архива Ubuntu сверялся по подписанному индексу noble-security. В пакет Debian 13 перенесены восемь исправлений из исходников версии 2.9.14+dfsg-1.3ubuntu3.10. Для CVE-2026-76781 адаптирована одна строка контекста. Изменяемые строки патча сохранены. Компиляция идёт без сети. Готовый пакет допускается к сборке приложения только при совпадении с `xml-patches.lock`. Если зеркало изменилось, используйте проверенный кеш либо отдельно проверьте новые входы и повторите квалификацию.

Сборка рассчитана на MariaDB. Драйвер PostgreSQL с вложенными библиотеками Kerberos, клиент PostgreSQL и цепочка iproute2 → libtirpc удалены. Для печати используется PlutoPrint 0.24.0 из renderer.lock для CPython 3.14 и linux/amd64. В отличие от 0.23.0 этот wheel не содержит отдельных библиотек libkrb5. При сборке проверяются отсутствие таких библиотек в виртуальном окружении, создание и чтение PDF. Для MariaDB сохранены mysqlclient и утилиты дампа. Используется [стабильный пакет NGINX для Debian 13](https://nginx.org/en/linux_packages.html) 1.30.9 с закреплённым SHA-256. Сохранены конфигурация Frappe, типы MIME, защитные заголовки и журналы контейнера. Штатный сервер по умолчанию удалён. Для обновления сверить подпись Release ключом NGINX, SHA-256 Packages и пакета, обновить os-patches.lock и повторить TLS, WebSocket, проверку прав и восстановления. При несовпадении хеша сборка прерывается.

В локальной версии Framework 16.67.1+saures.2 используется адаптер Python json. Git остаётся на стадии сборки интерфейса. В рабочем образе bench импортирует GitPython с `GIT_PYTHON_REFRESH=quiet`. Операции Git внутри контейнера недоступны. Для новых проектов B01 пять постоянно работающих служб приложения и одноразовые операции ops запускаются с `cap_drop: ALL` и `no-new-privileges`. Профиль рабочего сайта на 18800 не меняется. Результаты сканирования и применимость исправлений фиксируются раздельно.

### Служебные образы синтетического B01

Используйте только отдельный проект B01 и новые тома. MariaDB и Redis запускаются через штатные entrypoint от mysql и redis с нулевыми дополнительными полномочиями. Идентификаторы двух локальных образов linux/amd64 закреплены в b01.py по [результату проверки](../../work/frappe-adaptation-evidence/e1-af77e5c/service-images.json). Для подготовки из корня полной копии репозитория выполните следующую команду с локальным Docker Desktop и уже загруженными базовыми образами из [Dockerfile](../../work/frappe-adaptation-evidence/e1-service-images/Dockerfile).

```sh
python3 -B work/frappe-adaptation-evidence/e1-service-images/rebuild.py
```

Последним аргументом можно передать каталог локального кеша с подкаталогами deb и apk. Скрипт проверяет хеши, собирает и испытывает образы без подключения к сайту. При несовпадении полученных image ID с DB и REDIS требуется отдельная проверка происхождения, сканирование и обновление закреплённых идентификаторов в ревью. Создание и запуск B01 не подбирают теги и не загружают замену. Для старого синтетического проекта сохраните его ревизию, исходные образы, каталог состояния и тома. Переход проверяйте через восстановление на копии. Рабочий профиль на 18800 использует собственные настройки.

## Проверка аудио и видео

Для новой сборки подготовьте кеш `.runtime/media/runtime` из исходников PyAV 19.1.0 и FFmpeg 9.1 под Linux x86_64, CPython 3.14. Если кеш уже есть, `local.py` сверит его с `media.lock`. Для новой машины из каталога `infra` выполните команды ниже. На Windows используйте `py -3` и передайте Dockerfile через файл.

```sh
docker build --platform linux/amd64 --pull=false -t saures-media-tools:trixie - <<'EOF'
FROM python@sha256:6d1ef73b35eb9aa9e2e268517bc82e2e8ec7a74dbac397b46c70b020331084d0
RUN sed -i 's|http://deb.debian.org|https://deb.debian.org|g' /etc/apt/sources.list.d/debian.sources && apt-get update && apt-get install -y --no-install-recommends \
    gcc=4:14.2.0-1 libc6-dev=2.41-12+deb13u6 make=4.4.1-2 pkg-config=1.8.1-4 xz-utils=5.8.1-1+deb13u2
EOF
python3 prepare_media.py
```

Сборка инструментов использует Debian и требует сети. `prepare_media.py` загружает исходные архивы и инструменты сборки, если их ещё нет в `.runtime/media`. `media.Dockerfile` сверяет четыре SHA-256 и выполняет сборку без сети. В образ включаются только локальный wheel, семь динамических библиотек и тексты лицензий. Хеши выходных файлов входят в `media.lock` и идентификатор исходников контура. При расхождении сборку нужно проверить заново, включая состав библиотек и матрицу форматов. Подробности в [отчёте этапа 8](../../work/frappe-adaptation-evidence/stage8-media-2026-12-27.md).

Из папки `SAURES-CRM-frappe/infra` в обычной Windows-консоли:

```cmd
SAURES-FRAPPE.cmd preflight
SAURES-FRAPPE.cmd prepare-images
SAURES-FRAPPE.cmd install
SAURES-FRAPPE.cmd start
SAURES-FRAPPE.cmd status
SAURES-FRAPPE.cmd stop
```

На macOS в терминале из той же папки:

```sh
python3 local.py preflight
python3 local.py prepare-images
python3 local.py install
python3 local.py start
python3 local.py status
python3 local.py stop
```

Для уже установленного сайта запустите Docker Desktop и создайте ярлык на рабочем столе из папки `infra` (один раз).

```sh
ln -s "$PWD/SAURES-FRAPPE.command" "$HOME/Desktop/SAURES CRM.command"
```

Двойной щелчок по ярлыку запускает остановленный контур или использует уже работающие шесть служб. После ответа HTTP 200 от `/login` открывается [главная страница SAURES CRM](http://127.0.0.1:18800/crm). При частичном запуске проверьте `python3 local.py status`. Закрытие браузера оставляет службы запущенными. Для остановки выполните `python3 local.py stop` из папки `infra`.

Для macOS принимается только контекст Docker Desktop `desktop-linux` с локальным сокетом `~/.docker/run/docker.sock`. Другие контексты и перенаправление Docker через переменные окружения отклоняются.

Для WebSocket включён Docker init. При обновлении ранее созданного контура требуется отдельное пересоздание только остановленного контейнера WebSocket с сохранением томов и проверкой image lock. Штатный `start` использует `--no-recreate` и проверяет наличие init. [Проверка обновления и восстановления вложений](../../work/frappe-adaptation-evidence/stage1-macos-followup-2026-12-26.md).
Локальный launcher выбирает две свободные подсети `/24` в `172.16.0.0/16`, проверяя существующие Docker-сети; на macOS также отклоняется подсеть с отдельным маршрутом хоста. Выбор записывается в owner-маркер и применяется при следующих операциях с тем же контуром. Backend, MariaDB и Redis находятся только во внутренней сети. Только nginx frontend подключён также к ingress bridge для публикации HTTP на loopback: это даёт frontend техническую возможность исходящего доступа в сеть, хотя штатная конфигурация nginx использует её для локального входящего трафика. До отдельной проверки сетевой политики не использовать этот контур для реальных данных.

Слой расширения использует локально сохранённый wheel `flit_core 3.12.0` для сборки Python-пакета без сети внутри контейнера. Источник: [PyPI flit_core 3.12.0](https://pypi.org/project/flit-core/3.12.0/), лицензия BSD-3-Clause, SHA-256 `e7a0304069ea895172e3c7bb703292e992c5d1555dd1233ab7b5621b5b69e62c`. Wheel входит в контрольный хэш исходников слоя.

Статические файлы SAURES из `saures_crm/public` подключаются к штатному каталогу `assets/saures_crm` при сборке образа. Базовый runtime-образ не содержит Node, поэтому `bench build` для этого слоя не используется; JS, CSS и изображение не требуют компиляции. После установки проверьте ответы `200` для `/assets/saures_crm/js/counterparties.js` и `/assets/saures_crm/css/counterparties.css`.

По умолчанию двойной клик по CMD выполняет только preflight. Требуется вручную запущенный Docker Desktop (локальный Linux Engine/Compose) и доступ к официальным registry. `prepare-images` требует подтверждения `FETCH`, загружает официальный `ghcr.io/frappe/crm:v16.10.0`, `mariadb:11.8`, `redis:7.2-alpine`, фиксирует фактические digest и собирает только локальный слой `app/saures_crm` с отключённой сетью сборки. Версия тега CRM недостаточна: проверяются 1264 отслеживаемых исходных файла release commit `3f710ff8f656032a52e9ba7a582d760d78df0d2a`, CRM 16.10.0, Frappe 16.x, Python 3.14 и ID образа. Если образ с этим тегом не соответствует release, установка блокируется. Digest не угадывается, нет `latest` и автоматического обхода проверки.

`install` создаёт только новый проект с уникальным именем/маркером, отдельные тома MariaDB и сайта; запросит `INSTALL` и новый пароль Administrator (16–128 символов) дважды. Не передавайте пароль в аргументах. Пароль DB создаётся случайно в отдельном Docker secret volume; frontend/backend его не монтируют. После установки сайт остановлен, без подтверждения `start` ничего не публикуется. `start` поднимает только собственный новый контур. Адрес-кандидат: `http://127.0.0.1:18800/`, native CRM `/crm`. Доступность приложения необходимо подтвердить тестом; статус «запущены контейнеры» не равен готовому сайту.

После первичной настройки Frappe проверьте, что штатная `FCRM Settings.currency` совпадает с валютой сайта (`System Settings.currency`); для синтетического контура используется RUB. Пустое значение CRM может вызвать попытку получения курса RUB→USD при создании сделки, а backend во внутренней сети не имеет внешнего доступа. Настройте валюту средствами Frappe CRM; не подставляйте фиктивный курс и не открывайте backend egress. Пропуск onboarding CRM не означает подключения почты или других каналов.

HTTP пробрасывается только на `127.0.0.1:18800`; MariaDB/Redis не пробрасываются. Общий scheduler и workers выключены. Сервис reminders во внутренней сети каждые 30 секунд проверяет только задачи SAURES и создаёт CRM Notification. При включении почты, очереди писем или общего scheduler процесс останавливается. Для штатного запуска проверяются семь сервисов. Почта и телеметрия отключены настройками; отсутствие egress у внутренних сервисов и полноценная работа асинхронных функций подлежат проверке после запуска. Не использовать реальные персональные данные, провайдеры, секреты или базы R31/R32. Частично созданный контур автоматически не сбрасывается/не присваивается другому владельцу. `stop` проверяет метки владения и останавливает только точные ID собственных контейнеров; тома не удаляются.

## Backup / restore

Хостовому Python для шифрования архива требуется пакет `cryptography`. Устанавливайте его в отдельное виртуальное окружение и запускайте `local.py` Python из этого окружения; системный Python менять не требуется.

```cmd
SAURES-FRAPPE.cmd stop
SAURES-FRAPPE.cmd backup synthetic-2026-12-22.sfrappe
SAURES-FRAPPE.cmd verify-backup synthetic-2026-12-22.sfrappe
SAURES-FRAPPE.cmd restore-rehearsal synthetic-2026-12-22.sfrappe
```

Резервирование требует остановленного принадлежащего этому контуру сайта. Парольная фраза вводится интерактивно, шифрование AES-GCM/PBKDF2 привязано к точному image lock, файл создаётся исключительно в `infra/backups/` без перезаписи. Архив содержит собственный DB backup, конфигурацию и публичные/приватные файлы. Проверка аутентифицирует файл; это не подтверждение его пригодности к работающему восстановлению. Прерванная запись может оставлять негодный зашифрованный файл, `verify-backup` его отклонит. Размер ограничен 128 МиБ полезных данных; остановленный исходный контур не запускает HTTP.

`restore-rehearsal` требует пароль и `RESTORE-NEW`, проверяет архив и создаёт **отдельный новый непубликуемый** проект со своим набором томов и БД. Проверка на синтетических данных описана в [отчёте macOS](../../work/frappe-adaptation-evidence/stage1-macos-2026-12-26.md). Для пользовательской базы требуется отдельная квалификация. Не передаётся `--force` в основной сценарий запуска, официальный внутренний restore вызывается только на только что созданном отдельном тестовом сайте. Восстановленный контур останавливается, не получает owner-маркер запуска и не публикует HTTP. Исходная база не перезаписывается. Не удалять вручную маркеры и не переиспользовать тома. Для промышленного восстановления требуется независимый реальный прогон.
