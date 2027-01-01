# SAURES CRM Development

Цель — автономная разработка Frappe CRM 16.10.0 в dev/frappe-crm на Linux AMD64. [Паспорт](PROJECT-PASSPORT.md), [план](ROADMAP.md), [матрица](ACCEPTANCE-MATRIX.md). Данные [прошлой машины](previous-environment.json) исторические. Не выдавайте их за актуальную проверку.

## Установка

Используйте существующий checkout. Каждая облачная задача изолирована. Дополнительный worktree не нужен. Требуются Git, Docker с Buildx и Compose, Node 24, npm, uv, Python 3.12 с venv, Java 21, системный Chromium, Bash, jq, ripgrep и инструменты Debian. Установка проверена на Debian 13. install-system.sh — отдельная вспомогательная команда для apt, не устанавливает Docker, Node и uv. На управляемом хосте системные пакеты автоматически не меняются.

```bash
git status -sb
git ls-remote origin refs/heads/dev/frappe-crm
export SAURES_DEVKIT=/workspace/saures-devkit
tools/codex/setup.sh --full
export PATH="$SAURES_DEVKIT/venv/bin:$SAURES_DEVKIT/cli/node_modules/.bin:$SAURES_DEVKIT/bin:$SAURES_DEVKIT/serena-env/bin:$SAURES_DEVKIT/nginx/usr/sbin:$PATH"
tools/codex/maintenance.sh
tools/codex/check-recovery.sh
tools/codex/graph.sh rebuild
tools/codex/verify.sh
```

Без --full устанавливаются инструменты Python и локальный источник Ponytail. С --full добавляются Python 3.14.11, Serena, Context7, Allure, Yarn, RTK, Mailpit, k6, WireMock и nginx. Версии инструментов закреплены в tools/codex/devkit. Манифест локальной установки — config/environment.txt в каталоге комплекта. Контрольные суммы nginx относятся к Debian 13 AMD64. Для другого дистрибутива проверьте совместимость отдельно.

Файлы .codex задают предпочтительные модели. Основная модель облачного сеанса может отличаться. До четырёх агентов. Для аналитика, ревьюера и архитектора выбран режим чтения. Graphify нужен координатору, backend, архитектору и ревьюеру. Применяйте Ponytail выборочно по [инструкции](GRAPHIFY-PONYTAIL.md). GitHub используется координатором и DevOps, Playwright — QA и frontend, Serena — разработчиками. Для тестов доступны WireMock, Mailpit, Allure и k6. Применяйте RTK для сокращения вывода. Не отправляйте исходники в Context7, не запускайте все MCP автоматически. В задания включайте роль, SHA, разрешённые пути, контекст, ограничения, проверяемые критерии и формат доказательств.

## Проверки и границы

```bash
export PYTHONPATH=$PWD/SAURES-CRM-frappe/app/saures_crm
for suite in "$PYTHONPATH/tests" SAURES-CRM-frappe/infra SAURES-CRM-frappe/gates; do
  "$SAURES_DEVKIT/python/bin/python3" -B -m unittest discover -s "$suite" -v || exit 1
done
```

verify.sh сообщает BLOCKED, если тесты исторического сборщика отсутствуют. build.sh требует build_image.py и canonical_image.py. Переменную SAURES_USE_FLAT_BASE=1 разрешено задавать только для проверенной однослойной базы. Объём диска 63 ГиБ оказался недостаточным для безопасной загрузки всей CRM в Docker VFS. Рекомендуется от 120 ГиБ. Не удаляйте существующие образы или тома. Используйте [штатный launcher](../SAURES-CRM-frappe/infra/README.md) только на поддерживаемой платформе. На текущей версии Linux preflight завершается отказом.

Только изолированные синтетические данные. Основной сайт saures-test.localhost на 127.0.0.1, порт 18800. Проверка кандидата на 18801. Квалификационный сайт saures-qualification.localhost на 18810. Сверяйте владельца контейнеров, SHA, image lock и реальные порты. Исторические имена не гарантируют принадлежности стенду. Проверяйте ping до входа через интерфейс, затем выполните матрицу. Реальные интеграции отключены.

## Резервное копирование

```bash
export SAURES_BACKUP_DIR=/workspace/saures-backups
tools/codex/backup.sh
# Подставьте путь из вывода backup и новый каталог
tools/codex/restore.sh "$BACKUP" "$NEW_DIRECTORY"
```

Остановите параллельные изменения. Предпочтителен чистый checkout. Храните bundle и патч в закрытом каталоге вне Git. Коммиты всех ссылок входят в bundle. Патч включает только отслеживаемые изменения SAURES-CRM-frappe, docs, tools/codex, .codex и AGENTS.md. Новые файлы перечислены по именам. Проверьте и зафиксируйте нужные исходники до резервирования. Восстановление рассчитано на собственную доверенную копию, проверяет SHA256SUMS и HEAD, применяет проверенный патч в отдельном каталоге и оставляет origin на bundle. Перед публикацией сверяйте разрешённый репозиторий и remote. Секреты, сайт и Docker-тома не входят в процедуру восстановления приложения.

Ежедневный отчёт включает дату, этап, номер задачи, ветку, начальный и итоговый SHA, Image ID, файлы и дефекты, числа тестов и пропусков, независимые QA и ревью, модели и инструменты, блокеры, публикацию, резервную копию, следующий шаг и решения владельца.
