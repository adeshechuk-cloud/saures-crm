"""Add reviewed B01 observations to the offline E1 inventory for the two verified candidate inventories."""
import csv
import json
import sys
from pathlib import Path
from collections import Counter

if not __debug__:
    raise SystemExit("Enable assertions")
if sys.argv[1:] not in ([], ["--remediation"]):
    raise SystemExit("Expected --remediation or no argument")
current = bool(sys.argv[1:])
base = Path(__file__).parent / ('e1-c6ed018' if current else 'e1-8478ddd')
if current:
    ops = json.loads((base/'build.json').read_bytes())
    assert __debug__ and ops['revision'] == 'c6ed0189585bcf7cb626612a251f726399029e7a'
    assert ops['local_build']['image'] == json.loads((base/'recovery.json').read_bytes())['image']
else:
    ops = json.loads((base.parent/'pre-stage11-ops.json').read_bytes())
    assert __debug__ and ops['revision'] == '8478ddd53b781b75c9901411693ab2ad41afa349'
with (base/'trace.tsv').open() as src:
    header, *rows = csv.reader(src, delimiter='\t')
index = {row[2]:row for row in rows}
assert len(rows) == len(index) == 100 and all(row[0] == ops['revision'] for row in rows)
seen = set()


def record(keys, result, file, limit, qa=False):
    for key in keys.split():
        assert key not in seen and (base.parent/file).is_file()
        seen.add(key)
        row = index[key]
        if row[9] == 'NOT_TESTED':
            row[8:12] = [result,'PARTIAL',file,limit]
        else:
            row[8] += '. ' + result
            row[10] += ', ' + file
            row[11] += '. ' + limit
        if qa:
            row[12] = 'PARTIAL (QA), REVIEW_PENDING по полному AT'


Q = 'e1-patch-qa.md' if current else 'pre-stage11-qa.md'
O = 'e1-remediation-2026-12-29.md' if current else 'pre-stage11-ops.md'
S = 'e1-os-review.md' if current else 'pre-stage11-open-source-review.md'
record('B01 FR-01-01 FR-01-02 FR-01-10 SUP-02 NFR-12',
       '8 сервисов, HTTPS, отдельные тома и синтетика, запуск после смены образа',O,
       'Чистый запуск выполнен, открыты отказные режимы' if current else 'Нужен запуск с чистого состояния, все отказы и сверка конфигурации')
record('FR-03-02 FR-31-02','Приглашение в ожидании, добавление и удаление сотрудника',Q,
       'Нет реального письма, активации и полного аудита с MFA',True)
record('FR-03-04 FR-03-11 FR-03-12','Вход, блокировка User, 401, повторный вход и снятие ролей',Q,
       'Не проверены все сеансы, TTL и отзыв на всех устройствах',True)
record('FR-03-05 NFR-09 SEC-01 FR-32-08','Изолированный TOTP, проверка порога попыток, запрет эскалации',Q,
       'Глобальный MFA выключен, нет полного негативного набора, NAT и ротации',True)
record('OWN-11 FR-04-06 FR-31-03 FR-32-01 FR-32-02','Роли через Frappe и CRM, 403 на чужие объекты и приглашение',Q,
       'Не доказана единая служба двух нормативных путей и вся матрица',True)
record('FR-11-10 SUP-03 FR-32-09','Скачивание приватного файла, контроль содержимого, запрет чужого чтения',Q,
       'Антивирус, карантин и срок жизни ссылок открыты',True)
record('FR-32-07','TLS 1.3, проверка SAN, неизвестный сертификат и неверное имя отклонены',O,
       'Нет полной матрицы исходящих соединений')
record('FR-32-11 NFR-11','Открыты 2 CRITICAL и 127 HIGH' if current else 'Выявлены 15 CRITICAL и 348 HIGH, устранение не доказано',S,
       'Нужна проверка применимости и повторный аудит')
record('SUP-01 FR-28-14','Выключение User, после возврата личный опрос не вызвал имитатор',
       base.name+'/integration.txt','Нет полного цикла запроса субъекта, удаления и восстановления')
record('FR-33-03 FR-33-04 FR-33-07 FR-33-08 SUP-04 RES-02 NFR-07',
       'Синтетическая MariaDB, PITR 1 и 2 без 3, сверка объектов и ключа аудио, вход на копию',O,
       'Плановый останов, нет боевого RPO/RTO, смены KEK и внешнего архива. PostgreSQL/WAL не проверялись')
record('FR-34-01 FR-34-02 FR-34-04 FR-34-05 FR-34-07 FR-34-10 NFR-10 OBS-01',
       'Пять минут HTTPS, задержки, RQ за последние пять минут, Redis, режим binlog и возраст архива' if current else 'Пять минут HTTPS, задержки, счётчики RQ, Redis и БД, отказ на просроченном окне',O,
       'Нет всех отказов, непрерывной телеметрии и доставки дежурному')
record('FR-34-08','Четыре шаблона в восьми контейнерах и файлах, без совпадений',base.name+'/logs.json' if current else S,
       'Исторические журналы и ротация проверены не полностью')
if current:
    record('FR-03-09', 'Срок ссылки 1200 с, при замене и истечении обработчик возвратил 410, пароль не записан',
           base.name+'/reset-qa.txt', 'Проверка обработчика в транзакции, без рассылки и полной проверки неразличимости ответов', True)
    record('FR-03-08', 'Выход через POST, повторный выход 200, прежний сеанс получил 401',
           base.name+'/mfa-login.txt', 'Один сеанс восстановленной копии, без независимого повтора')
    for k in ('FR-03-04','FR-03-05','SEC-01'):
        index[k][8] += '. На отдельной копии пароль без OTP не дал доступа, TOTP и проверка личности прошли'
        index[k][10] += ', '+base.name+'/mfa-login.txt'
    index['SEC-01'][11] += '. Условие отсутствия CRITICAL/HIGH не выполнено'
with (base/'observations.tsv').open('w') as dst:
    csv.writer(dst, delimiter='\t',lineterminator='\n').writerows([header,*rows])
print(Counter(row[9] for row in rows))
