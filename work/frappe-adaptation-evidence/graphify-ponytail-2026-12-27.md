# Graphify и Ponytail — 27.12.2026

Ветка `dev/frappe-crm`. Начальный origin и отдельное рабочее дерево — `d80d61046df9995230ecc6fa5a0789bd9af5d2ff`. Основная локальная ветка при старте — `19f9a70`, три дополнительных коммита и незакоммиченный отчёт. Во время проверки локальная ветка продвинулась до `31c8a34`. Для изоляции использовано `git worktree add --detach` от origin. Публикация только собственного коммита через `git push origin HEAD:refs/heads/dev/frappe-crm` после проверки HEAD. Изменения касаются инструментов разработки. Решения о готовности MVP, G-E0 и G-E1 остаются за владельцем.

[Инструкция и команды](../../docs/GRAPHIFY-PONYTAIL.md) · [Правила](../../AGENTS.md) · [Область](../../SAURES-CRM-frappe/.graphifyignore)

## Установка и границы

- Graphify — [README](https://github.com/Graphify-Labs/graphify/blob/64c17f0f08cccbb0ac08a538d5879ddf136c4352/README.md), HEAD 26.12.2026. Версия 0.9.134 совпала с pyproject и PyPI. Изначально обнаружен только коннектор. Установлен CLI из wheel в `~/.local/share/uv/tools/graphifyy`, исполняемый файл `~/.local/bin/graphify`. Системный Python 3.9.6 ниже минимума. Временный uv 0.14.0 из PyPI установил Python 3.12.16 и 31 пакет из готовых сборок. Без sudo и сторонних установочных скриптов. CLI запускается по полному пути. В `codex app-server` запрос `skills/list` вернул graphify, enabled, repo. Установщик добавил стандартный блок и PreToolUse, оба заменены проектными правилами без автоматического обхода. Локальный SKILL.md исключён из Git.
- Ponytail — [README](https://github.com/DietrichGebert/ponytail/blob/c01848810e995f356b91dfcf5d1d24fa8c5dda67/README.md), HEAD 14.12.2026. Оригинал 5.4.0, MIT. В Codex установлен отдельный пакет `engineering-suite-ponytail` 2.0.0, MIT, `~/.codex/plugins/cache/openai-curated-remote/engineering-suite-ponytail/2.0.0/skills/ponytail/SKILL.md`. Проверены manifest, `codex plugin list` и доступный в текущей сессии навык. Текст отличается от оригинала. Общие принципы — повторное использование, штатные механизмы, минимальный объём, сохранение валидации. Установленный вариант содержит `disable-model-invocation: true` и использует комментарий `ponytail:` вместо `shortcut:`. Пакет не переустанавливался. В отдельном запросе CLI `skills/list` Ponytail отсутствовал. Автоматическая активация в CLI не подтверждена. Использован явный вызов в Desktop и правила AGENTS.md.
- Проверены глобальные настройки Codex по относящимся к инструментам ключам, проектные настройки и пути навыков. Платные API, внешние embeddings, новые доверенные hooks, CI, Docker и загрузка исходников в облачный индекс не использовались. Сеть для Git, официальной документации и пакетов. Проверка активных Actions через публичный API вернула HTTP 404. В локальных workflows нет push-триггера для dev/frappe-crm.

## Граф и проверка исключений

В локальных каталогах не найден прежний graph.json. Коннектор `graph_stats` вернул `89b7552d48261abe8b5cb731d8431fe9877c690c`, 31 узел, 41 ребро. `git diff --shortstat 89b7552d HEAD -- SAURES-CRM-frappe` показал 72 новых файла, 8008 строк. Точный состав и исключения облачного графа неизвестны. Обновление этого индекса не требовалось. Для анализа нескольких модулей создан отдельный локальный AST-граф.

До сборки `graphify.detect.detect` подтвердил 42 разрешённых файла, 287281 байт, 30 пропущенных путей, 0 документов, изображений, статей и видео. Во временном каталоге с теми же правилами разрешён только infra/local.py. Исключены .env, secret.py, client.py, R32/old.py, node_modules/skip.js, backup.sql, catalog.xlsx, min.js, runtime/data.json. Проверены отслеживаемые пути и отсутствие ссылок за пределы области. Поиск признаков приватных ключей, токенов, паролей в строковых литералах и адресов почты по исходникам и 45 JSON-файлам результата не дал совпадений. Проверка ограничена этими признаками. В compose используются переменные и пути к секретам. Реальные значения исключены.

`graphify extract . --code-only --no-viz --no-label` — 5,68 с, 0 попаданий в кеш, 604 узла, 1571 ребро, 27 сообществ. `built_at_commit` совпал с исходным HEAD, 42/42 хеша совпали. Файлы результатов созданы с правами 0600, graph.json — 672272 байта. Пять JSON DocType в манифесте без собственных узлов. По hooks.py есть предупреждение об отсутствии символов. `graphify update .` поддерживается для кода. Фактическое обновление не требовалось, стоимость не измерена.

## Проверки по коду

Пути относительно SAURES-CRM-frappe. Для приложений сокращён префикс `app/saures_crm/saures_crm/`, для тестов — `app/saures_crm/tests/`.

1. `query "guard_related guard_sales ensure_links"` нашёл counterparty/install.py:14 и guards.py:35,89. `ensure_links` создаёт custom_saures_counterparty на Contact, CRM Organization, CRM Lead и CRM Deal. hooks.py:34–40 привязывает проверки. guards.py:20–32 проверяет native_contact или native_organization по типу контрагента. В лиде есть отдельная ссылка на Contact.
2. `query "convert_to_deal"` нашёл counterparty/conversion.py:22. hooks.py:25 переопределяет штатный RPC CRM Lead. POST блокирует лид через for_update. Проверяются квитанция Saures Lead Conversion, подпись, владелец, флаг converted и наличие сделки. Повтор по умолчанию отклоняется. Return Existing требует совпадения. Сделка, лид и квитанция пишутся в одной транзакции Frappe без ручного commit. `graphify tests convert_to_deal` пропустил test_conversion_retry.py:8–15,63–77 из-за загрузки через AST. Найден через rg. Проверен также test_counterparty_contract.py:29. Реальное конкурентное выполнение не запускалось.
3. `path apply_import build_plan` подтвердил два вызова через _plan. catalog_import/planner.py:107–110 задаёт standard_rate, снимок, валюту и автора при подтверждении. api.py:90–114 проверяет preview, записывает CRM Product и время. counterparty/guards.py:134–149 проверяет products сделки и подтверждение цены. test_catalog.py:71–114 проверяет историю строк, повторный импорт и подтверждение.
4. `callers infra/local.py:ops` нашёл install, start, backup и restore. SAURES-FRAPPE.command вызывает local.py status/start. local.py:117,176,248,263 использует compose.yaml, сервис ops и шифрование архива. compose.yaml:67–70 запускает /opt/saures/ops.py из Dockerfile:5. ops.py:73,92 выполняет backup и проверяет восстановление только в отсутствующий сайт.
5. `callers unchanged_historical_line` и `tests unchanged_historical_line` нашли guard_sales в counterparty/guards.py:146 и test_catalog.py:74,78,79. Изменение catalog_import/line_policy.py:16 затронет сохранение исторических строк отключённого товара. Проверены идентификатор, код товара, количество, цена и скидки. Новая строка без предыстории отклоняется.

## Применение Ponytail

- Задачи контрагента. CRM Task и Frappe permissions уже обеспечивают запись и доступ. counterparty/api.py:505–524 и guards.py:226 проверяют ссылку, исполнителя и дату. Достаточно существующей операции create_task с guard_task. Исключены отдельный DocType, таблица и второй API. Проверено чтением кода, без записи в сайт.
- Пользовательские поля. Frappe Custom Field и CRM Fields Layout покрывают хранение и отображение. fields.py:107,296,334 сохраняет штатные записи и ограничения. Исключены отдельная схема и собственный редактор карточек. test_fields.py и test_ui_setup.py проверяют преобразование, архивирование, запрет потери данных и сохранение стандартных блоков.
- Отключённый товар. CRM Product и штатные строки сделки сохраняют каталог. Для исторической строки требуется сравнение с прежним состоянием, поэтому оставлена единая проверка line_policy.py на Decimal в guard_sales. Исключены второй каталог и копирование проверки в клиент. test_catalog.py:71–81 покрывает неизменённые, изменённые и новые строки.

Из `SAURES-CRM-frappe/app/saures_crm` выполнено `~/.local/share/uv/tools/graphifyy/bin/python -B -m unittest discover -s tests -p 'test_*.py'` — 27 тестов, OK, 0,064 с. Только локальный пакет приложения.

## Сравнение

Одна задача, один HEAD и сеанс. Найти потребителей unchanged_historical_line, проверить условие и тест. Из SAURES-CRM-frappe в обоих вариантах выполнен `git diff --name-only HEAD -- app infra` (пусто). В A — `rg -n -g '*.py' unchanged_historical_line app`. В B — `graphify callers unchanged_historical_line` и выбор минимального решения по Ponytail. Одинаковое чтение line_policy.py целиком, counterparty/guards.py:134–148, test_catalog.py:71–81. Измерены байты stdout поиска и выбранных фрагментов, время Python perf_counter от запуска diff до проверки результата. Один прогон на способ, без времени рассуждения и подготовки графа.

| Способ | Файлы | Поиски | Вызовы процессов | Вывод поиска | Код | Всего | Время |
|---|---:|---:|---:|---:|---:|---:|---:|
| A | 3 | 1 | 2 | 1076 Б | 2931 Б | 4007 Б | 0,0404 с |
| B | 3 | 1 | 2 | 369 Б | 2931 Б | 3300 Б | 0,2484 с |

Оба способа выявили одну политику, один обработчик и один тест. В B вывод короче на 707 байт, но время больше. Graphify сам сверяет callers через rg. Для такой задачи достаточно rg. Данные не позволяют оценить экономию токенов. Счётчики токенов и недельного лимита недоступны. Точное соблюдение плановых 0,5 п. п. и дневных 7,5% не измерено.

## Независимые проверки

Отдельный агент QA воспроизвёл сверку 42 файлов и запросы ensure_links и convert_to_deal, подтвердил связи по install.py, hooks.py и pipelines.js:193. По замечаниям QA добавлены отчёт и явный пример запроса без полного обхода. Для другой рабочей копии нужна собственная сверка.

Отдельный аудитор проверил пять файлов правил и инструкции, graph.json и manifest.json. Из 604 узлов 66 без пути. Все заполненные пути узлов и рёбер входят в разрешённый список. Проверка ключей, паролей, токенов и URL с учётными данными дала 0 совпадений. Граф, кеш и навык игнорируются Git. Файл .codex/hooks.json отсутствует. Блокирующих дефектов не выявлено. Итоговый состав коммита проверяется отдельно.

| ID | Итог | Основание |
|---|---|---|
| OPT-01 | PASS | README Graphify, SHA выше |
| OPT-02 | PASS | README, INSTALL.md и SKILL.md Ponytail |
| OPT-03 | PASS | graphify --version 0.9.134 |
| OPT-04 | PASS | manifest и список плагинов 2.0.0 |
| OPT-05 | PASS | Graphify в skills/list, Ponytail в Desktop |
| OPT-06 | PASS | Локальная сборка и запросы |
| OPT-07 | PASS | Явное применение Ponytail в текущем сеансе |
| OPT-08 | PASS | SHA и 42 хеша, старый облачный индекс отсеян |
| OPT-09 | PASS | 9 исключений и сверка путей до сборки |
| OPT-10 | PASS | Контрагенты и четыре связи |
| OPT-11 | PASS | RPC, транзакция, защита от повтора, тесты |
| OPT-12 | PASS | Импорт, цена, строки сделки, тесты |
| OPT-13 | PASS | Запуск, compose, backup и restore |
| OPT-14 | PASS | Пять сверок с кодом, включая пропущенный тест |
| OPT-15 | PASS | Три решения по существующим компонентам |
| OPT-16 | PASS | Раздел в AGENTS.md |
| OPT-17 | PASS | Проверенные пути и шаблоны, совпадений нет |
| OPT-18 | PASS | Локальный AST, внешние операции разобраны |
| OPT-19 | PASS | Измерены байты и время, токены недоступны |
| OPT-20 | NOT_TESTED | На момент подготовки коммита. Проверка после push — сравнить `git rev-parse HEAD` с `git ls-remote origin refs/heads/dev/frappe-crm`. Итог фиксируется в сообщении владельцу. |
