# SAURES CRM v0.14.1 — Core Migration Pilot

## Границы релиза
Корень — неизменённое исполняемое ядро v0.13.0 Alpha, `next/` — отдельный пилот v0.14.1. Не заменяет старую CRM, не синхронизируется с ней. Только новые синтетические данные в изолированной локальной БД. Не использовать реальные данные, даже если база имеет маркер demo. Не открывать порты в интернет. NestJS, Prisma, PostgreSQL и React в текущей среде не запускались: нет PostgreSQL и npm registry недоступен. Полный build и интеграционный smoke — обязательный следующий контрольный барьер.

## Что изменилось
- В свежий экспорт добавлены задачи (без notes). Данные пользователей: ID, имя, роль, активность. Пароли, сессии, TOTP, личные контакты не переносятся.
- `migration/core.sql` создаёт таблицы учётных данных, сессий, аудита, последовательности ID после максимального импортированного ID, колонку хеша запроса заказа. Выполнять только после свежего экспорта v0.14.1, однократно. Схема 0.14.0 напрямую не обновляется: создать новую тестовую БД. Не применять prisma db push/migrate dev.
- Вход по тестовому логину и паролю, scrypt с солью; токен 256 бит, в БД только SHA-256, срок 8 часов. Токен React только в памяти, не cookie и не localStorage; перезагрузка требует входа. Защита от CSRF строится на явном Authorization, без автоматически отправляемых cookie, дополнительно проверяются Host и Origin. Локальный глобальный лимит 30 попыток/мин, не промышленный rate limiter. 2FA старого ядра НЕ перенесена.
- Роли: admin — чтение и запись; manager — чтение и создание/изменение клиентских карточек, создание заказов, изменение своих ручных заказов и своих задач; viewer — чтение. Чтение всех записей для всех этих ролей, дилерская изоляция в новом контуре не реализована. Администратор управляет каталогом. Аккаунты создаются CLI; отключение пользователя и сроки проверяются на каждом запросе. Нет интерфейса управления аккаунтами/сессиями, нет сброса паролей.
- Клиенты: создание, замена четырёх основных полей, просмотр связанных заказов и задач (до 50 каждой сущности); без удаления/слияния, контактных полей, поиска дублей. Каталог: создание и редактирование; складской учёт и резервы не реализованы.
- Заказы: ручное создание из активных товаров, только розничные цены, денежные значения в копейках, позиционные снимки. Идемпотентность по ключу сотрудника и запроса; тот же ключ с другим содержимым — конфликт. При параллельном конфликте PostgreSQL возвращается 409, повторить с тем же ключом. Статус можно менять только у своих пилотных заказов (admin — всех пилотных), отменённый не возобновляется. Импортированные заказы доступны только для чтения. Оплаты не редактируются, 1С и сайт не подключены. Сумма заказов не выручка. Скидки/дилерские цены в создании заказа пока не используются.
- Задачи: создание и редактирование своих задач, администратор может редактировать все. Новая задача назначается создателю. Формы React, API-вызовы и журнал мутаций в одной транзакции с изменением данных. UI показывает 360° и состав заказа в техническом представлении JSON; финальный UX не реализован.

## Развёртывание на отдельной тестовой машине (bash)
Требуются Python 3.10+, Node 22, npm, PostgreSQL 16/psql и доступ к npm registry. Docker опционален. Команды ниже подготовлены, не проверены end-to-end. Не используйте существующую БД или реальные пароли. Пакеты унаследованы из 0.14.0, lockfile пока отсутствует; перед промышленным применением необходима проверка зависимостей.

