# Этап 8. Выбор компонентов для Telegram и MAX

27.12.2026 · База `cfd0784ddd70fe2e01ad1563465e5a4d721e81a5` совпала с локальным указателем `origin/dev/frappe-crm`. Исходники этапа изучены в рабочей копии. Проверка публичных источников и кода без установки, сборки, входа в аккаунты и обмена сообщениями. Статус оценки — документальная проверка. Совместимость новых пакетов в контейнере и живые сценарии требуют отдельных испытаний.

## Решение

**A для ботов.** Использовать Frappe CRM 16.10.0, Framework 16.67.1 и существующие механизмы SAURES. Для контролируемого обмена JSON использовать `http.client.HTTPSConnection`, `json` и `urllib.parse` из Python 3.14 вместе с двумя SDK. В `bots.py` уже есть экспортируемые операции проверки, опроса и отправки с фиксированными хостами, ограничением ответа и сетевой блокировкой. Для TCP используется `mail_transport._connect` из этапа 6. Два Bot API работают поверх HTTPS. В рабочей копии выбраны python-telegram-bot 22.8 и maxapi 1.2.5. SDK формируют запросы и модели, а собственный транспорт ограничивает хосты, методы, объём ответа и обработку ошибок. Собственная реализация MTProto, пользовательского протокола MAX и SDK полного покрытия не нужна.

