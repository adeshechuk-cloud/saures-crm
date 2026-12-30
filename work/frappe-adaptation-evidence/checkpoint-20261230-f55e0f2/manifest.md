# Опись проверенных источников

30.12.2026 · Контрольная точка f55e0f2 · [Отчёт](report.md) · [Закрытый каталог Drive](https://drive.google.com/drive/folders/1K7liuo81L-bNtkCy5WTJzAnmPNCnieCw).

## GitHub на момент первого чтения

Все восемь ссылок разрешились в полные SHA из поручения. Репозиторий adeshechuk-cloud/saures-crm закрыт. Ветка B01 и передача поручения сверены дополнительно.

| Ветка | Коммит |
|---|---|
| dev/frappe-crm | [4fd3321f3683a998789c1628eb8aa977888787b4](https://github.com/adeshechuk-cloud/saures-crm/commit/4fd3321f3683a998789c1628eb8aa977888787b4) |
| archive/mac-20261230/frappe-wip | [3bf314363c1decc66d406c58a9ab804e994a412a](https://github.com/adeshechuk-cloud/saures-crm/commit/3bf314363c1decc66d406c58a9ab804e994a412a) |
| archive/mac-20261230/qualification | [b444863d1b3dffa207d79c3b6426c06e5e6beaf1](https://github.com/adeshechuk-cloud/saures-crm/commit/b444863d1b3dffa207d79c3b6426c06e5e6beaf1) |
| archive/mac-20261230/scan | [71a8eb0f370270e9087a74a6dccecff76a41f523](https://github.com/adeshechuk-cloud/saures-crm/commit/71a8eb0f370270e9087a74a6dccecff76a41f523) |
| archive/mac-20261230/stage10-detached | [ceacc4007e8e8bea644f354aa7feb6497ca2e8df](https://github.com/adeshechuk-cloud/saures-crm/commit/ceacc4007e8e8bea644f354aa7feb6497ca2e8df) |
| archive/mac-20261230/recovery | [8bdf2185eb568201ab199a35424bc2aee60abce0](https://github.com/adeshechuk-cloud/saures-crm/commit/8bdf2185eb568201ab199a35424bc2aee60abce0) |
| backup/encrypted-18800-20261230 | [46f75507808ffc575e903461e78391a8e076d2c8](https://github.com/adeshechuk-cloud/saures-crm/commit/46f75507808ffc575e903461e78391a8e076d2c8) |
| backup/mac-full-20261230 | [bb1d28e37a3811314fa2d1ff6aee7a159f97ceec](https://github.com/adeshechuk-cloud/saures-crm/commit/bb1d28e37a3811314fa2d1ff6aee7a159f97ceec) |
| work/b01-recovery-20261230 | [86acf21bed60b7c3b0a35c08e62fd79e655787da](https://github.com/adeshechuk-cloud/saures-crm/commit/86acf21bed60b7c3b0a35c08e62fd79e655787da) |
| handoff/restore-20261230 | [526b457d9b923d8af4c648382170a36513597fe7](https://github.com/adeshechuk-cloud/saures-crm/commit/526b457d9b923d8af4c648382170a36513597fe7) |

## Состояние после обновления

Вершины dev/frappe-crm и work/b01-recovery-20261230 подтвердили [f55e0f22dd7a119bda2e2d2548338e1f481762e6](https://github.com/adeshechuk-cloud/saures-crm/commit/f55e0f22dd7a119bda2e2d2548338e1f481762e6). Исходные семь архивных и резервных веток остались на тех же SHA.

## Копия B01 на 18811

Отдельное хранилище Drive содержит B01-18811-20261230.sfrappe. Доступ подтверждён только для владельца. SHA-256 по 418 065 байтам совпал с метаданными и [поздним протоколом](https://github.com/adeshechuk-cloud/saures-crm/blob/f55e0f22dd7a119bda2e2d2548338e1f481762e6/work/frappe-adaptation-evidence/e1-b01-closure-20261230.json) — 306dce9e26a7435eaa6e790348cf9e35046462934ab17d6dfc0622c9ee3e1e59. Ключ B01 по протоколу хранится только на Mac. Это отдельная копия синтетического сайта. Реальное восстановление с Drive не проверялось.

## Архивы Drive

SHA-256 из метаданных сопоставлены с START-HERE.md для всех пяти перечисленных там архивов. Контрольные суммы START-HERE и B01 сверены по самим байтам и метаданным. Три доступных ZIP проверены по структуре, типам, путям и CRC-32 в памяти без записи файлов. Для остальных коннектор прерывал чтение больших ZIP. Наличие метаданных не подтверждает возможность извлечения.

| Файл | Байт | SHA-256 | Уровень проверки |
|---|---:|---|---|
| SAURES-CRM-START-HERE.zip | 3784 | 993373872842578e65251e98a18deebafc6923eda66d73c9b952b635043b2523 | Байты и 2 файла, прочитана опись |
| SAURES-CRM-18800-20261230.zip | 3008861 | 3e198b498f2eaf1a33d58d8d6fb41d56190256be0a101891366abf2a11dfa076 | Байты и 3 файла, сверены с GitHub |
| SAURES-CRM-Recovery-20261230.zip | 14284900 | 181dad0129d207b09399adfacb7b39a239511ace18cc11a21add7b381e4d40f5 | Метаданные и опись |
| SAURES-CRM-Source-20261230.zip | 32094873 | f889a9efd2782d0542ab9d001415b4d0be639a32b83d7fdf663ec3966befeed9 | Метаданные и опись |
| SAURES-CRM-Worktrees-20261230.zip | 36380019 | aba55abf7338039f9de9473eb5afdff467bff1f6b5caaf2c0489cb316c0d4697 | Метаданные и опись |
| SAURES-CRM-Mac-20261230.tar.gz.aes | 3410432028 | 22be62a2907dfdd7b58965a66d0749c0b4c84f836cb01d2118c5a7573c6ada01 | Метаданные, ARCHIVE.sha256 и указатели LFS |
| SAURES-CRM-B01-20261230-7b66615.zip | 27313 | c8b76a39e146c6125612dc1dc6d6233544c34c403255c8bcf1c81e1e7ca72f79 | Байты и 5 файлов, 4 записи SHA256SUMS |

[Таблица сверки](https://docs.google.com/spreadsheets/d/1cWgNj77fGBMuIKqgq5G4jKaeezZjdte1La6hnqE7Wuk/edit) содержит предыдущие результаты. Для каждого архива на Drive доступна одна ревизия. Большие архивы повторно не загружались в хранилища. По START-HERE.md снимки dev и frappe-wip находятся в Source, ещё три архивные рабочие копии — в Worktrees. При получении на доверенном хосте проверить содержимое всех трёх оставшихся ZIP до извлечения.

## Сайт 18800 и средства восстановления

Первая тройка — зашифрованные файлы из GitHub и Drive. Байты совпали, сверены размер и SHA-256. Далее приведены файлы из ветки recovery, их суммы совпали с таблицей на Drive. Проверены тексты RECOVER-MAC.md, recover_mac.py, restore_full.py, инструкции и join.py. Ничего из архивов не исполнялось. Файл ключа не открывался.

| Файл | Байт | SHA-256 |
|---|---:|---|
| images.json.enc | 768 | 19ed28cae7bffeb7adf425acee6ba528c1e4fecc9f11f1d2834cb4c7724cce31 |
| owner-18800.sfrappe | 501857 | f56789200d069c24c0568aa376398313ebe551f526b8f643ba4192858b17567e |
| aux-source.tar.gz.enc | 2505720 | d5601e6efdaa68babd96c4804f4148d5e74cdc4a87c47bea7af944b1800e24a9 |
| RECOVER-MAC.md | 4702 | 597aab667d5035c2659ef4f155cbb09162a90e878ba10855979bc174eb640cf0 |
| recover_mac.py | 2450 | f142f729021e4432eeb03e2e784cf34b0f5ddb97fd245a2e39fba28eb4ffb877 |
| SAURES-CRM-frappe/infra/local.py | 25043 | b01f1b7b5cac691ba6c11136e1fcd08b449d0f9ab8d88ec15fe53ee9fee145df |
| SAURES-CRM-frappe/infra/ops.py | 11632 | e34bd2cf74a10fd8b7592ae6dcb1422d31b55a2188bd69e124d0e3025f0e4c6d |
| SAURES-CRM-frappe/infra/compose.yaml | 4354 | 46018f319053875ac821c990deaad1fa859f404098d1b9701143457cd13cd20a |
| restore_full.py | 2247 | 443de01418a901da72328df59eb3b41c72911f51e10e5bc7f40967fe06531163 |

## Полный архив

Семь SHA-256 указателей совпадают с SHA256SUMS. Сумма размеров равна 3 410 432 028 байтам. Фактические LFS-объекты не загружались. Архив не собирался и не расшифровывался. Тома Docker в него не входят.

| Часть | Байт | OID SHA-256 |
|---|---:|---|
| part-001 | 536870912 | 4c6dc37021c71216d5a272511c8c5894d456eebda083239015f293300a0699a7 |
| part-002 | 536870912 | 3e88f209dcc5e8cd5e624b24cc467d344958de9a73112b2e8940bdd4b0153aef |
| part-003 | 536870912 | e4d1b63bdec4a008452c4b0c90958d012dbd2d8fda3ff20e7711c8929d1a64ad |
| part-004 | 536870912 | 2f8229b6d33c911669ac6ad30b9960dbba00469483247aa311db00190828ede6 |
| part-005 | 536870912 | 5a92b74b67daa08f07eaa5c9c889303620e2413e358d8094a479456251eaf906 |
| part-006 | 536870912 | c2b35c9ab789b84bd87bea8f2e1541d4fde90bdb1d06ba6bf683a7a5b5802b05 |
| part-007 | 189206556 | af503021a72c2af5d695cbcdf2e359da689c06d76f885b9755aeeae43d192fb9 |

## Дополнение B01 к копии на Drive

Старый ZIP содержит B01-4fd3321-to-7b66615.bundle. Заголовок указывает базу 4fd3321f3683a998789c1628eb8aa977888787b4 и вершину 7b6661552ffe6fa9c2416a6ccf31155fd9361b63. Два отчёта из ZIP совпали с GitHub по байтам. Полный импорт этой истории здесь не выполнялся.

[Новый пакет в виде Base64](https://docs.google.com/document/d/1QRlIJQl1FfhXCy2GywCrxoUuaa8018OsGkqVH_23m10/edit?usp=drivesdk) продолжает историю с 7b66615 до 86acf21. Для передачи без локальной записи используется закрытый документ Drive с текстовым представлением файла. Бинарный размер после декодирования 355785 байт. SHA-256 a1171e3b1232295dc08356d52ab9f4ea6d222b151090f74a7ed684e6b0909a61.

В дополнении 6 коммитов, 21 дерево, 16 версий содержимого файлов. Для двух больших документов использованы изменения относительно объектов из базы. Упаковка выполнена в памяти из исходных объектов GitHub. После обратного чтения Drive проверены целостность пакета PACK, контрольные суммы потоков и идентификаторы всех 43 объектов, включая развёртывание двух изменений. Шесть коммитов образуют непрерывную цепочку. Это дополнение требует исходной истории. Проверка штатным Git и восстановление чистой рабочей копии остаются открытыми.

| SHA | Содержание коммита |
|---|---|
| 8e60ebe9261ca1735dc822498432f7bc42e0fb53 | Обработка неполной минуты наблюдения |
| b77e66ab374b7de6af21fddddad3b284b7900753 | Привязка архивного теста к исходной версии |
| 0f66947813ef624731c5b19df62a3ccc202319a2 | Репетиция двух миграций |
| ba5c2a12ab4a1e46b8eb0ea97c25b6408683695f | Восстановление на заданную позицию журнала |
| 1929c2d3c035d9ead1fc202a2ed1650deba9cdd9 | Протоколы замеров, миграций и восстановления |
| 86acf21bed60b7c3b0a35c08e62fd79e655787da | Уточнение контрольных чисел контактов |

## Второе дополнение к истории

[Пакет 86acf21 → f55e0f2 в виде Base64](https://docs.google.com/document/d/1x1m_me8gGplW54BO4L1LgyuPBUPRt4JIQL-p1woDie0/edit?usp=drivesdk) · 306605 байт · SHA-256 97b0e3ae5518eff17fd48f2fa39d78fbc6f0783c6b940a6b4404caea7c651a33.

После обратного чтения с Drive проверены все 32 объекта. Три коммита, десять деревьев и 19 версий содержимого файлов. Два документа восстанавливаются с использованием объектов из базы. Цепочка продолжает первый пакет.

- 805e1d65edf55cf844892a2f1239de06d4ccad1c · Испытания восстановления, отказов и карточек
- 5196862f2c95b16d23b37e04d46738468b156742 · Контрольный снимок без остановки приложений
- f55e0f22dd7a119bda2e2d2548338e1f481762e6 · Протоколы и матрица этапа 5.1

## Проверка на доверенном компьютере вне Mac

В отдельной чистой копии с полной историей до 7b66615 экспортировать новый документ как обычный текст в закрытый каталог вне Git. Указать в переменной $TextPath путь к тексту, в $BundlePath — путь к новому файлу с расширением .bundle. Если исходной истории нет, сначала восстановить базу 4fd3321 и предыдущий пакет. Декодирование в PowerShell с проверкой до записи и запретом перезаписи.

```powershell
$bytes = [Convert]::FromBase64String([IO.File]::ReadAllText($TextPath))
$expected = 'a1171e3b1232295dc08356d52ab9f4ea6d222b151090f74a7ed684e6b0909a61'
$hash = [BitConverter]::ToString([Security.Cryptography.SHA256]::Create().ComputeHash($bytes)).Replace('-','').ToLowerInvariant()
if ($hash -ne $expected -or $bytes.Length -ne 355785) { throw 'Unexpected bundle' }
$out = [IO.File]::Open($BundlePath, [IO.FileMode]::CreateNew)
try { $out.Write($bytes, 0, $bytes.Length) } finally { $out.Dispose() }
git cat-file -e '7b6661552ffe6fa9c2416a6ccf31155fd9361b63^{commit}'
if ($LASTEXITCODE -ne 0) { throw 'Missing prerequisite' }
git bundle verify "$BundlePath"
if ($LASTEXITCODE -ne 0) { throw 'Bundle verification failed' }
git bundle list-heads "$BundlePath"
```

Сверить refs/heads/work/b01-recovery-20261230 с 86acf21bed60b7c3b0a35c08e62fd79e655787da. Проверить импорт в новую временную копию с исходной историей до 7b66615, затем git fsck и сравнение дерева. Не менять существующие рабочие ветки и архивы.

После успешного импорта первого дополнения в отдельную копию повторить процедуру для второго пакета. Использовать другие пути, заменить размер на 306605, ожидаемый SHA-256 на 97b0e3ae5518eff17fd48f2fa39d78fbc6f0783c6b940a6b4404caea7c651a33, исходный коммит на 86acf21bed60b7c3b0a35c08e62fd79e655787da и ожидаемую вершину на f55e0f22dd7a119bda2e2d2548338e1f481762e6. Нативная проверка обоих дополнений и полное восстановление не проводились.