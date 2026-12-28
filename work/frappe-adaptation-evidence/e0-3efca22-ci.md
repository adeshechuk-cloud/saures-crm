# G-E0 · GitHub Actions и отдельное заключение от 28.12.2026

[Проверенная ревизия 3efca220527c63e387cc50002995f35acb4ea526](https://github.com/adeshechuk-cloud/saures-crm/commit/3efca220527c63e387cc50002995f35acb4ea526) · [задание offline](https://github.com/adeshechuk-cloud/saures-crm/actions/runs/52346276167/job/161902094151) · [подписанное заключение](https://github.com/adeshechuk-cloud/saures-crm/blob/a561725b1f0acb934ab5293f35787d6383fdf67f/review.md) · [пакет вне ветки](https://github.com/adeshechuk-cloud/saures-crm/tree/a561725b1f0acb934ab5293f35787d6383fdf67f).

**CI подтверждён.** GitHub API вернул completed / success для push в dev/frappe-crm, запуск 52346276167, попытка 1. Задание offline выполнило тесты gates 10/10, каталога 10/10 и цен 9/9. Два отрицательных запроса допуска вернули ожидаемый код 2. В журнале подтверждены SHA кандидата, дерево 6379a0885cf56c5c3ddaac3857f6200c89baf717, SHA-256 обоих манифестов и ZIP. Данные в CRM не загружались, сайт и БД не запускались.

## Причина и изменение

Переменная репозитория SAURES_FRAPPE_CI отсутствовала. Старое условие задания исключало обычный push без значения 1. Например, [52338518591](https://github.com/adeshechuk-cloud/saures-crm/actions/runs/52338518591) завершился skipped. На момент проверки включённый объём вычислений и хранения был исчерпан. Настройки оплаты и переменные не менялись.

Добавлен явный маршрут для кандидата с маркером `[frappe-ci]` в последнем сообщении push при совпадении ветки, репозитория и путей. Он работает без переменной и выбирает только ярлык saures-e0-<полный SHA>. Без маркера сохраняется прежнее условие для GitHub-hosted. Инструкция в [README](../../SAURES-CRM-frappe/README.md). Для следующего кандидата нужен новый одноразовый исполнитель. Регистрация допустима только после проверки исходников и ожидающего задания. [Первая редакция](https://github.com/adeshechuk-cloud/saures-crm/actions/runs/52345586527) была отклонена из-за YAML в inline-команде pip. В 3efca22 применён блок run, повторно проверен разбор YAML, все пять шагов и bash -n.

Использован контейнер GitHub Actions runner 2.338.2 на базе ghcr.io/actions/actions-runner с Python 3.12, openpyxl 3.1.5, et-xmlfile 2.0.0 и клиентом Docker Compose. Время работы ограничено. Регистрация JIT в этом репозитории под единственным ярлыком ревизии после проверки очереди. У процесса нет томов хоста, Docker-сокета и привилегий администратора. Сеть использована для GitHub. Декларации Compose проверялись через config. Необходимые зависимости установлены в образе. Два шага подготовки hosted и загрузка hosted-артефакта штатно пропущены. Проверки и всё задание завершились успешно. После завершения контейнер удалён, GitHub API вернул 0 зарегистрированных исполнителей. Повторных запусков активного SHA не было.

## Воспроизводимость и граница доверия

В чистой рабочей копии dev/frappe-crm на указанном SHA выполнили `git diff --check f9249a2..HEAD`, разбор workflow через Ruby Psych, `bash -n SAURES-CRM-frappe/gates/ci.sh` и `bash SAURES-CRM-frappe/gates/ci.sh "$(git rev-parse HEAD)" "$(mktemp -d)"`. Независимое QA повторило локальные проверки. Аудитор, не участвовавший в изменениях, получил отдельный клон с GitHub, проверил семь условий, реестр блокеров, дерево, запуск и журнал через API, воспроизвёл архив и подписал заключение. Реестр и архив вошли в отдельный корневой коммит без родителей. Публичный ключ опубликован до кандидата в объекте тега 4c69ecfcf4b4a20b1e41f02d38f90db9a2efe28c. Отчёт SHA-256 98a73a102ad405d62a510312dad29fb392a3b1719b6a661f54ec7ac824bf8b34. Оригинал прошёл проверку подписи, изменённая копия отклонена. Контрольные суммы перепроверены после отдельного получения тегов из GitHub.

**Граница результата.** Подтверждены реальное исполнение GitHub Actions и независимое воспроизведение вне ветки. В хранилище Actions нет артефакта с собственным digest GitHub. ZIP аудитора побайтно совпал с локальным, его хеш совпал со значением в журнале GitHub. Среда и аккаунт общие. Одноразовый ключ связывает подпись с отчётом, но отдельного доверенного удостоверения полномочий рецензента нет. По [политике доказательств](../../docs/gate-policy.md) не присваивать PASS автоматически. G-E0-FOUNDATION остаётся OPEN / REVIEW_PENDING, G-E1 открыт для дальнейшей проверки, продвижение и импорт запрещены.

Для формального решения требуется проверить полномочия подписанта через доверенный источник проекта либо получить заключение доверенного рецензента по этому SHA и подтвердить допустимость источника архива. Если нужен именно артефакт хранилища Actions, текущий ZIP его не заменяет. Результаты не подтверждают эксплуатационные показатели, фактические права или сетевую изоляцию CRM.

## Повторная проверка в отдельном каталоге

```bash
set -euo pipefail
out=$(mktemp -d)
git init -q --bare "$out/audit.git"
git -C "$out/audit.git" fetch -q --depth=1 --no-tags https://github.com/adeshechuk-cloud/saures-crm.git \
  refs/tags/audit/e0-key-124a096:refs/tags/audit/e0-key-124a096 \
  refs/tags/audit/e0-3efca22-52346276167:refs/tags/audit/e0-3efca22-52346276167
cd "$out"
export GIT_DIR="$out/audit.git"
key=4c69ecfcf4b4a20b1e41f02d38f90db9a2efe28c
proof=a561725b1f0acb934ab5293f35787d6383fdf67f
test "$(git rev-parse refs/tags/audit/e0-key-124a096)" = "$key"
test "$(git rev-parse 'refs/tags/audit/e0-3efca22-52346276167^{commit}')" = "$proof"
git cat-file tag "$key" | sed -n 's/^ssh-ed25519 /auditor ssh-ed25519 /p' > allowed
for f in review.md review.md.sig blockers.json frappe-offline.zip; do git show "$proof:$f" > "$f"; done
ssh-keygen -Y verify -f allowed -I auditor -n saures-e0-review -s review.md.sig < review.md
for f in blockers.json frappe-offline.zip frappe-candidate.json frappe-environment.json; do
  case "$f" in frappe-*.json) unzip -p frappe-offline.zip "$f" > "$f";; esac
  hash=$(shasum -a 256 "$f" | cut -d' ' -f1)
  grep -Fq "$hash" review.md
  echo "$hash $f"
done
```
