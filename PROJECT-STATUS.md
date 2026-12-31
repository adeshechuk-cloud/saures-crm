# Состояние SAURES CRM

31.12.2026 · dev/frappe-crm на f55e0f2, work/b01-recovery-20261230 на 38cba61. [CI № 52833579662](https://github.com/adeshechuk-cloud/saures-crm/actions/runs/52833579662/job/163602172643) · попытка 2, задание offline № 163602172643, runner № 51. GitHub подтвердил success в 01:32 UTC 31.12.2026. Сверены обязательные шаги и четыре SHA-256. Повторно не запускать.

[Инструкция и протокол 31 декабря](work/frappe-adaptation-evidence/checkpoint-20261231-38cba61/report.md) · [Сводки на Drive](https://docs.google.com/document/d/18VOmfLTEH9c_XLErMYhTC4R5nJsKs9a98jZ1h7rOHvM/edit).

G-E1 OPEN / REVIEW_PENDING. Этап 11 закрыт. [Протокол основания и B01](https://github.com/adeshechuk-cloud/saures-crm/blob/38cba615f25bb369a9d5415897bb55b10cdf5be3/work/frappe-adaptation-evidence/e1-b01-run-20261231.md) подтверждает E1-PRIOR у f55e0f2 на основании cbfad811. Открыты E1-CI, E1-B01, E1-TEST, E1-REVIEW. Из 133 проверок 41 частичная, 92 без индивидуальных протоколов, независимых PASS нет.

| Этап | Что подтверждают документы | Что требуется проверить |
|---|---|---|
| 5.1 | По новому протоколу 331 тест в 31 наборе. Возврат B01 из Drive на том же срезе дал 24 совпадения из 24. На более позднем стенде одна группа отличается. | Повторное построение файлов CI, потеря узла, свежесть копий, MFA, права, нагрузка, SEC-01, RES-02, OBS-01. |
| 8 | В репозитории есть обработка повторов и неопределённой доставки. | Переподключение Telegram и MAX, курсоры, смена учётных данных, очередь и вложения под нагрузкой. |
| 9А | Найдены тесты приглашений и отзыва прав. | Реальная доставка в локальный приёмник и активация в браузере на синтетике. |
| 9Б | В прежнем отчёте REC-04 прошёл локально. | Большие выборки, фильтры, аудио, закрытые вложения, исчезновение доступа при открытой сессии. |
| 10 | Статусы всех 100 ID совпали в двух хранилищах. | Полный повтор на одной сборке, раздельный учёт внешних ограничений. |

[Матрица](https://github.com/adeshechuk-cloud/saures-crm/blob/4fd3321f3683a998789c1628eb8aa977888787b4/work/frappe-adaptation-evidence/stage10-matrix.md) · [Прежние испытания](https://github.com/adeshechuk-cloud/saures-crm/blob/f55e0f22dd7a119bda2e2d2548338e1f481762e6/work/frappe-adaptation-evidence/e1-b01-closure-20261230.md) · [Первый отчёт B01](https://github.com/adeshechuk-cloud/saures-crm/blob/86acf21bed60b7c3b0a35c08e62fd79e655787da/work/frappe-adaptation-evidence/e1-b01-18811-20261230.md) · [Протокол 30 декабря](work/frappe-adaptation-evidence/checkpoint-20261230-f55e0f2/report.md) · [Открытые вопросы](https://github.com/adeshechuk-cloud/saures-crm/blob/38cba615f25bb369a9d5415897bb55b10cdf5be3/work/frappe-adaptation-evidence/pre-stage11-open-issues.md).

18800 и B01 в этом сеансе не запускались. Состояние уже работавших на Mac служб не проверялось. Сохранено дополнение Git с новым коммитом B01. Содержимое CRM и workflow в служебной ветке не менялись.