Из корня архива, в новой папке:
```bash
python -c 'import server; from pathlib import Path; p=Path("demo-pilot.sqlite3"); assert not p.exists(); server.DB=p; server.init(True)'
python next/migration/export_demo.py demo-pilot.sqlite3 next/demo.sql.generated
cd next
read -rsp 'Пароль новой тестовой БД: ' PILOT_DB_PASSWORD; echo
export PILOT_DB_PASSWORD
docker compose up -d --wait
PGPASSWORD="$PILOT_DB_PASSWORD" psql -h 127.0.0.1 -p 55432 -U saures_demo -d saures_demo -v ON_ERROR_STOP=1 -f demo.sql.generated
PGPASSWORD="$PILOT_DB_PASSWORD" psql -h 127.0.0.1 -p 55432 -U saures_demo -d saures_demo -v ON_ERROR_STOP=1 -f migration/core.sql
```
Если используется не Docker, создайте отдельную пустую базу и подставьте локальные параметры. В `DATABASE_URL` укажите URL-кодированный пароль вручную (не записывать в репозиторий):
```bash
export DATABASE_URL='postgresql://saures_demo:REPLACE@127.0.0.1:55432/saures_demo?schema=saures_pilot'
export SAURES_PILOT_DEMO=1
npm install
npm run build
```
После успешной сборки создайте три новые тестовые учётные записи (ID 1/2/3 в стандартной свежей демобазе). Пароль минимум 12 символов, индивидуальный для каждой роли:
```bash
read -rsp 'Новый тестовый пароль admin: ' PILOT_ADMIN_PASSWORD; echo
export PILOT_ADMIN_PASSWORD
PILOT_USER_PASSWORD="$PILOT_ADMIN_PASSWORD" npm run bootstrap:user -- 1 admin
read -rsp 'Новый тестовый пароль manager: ' PILOT_MANAGER_PASSWORD; echo
export PILOT_MANAGER_PASSWORD
PILOT_USER_PASSWORD="$PILOT_MANAGER_PASSWORD" npm run bootstrap:user -- 2 manager
read -rsp 'Новый тестовый пароль viewer: ' PILOT_VIEWER_PASSWORD; echo
export PILOT_VIEWER_PASSWORD
PILOT_USER_PASSWORD="$PILOT_VIEWER_PASSWORD" npm run bootstrap:user -- 3 viewer
```
Для самого API предпочтительна отдельная роль с ограниченными правами. Интерактивно через psql от владельца тестовой БД:
```sql
CREATE ROLE saures_pilot_app LOGIN;
\password saures_pilot_app
GRANT CONNECT ON DATABASE saures_demo TO saures_pilot_app;
GRANT USAGE ON SCHEMA saures_pilot TO saures_pilot_app;
GRANT SELECT ON ALL TABLES IN SCHEMA saures_pilot TO saures_pilot_app;
GRANT INSERT, UPDATE ON saures_pilot.clients, saures_pilot.products, saures_pilot.orders, saures_pilot.tasks TO saures_pilot_app;
GRANT INSERT ON saures_pilot.order_items, saures_pilot.pilot_sessions, saures_pilot.pilot_audit TO saures_pilot_app;
GRANT DELETE ON saures_pilot.pilot_sessions TO saures_pilot_app;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA saures_pilot TO saures_pilot_app;
```
Поменяйте DATABASE_URL на URL новой роли. Запустите `npm run start:api` (порт 8790). В отдельном терминале в `next/` запустите `npm run dev:web` (порт 5173), откройте http://127.0.0.1:5173. Пароли старой Alpha здесь не действуют.

## Проверки
`npm run test:core` и `npm run test:contracts` — локальные unit-тесты; `python tests/test_export.py` из `next/` — проверка экспорта. `node tests/smoke.mjs` после запуска API с тремя паролями в окружении — интеграционный сценарий только на свежей одноразовой демобазе, добавляет данные и не откатывает их; повторять на заново созданной БД. Он проверяет вход/выход, отказ без токена и чужого Origin, запрет записи viewer, запрет каталога manager, клиент 360, задачу, заказ, повтор заказа, неизменность цены и отмену. В этом релизе интеграционный сценарий не выполнен. Не публикуйте секреты и сгенерированный SQL.

## Дальнейшие работы
Сначала выполнить сборку, фактическую миграцию PostgreSQL и smoke, исправить обнаруженные дефекты, зафиксировать lockfile. Затем перенести контакты и историю, полную авторизацию и MFA, расширенную карточку, лиды, сделки и КП, после — дилерский и сервисный контуры. Обновление рабочей базы только после полной сверки, тестов безопасности и плана отката.
