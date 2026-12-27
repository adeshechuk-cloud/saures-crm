# SAURES CRM · этап 4 · независимый аудит

Среда 2026-12-27 · локальная синтетическая CRM · saures-frappe-7c82d0a31853 · 025b3cd727149af6028f8df9241719b013ae2aa0

Frappe 16.67.1, CRM 16.10.0. Проверки через отдельные сессии Administrator, Sales User и Guest. Запуск `../qa-browser-venv/bin/python ../stage4-audit.py`. Проверялись чтение и отклонение некорректных операций. Действующие записи для изменения не использовались.

| Проверка | Результат | Наблюдение |
|---|---|---|
| Проверка набора | PASS | Лиды 3 воронок · сделки 3 воронок |
| Метаданные · CRM Lead | PASS | Доступно 9 из 9 |
| Общий агрегат · CRM Lead | PASS | По REST 10 · агрегат 10 |
| Изоляция board · CRM Lead 2f8keiofip | PASS | REST 7 · board 7 · агрегат 7 |
| Канбан · CRM Lead 2f8keiofip | FAIL | Колонки 1 из 7 · записи 0 · проверена подмена сохранённых колонок |
| Штатный список · CRM Lead 2f8keiofip | PASS | HTTP 200 · записей 7 из 7 |
| Изоляция board · CRM Lead 623rtjpmq1 | PASS | REST 2 · board 2 · агрегат 2 |
| Канбан · CRM Lead 623rtjpmq1 | FAIL | Колонки 1 из 4 · записи 0 · проверена подмена сохранённых колонок |
| Штатный список · CRM Lead 623rtjpmq1 | PASS | HTTP 200 · записей 2 из 2 |
| Изоляция board · CRM Lead 62rl4g0ur9 | PASS | REST 1 · board 1 · агрегат 1 |
| Канбан · CRM Lead 62rl4g0ur9 | FAIL | Колонки 1 из 3 · записи 0 · проверена подмена сохранённых колонок |
| Штатный список · CRM Lead 62rl4g0ur9 | PASS | HTTP 200 · записей 1 из 1 |
| Набор воронок через native_view · CRM Lead | FAIL | HTTP 200 ·  |
| Метаданные · CRM Deal | PASS | Доступно 1 из 1 |
| Общий агрегат · CRM Deal | PASS | По REST 10 · агрегат 10 |
| Изоляция board · CRM Deal 2f9o41caec | PASS | REST 7 · board 7 · агрегат 7 |
| Канбан · CRM Deal 2f9o41caec | FAIL | Колонки 1 из 7 · записи 0 · проверена подмена сохранённых колонок |
| Штатный список · CRM Deal 2f9o41caec | PASS | HTTP 200 · записей 7 из 7 |
| Изоляция board · CRM Deal 62jsh02med | PASS | REST 2 · board 2 · агрегат 2 |
| Канбан · CRM Deal 62jsh02med | FAIL | Колонки 1 из 3 · записи 0 · проверена подмена сохранённых колонок |
| Штатный список · CRM Deal 62jsh02med | PASS | HTTP 200 · записей 2 из 2 |
| Изоляция board · CRM Deal 62sal0cmq6 | PASS | REST 1 · board 1 · агрегат 1 |
| Канбан · CRM Deal 62sal0cmq6 | FAIL | Колонки 1 из 3 · записи 0 · проверена подмена сохранённых колонок |
| Штатный список · CRM Deal 62sal0cmq6 | PASS | HTTP 200 · записей 1 из 1 |
| Набор воронок через native_view · CRM Deal | FAIL | HTTP 200 ·  |
| Гость · CRM Lead | PASS | HTTP 403 · PermissionError |
| Чужой ответственный · CRM Lead | PASS | По REST 1 · агрегат 1 |
| Гость · CRM Deal | PASS | HTTP 403 · PermissionError |
| Чужой ответственный · CRM Deal | PASS | По REST 0 · агрегат 0 |
| Несовместимые этап и воронка | PASS | HTTP 417 · ValidationError |
| Подмена UUID этапа | PASS | HTTP 417 · ValidationError |
| Встроенная история | PASS | HTTP 417 · ValidationError |
| Произвольное converted | PASS | HTTP 403 · PermissionError |
| Некорректное значение · Int | PASS | HTTP 417 · ValidationError |
| Некорректное значение · Float | PASS | HTTP 417 · ValidationError |
| Некорректное значение · Small Text | PASS | HTTP 417 · ValidationError |
| Некорректное значение · Small Text | PASS | HTTP 417 · ValidationError |
| Некорректное значение · Date | PASS | HTTP 417 · ValidationError |
| Некорректное значение · Select | PASS | HTTP 417 · ValidationError |
| Некорректное значение · MultiSelect | PASS | HTTP 417 · ValidationError |
| Некорректное значение · Check | PASS | HTTP 417 · ValidationError |
| Некорректное значение · URL | PASS | HTTP 417 · ValidationError |
| Попытка передать системные поля | PASS | HTTP 403 · PermissionError |
| Подмена через REST Custom Field | PASS | HTTP 403 · PermissionError |
| Чужой статус в списке | PASS | HTTP 417 · ValidationError |
| XSS-заголовок | PASS | HTTP 417 · ValidationError |
| Скрипт в свойствах | PASS | HTTP 417 · ValidationError |
| Подмена системного поля | PASS | HTTP 417 · ValidationError |
| Поиск созданных лидов с меткой аудита | PASS | Проверено через REST |
| Подделка события Перенос · | PASS | HTTP 403 · PermissionError |
| Подделка события Конвертация · | PASS | HTTP 403 · PermissionError |
| Подделка события Смена этапа · | PASS | HTTP 403 · PermissionError |
| Поиск событий с меткой аудита | PASS | Проверено через REST |

