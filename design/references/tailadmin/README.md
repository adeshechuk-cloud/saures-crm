# TailAdmin Free React — reference source

Статус: **исходники upstream пока не импортированы**. GitHub не разрешается в сети среды разработки; скачивание ZIP также не удалось. Этот каталог содержит только инструменты импорта и правила использования.

Официальный репозиторий: https://github.com/TailAdmin/free-react-tailwind-admin-dashboard
Страница загрузки: https://tailadmin.com/download
Проверенный публичный package.json: версия 2.5.1, React 19, Tailwind CSS 4, Vite 8. CRM v0.15.9: React 18.3.1, Vite 6.3.5. Совместимость компонентов не проверена.

Из корня проекта (Python 3.10+, Git и доступ к сети):

```powershell
python design/references/tailadmin/import_template.py
```

Либо скачайте официальный ZIP через GitHub Code → Download ZIP:

```powershell
python design/references/tailadmin/import_template.py --zip "C:\Downloads\free-react-tailwind-admin-dashboard-main.zip"
```

Скрипт сохраняет файлы в `upstream/`, проверяет базовую структуру и наличие MIT License, записывает SHA коммита (Git) или SHA-256 архива (ZIP), не устанавливает зависимости и не выполняет код шаблона. Не перезаписывает существующий каталог. ZIP-происхождение проверяется пользователем. Для повторного импорта можно указать `--ref <commit-SHA>`.

## Правила использования

- TailAdmin React Free — основа всего интерфейса; `design/approved/dashboard.webp` сохраняется как ориентир состава виджетов, оригинальные логотипы обязательны.
- Использовать целые готовые страницы и компоненты TailAdmin Free; собственная вёрстка только для недостающих функций CRM.
- Не переносить демо-авторизацию, бизнес-логику, данные, весь package.json или компоненты Pro.
- Сверить совместимость React/Vite и выбрать проверяемый набор зависимостей; сохранять существующие API.
- Сохранять лицензию и copyright в заимствованном коде и комплекте поставки. Проверять лицензии зависимостей, иконок, шрифтов и графиков отдельно.
- Хранить upstream отдельно; переносить проверенные страницы и компоненты в `next/apps/web/src/`.
- Использовать реальные фотографии оборудования SAURES, не изображения контроллеров из макета.

Актуальное решение: [TailAdmin Base Policy](../../../docs/TAILADMIN-BASE-POLICY.md).

### v0.16.1.1
`partial/` содержит оригинальные файлы Card/Table/Skeleton и MIT license из зафиксированной ревизии GitHub. `origin.json` содержит Git blob SHA-1. Это не полный `upstream/`. Для полного архива используйте существующий импортёр. Детали — `docs/TAILADMIN-PARTIAL-MIGRATION.md`.
