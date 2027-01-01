# Этап 02. Локальная сборка Frappe CRM 16.10.0

Единственный продукт — Frappe CRM 16.10.0 с приложением saures_crm. Команды ниже предназначены для Bash на Linux amd64 с локальным rootless Docker, Python 3.12 и Crane 0.22.1. Выполнять из корня проверенной ветки dev/frappe-crm. Подготовка загружает зависимости, компиляция работает без сети. Сборщик не вызывает Compose, не записывает images.json и не меняет сайт.

## Подготовка

```bash
export SAURES_DEVKIT=/workspace/saures-devkit
export PATH="$SAURES_DEVKIT/venv/bin:$SAURES_DEVKIT/bin:$PATH"
bash tools/codex/verify.sh
work=$(mktemp -d "$SAURES_DEVKIT/inputs-XXXXXXXX")
python3 -B tools/codex/prepare-inputs.py "$work"
bash tools/codex/build.sh --prepare-base
bash tools/codex/build.sh --verify-base
```

При повторном использовании готовой базы пропустите --prepare-base. Команда загружает linux/amd64 manifest 6eb72e0f из официального индекса c27868f8. Контрольные суммы исходной конфигурации, выгруженного слоя и итогового ID записаны в infra/canonical_image.py. Docker получает архив с одним слоем и исходной конфигурацией процесса без тегов. ID отличается от исторического образа. Путь --verify-base проверяет локальный ID, платформу и слой. Для загрузки подготовьте свободное место под два временных архива по 5,2 ГБ и копии Docker.

Исходники и пакеты компиляторов сверяются с тремя исходными манифестами проекта и tools/codex/devkit/media-tools.sha256. Последний фиксирует использованные 42 DEB для отдельной сборки мультимедиа. При наличии локальных копий можно заранее положить их в новый каталог $work/parts под именами из манифестов. При ошибке сохраняйте рабочий каталог для диагностики. Для повтора создайте новый.

## Системные библиотеки

```bash
bash tools/codex/build-debs.sh "$work" xml
bash tools/codex/build-debs.sh "$work" expat
bash tools/codex/build-debs.sh "$work" util
python3 -B tools/codex/fetch-debs.py --cache "$work"
```

Собирайте группы последовательно. Каждая использует отдельный контейнер с однослойной базой. Expat использует инструменты из xml/tools. Используйте только приватный рабочий каталог с подготовленными входами без посторонних файлов. Утилита импорта сверяет каждый итоговый DEB с соответствующим lock. Уже существующие файлы с другой суммой не заменяются. Для nginx требуется официальный nginx.org либо точный пакет в $work/os-patches. Проверки X11 и debian-libs, SDK и JavaScript описаны в [README](../SAURES-CRM-frappe/infra/README.md).

## PyAV 19.1.0 и FFmpeg 9.1

При отсутствии локального тега saures-media-tools:trixie в проверенном окружении можно собрать компилятор из подготовленных пакетов. Сначала проверьте наличие закреплённого образа Python через docker image inspect. Если его нет, загрузите через docker pull --platform linux/amd64 по ссылке из FROM.

```bash
(cd "$work/media-tools" && sha256sum -c "$OLDPWD/tools/codex/devkit/media-tools.sha256")
docker --context default build --network none --pull=false --platform linux/amd64 \
    -t saures-media-tools:trixie -f - "$work/media-tools" <<'DOCKERFILE'
FROM python@sha256:6d1ef73b35eb9aa9e2e268517bc82e2e8ec7a74dbac397b46c70b020331084d0
RUN --mount=type=bind,target=/packages,ro dpkg -i /packages/*.deb && apt-get check
DOCKERFILE
(cd SAURES-CRM-frappe/infra && python3 -B prepare_media.py)
```

При расхождении media.lock не переносите candidate в runtime. Сохраните оба манифеста и повторите проверку сборки и матрицы форматов.

## Две сборки

```bash
SAURES_USE_FLAT_BASE=1 bash tools/codex/build.sh
```

Без переменной используется исходный закреплённый многослойный образ из gates/build.py при наличии в локальном Docker. Сборщик проверяет чистую рабочую копию, входы, штатный контекст, upstream, pip check и тесты приложения. При повторе сверяются source SHA-256 и Docker Image ID. Для VFS предварительная оценка составляет размер базы × число COPY и RUN, около 25,04 ГБ для пяти RUN вместо 150,23 ГБ для прежних 30 операций на однослойной базе. Один RUN собирает интерфейс отдельно, четыре добавляют слои к базе. Итоговый образ содержит пять слоёв. Это предварительная оценка одного прохода на общем диске рабочей копии и Docker. Пиковый расход может быть выше. Учитывайте также временные данные и кеш двух запусков. При недостатке места используйте локальный Linux Engine с достаточным диском. Не удаляйте чужие тома или данные.

В Codex на VFS обе сборки ревизии `0d2f58e` прошли проверки каждого образа, но Docker Image ID различаются. Статус повторяемости BLOCKED. Подробности в [журнале проверок](TECH-222.md#оптимизация-docker-vfs-и-повторная-сборка-saures-crm).
