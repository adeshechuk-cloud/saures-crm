# SAURES CRM v0.16.1.1 — TailAdmin Partial Migration Pilot

## Источник
Официальный TailAdmin React Free, https://github.com/TailAdmin/free-react-tailwind-admin-dashboard, ревизия `486ed748b21e032a4432effeca4ef3684fa223d3`. GitHub connector предоставил содержимое отдельных файлов. Git blob SHA-1 всех трёх компонентов и LICENSE.md совпали с идентификаторами GitHub. Полный репозиторий не загружен: DNS codeload.github.com недоступен, веб-инструмент не отдаёт ZIP. Это частичный перенос, не полная оболочка TailAdmin.

## Что перенесено
- `design/references/tailadmin/partial/`: три оригинальных исходника, MIT-лицензия и origin.json с зафиксированной ревизией и Git blob SHA-1. Каталог `upstream/` остаётся зарезервированным для полного репозитория.
- `next/apps/web/src/vendor/tailadmin/`: Card, Table, Skeleton. В Card и Skeleton изменён только импорт `cn` на локальный адаптер; Table идентичен оригиналу. Адаптер соединяет строковые классы, не реализует tailwind-merge. Не передавать конфликтующие классы.
- Dashboard использует Card и CardContent для семи панелей; загрузка использует Skeleton. Универсальная карточка UI также обёрнута в Card, CardHeader, CardTitle, CardContent. Четыре базовых реестра (клиенты, товары, заказы, задачи) используют Table и семантические ячейки заголовков. Бизнес-логика и маршруты остаются прежними.
- Tailwind 4.1.10 компилирует зарегистрированные классы оригинальных примитивов. Токены SAURES дополнены; светлая тема сохранена. Тёмная тема всего приложения пока не реализована. Никаких новых npm-зависимостей не добавлено; версии React и Vite прежние. Версия package.json 0.16.1-1 — техническая SemVer-метка, отображаемый номер релиза 0.16.1.1.
- Лицензия MIT сохранена в оригинале, в каталоге vendor и в public/licenses/TailAdmin-MIT.txt для будущей сборки.
- Автономный HTML-предпросмотр генерирует разметку из DashboardView и оригинальных карточек через упрощённый JSX-рендерер. Не является собранным React-приложением. Синтетические данные, переходы демонстрационные, фильтры периода отключены. Прежний preview дизайн-системы оставлен историческим.

## Полный перенос
Скачать архив по https://tailadmin.com/download (React Free) либо официальный ZIP фиксированной ревизии:
https://github.com/TailAdmin/free-react-tailwind-admin-dashboard/archive/486ed748b21e032a4432effeca4ef3684fa223d3.zip

Из корня проекта:
```
python design/references/tailadmin/import_template.py --zip "C:\\Downloads\\tailadmin.zip"
```
Или в среде с Git и доступом к сети:
```
python design/references/tailadmin/import_template.py --ref 486ed748b21e032a4432effeca4ef3684fa223d3
```
Локальный ZIP фиксируется по SHA-256, его происхождение не проверяется автоматически. Просмотреть полный LICENSE и лицензии ассетов/зависимостей. Не запускать неподтверждённые скрипты. Не копировать demo-авторизацию или demo-данные TailAdmin в рабочую CRM.

Следующий этап — полный layout, sidebar, header, формы, модальные окна, страницы и темы на оригинальных компонентах. Текущий upstream использует React 19 и Tailwind 4; прежде чем переносить остальные компоненты, проверить совместимость React/Vite и зависимостей Base UI. Не менять серверную часть и контракты в процессе переноса. При наличии Pro использовать только файлы, на которые у пользователя есть лицензия.

## Проверки
`cd next && npm run test:all-local` (при установленных зависимостях). В текущей среде использованы глобальные TypeScript 5.8.3, Tailwind 4.1.10, Node.js 22 и временный локальный symlink для глобальных Node typings. `node tools/build_ui.cjs` и `node tools/render_dashboard_preview.cjs` выполняют компиляцию CSS и генерацию автономного предпросмотра; `python tests/test_dashboard_preview.py` проверяет его Chromium. Для тестов браузера нужен Python Playwright и Chromium.

PostgreSQL, Docker, React, NestJS и Vite не установлены; полноценная сборка и интеграционные тесты не выполнялись. Реальные интеграции отключены. Рабочие данные не использовать.
