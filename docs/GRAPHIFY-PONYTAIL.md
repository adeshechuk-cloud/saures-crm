# Graphify и Ponytail в SAURES CRM

Для Frappe CRM 16.10.0 и Framework 16.67.1. Начните с `git status -sb`, `git rev-parse HEAD` и `git ls-remote origin refs/heads/dev/frappe-crm`. Если достаточно одного файла или `rg`, используйте их. Для связей между модулями сначала проверьте локальный граф. Правила проекта в [AGENTS.md](../AGENTS.md).

## Установка и активация

**Graphify** строит граф кода и отвечает на структурные запросы. Проверена версия 0.9.134, Apache-2.0, macOS arm64. Поддерживаются macOS, Linux и Windows. Нужны Python 3.11.5–3.14, uv или pipx. На Mac использован uv 0.14.0 с управляемым Python 3.12.16, Tree-sitter, NetworkX, NumPy и зависимостями пакета. Установка из PyPI требует сети. Из корня чистого рабочего дерева:

```sh
UV_NO_BUILD=1 uv tool install --python 3.12 graphifyy==0.9.134
export PATH="$HOME/.local/bin:$PATH"
graphify --version
graphify install --project --platform codex
```

Установщик создаёт `.codex/skills/graphify/SKILL.md`, раздел в AGENTS.md и PreToolUse в `.codex/hooks.json`. Проверьте diff. Оставьте локальный навык и проектный раздел SAURES. Уберите добавленные установщиком стандартный раздел и пустой по действию hook, сохранив прочие настройки. В новом сеансе Codex задайте явный запрос «`$graphify` только по готовому графу в `SAURES-CRM-frappe/`, выполни `graphify callers unchanged_historical_line`». Вызов навыка без задания может запустить полный обход текущей папки. Приоритет у ограничений SAURES. Сборка только CLI по инструкции ниже. При отсутствии команды проверьте `~/.local/bin/graphify --version` и PATH. Для отключения уберите локальный навык и используйте обычный поиск. Для удаления пакета — `uv tool uninstall graphifyy`. При обоснованном обновлении проверьте релиз, зависимости и правила установки в отдельной копии, затем используйте `uv tool upgrade graphifyy` и проверьте совместимость навыка. Избегайте `--purge`.

**Ponytail** — инструкция для выбора простейшей полной реализации, MIT. В Codex Desktop доступен `engineering-suite-ponytail@openai-curated-remote` 2.0.0. Для разработки явно вызовите `$engineering-suite-ponytail:ponytail` или попросите применить навык. Установленный SKILL.md требует явного вызова, режим full по умолчанию. Сначала проследите весь поток и вызовы, затем проверьте готовые функции CRM, Framework, настройки и имеющийся код. Приоритет у штатных CRM Task, CRM Product, Custom Field, Layouts, Dashboard, авторизации и импорта при соответствии ТЗ. Сохраните проверки доступа, валидацию и транзакции. Если навык недоступен в CLI, примените правила AGENTS.md.

Оригинальный Ponytail 5.4.0 — отдельный плагин. Его официальный способ установки при отсутствии рабочего навыка — `codex plugin marketplace add DietrichGebert/ponytail`, затем `codex plugin add ponytail@ponytail`. Для автоматической активации нужны Node.js в PATH, проверка и доверие обработчикам в `/hooks`, новый сеанс. Проверьте manifest и команды до доверия. Навык сам по себе не требует Node.js, ключа, внешнего API или отдельного CLI. Платформы зависят от хоста. В Codex проверьте `codex plugin list` и список навыков. При необходимости обновляйте через менеджер соответствующего источника после проверки изменений. Отключить режим можно фразой `stop ponytail`, удалить оригинальный плагин — `codex plugin remove ponytail`. Для установленного пакета отключение через настройки плагинов Codex.

## Локальный граф

Работайте из `SAURES-CRM-frappe/`. Граф хранится в `graphify-out/graph.json`, список входов и хеши — в `graphify-out/manifest.json`. Проверяйте `built_at_commit` и фактические входы. При изменении только документации граф можно использовать после сверки хешей. Облачный коннектор Graphify имеет собственную ревизию и область. Для SAURES используйте локальный CLI. Вывод запросов может сохраняться в `~/.cache/graphify-queries.log`. Не включайте в запросы данные клиентов и ключи.

Перед сборкой вручную проверьте список разрешённых файлов и изменения в них. Исключите персональные данные, переписку, прайсы, реальные записи, секреты, конфигурацию с ключами, бэкапы, базы, логи, артефакты и историю R1–R32. Проверенный код, тесты, определения DocType и compose перечислены поимённо в `.graphifyignore`. Новые пути добавляйте только после ревью. Архитектурные документы, миграционные инструкции и скрипты запуска читайте адресно. Не расширяйте обход на родительский каталог или всю платформу.

