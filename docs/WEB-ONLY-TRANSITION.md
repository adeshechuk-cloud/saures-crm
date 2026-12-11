# SAURES CRM — переход к ТЗ 2.2.1 / 2.2.2-TECH

Владелец Андрей. Только release-candidate. Main, история, реальные данные и действующий сервер не изменяются. Вариант A (215 FR + 7 SUP) — предварительная проектная база; 398 FR / 12 SUP / 53 DD / 20 OWN не сокращаются. CR-2.2.2-TECH остаётся PROPOSED. Только владелец ставит ACCEPTED и разрешает production.

## Исходная точка
01ab308ca1eaf771f5b5a9b87acf3bfc189a70d6, unified CI 48546580916: успешны синтетические сборка, PostgreSQL, API/browser, restore, legacy. Это не gate нового ТЗ. Старые отчёты не являются актуальным статусом CI. Целевой контур next/ (React, NestJS, Prisma, PostgreSQL); корневой Python/SQLite — источник миграции и исторической регрессии. Windows/Tauri/workflows сохранены как история, выведены из активной квалификации. Не удалять данные и исходники, не дублировать CRM.

## Источник требований
Архив SAURES_CRM_ТЗ_2_2_2_TECH_проект.zip; SHA256 15263ad19021344581c5c21f3049f251d991b4bb5b2ca5e9272b3517aecc0948. Полные 5 файлов необходимо импортировать без изменений из исходного ZIP; данный документ и manifest не заменяют ТЗ. До импорта не утверждать G-E0-FOUNDATION.
- 01_Описание_архитектура_испытания_E0.md: 63e2527707cec1556d8895b4915c8daa5510ac74b86bafe167716b5c7f02efbf
- 02_Функциональный_каталог.md: 0749111abd75470e9cf91b6f0911d11fcfa38a87c777f879b8adb8be5961a907
- 04_Реестры.xlsx: 13142f2b564739e944d5cba4ec1242eb5ddbd38edfa55c3a190052ee420556a4
- event-envelope.schema.json: ba2fa26360ba7b2574ad1bf0932a118b34ae98a5ba104636597273f89721a77d
- call-event.fixture.json: e185bfb5c2778f1bc905b4b9aeec2e450c5a2b64c2702e87d432769a29e8f977

## Текущее изменение (IMPLEMENTED_UNVERIFIED до CI и review)
- Web Only qualification вместо Windows jobs; исторические workflow перенесены в docs/archive/workflows. Сохранены legacy regression, target build, restore; qualification не объявляет baseline gate или production.
- Начальная защита редактирования чужих карточек, чтения чужих лидов, сделок и КП по существующей модели owner_id (admin сохраняет права пилота). Негативные smoke-тесты. Не является полной ACL: клиентские списки/360, агрегаты, назначения, администратор без бизнес-доступа, field ACL, порталы и сервис требуют отдельной проверки. Решение E0-17 не закрыто.
- Runtime запрещает конфигурацию OPENAI/AZURE_OPENAI/CHATGPT и известные GPT-названия Ollama; не доказательство полного запрета egress, прокси и происхождения модели. Локальный AI остаётся выключенным по умолчанию. OpenAPI собственного REST сохраняется.
- Demo guard, localhost и синтетический режим сохранены намеренно. Запрещено использовать реальные ПДн или открывать API в интернет.

## Следующий допустимый scope
1. Импорт всех пяти файлов с проверкой SHA; FR↔код↔тест↔CI, граф W1/FR и ADR. Ни один FR/DD/OWN не повышать только по наличию кода.
2. Защитить release-candidate; отдельный reviewer на точном SHA; не запускать дублирующий CI. Не изменять тесты/критерии ради PASS. До доказательств G-E0-FOUNDATION / G-E1 открыты.
3. E1: безопасный синтетический staging, отдельные runtime credentials, HTTPS, MFA, deny-by-default объектные/полевые права, Core модульные границы, API /api/v1 + OpenAPI, inbox/outbox, миграционные блокировки, restore/fencing, NFR/evidence.
4. E2 после G-E1: канонический Party / Person / Organization / ContactPoint / CommercialInterest; отдельные Lead/Deal, обязательный DEDUP-FOUNDATION, миграция без потери истории, негативные тесты DD/OWN. Не переписывать действующую базу без dry-run. E3 после G-E2 и внешних контрактов. E4–E6 после G-MVP-ACCEPT.
5. Все реальные провайдеры BLOCKED_EXTERNAL до подтверждения. Не использовать mock как принятую интеграцию. Правовые основания, инфраструктура, финансы и бюджет OPEN. Никаких закупок, реальных отправок, production или самостоятельной приёмки.