**Telegram User — отдельный сценарий.** При разрешённом подключении оценить TDLib и Telethon на отдельной синтетической копии. Требуются собственные API ID/Hash, изолированные зашифрованные сессии, согласие, отзыв доступа, восстановление пропусков и обработка FloodWait. У Telegram Business Bot отдельные права и события. Доступ ограничен выбранными диалогами, а отправка с `can_reply` — личными чатами с входящим сообщением за последние 24 часа. Обычный бот не предоставляет список личных диалогов и их историю. [Telegram API](https://core.telegram.org/api) · [TDLib](https://core.telegram.org/tdlib) · [Условия](https://core.telegram.org/api/terms) · [Business](https://core.telegram.org/api/bots/connected-business-bots) · [Bot API](https://core.telegram.org/bots/api)

**MAX User — BLOCKED.** Официальная программа Open Client API требует одобрения, сертификата и App-ID для конкретного клиентского приложения. Разрешён прямой обмен с устройства пользователя. Запрещены серверная часть, прокси, автоматический сбор, архивы, индексирование и объединение данных с другими источниками. Даже локальный сервер CRM подпадает под ограничения. Бизнес-аккаунты Beta доступны части партнёров, имеют тарифы и интерфейс общения от имени организации. Публичный API синхронизации их переписки с CRM не подтверждён. [Open Client API](https://legal.max.ru/openclient-docs) · [Бизнес-аккаунты](https://dev.max.ru/docs/business-accounts/)

## Что уже даёт Frappe

| Задача | Повторное использование и границы |
|---|---|
| Подключение, доступ, ошибки | DocType, права, серверные методы и шифрование Password. В `messenger.py` применены `set_encrypted_password`, `remove_encrypted_password`, проверка сотрудника, состояния и принадлежности диалога. В `bots.py` нормализуются ошибки, повторы и отзыв токена. |
| Список, окно, непрочитанные и статусы | Штатный интерфейс CRM и существующая страница SAURES. Специфичные для платформ поля учётной записи, диалога, сообщения и идентификаторов хранятся в трёх DocType. `dialogs`, `thread`, `_apply` и `send` работают с локальной историей. Статус обработки не доказывает прочтение адресатом. |
| История и контакты | Переиспользованы API контрагентов, `ensure_active`, задачи и связи с документами. `get_doc`, блокировки `for_update`, ключ события и транзакции MariaDB дают основу для защиты от повторов. |
| Вложения и очереди | Штатные [File](https://docs.frappe.io/framework/user/en/desk/attachments) и [фоновые задания](https://docs.frappe.io/framework/user/en/api/background_jobs) доступны. На момент чтения `bots.event` извлекает тип вложения. Передача байтов, проверка права на скачивание и фоновая доставка требуют отдельного подтверждения. |

Docker под macOS использует Linux-контейнеры. База MariaDB 11.8, Redis 7.2, Python 3.14. `infra/Dockerfile` собирает UI через `yarn --offline`, устанавливает приложение с `--no-index --no-deps --no-build-isolation`. SDK устанавливаются отдельно с `--require-hashes` из `infra/messenger.lock`. Шесть зафиксированных пакетов включают оба SDK, backoff 2.2.1, magic-filter 1.0.12, aiofiles 25.1.0 и puremagic 1.30. Остальные зависимости должны быть доступны в базовом образе. На момент проверки в vendor присутствовал только flit_core. Для сборки нужны локальные wheel, проверка хешей и совместимости с Linux и Python 3.14. Отдельный процесс с Node.js, Go или нативным TDLib также потребует нового артефакта.

## Библиотеки и релизы

Даты публикации по GitHub `releases/latest`, для Python дополнительно сверены метаданные PyPI. README основной ветки может опережать релиз. Для CRM и Framework проверены конкретные теги v16, поскольку общий `latest` возвращал ветку v15. Даты относятся к релизам, кроме явно обозначенных снимков. Ссылки ведут на проекты с README, лицензиями и тестами.

| Проект | Версия и дата | Лицензия, применимость и риск |
|---|---|---|
| [TDLib](https://github.com/tdlib/td) | 1.8.73 в README, обновление master 25.12.2026 | Boost Software License 1.0. Официальный клиент, локальная БД, события и авторизация. GitHub Latest Release отсутствует. C++ и JSON-интерфейс, нативная сборка для Linux, отдельное сопровождение сессий. |
| [Telethon](https://github.com/LonamiWebs/Telethon) · [Codeberg](https://codeberg.org/Lonami/Telethon) · [PyPI](https://pypi.org/project/Telethon/) | 1.46.0, 17.11.2026 | MIT. GitHub архивирован, актуальный адрес указан в PyPI. MTProto, асинхронный клиент, зависимости pyaes и rsa. Python ≥3.5, явное подтверждение 3.14 отсутствует. Требуется проверка сессий и поддержки актуального слоя. |
| [python-telegram-bot](https://github.com/python-telegram-bot/python-telegram-bot) · [PyPI](https://pypi.org/project/python-telegram-bot/22.8/) | 22.8, 12.06.2026 | README указывает LGPL-3.0. В репозитории несколько лицензий. Python 3.14 заявлен, httpx и httpcore, asyncio. Подходит при расширении Bot API. Для новых методов сверять конкретный релиз и условия отдельных компонентов. |
| [aiogram](https://github.com/aiogram/aiogram) · [PyPI](https://pypi.org/project/aiogram/3.34.0/) | 3.34.0, 22.11.2026 | MIT. Python 3.11–3.15, asyncio, aiohttp, pydantic и ещё четыре обязательных пакета. Подходит для маршрутизации событий, пока избыточен для синхронного Frappe. |
| [GramJS](https://github.com/gram-js/gramjs) | 2.17.4, 14.05.2023 | MIT. GitHub архивирован, README сообщает о прекращении поддержки. JavaScript, MTProto, отдельный runtime. Исключён. |
| [MAX OpenAPI](https://github.com/max-messenger/api-schema) | Снимок 08.12.2026, релиза нет | Официальный YAML, лицензия репозитория в метаданных не определена. Использовать как справочник. Для генерации Python-клиента проверить лицензию схемы, генератора и результата. |
| [MAX TypeScript](https://github.com/max-messenger/max-bot-api-client-ts) · [MAX Go](https://github.com/max-messenger/max-bot-api-client-go) | 1.1.0 и 2.4.9, 05.11.2026 | MIT и Apache-2.0 соответственно. Официальные SDK ботов, примеры и тесты. Для Python нужен отдельный процесс или генерация по схеме. [Документация MAX](https://dev.max.ru/docs/chatbots/bots-coding/prepare) |
| [maxapi](https://github.com/love-apples/maxapi) · [PyPI](https://pypi.org/project/maxapi/1.2.5/) | 1.2.5, 10.12.2026 | MIT, сторонний Python Bot API, 3.14 заявлен. Семь обязательных пакетов, включая aiohttp, pydantic и backoff. Есть тесты. Перед выбором проверить домен, TLS, ошибки в HTTP 200, маркеры и повторы. |
| [maxapi-sdk](https://github.com/Maxi-online/maxapi-sdk) | 0.13.0, 29.03.2026 | MIT, сторонний Bot API. aiofiles, aiohttp, pydantic. README указывает CI 3.10–3.13. Совместимость с 3.14 и актуальным доменом требует проверки. |
| [PyMax](https://github.com/MaxApiTeam/PyMax) | 2.5.0, 25.10.2026 | MIT, Python 3.14 заявлен. README описывает внутренний API MAX. Исключён по условиям официального доступа. |

У MAX опубликованы [примеры запросов](https://dev.max.ru/docs-api/methods/POST/messages), [опрос](https://dev.max.ru/docs-api/methods/GET/updates/) и [каталог партнёров](https://dev.max.ru/docs/partners-integration). В каталоге есть CRM и омниканальные сервисы, в том числе UIS. Условия тарифа, передачи данных и совместимость с локальной Frappe не подтверждены. [Chatwoot Gateway](https://github.com/maxima2106/chatwoot-gateway) — сторонний пример MAX Bot, снимок 07.08.2026. FastAPI, worker, PostgreSQL, Redis и отдельно Chatwoot. Лицензия в метаданных отсутствует, копирование исключено.

## Сравнение вариантов

| Вариант | Результат | Цена сопровождения |
|---|---|---|
| A. Frappe и доступные API | Выбран для локального контура. Сохраняет права, ссылки и данные в существующей CRM. Для двух ботов ограничен набор HTTP-методов. | 6 пакетов в отдельном lock-файле, 0 дополнительных контейнеров и БД. Изменения контрактов проверять по официальной документации и фикстурам. |
| B. Отдельные компоненты | [Frappe Helpdesk](https://github.com/frappe/helpdesk) 16.4.0, 23.12.2026, AGPL-3.0. Полезны интерфейс треда, назначение и статусы тикетов. У Chatwoot есть виджеты списка и сообщений. | Перенос потребует адаптации хранилища, Vue-компонентов, маршрутов, прав и стилей. Полезность отдельных компонентов сверх текущего окна не доказана. |
| C. Внешняя система | Документированный API позволяет отдельную интеграцию, но появляется синхронизация контактов, прав, сообщений и ошибок. Дополнительный сервис не снимает ограничений MAX User. | Новая база, фоновые службы, мониторинг, резервирование и согласованное восстановление. Издержки синхронизации и обновлений не компенсированы измеренным сокращением разработки. |

**Системы для B и C**

- [Frappe CRM](https://github.com/frappe/crm/releases/tag/v16.10.0) 16.10.0 и [Framework](https://github.com/frappe/frappe/releases/tag/v16.67.1) 16.67.1, оба 18.12.2026. AGPL-3.0 и MIT. Штатная инфраструктура покрывает хранение, роли, фоновые работы и интерфейс. Текущие версии зафиксированы в доказательствах этапов 2 и 6.
- [Chatwoot](https://github.com/chatwoot/chatwoot) 4.21.0, 17.12.2026. Telegram Bot, общая очередь, контакты, вложения и API. Rails, worker, PostgreSQL и Redis. [Архитектура](https://developers.chatwoot.com/self-hosted/deployment/architecture) · [Лицензия](https://github.com/chatwoot/chatwoot/blob/develop/LICENSE)
- [Zammad](https://github.com/zammad/zammad) 7.3.1, 07.12.2026, AGPL-3.0. Очереди заявок, переписка и история, отдельная база и поисковая инфраструктура. Для Docker заявлено минимум 4 ГБ RAM. [Docker](https://docs.zammad.org/en/latest/install/docker-compose.html)
- [Rocket.Chat](https://github.com/RocketChat/Rocket.Chat) 9.1.2, 22.12.2026. Потребуются Node.js, MongoDB и отдельные приложения каналов. Проверять доступность используемых функций на выбранном тарифе. [Telegram](https://docs.rocket.chat/v1/docs/telegram-app) · [Лицензия](https://github.com/RocketChat/Rocket.Chat/blob/develop/LICENSE)

У Chatwoot и Rocket.Chat основная часть под MIT, каталоги Enterprise под отдельными условиями. Для SAURES AGPLv3+ при использовании внешнего кода сохранять авторские уведомления и лицензии, проверять обязательства по исходникам и сетевому доступу. Apache-2.0 требует учитывать NOTICE, LGPL — условия замены и модификации библиотеки. [AGPLv3](https://www.gnu.org/licenses/agpl-3.0.html) · [Совместимость лицензий GNU](https://www.gnu.org/licenses/license-list.html). Исходники других продуктов не копировались. Для поставки SDK проверить уведомления и лицензионные тексты в wheel.

## Сетевые ограничения и риски

- Telegram Bot использует `api.telegram.org`, токен в пути. `getUpdates` и webhook взаимоисключающие, очередь до 24 часов. Подтверждать `offset` после сохранения событий. Учитывать `retry_after`, ограничения на чат и группу. Платные рассылки для сценария не нужны. [FAQ](https://core.telegram.org/bots/faq)
- MAX Bot требует верифицированного партнёра и модерации. `platform-api2.max.ru`, доверенный сертификат Минцифры, токен в Authorization. До 30 запросов/с и двух сообщений/с на диалог. Long polling только для разработки и тестирования без webhook. Для webhook нужен доступный платформе HTTPS 443 с доверенным TLS. [API](https://dev.max.ru/docs-api/) · [Webhook](https://dev.max.ru/docs-api/methods/POST/subscriptions)
- Локальный порт 18800 остаётся внутренним. В `bots.exchange` тестовый сайт, режим тестового каталога и отсутствие явного разрешения сети блокируют запрос до проверки токена. Публичный webhook, платные услуги и дополнительные сервисы для синтетических проверок не требуются.

## Проверка сопровождения и безопасности

Проверены GitHub metadata, README и опубликованные предупреждения. Поиск `repo:OWNER/REPO is:issue is:open critical in:title` нашёл у Helpdesk жалобу на переопределение маршрутов входа, у CRM запрос функции ERPNext. Для TDLib, Telethon, python-telegram-bot, aiogram, GramJS, Chatwoot, Framework и Zammad совпадений не было. Для Rocket.Chat и шести репозиториев MAX GitHub вернул 403 по лимиту поиска. Для Gateway отдельный поиск не проводился. Поиск по заголовкам неполон. Пустой ответ API `security-advisories` перепроверен по веб-страницам, где обнаружены опубликованные предупреждения.

- [aiogram](https://github.com/aiogram/aiogram/security/advisories) — исчерпание ресурсов webhook и обход фильтров в версиях до 3.32.0 включительно. Исправления в 3.33.0.
- [Frappe GHSA-vwqr-4mjv-ffrm](https://github.com/frappe/frappe/security/advisories/GHSA-vwqr-4mjv-ffrm) — отправка почты без достаточной проверки, исправлена в 16.60.1. Зафиксированная 16.67.1 выше этой границы.
- [Chatwoot GHSA-g8f9-hh83-rcq9](https://github.com/chatwoot/chatwoot/security/advisories/GHSA-g8f9-hh83-rcq9) — критическая SQL-инъекция в фильтрах, патч 3.16.0. Эти сведения не заменяют проверку зависимостей конкретной сборки.

## Объём и повторное использование

Ponytail Engineering Suite 2.0.0 Full применён к выбору зависимостей. Проверены штатные механизмы Frappe, существующий сетевой транспорт и адаптеры, затем SDK. Graphify 0.9.134 — `built_at_commit` совпал с базой, но среди 45 входов изменились `hooks.py`, `counterparties.js` и `infra/local.py`. Новые файлы мессенджеров отсутствуют в манифесте. Для этого обзора использованы адресные `rg` по `mail_transport`, `frappe.get_doc`, `attachment`, `enqueue` и `def test_`. Запросы к устаревшему графу и повторная сборка исключены.

Снимок `wc -l` в рабочей копии во время оценки — 259 строк `bots.py`, 411 строк `messenger.py`, 272 строки `messengers.js`. Всего 942 физических строк трёх файлов с комментариями и пустыми строками. Это промежуточный замер без DocType, стилей и тестов. В `bots.py` TelegramRequest и MaxBot ограничивают три метода на канал. При обновлении SDK проверить сохранение интерфейсов транспортов, исключение автоматических повторов, отсутствие токенов в логах и сетевую блокировку. В `tests/test_bots.py` найдены проверки лимитов, личных диалогов, адресата, курсоров, скрытия секретов и ошибок в успешном HTTP-ответе. Выполнение тестов относится к независимому QA. Расход токенов и экономия не измерялись.

### 28.12.2026 · Клиент личного Telegram на имитаторе

Для [изолированного сценария](stage8-max-telegram-2026-12-28.md) выбран [Telethon 1.46.0](https://pypi.org/project/Telethon/1.46.0/) (MIT). [Методы клиента](https://docs.telethon.dev/en/stable/modules/client.html) и [StringSession](https://docs.telethon.dev/en/stable/concepts/sessions.html) позволяют проверить жизненный цикл авторизации внутри Python и хранить сессию в существующем Frappe Password без файлов SQLite. В отличие от TDLib для этого теста не нужна нативная сборка. Проверены локальные импорты и сценарии на Python 3.14.11. Зафиксированы [SHA-256 дистрибутивов](stage8-personal-sdk.lock), включая rsa 4.9.1 (Apache-2.0), pyasn1 0.6.5 (BSD-2-Clause) и pyaes 1.6.1 (MIT). Архив pyaes использован без запуска setup.py. Лицензии остаются при пакетах в локальном каталоге QA. Исходники библиотек, wheel и сессии в Git не включены. Реальное подключение, условия [Telegram API](https://core.telegram.org/api/terms), сопровождение зависимостей и работа с настоящими ключами требуют отдельной проверки до сетевого применения.
