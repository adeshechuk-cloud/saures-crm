# Integration contracts — discovery register

Source: synthetic pilot at 01ab308. No authorized external account confirmed. All live routes remain disabled. Fields not evidenced are UNKNOWN, not assumed.

| Provider | Scope/entity | Contract status | Blocker | Removal criterion |
|---|---|---|---|---|
| 1C UNF | accounts, inventory, orders, financial facts | MOCK_ONLY / BLOCKED_EXTERNAL live | E0-19 | verified methods/auth/version/reconciliation, sandbox, finance rules |
| Telephony | call/delivery | MOCK_ONLY / BLOCKED_EXTERNAL live | E0-20 | stable IDs, event sequence, signature, replay, sandbox |
| Bitrix/site | orders/forms | MOCK_ONLY / BLOCKED_EXTERNAL live | E0-21 | actual payload, signing, consent, sandbox |
| Email | mailbox/message | MOCK_ONLY / BLOCKED_EXTERNAL live | MAIL | verified authorized test mailbox, ID/replay/retention |
| SAURES Cloud | devices/telemetry | MOCK_ONLY / BLOCKED_EXTERNAL live | CLOUD / E0-22 | authorized read-only account, limits and timestamps |
| CDEK | shipment/quote | MOCK_ONLY / BLOCKED_EXTERNAL live | CARRIER | authorized sandbox and reconciliation |
| Telegram/MAX | message | MOCK_ONLY / BLOCKED_EXTERNAL live | MSG | allowed channels, consent, signed delivery |
| n8n | workflow | BLOCKED_EXTERNAL | E0-24 | license, self-hosted isolated test, scoped REST, no GPT |
| Ozon | orders | BLOCKED_EXTERNAL | OZON | authorized test account and contract |
| Advertising | campaigns | BLOCKED_EXTERNAL | LEGAL | lawful operation and contract |

Before enabling: accountScope, method/path, auth, idempotency, reconciliation, retention, license, confirmation actor/date, evidence, exact FR/SUP and blocker must be recorded. No production authorization.

## Runtime development boundary

The current CRM does not wire a model client, generic HTTP adapter or n8n trigger. Startup rejects excluded AI-provider settings, live model activation and unapproved integration transport settings. Rules and reviewed manual candidates remain available. Treat a local model process or webhook adapter as an external trust boundary until the build, model origin and network controls are independently verified.

The isolated mock records one accepted effect in a separate SQLite database and then kills the synthetic caller before acknowledgement. An expired external lease moves to UNKNOWN. Automatic retry and replay are refused. Provider reconciliation remains outside the enabled runtime.

## Ранние внутренние контракты

| Возможность | Срок, владелец и границы | Контракт и минимальный AT до потребителя |
|---|---|---|
| FR-11-10, ранняя часть | E1, Documents. Нужна Backup/SUP-03. Полная приёмка FR в E3. | Файл передаётся на проверку типа, размера, содержимого и ACL. До прохождения карантина или после отзыва доступа скачивание запрещено. Снимок резервирования связывает идентификатор, версию и хеш байтов. AT-32-09 и ранний AT FR-11-10: запрещённый файл, чужой объект, отзыв права, восстановление хеша. |
| FR-22-04, ранняя часть | E2, Equipment. Базовая команда для Deals и зависимых проектов. Полная приёмка FR в E4. | Команда получает Party, адрес, scoped actor и idempotency key, возвращает Site ID и версию. Нормализованный адрес — сигнал кандидата. AT ранней части: повтор команды, отказ чужой области, отсутствие записи в таблицу Equipment из Deals. Телеметрия требует отдельного контракта. |

Обе записи — проектные. Потребитель использует ранний контракт после проверки и не получает право принимать полный FR по частичному испытанию. Пары Auth/Security, CRM/Deals и Sales/Partners согласуют общий интерфейс в пределах соответствующего этапа, сохраняя владельцев записи.

### E0-22 — входящий envelope

Идентичность доставки — `(connectionId, deliveryId)` после подтверждения scope провайдера. Сначала проверить подключение и transport auth/signature, затем зарегистрировать envelope и нормализовать часовой пояс UTC. Версия провайдера применяется только там, где установлены тип и порядок. `schemaVersion` выбирает версию envelope, `type` выбирает зарегистрированную payload-схему. Незнакомая версия, неподходящий тип и неподтверждённый источник отклоняются. Доверенные `receivedAt`, `causationId` и `producerVersion` хранятся внутри контура. Повтор того же ключа с другим canonical hash отправляется на разбор. Корреляционный идентификатор берётся из проверенного внутреннего контекста или назначается при первом приёме.

Закрытый входящий v1 и образец сохранены в [baseline](spec/2.2.2-tech/event-envelope.schema.json). Contract tests должны отдельно покрыть дубликат доставки, несколько событий одного звонка, reorder, отозванное подключение, некорректные UTC/версии, отсутствие ACL на replay и позднее подтверждение UNKNOWN. Синтетические проверки внешних эффектов покрывают только механизмы Core.

### OpenAPI Core

Машиночитаемый dev-контракт — [openapi.ts](../next/apps/api/src/openapi.ts). `GET /api/v1/health/live` возвращает 200, `GET /api/v1/ready` возвращает 200/503 (недоступна обязательная зависимость или идёт drain). `GET /api/v1/admin/core` требует bearer-сессию и admin, ошибки доступа 401/403. Метрики возвращаются как агрегированные состояние и число событий. Swagger использует локальные assets, отключённый внешний валидатор и выключенные интерактивные запросы. Тест [smoke](../next/tests/smoke.mjs) покрывает заявленный синтетический профиль. Единый формат ошибок, DTO, пагинация и условные изменения через ETag/If-Match относятся к E0-11 по мере публикации соответствующих маршрутов. Проверка серверного ограничения Swagger относится к staging.
