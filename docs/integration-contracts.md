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

### W1.4/W1.5 — синтетические контракты хранения и доставки

| Контракт | Поля и граница записи | Отказы и условия испытания |
|---|---|---|
| Файлы, SUP-03 / AT-SUP-03 | Documents владеет `fileId, version, ownerScope, bytes, sha256, detectedType, state`. Хранилище получает непрозрачный ключ конкретной версии. Загрузка начинается в карантине, производные данные недоступны до проверки содержимого. Снимок Backup включает версию объекта и контрольную сумму. | Чужая область, неподходящий тип или размер, подмена хеша, карантин и удаление отклоняют доступ. Проверять ACL при выдаче подписанной ссылки. Ссылка ограничена операцией, версией и сроком. Для немедленного отзыва использовать скачивание через авторизованный шлюз. Уже выданная прямая ссылка действует до истечения срока, если провайдер не может её отозвать. |
| Scoped IntegrationConnection | Integrations владеет `connectionId, provider, tenantScope, allowedOperations, state, version, secretRef`. Конфигурация не расширяет список поддерживаемых операций. Scope выводится на сервере из действующего подключения. | Сопоставить полномочия актора, ожидание версии, scope и разрешённую операцию. Отказы для отзыва, чужого scope, устаревшей версии и неподдерживаемого вида доставки. Аудит хранит ссылку и версию без секрета. |
| Секреты | `secretRef` содержит непрозрачную ссылку и версию ключа. Чтение секрета получает выделенный адаптер для конкретного подключения и операции. Ротация публикует новую версию атомарно и ограничивает окно старой. | Протестировать отозванную или отсутствующую версию, отказ хранилища и отсутствие значения в DTO, логах и событиях. Нельзя отправлять секреты через transactional outbox. |
| Inbox и курсоры, E0-22 | Core записывает `connectionId, deliveryId, canonicalHash, state, receivedAt`. Integrations владеет `connectionId, streamId, checkpoint, version`. Checkpoint непрозрачен и изменяется только после надёжной фиксации обработанного события или атомарного журнала пакетной обработки. Outbox хранит исходящие события отдельно. | Повтор ключа и хеша возвращает сохранённый результат. Другой хеш того же ключа требует разбора. Отклонять гонку курсора с устаревшей версией, повторять после прерывания без второго эффекта, сохранять порядок только при подтверждённом контракте источника. Отзыв или смена области требуют сверки перед возобновлением потока. |

Эти интерфейсы не включают провайдеры или хранилище. Для SUP-03 нужен имитатор бинарного объекта и проверка содержимого, ACL, срока ссылки, retention и восстановления. Для Inbox и курсоров нужны транзакционные испытания PostgreSQL с конкурентной доставкой и fault-injection перед фиксацией. AT-SUP-03 и E0-22 остаются открытыми.

Синтетическая миграция `next/migration/integration-dev/001_inbox_foundation.sql` закрепляет единственный Inbox-прототип. Она требует локальную демо-БД и Core версии 6. Сервисный доступ привязан к `session_user`, подключению, области, потоку и поколению. Runtime получает вызов приёма, а таблицы, opaque credential reference и операции управления доступны только владельцу схемы. Ротация меняет ссылку и сервисную роль с повышением поколения. Несовпадающий WAL timeline, quarantine или отзыв блокируют обработку. Сверка требует нового credential reference, сервисной роли и SHA-256 внешнего свидетельства. Настоящее независимое свидетельство и его источник выходят за рамки синтетики.

Ключи Inbox, команды и внешней версии различаются. Хеш объекта считается на стороне PostgreSQL из нормализованного JSONB, внешнего идентификатора и его версии. Изменение payload при прежней идентичности отклоняется, перестановка ключей сохраняет хеш. Профиль передаёт только агрегированный статус и не хранит payload. Cursor, command receipt, Inbox и существующий Core Outbox фиксируются в одной транзакции. В Outbox добавляется только внутреннее синтетическое событие без исходного тела. Повторы, lease и DLQ остаются в Core.

`next/tests/core_inbox_pg.py` проверяет транзакции, конкурентное резервирование версии cursor, управление credential identity, закрытые операции, rollback и повторы. Тест смены timeline подставляет прежний fence на синтетической БД. Отдельная физическая репетиция Core проверяет PITR. Внешняя подпись поставщика и настоящий sandbox остаются внешними условиями. FR-28-03 — BLOCKED_EXTERNAL.

`next/packages/core/synthetic-file-storage.ts` уточняет контракт чтения SUP-03 для синтетики. Шлюз проверяет совпадение ID, версии, разрешённой области, разрешённых типов и состояния до обращения к объектному хранилищу. Адаптер получает непрозрачный ключ, точную версию объекта и предел байтов. Для восстановления отдельная операция сверяет размер и SHA-256, оставаясь без права публикации файла и снятия карантина. Тест использует имитатор чтения объекта. Нужны реальные транзакции метаданных, проверка содержимого на загрузке, потоковые ограничения на S3, отзыв объектных прав и испытания retention и восстановления. AT-SUP-03 остаётся открытым.