Итог · 46 успешных проверок · 8 отклонений.

Сверка выполнена на доступных синтетических данных, без закрытых от менеджера записей. Первичный аудит 87d632e сохранён отдельно. Повторная проверка не заменяет QA успешных операций, конкурентности и восстановления.

## Повтор после очистки кэша и перезапуска

| Проверка | Результат | Наблюдение |
|---|---|---|
| Канбан · CRM Lead 2f8keiofip | PASS | Колонки 7 из 7 · записи 7 · проверена подмена сохранённых колонок |
| Канбан · CRM Lead 623rtjpmq1 | PASS | Колонки 4 из 4 · записи 2 · проверена подмена сохранённых колонок |
| Канбан · CRM Lead 62rl4g0ur9 | PASS | Колонки 3 из 3 · записи 1 · проверена подмена сохранённых колонок |
| Набор воронок через native_view · CRM Lead | PASS | HTTP 417 · ValidationError |
| Канбан · CRM Deal 2f9o41caec | PASS | Колонки 7 из 7 · записи 7 · проверена подмена сохранённых колонок |
| Канбан · CRM Deal 62jsh02med | PASS | Колонки 3 из 3 · записи 2 · проверена подмена сохранённых колонок |
| Канбан · CRM Deal 62sal0cmq6 | PASS | Колонки 3 из 3 · записи 1 · проверена подмена сохранённых колонок |
| Набор воронок через native_view · CRM Deal | PASS | HTTP 417 · ValidationError |

Итог повторной проверки · 8 успешных проверок · 0 отклонений.

На исходном запуске 025b3cd штатный вызов crm.api.doc.get_data обходил замену native_view. Повтор после очистки кэша и перезапуска прошёл через тот же штатный маршрут. Во всех шести воронках совпали точные наборы ID записей и подписи колонок. Переданные чужие колонки исключались. Запросы нескольких воронок отклонены с HTTP 417. По совокупности двух прогонов 54 из 54 проверок чтения и отказов пройдены на указанной сборке. Эти проверки относятся к аудиту и имеют собственный набор критериев. Оценка функций этапа определяется отдельно по CFG.

Команды повторной проверки `../qa-browser-venv/bin/python ../stage4-audit-repeat.py` и `../qa-browser-venv/bin/python ../stage4-audit-recheck.py`. До перезапуска `bench --site saures-test.localhost execute frappe.override_whitelisted_method --args '["crm.api.doc.get_data"]'` возвращал исходный маршрут. После очистки кэша активна замена. При следующем обновлении образа требуется проверить актуальность кэша хуков.
