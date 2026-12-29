# SEC-01. Независимая повторная сборка libxml2

**29.12.2026. DEB и библиотека ELF воспроизведены побайтово.** Проверены исходники `543df1af31dd4a636f19e6db5ce701b11a5070be` для кандидата `bb8bfdead20c1606b5a89d7da7b83ab4e96a36c7`. Сценарий, список входов и зафиксированная сумма пакета между этими ревизиями не менялись.

| Файл | Байт | SHA-256 исходного и повторного файла |
|---|---:|---|
| libxml2, amd64, 2.12.7+dfsg+really2.9.14-2.1+deb13u3+saures1 | 700020 | `8a840d14cf1456e57dc672fdf2320321fa855994c62eb7a584d2e1a1141b5dc8` |
| libxml2.so.2.9.14 | 1799288 | `3ffa1ff75cb823b8a965d7b10a16917787953e994fbd3c81b0d686094ec1a603` |

В пустой временный каталог перенесены только четыре исходных файла и 75 пакетов инструментов. Сверен весь [список входов](../../SAURES-CRM-frappe/infra/libxml2-inputs.sha256). Одна сборка заняла 999 с при ограничении в 2 CPU и 1350 МиБ. Использован закреплённый локальный образ linux/amd64 без сети, скачивания и томов B01. Применены 40 патчей Debian и восемь перенесённых исправлений. Профиль nopython, SOURCE_DATE_EPOCH равен 1798459200.

Оба DEB и извлечённые из них ELF сравнил целиком. Совпали также 14 записей файлов и ссылок архивов control и data. В [повторном buildinfo](e1-continuation/xml-reproduction.buildinfo) совпадают SHA-256 всех пяти выходных пакетов. Единственное отличие от исходного buildinfo — время Build-Date. Сохранены отметки Build-Tainted-By об инструментах, библиотеках и заголовках в /usr/local исходного образа. [Сравнение и хеши](e1-continuation/xml-reproduction.json) и [выдержка из журнала](e1-continuation/xml-build-excerpt.txt) относятся к одной сборке.

Сумма DEB совпала с [входом сборки](e1-bb8bfde/build.json), сумма ELF — с обоими полями [протокола библиотеки](e1-bb8bfde/elf.json) для образа `sha256:fb6277d5f1256428d90da95003a5417d40424fefc9177a05e4b50ab4accc56d0`. Действующий контейнер повторно не проверялся.

**Границы вывода.** Подтверждена воспроизводимость ранее [проверенных переносов](e1-libxml-audit.md) для системной библиотеки, включая CVE-2026-6653 и пять HIGH. Для CVE-2026-74860 подтверждён профиль без привязок Python в этом пакете. Встроенные копии библиотеки у других зависимостей и поведение по каждому CVE здесь не испытывались. Сохраняется предупреждение dpkg-source о непроверенной подписи Debian .dsc. Повтор на том же наборе инструментов не устанавливает независимую цепочку доверия к Debian. Семь записей остаются в исходном отчёте Trivy. Допуск G-E1 не присваивался.

## Воспроизведение без сети

Команды Bash из корня репозитория используют локальный кеш проверенных входов и закреплённый образ. Каталог для сборки каждый раз создаётся заново.

```bash
set -euo pipefail
umask 077
export LC_ALL=C
N="$HOME/.cache/saures-bc1b/second"
S=$(mktemp -d "$HOME/.cache/saures-bc1b/xml-repro.XXXXXXXX")
cd SAURES-CRM-frappe/infra
CTX=$("$N/../venv/bin/python" -B -c 'import local; print(local.Docker().context)')
BASE=$(sed -n 's/^base=//p' libxml2-prepare.sh)
mkdir "$S/tools" "$S/verified"
cp "$N/xml"/libxml2_*.tar.xz "$N/xml"/*.dsc "$S/"
cp "$N/xml/tools/"*.deb "$S/tools/"
(cd "$S" && shasum -a 256 libxml2_*.tar.xz *.dsc tools/*.deb) | cmp - libxml2-inputs.sha256
docker --context "$CTX" run --rm -i --pull never --network none --user root \
  --platform linux/amd64 --cpus 2 --memory 1350m \
  --mount "type=bind,src=$S,dst=/out" --entrypoint /bin/sh "$BASE" -s \
  < libxml2-rebuild.sh > "$S/rebuild.log" 2>&1
(cd "$S/verified" && shasum -a 256 *.deb) | cmp - xml-patches.lock
cmp "$N/xml/verified/"*.deb "$S/verified/"*.deb
for dir in "$N/xml/verified" "$S/verified"
do
  ar -p "$dir/"*.deb data.tar.xz | bsdtar -xOf - ./usr/lib/x86_64-linux-gnu/libxml2.so.2.9.14 | shasum -a 256
done
```

## Дополнение к проверке подписи Debian

В отдельном журнале seventh/gpg.log (SHA-256 `3a5d8972f0c9c7b83c53d26a9b2b9df338e206c021aceecfd68db21aaa409a4c`) для libxml2 .dsc с SHA-256 `04b1da890535b11e3db231f39114ee09e643badceff79441d749d0ca78efaaa5` зафиксирован VALIDSIG ключа `469CBAA776FDB1FCD475B304D39A499C3C21A552`, основной ключ `7420DF86BCE15A458DCE997639278DA8109E6244`. Это подтверждает успешную отдельную проверку подписи после предупреждения сборщика. При этой сверке происхождение ключа самостоятельно не проверял. NO_PUBKEY в том же журнале относится к другому пакету util-linux. Вывод по libxml2 на него не распространяется.