Проверка до индексации для установленного uv-окружения. Сравнивает фактический набор Graphify с разрешёнными путями и проверяет содержимое по хешам манифеста. MD5 здесь используется только для обнаружения изменений. При расхождении остановитесь и выясните причину.

```sh
"$HOME/.local/share/uv/tools/graphifyy/bin/python" - <<'PY'
from pathlib import Path
from graphify.detect import detect
import hashlib, json, subprocess

root = Path.cwd()
expected = {s[2:] for s in Path(".graphifyignore").read_text().splitlines()
            if s.startswith("!/") and not s.endswith("/")}
report = detect(root)
actual = {str(Path(p).relative_to(root)) for group in report["files"].values() for p in group}
tracked = set(subprocess.check_output(["git", "ls-files"], text=True).splitlines())
if (not expected or actual != expected or not actual <= tracked
        or report["walk_errors"] or report["skipped_sensitive"]
        or any(Path(p).resolve() != root / p for p in actual)):
    raise SystemExit("Проверить область и исключения")
print("Файлов:", len(actual), "HEAD:", subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip())
out = Path("graphify-out")
if (out / "graph.json").is_file():
    print("Граф:", json.loads((out / "graph.json").read_text())["built_at_commit"])
    manifest = json.loads((out / "manifest.json").read_text())
    changed = [p for p in sorted(actual) if hashlib.md5(Path(p).read_bytes()).hexdigest()
               != manifest.get(p, {}).get("ast_hash")]
    print("Изменены или добавлены:", changed, "Убраны:", sorted(set(manifest) - actual))
PY
```

Если графа нет, выполните `umask 077` и `graphify extract . --code-only --no-viz --no-label`. Если изменились проверенные исходники и нужен актуальный граф, выполните `graphify update .` и повторите сверку. При удалении чувствительного файла из области изолируйте старые результаты и кеш, прежде чем собирать чистый граф. Не включайте Git hooks, watch, облачный MCP и семантическую обработку. Локальный AST не требует модели, embeddings, ключа или оплаты. Обработка документов через ассистента или внешние API может передать данные и вызвать расходы.

```sh
graphify query "guard_related guard_sales ensure_links" --depth 1 --budget 300
graphify query "convert_to_deal" --depth 1 --budget 280
graphify path apply_import build_plan
graphify callers infra/local.py:ops
graphify callers unchanged_historical_line
graphify tests unchanged_historical_line
rg -n 'convert_to_deal|guard_sales' app/saures_crm/saures_crm/hooks.py app/saures_crm/tests
```

Вывод с ограниченным бюджетом может быть усечён. Сверяйте DocType JSON, строковые hooks и тесты с динамической загрузкой по исходникам. Перед публикацией проверьте `git diff --cached` и список файлов. В Git включайте правила, документацию и доказательства. Граф, кеш, локальные навыки и настройки уходят только в локальное окружение.

Источники на 27.12.2026 — [Graphify](https://github.com/Graphify-Labs/graphify/blob/64c17f0f08cccbb0ac08a538d5879ddf136c4352/README.md), [Ponytail](https://github.com/DietrichGebert/ponytail/blob/c01848810e995f356b91dfcf5d1d24fa8c5dda67/README.md), [установка Ponytail](https://github.com/DietrichGebert/ponytail/blob/c01848810e995f356b91dfcf5d1d24fa8c5dda67/INSTALL.md), [проверки SAURES](../work/frappe-adaptation-evidence/graphify-ponytail-2026-12-27.md).

## Проверенный процесс Linux

Запустите `tools/codex/setup.sh` из корня ветки. Используйте `tools/codex/graph.sh rebuild` после проверки разрешённых путей и git diff. Сценарий копирует только 11 проверенных исходников, разрешённых .graphifyignore, во внешний каталог. Перед `tools/codex/graph.sh callers guard_sales` сверяются SHA-256 исходников и копий. Для изменений вне списка и при отсутствии совпадения используйте rg. Не расширяйте область на сайты, источники данных, историю, архивы или окружения. Проверяйте вручную строки hooks, события DocType, динамический импорт, маршруты и RPC. На hooks.py извлечение AST не нашло символов.

В Linux применяйте Ponytail 5.4.0 в режиме full из `$SAURES_DEVKIT/ponytail/skills/ponytail/SKILL.md`. Установка источника не включает глобальные hooks. Проверяйте CRM, Framework, saures_crm, переиспользование, затем минимальное расширение. Контроль прав, целостность, проверки входов, обработка ошибок, тесты и доказательства обязательны. Передавайте агентам SHA, точную задачу, разрешённые пути, ограничения и критерии. Оставляйте большие журналы за пределами Git. Используйте вывод diff --stat и адресный поиск до расширения контекста.
