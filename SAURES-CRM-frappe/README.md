# SAURES CRM — Frappe adaptation

22.12.2026: owner approved Frappe CRM v16.10.0 as new base. Engineering only in this folder; R31/R32 and databases are read-only and not to be used by this deployment. Local Windows only, isolated, synthetic data until verified acceptance. No production migration or public cloud without separate owner approval.

Scope: dashboard, unified counterparty, lead/deal pipelines and cards, tasks, product catalog/items, communications, settings. Advanced manager-specific visibility and extended role matrix deferred. Native authentication/access checks, integrity, secrets, backup/restore and independent review remain mandatory. External delivery only with confirmed test credentials, no fake sends. All existing G-E0/G-E1 statuses remain OPEN. Implementation must preserve upstream AGPL obligations.

Prior evidence: ../work/open-source-crm-evaluation-2026-12-22/. New evidence: ../work/frappe-adaptation-evidence/. Six roles continue under existing project AGENTS.md. Infrastructure and app authored separately by agents; deployment/acceptance is not established by static checks.

## Этап 5.1 · Профиль проверок Frappe

Актуальный профиль для macOS и Windows, локальной синтетической среды и MariaDB описан в [матрице требований](gates/requirements.md). [Открытые вопросы](gates/blockers.json) сверяются с отдельным заключением независимого проверяющего. Условия G-E0-FOUNDATION и G-E1 остаются открытыми.

Из корня чистой ветки `dev/frappe-crm` в Python 3.12 с openpyxl 3.1.5 выполните следующие команды. Результаты сохраняйте вне рабочего дерева.

```sh
revision=$(git rev-parse HEAD)
python3 -B -m unittest discover -s SAURES-CRM-frappe/gates
python3 -B SAURES-CRM-frappe/gates/check.py --revision "$revision"
python3 -B SAURES-CRM-frappe/gates/check.py --revision "$revision" --require-gate G-E0-FOUNDATION
python3 -B SAURES-CRM-frappe/gates/check.py --revision "$revision" --require-gate G-E1
```

Первая команда проверки ревизии сверяет исходное ТЗ, индивидуальный граф W1, связанные тесты и контрольные суммы. Код 0 означает успешный сбор сведений. Оба вызова с `--require-gate` возвращают 2 до подключения доверенной аттестации. Утверждение допуска из локального файла исключено. Ошибки входных данных прерывают сбор.

При наличии закреплённого образа CRM и локального кеша из [инструкции](infra/README.md) команда `python3 -B SAURES-CRM-frappe/gates/build.py --revision "$revision"` собирает отдельный образ без замены штатного images.json. В одноразовых контейнерах без сети запускаются проверка 1264 файлов upstream и модульные тесты. Запуск сайта и запись в БД исключены.

В [GitHub Actions](../.github/workflows/frappe-checks.yml) предусмотрен ограниченный прогон с правами чтения. Автоматический запуск по push включается переменной репозитория `SAURES_FRAPPE_CI=1`. Ручной запуск доступен после регистрации workflow в основной ветке GitHub. Пропущенный запуск не подтверждает CI. Для квалификации нужны сверка SHA, результатов и архива через GitHub API, испытания стенда и независимое заключение. Ревизия с отчётом хранится отдельно от проверенной ревизии.
