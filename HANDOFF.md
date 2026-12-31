# SAURES CRM · Передача работ

31.12.2026 · G-E1 OPEN / REVIEW_PENDING · Этап 11 закрыт.

[CI № 52833579662](https://github.com/adeshechuk-cloud/saures-crm/actions/runs/52833579662/job/163602172643) · попытка 2, задание offline № 163602172643, runner № 51. GitHub подтвердил success в 01:32 UTC 31.12.2026. Сверены обязательные шаги и четыре SHA-256. Повторно не запускать.

[Инструкция и протокол 31 декабря](work/frappe-adaptation-evidence/checkpoint-20261231-38cba61/report.md) · [Сводки на Drive](https://docs.google.com/document/d/18VOmfLTEH9c_XLErMYhTC4R5nJsKs9a98jZ1h7rOHvM/edit).

В отдельной среде Codex Cloud с репозиторием ID 1490004428 проверить чистую dev/frappe-crm, выполнить e1_review.inventory и сверить подтверждение одноразовой регистрации и её снятия у оператора. На Mac не выполнять команд и не подключать его каталоги. Для B01 отдельно нужен доверенный хост с локальным Docker. До испытаний проверить совместимость ОС, в том числе блокировки и владельца файлов.

## С чего продолжить

В отдельном чистом каталоге на защищённом диске вне синхронизации, только если ещё нет рабочей копии, получить исходную ветку с полной историей. Для существующей копии начать с проверки каталога, origin и состояния. Пример для PowerShell.

```powershell
git clone --branch dev/frappe-crm https://github.com/adeshechuk-cloud/saures-crm.git saures-dev
Set-Location saures-dev
git status --short --branch
git remote get-url origin
git rev-parse HEAD
git ls-remote origin refs/heads/dev/frappe-crm refs/heads/work/b01-recovery-20261230
```

dev/frappe-crm · f55e0f22dd7a119bda2e2d2548338e1f481762e6

work/b01-recovery-20261230 · 38cba615f25bb369a9d5415897bb55b10cdf5be3 · [один новый коммит, 16 файлов](https://github.com/adeshechuk-cloud/saures-crm/compare/f55e0f22dd7a119bda2e2d2548338e1f481762e6...38cba615f25bb369a9d5415897bb55b10cdf5be3). Сверять отдельно от целевого кандидата.

При новых коммитах изучить разницу. Не сбрасывать существующие изменения. Ветка work/verification-20261230-f55e0f2 содержит сводки, протоколы и комплект отдельного runner. Её нельзя использовать как кандидата для допуска.

## Ревизии и образы

Код 18800 · c4b02c4eb2d32f472d532e088505fea22da1d401. В отчёте Drive исходный образ начинается на 15ff572d, пересобранный на fa58eaab. Текущий запуск на новом хосте не проверялся.

Исторический B01 на ebb25f7 предшествовал двум окнам наблюдения из [позднего отчёта](https://github.com/adeshechuk-cloud/saures-crm/blob/86acf21bed60b7c3b0a35c08e62fd79e655787da/work/frappe-adaptation-evidence/e1-b01-18811-20261230.md). В них использован образ sha256:0c3005c81d4ba2fb27322b5b94b0d2c99e1f110852b9594cd1f5ef6d7e0c9c56 от 4fd3321. Служебные ID взять из infra/b01.py и сверить с локальными объектами. Подмена ID запрещена.

## Документы

[Состояние](PROJECT-STATUS.md) · [Очередь](NEXT-TASKS.md) · [Блокеры](BLOCKERS.md) · [Решения](DECISIONS.md) · [Протокол](work/frappe-adaptation-evidence/checkpoint-20261230-f55e0f2/report.md) · [Опись и восстановление](work/frappe-adaptation-evidence/checkpoint-20261230-f55e0f2/manifest.md) · [QA](work/frappe-adaptation-evidence/checkpoint-20261230-f55e0f2/qa.md) · [Аудит](work/frappe-adaptation-evidence/checkpoint-20261230-f55e0f2/audit.md) · [Журнал](docs/TECH-222.md) · [Контрольная точка Drive](https://drive.google.com/drive/folders/1K7liuo81L-bNtkCy5WTJzAnmPNCnieCw).

Для B01 на 18811 есть также [предыдущий протокол](https://github.com/adeshechuk-cloud/saures-crm/blob/f55e0f22dd7a119bda2e2d2548338e1f481762e6/work/frappe-adaptation-evidence/e1-b01-closure-20261230.md). По нему код испытаний — 5196862, образ приложения прежний. [План из 133 проверок](https://github.com/adeshechuk-cloud/saures-crm/blob/f55e0f22dd7a119bda2e2d2548338e1f481762e6/work/frappe-adaptation-evidence/e1-b01-coverage.json) требует подтверждений. [Возврат с Drive и проверка G-E0](https://github.com/adeshechuk-cloud/saures-crm/blob/38cba615f25bb369a9d5415897bb55b10cdf5be3/work/frappe-adaptation-evidence/e1-b01-run-20261231.md). По протоколу 41 частичный результат и 92 без индивидуальных подтверждений, независимых PASS нет.

До начала правок прочитать AGENTS.md и docs/GRAPHIFY-PONYTAIL.md. Для прогона G-E0 использовать внешний доверенный источник подтверждения. Окно G-E0 заканчивается 11.01.2027 в 18:48:54 UTC, окно CI для f55e0f2 заканчивается 13.01.2027 в 20:27:25 UTC.