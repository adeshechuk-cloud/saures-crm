> **Историческая документация v0.14.0.** Для v0.14.1 используйте [CORE-MIGRATION-WORKFLOW.md](CORE-MIGRATION-WORKFLOW.md). Старые команды read-only не подходят к новому API.

# SAURES CRM v0.14.0 — первый этап миграции

## Статус
В корне сохранён неизменённый исполняемый код v0.13.0 (в том числе VERSION и Windows-скрипты). `next/` — отдельный пилот v0.14.0. Он не заменяет CRM и не является её обновлением базы. Ни одна запись SQLite не изменяется. Пилот допускается только на синтетических данных. Нет аутентификации нового API: все порты только loopback, не публиковать, не использовать реальные данные. Маркер demo — дополнительная проверка, а не доказательство отсутствия реальных данных.

## Компоненты
- `next/migration/schema.sql`: PostgreSQL, шесть таблиц, ключи, ограничения; деньги bigint (копейки), даты в исходном текстовом формате.
- `next/migration/export_demo.py`: согласованный read-only снимок, явный список полей, проверка integrity и FK, исключение паролей/сессий и личных контактов, SQL с транзакцией и сверкой количества и сумм. Текст кодируется через UTF-8 hex. Создание новой схемы `saures_pilot` — без DROP/TRUNCATE. Повторный импорт в существующую схему завершится ошибкой, для новой попытки создайте отдельную тестовую БД. Генератор не является полной миграцией.
- `next/packages/database/schema.prisma`: модели для читаемого подмножества; DDL управляется SQL, не применять `prisma db push` или migrate dev к пилотной базе.
- `next/apps/api`: NestJS, четыре GET-эндпоинта; проверка demo на старте, без записи. `next/apps/web`: React, TypeScript, сводка, три таблицы, пагинация, адаптивное оформление.
- `next/packages/contracts`: типы API, точные десятичные строки для ID и денежных сумм, форматирование без потери точности.

## Пример запуска на тестовой машине (Linux bash)
Не проверен в данном окружении целиком. Требуются Python 3.10+, Node 22, npm, PostgreSQL 16/psql и доступ к npm registry; Docker необязателен, если уже есть отдельная тестовая PostgreSQL. Версии пакетов выбраны для прототипа, без аудита зависимостей; lockfile пока не создан.

Из корня архива:
```bash
python -c 'import server; from pathlib import Path; server.DB=Path("demo-pilot.sqlite3"); server.init(True)'
python next/migration/export_demo.py demo-pilot.sqlite3 next/demo.sql.generated
cd next
export PILOT_DB_PASSWORD='replace-with-unique-demo-password'
docker compose up -d --wait
PGPASSWORD="$PILOT_DB_PASSWORD" psql -h 127.0.0.1 -p 55432 -U saures_demo -d saures_demo -v ON_ERROR_STOP=1 -f demo.sql.generated
```
Для API рекомендуется отдельная роль с SELECT-only правами. В интерактивном psql от владельца базы:
```sql
CREATE ROLE saures_reader LOGIN;
\password saures_reader
GRANT CONNECT ON DATABASE saures_demo TO saures_reader;
GRANT USAGE ON SCHEMA saures_pilot TO saures_reader;
GRANT SELECT ON ALL TABLES IN SCHEMA saures_pilot TO saures_reader;
ALTER ROLE saures_reader SET default_transaction_read_only = on;
```
В следующей команде подставьте пароль reader, URL-кодированный при необходимости. Не включайте пароль в архив или git.
```bash
export DATABASE_URL='postgresql://saures_reader:REPLACE@127.0.0.1:55432/saures_demo?schema=saures_pilot'
export SAURES_PILOT_DEMO=1
npm install
npm run build
npm run start:api
```
Во втором терминале в `next/`: `npm run dev:web`. Открыть http://127.0.0.1:5173. Для проверки API выполнить `node tests/smoke.mjs`. Smoke ожидает стандартную свежую демонстрационную базу (80 клиентов, 8 товаров, 24 заказа). `npm run test:contracts` проверяет типы/форматирование. Из корня `python next/tests/test_export.py` проверяет генератор.

## План полного переноса
1. Выполнить пробный импорт в PostgreSQL, сгенерировать Prisma Client, собрать NestJS/React, прогнать smoke. Зафиксировать lockfile, проверить зависимости и UI.
2. Перенести все поля клиентов и авторизацию, затем права, аудит, 2FA, задачи и сделки; тестировать эквивалентность API. Аккаунты, секреты и сессии не входят в этот пилот: продумать перенос хешей или сброс паролей и обязательную переавторизацию.
3. Перенести остальные сущности, интеграционные ID, версии КП, партнёрские назначения, звонки, аудио, фото и гарантию; обеспечить транзакционные ограничения и отдельное S3-хранилище с контрольными суммами.
4. Реализовать Redis/BullMQ для фоновых задач, реальные коннекторы, полноценные права и React-кабинеты. Tauri 2 — после готовности защищённого API; локальный режим требует отдельного решения по базе/синхронизации, нельзя считать PostgreSQL заменой SQLite на ПК автоматически.
5. До переключения: полная сверка строк, сумм и связей, тесты безопасности, резервное копирование/восстановление, нагрузка, контрольная миграция и план отката. На переходе — остановка записи, финальная миграция, сверка, ручное переключение. Не включать двустороннюю синхронизацию без дизайна конфликтов.

Исходная система остаётся доступной из корня архива. Для реального перехода ещё необходимы все пункты выше.
