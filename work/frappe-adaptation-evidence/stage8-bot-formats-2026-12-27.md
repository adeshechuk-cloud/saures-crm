# Этап 8. Все форматы вложений через имитаторы Telegram и MAX

Исходная база `d6d1f5fe7b0fdb43047730477389f295c4d8f9ea`, итоговая база `a71f157ff48819b4d7932878c69fc7cfd41e9613`, dev/frappe-crm. Проверка MSG-31 и MSG-32 в изолированном контейнере без сети, сайта, БД и пользовательских томов. Рабочая CRM на 18800 не участвовала.

**Результат — PASS на имитаторах.** Для каждого из десяти расширений выполнен приём и ответ с теми же байтами в обоих каналах. Всего 20 пар входящего и исходящего файлов. Дополнительно прошли две пары с типом audio/x-wav. Оба канала отклонили JPEG с этим типом до скачивания и повреждённый WAV после скачивания, до отправки ответа.

[Имитаторы](stage8-bot-wire.py) · [Проверка входящих событий](stage8-bot-probe.py) · [Генерация образцов](stage8-formats-qa.py) · [Синтетические медиафайлы](stage8-media-samples.json)

## Что проверено

Использованы SDK python-telegram-bot 22.8 и maxapi 1.2.5. Подменено только соединение на локальную пару сокетов. Сценарий получает событие личного чата, проверяет отправителя и метаданные, шифрует ссылку или идентификатор в памяти, явно загружает файл, проверяет байты и передаёт их в исходящий валидатор. У имитатора проверяются адресат, ссылка на исходное сообщение, имя, MIME и содержимое multipart. Ответ провайдера проверяется по идентификатору и метаданным вложения.

Telegram использует getFile и sendDocument. MAX получает файл с разрешённого хоста, загружает через /uploads и передаёт токен файла в /messages. Запрос загрузки MAX использует application/octet-stream, Telegram передаёт проверенный MIME. Тестируется отправка всех форматов как документов. Реальный обмен, DNS, TLS и клиентское отображение файлов за пределами этого прогона. [Границы проверки](stage8-bot-probe-2026-12-27.md)

## Дефект WAV

На исходном образе 788b6e05eee2ee74 Telegram SDK подставил audio/x-wav вместо audio/wav. Первый прогон остановился на проверке MIME исходящего WAV после восьми успешных пар. Прежняя проверка входящих метаданных отклоняла audio/x-wav. Теперь Telegram получает MIME из проверенного вложения. При получении оба канала нормализуют audio/x-wav в audio/wav и проверяют соответствие расширению и структуре WAV.

Независимый аудит выявил, что wave.open округлял число кадров и игнорировал хвост после data. Проверка WAV перенесена в ограниченный дочерний процесс. Добавлены проверки границ RIFF, идентификаторов чанков, размера кадра, частоты дискретизации и скорости передачи. В каждом канале отвергнуты неполный кадр, посторонние байты, второй RIFF, несогласованная скорость передачи, нулевая частота и недопустимый идентификатор чанка. WAV с метаданными LIST/INFO прошёл в обоих каналах. Его размер 1668 байт, SHA-256 `da76e3a92bb96249160efac2a41960e7fe627da2e3b13cbdbfff530734d8a082`.

## Сверка файлов

Для каждой строки в обоих каналах совпали байты образца, полученного файла и поля multipart. Для .jpg и .jpeg использован один JPEG. Обе метки WAV дали одинаковую контрольную сумму.

| Расширение | MIME в CRM | Байт | SHA-256 |
| --- | --- | ---: | --- |
| jpeg | image/jpeg | 633 | 6235cdb3f43680868b6fb7a5e440612abf117170e57a2d560bc9f6317e5ed97a |
| jpg | image/jpeg | 633 | 6235cdb3f43680868b6fb7a5e440612abf117170e57a2d560bc9f6317e5ed97a |
| mp3 | audio/mpeg | 2925 | dbaedc986b6d04671adfc1038a1f64b0491ae97b1f0b1c75255d2ed17a2685ee |
| mp4 | video/mp4 | 1003 | f092285e35bc0a3c40e98d9eb8aad70acdf0e2f802ce4a7d6f7ff0058f738f4a |
| ogg | audio/ogg | 188 | bdf7b078e766ccde96d87be0ec04c8574e938a47c441f5a189107cf6c1f2ae82 |
| pdf | application/pdf | 429 | 260e2f55fdddd8a17c66699f0852fed9d9299cfe5b47d5d12c1b6cfb8f824f0c |
| png | image/png | 82 | 561edfd656078a0a4db98f55c8b037ab06ca2c6e87f382880ab73321dae3c511 |
| txt | text/plain | 38 | 516ae27ebd4b889a10a2a25976cb8774a85a8eb27d8127e6255a19fe34f5ff05 |
| wav | audio/wav | 1644 | c726d333dd159a31423f3480dbb1c5c4a9dfcd30efe1f7e12ade390dc92e8908 |
| webm | video/webm | 623 | c103b3dec9151111eedeab4d737d0442ba393e432b8f7ad61115509503c1c10b |

