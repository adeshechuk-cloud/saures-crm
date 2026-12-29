# SEC-01 · CVE-2026-6653 в системной libxml2 · 29.12.2026

**SEC-01 FAIL, G-E1 OPEN.** Независимая сверка на `b58a3995ed43ef7a076f78914f26411077f1ba8f`. Испытанный образ относится к `392cc37709076b62207fa493c60371e9266541cd`. Между ними Dockerfile, рецепт libxml2, список входов и lock не менялись.

Из корня репозитория запустить `python3 -B work/frappe-adaptation-evidence/e1-xml-chain.py`. Нужны системный `ar`, DEB в `SAURES-CRM-frappe/infra/.runtime/xml-patches` и прежний локальный кеш `~/.cache/saures-bc1b/{second,tenth/final}`. [Проверка](e1-xml-chain.py) использует функцию verify из [проверки B01](e1-expat-b01-check.py). Код выхода 0. На копиях в памяти отклонены усечение DEB, замена версии, ID образа и суммы ELF, 4 из 4. С ключом `-OB` получен ожидаемый отказ с кодом 1.

| Проверенный объект | SHA-256 |
|---|---|
| CVE-2026-6653.patch в архивах Noble 3.8 и 3.10 | `6c2b8a7b6fa470efcb1854e5c73bd7e1ae1663d8b111e27ce9232bbc1fe44f54` |
| DEB amd64 2.12.7+dfsg+really2.9.14-2.1+deb13u3+saures1 | `8a840d14cf1456e57dc672fdf2320321fa855994c62eb7a584d2e1a1141b5dc8` |
| libxml2.so.2.9.14 из DEB и поле libxml2_sha256 в [runtime](e1-392cc37/runtime.json) | `3ffa1ff75cb823b8a965d7b10a16917787953e994fbd3c81b0d686094ec1a603` |
| ID app в [сборке](e1-392cc37/build.json), runtime и обоих исходных отчётах Trivy | `795e5a0feb7d77d59a2369dbb5c694108a7f8b80178430363678335cee73ccb6` |

Сверены 79 входов из [списка](../../SAURES-CRM-frappe/infra/libxml2-inputs.sha256). В real.log из [аудита](e1-libxml-audit.md) зафиксированы применение патча и линковка SAX2, entities, parser и parserInternals. Сумма DEB совпала в обоих buildinfo [повторной сборки](e1-xml-reproduction.md), [lock](../../SAURES-CRM-frappe/infra/xml-patches.lock), локальном пакете и копии входа кандидата. Из DEB прочитаны control и ELF без установки.

Для 392cc37 полный framework.log с суммой из [tests.json](e1-392cc37/tests.json) показывает другую версию libxml2 у lxml, 2.14.6 при сборке и загрузке. Связь LLVM с системной 2.9.14 подтверждена [для bb8bfde](e1-bb8bfde/elf.json). Для 392cc37 нужна отдельная проверка потребителей через [e1-runtime-link.py](e1-runtime-link.py). В этой сверке не запускались контейнеры, компиляция, проверка подписей, испытания поведения CVE и перескан. Оба сохранённых [скана](e1-392cc37/scans.json) содержат CRITICAL affected без FixedVersion. Счётчик app сохранён, 1 CRITICAL и 77 HIGH.
