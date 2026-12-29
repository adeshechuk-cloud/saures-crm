# util-linux · независимая сверка двух прогонов

База `392cc37709076b62207fa493c60371e9266541cd`. Изучены только завершённые full.log, ext.log и vm-identities из локального каталога tenth, [ранний набор](e1-e62d093/suite.json) и [диагностика lsfd](e1-588e22e/lsfd.json). Оба журнала указывают ядро 6.1.0-59-cloud-amd64 x86_64 и UID 65534. В vm-identities указан QEMU 7.2.22. Совпадают SHA-256 lsfd, test_mkfds и libsmartcols.so.1 в начале обоих журналов. Архивы suite.cpio.gz и ext.cpio.gz различаются.

| Журнал | Скрипты | OK | SKIPPED | KNOWN FAILED | FAILED | Код |
|---|---:|---:|---:|---:|---:|---:|
| full.log | 368 | 184 | 170 | 5 | 9 | 1 |
| ext.log | 17 | 17 | 0 | 0 | 0 | 0 |

Подсчёт по уникальным путям заголовков `script: /tmp/testonly/tests/ts/…`. Исключены заголовки разбора ошибок, дубли diff и строки отдельных подтестов. При параллельной печати статусы сопоставлены по компоненту и описанию. В полном журнале 365 обычных итоговых строк. У fallocate/fallocate единственная строка с [01] сообщает пропуск на rootfs, у findmnt/filterQ строка [11] подтверждает все 11 подтестов, lsfd/option-inet внесён в итоговый список девяти отказов. В ext.log итог fincore/count на отдельной строке.

В полном прогоне 176 строк SKIPPED. Из них 120 скриптов пропущены из-за прав. Для трёх скриптов со статусом OK пропущены ещё шесть подтестов, по два для lsclocks, MODE/XMODE и UNIX dgram. Известные сбои относятся к getino/getino (3), lsfd/assoc-pidfs (1), script/replay (1), ul/basic (1) и waitpid/pidfd-ino (3). Четыре сводных строки KNOWN FAILED повторно не учитываются.

- **Девять отказов повторены успешно.** В fadvise/drop после сброса страниц вместо ожидаемых 128K остались 512K. В lsfd затронуты mkfds-tcp, mkfds-tcp6, mkfds-udp, mkfds-udp-lite, mkfds-udp6, mkfds-udp6-lite, option-inet и option-inet-udplite. Есть сообщения о недоступности сети, невозможности привязки адреса и проблемах с IPPROTO_UDPLITE. В повторе подтверждены поднятый lo с 127.0.0.1 и ::1 и вывод на ext4 в /dev/ram0. Условия изменены одновременно. Независимый вклад каждого изменения не измерялся.
- **Три прежних отказа** lsfd/mkfds-directory, mkfds-multiplexing и mkfds-symlink прошли в обоих журналах, включая четыре варианта мультиплексирования.
- **Ещё пять** в адресном повторе — fallocate/fallocate, fincore/count, lsfd/mkfds-socketpair, lsfd/mkfds-unix-dgram и lsfd/mkfds-unix-stream-requiring-sockdiag. В полном прогоне для них отмечались пропуски скриптов или подтестов.

Успех 17 повторов не изменяет результат полного запуска. Общий PASS по этим доказательствам не присвоен. Доступность всех функций B01 и устранение CVE данными журналами не подтверждаются.

| Файл | SHA-256 |
|---|---|
| full.log | `274eba0493ebdbffee480e473778ab43637a20029aa3ea5c81f524bea8335820` |
| ext.log | `9b08d8bbbd5d8ada813a48ebcb6b3460c49889d8dfce93bc97e8a0ff0f5f38e3` |
| vm-identities | `cb3fa79bf544c3cd79c9c8610084c446a25e60b32cc389886fbb75aec4e679c2` |