## Повторение

Образ `saures-frappe-extension:a44a4e1b312b2490` с ID `sha256:716a6b007d1917efacea6531911077d4f4d6209f3ce814e1469a1831594bf9fd`. Хеш входов `a44a4e1b312b2490050ab0d3779612d0dd23e789c3b3124768f228a1c724085e`. Сборка без сети на базе `ghcr.io/frappe/crm@sha256:c27868f8d1e9974247452f52839791835121c8984b1c9e3ba70fa968f7511a55`. Команды из корня репозитория

```sh
python3 work/frappe-adaptation-evidence/stage8-bot-wire.py --formats | docker run --rm --network none --platform linux/amd64 --read-only --tmpfs /tmp:rw,noexec,nosuid,size=64m --cap-drop ALL --security-opt no-new-privileges --entrypoint env/bin/python -i saures-frappe-extension:a44a4e1b312b2490 -
python3 work/frappe-adaptation-evidence/stage8-bot-wire.py | docker run --rm --network none --platform linux/amd64 --read-only --tmpfs /tmp:rw,noexec,nosuid,size=64m --cap-drop ALL --security-opt no-new-privileges --entrypoint env/bin/python -i saures-frappe-extension:a44a4e1b312b2490 -
docker run --rm --network none --platform linux/amd64 --read-only --tmpfs /tmp:rw,noexec,nosuid,size=64m --cap-drop ALL --security-opt no-new-privileges --entrypoint env/bin/python -i saures-frappe-extension:a44a4e1b312b2490 -m unittest discover -s apps/saures_crm/tests
docker run --rm --network none --platform linux/amd64 --read-only --tmpfs /tmp:rw,noexec,nosuid,size=64m --cap-drop ALL --security-opt no-new-privileges --entrypoint env/bin/python -i --mount "type=bind,src=$PWD/work/frappe-adaptation-evidence/stage8-formats-qa.py,dst=/tmp/qa.py,readonly" saures-frappe-extension:a44a4e1b312b2490 /tmp/qa.py --media-stdin wav < work/frappe-adaptation-evidence/stage8-media-samples.json
```

Итоговая матрица форматов завершилась с кодом 0. Приняты 24 пары файлов, отклонены 16 отрицательных образцов. Повторно прошли все 19 сценариев обмена и 64 модульных теста. Дополнительная проверка WAV с готовыми медиаобразцами завершилась без ошибок и пропусков. Проверка приватного хранения в CRM выполнялась [отдельно](stage8-files-2026-12-27.md).

Независимый QA повторил матрицу на итоговом образе и подтвердил 24 успешных обмена и 16 ожидаемых отказов. Независимый аудит проверил 34 варианта WAV тремя способами, через wav, validate и outgoing. Все 102 проверки прошли, включая 18 корректных PCM и 16 повреждённых файлов на каждый метод. Подтверждено соответствие файлов образа исходникам, совпадение всех десяти артефактов media.lock и блокировка 33 из 33 сетевых вызовов для профиля qualification. Имитаторы работают в отдельном одноразовом процессе без доступа к этому сайту.

Контрольные суммы итоговых сценариев и кода

- stage8-bot-wire.py — `acba42a547d76d354b923343c8842e16bed4c240a691edf6142b8b8e16f5189d`
- stage8-bot-probe.py — `27315b686f4fc57576297f06354b31b7e659f4bbffd0e1945a6a0e23fe3153a9`
- bots.py — `392d086d507999ca693ccc5c9fad3dd25b8ad4996ff8c101a30c230b73f099a0`
- messenger_files.py — `842f509435dcca8938bd004afe8250e4275b6b45e85c52efbf8a3c6dadf6c7c6`
- attachment_validation.py — `83c1da3a07202022f118630318ed6e3b0e2b3d0dbb725847675f309981d7ecd0`
