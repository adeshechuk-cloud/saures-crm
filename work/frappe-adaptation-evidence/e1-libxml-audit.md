# SEC-01 · Независимая квалификация libxml2 · 29.12.2026

**PARTIAL.** Проверен кандидат `1d50f4abd8b5e764dbc1a6fc37c34aead21402c5` по материалам `9a675ff8e2afca66c5e6132fc0412ef11f3e3aa4`. Подтверждены перенос официальных исправлений, состав пакета и соответствие установленной библиотеки. Для шести записей, включая CRITICAL, есть доказательства переноса исправления в системную библиотеку. Для одной HIGH проверяемый компонент не обнаружен. Отдельного решения об исключении записей из SEC-01 этот аудит не даёт.

[Отчёт Trivy](e1-1d50f4a/trivy.tsv) для образа `sha256:767f74533a0519dc88558a5496649d0f78a4e09045ac3a32e3390faa4e0d383d` остаётся без изменений. Из 1 CRITICAL и 89 HIGH семь записей относятся к libxml2. Остальные 83 HIGH соответствуют 35 разным CVE. Это разбиение исходной ведомости. Официальный счётчик остаётся 1/89. **G-E1 OPEN.**

| CVE | Уровень | Первая серия Noble 2.9.14+dfsg-1.3ubuntu | Объект и основание |
|---|---|---|---|
| CVE-2026-6653 | CRITICAL | 3.8 | SAX2, entities, parser и parserInternals вошли в линковку. Патчи 3.8 и 3.10 побайтно совпали. |
| CVE-2026-74860 | HIGH | 3.9 | Патч затрагивает только python/libxml.c. У пакета профиль nopython. В составе DEB нет привязок Python. В системном Python и env нет libxml2 и libxml2mod. |
| CVE-2026-86140 | HIGH | 3.9 | Исправление valid.c применено, объект valid.o вошёл в линковку. |
| CVE-2026-86138 | HIGH | 3.10 | Подтверждены патч dict.c и объект dict.o. |
| CVE-2026-86142 | HIGH | 3.10 | Подтверждены патч xpointer.c и объект xpointer.o. |
| CVE-2026-86143 | HIGH | 3.10 | Подтверждены патч xmlIO.c и объект xmlIO.o. |
| CVE-2026-86144 | HIGH | 3.10 | Подтверждены патч xinclude.c и объект xinclude.o. |

## Проверенные основания и ограничения

- Сверил 79 файлов с [контрольным списком](../../SAURES-CRM-frappe/infra/libxml2-inputs.sha256). SHA-256 списка `ae50971d0b999fb6adeb62f6da046d2b635d20279767911d57b6e2da4d8525cd`. Независимо проверил подписи двух InRelease с зафиксированным открытым ключом Ubuntu Archive 2018, затем длины и SHA-256 Sources.xz и архивов по записям libxml2. [Происхождение архивов и ключа](e1-eb268f1/xml-provenance.txt). Общий исходный архив Debian и Noble имеет SHA-256 `4fe913dec8b1ab89d13b489b419a8203176ea39e931eaa0d25b17eafb9c279e9`. Суммы двух исходных архивов Debian совпали с .dsc. Подпись самого .dsc не подтверждена. В журнале dpkg-source есть соответствующее предупреждение. По Debian использованы ранее полученные через APT файлы и проверенные суммы, отдельную цепочку подписей Debian повторно не проверял.
- В новом временном каталоге применил 40 патчей Debian и 8 патчей Noble по [сценарию сборки](../../SAURES-CRM-frappe/infra/libxml2-rebuild.sh) с помощью git apply. Допускались смещения строк при полном совпадении контекста. Адаптирована единственная строка контекста дополнительного CVE-2026-76781 для catalog.c. Состав добавленных и удалённых строк сохранён. Этот CVE отсутствует в семи предупреждениях.
- Сопоставил журнал real.log (SHA-256 `2368deb4964dcadba2d67535bc030f835478c9d80f2ffc3e737319ad0f84ad81`), команды компиляции, buildinfo, [lock](../../SAURES-CRM-frappe/infra/xml-patches.lock) и [входы образа](e1-1d50f4a/build.json). SHA-256 DEB `8a840d14cf1456e57dc672fdf2320321fa855994c62eb7a584d2e1a1141b5dc8`. Вновь извлёк библиотеку из DEB и сверил с установленной в отдельном контейнере без сети. Обе суммы равны `3ffa1ff75cb823b8a965d7b10a16917787953e994fbd3c81b0d686094ec1a603`, как в [протоколе ELF](e1-1d50f4a/elf.json). LLVM использует системную libxml2.so.2. В lxml загружается другая версия 2.14.6. Выводы для пакета Debian на неё не распространяются.
- [Регрессия библиотеки](e1-eb268f1/xml-tests.txt) проверяла тот же DEB. Полную компиляцию из исходников независимо не повторял. Сравнение DEB с загруженной библиотекой не доказывает воспроизводимость компиляции. Нет отдельного испытания каждого CVE. Для более сильного подтверждения нужен побайтовый повтор сборки пакета либо проверенное исправление дистрибутива. Сайты, штатные контейнеры и правила сканирования не изменялись.

<details>
<summary>Воспроизведение на локальном кеше исполнителя</summary>

Bash из корня репозитория с исходниками 1d50f4a. Требуются кеш second/xml и second/noble с ранее полученными публичными архивами и оба закреплённых образа в локальном Docker Desktop. Команды используют временный каталог и одноразовые контейнеры без сети и без томов B01.

```bash
set -euo pipefail
umask 077
F="$PWD/SAURES-CRM-frappe/infra"
N="$HOME/.cache/saures-bc1b/second"
X="$N/xml"
P="$N/../venv/bin/python"
CTX=$(cd "$F" && "$P" -B -c 'import local; print(local.Docker().context)')
isolated() {
  docker --context "$CTX" run --rm -i --network none --pull never --read-only \
    --platform linux/amd64 --user frappe --cap-drop ALL --security-opt no-new-privileges \
    --cpus 1 --memory 320m --tmpfs /tmp:rw,noexec,nosuid,nodev,size=8m,mode=1777 \
    --entrypoint /bin/sh "$1" -ec "$2"
}
(cd "$X" && shasum -a 256 -c "$F/libxml2-inputs.sha256")
(cd "$X/verified" && shasum -a 256 -c "$F/xml-patches.lock")
base=$(sed -n 's/^base=//p' "$F/libxml2-prepare.sh")
(cd "$N/noble" && COPYFILE_DISABLE=1 tar cf - archive.asc InRelease snapshot/InRelease) |
isolated "$base" '
  cd /tmp
  tar xf -
  export GNUPGHOME=/tmp/g
  mkdir -m700 "$GNUPGHOME"
  gpg --batch --dearmor -o key.gpg archive.asc
  for f in InRelease snapshot/InRelease; do
    gpg --batch --no-default-keyring --keyring /tmp/key.gpg --no-auto-key-retrieve --status-fd 1 --verify "$f" >status
    grep -F "VALIDSIG F6ECB3762474EDA9D21B7022871920D1991BC93C " status
  done'
"$P" -B - "$N" <<'PY'
from pathlib import Path
import hashlib, lzma, re, subprocess, sys, tarfile, tempfile
n = Path(sys.argv[1])
x = n/"xml"
orig = next(x.glob("*.orig.tar.xz"))
def sha(f): return hashlib.sha256(f.read_bytes()).hexdigest()
for p in (n/"noble/snapshot", n/"noble"):
    s = p/"Sources.xz"
    a = next(p.glob("libxml2_*.debian.tar.xz"))
    assert re.search(rf"{sha(s)}\s+{s.stat().st_size}\s+main/source/Sources.xz", (p/"InRelease").read_text())
    row, = [r for r in lzma.decompress(s.read_bytes()).decode().split("\n\n") if r.startswith("Package: libxml2\n")]
    assert f"{sha(a)} {a.stat().st_size} {a.name}" in row and f"{sha(orig)} {orig.stat().st_size} " in row
    with tarfile.open(a) as ar:
        data = ar.extractfile("debian/patches/CVE-2026-6653.patch").read()
        assert hashlib.sha256(data).hexdigest() == "6c2b8a7b6fa470efcb1854e5c73bd7e1ae1663d8b111e27ce9232bbc1fe44f54"
assert sha(a) == sha(x/a.name)
with tempfile.TemporaryDirectory() as tmp:
    subprocess.run(["tar","-xf",orig,"-C",tmp,"--strip-components","1"],check=True)
    for package in [next(x.glob("libxml2_2.12*.debian.tar.xz")),a]:
        with tarfile.open(package) as ar:
            get = lambda name: ar.extractfile("debian/patches/"+name).read()
            series = get("series").decode().splitlines()
            names = series if package != a else ["CVE-2026-"+v+".patch" for v in "6653 86140 74860 76781 86138 86142 86143 86144".split()]
            for name in names:
                assert name in series
                raw = patch = get(name)
                if name == "CVE-2026-76781.patch":
                    patch = raw.replace(b"(xmlStrEqual (prev->value, entry->value))",b"(prev->prefer == entry->prefer)")
                    assert sum(u != v for u,v in zip(raw.splitlines(),patch.splitlines())) == 1
                    lines = lambda b: [u for u in b.splitlines() if u.startswith((b"+",b"-"))]
                    assert lines(raw) == lines(patch)
                subprocess.run(["git","apply","--whitespace=nowarn","-"],input=patch,cwd=tmp,check=True)
            print(package.name,len(names))
PY
ar p "$X"/verified/*.deb data.tar.xz | tar -xJOf - ./usr/lib/x86_64-linux-gnu/libxml2.so.2.9.14 | shasum -a 256
isolated sha256:767f74533a0519dc88558a5496649d0f78a4e09045ac3a32e3390faa4e0d383d '
  dpkg-query -W libxml2
  sha256sum /usr/lib/x86_64-linux-gnu/libxml2.so.2
  ldd /usr/lib/x86_64-linux-gnu/libLLVM.so.19.1 | grep libxml2.so.2
  for py in python3 env/bin/python; do
    "$py" -B -c "from importlib.util import find_spec; assert not any(find_spec(x) for x in [\"libxml2\",\"libxml2mod\"])"
  done
  env/bin/python -B -c "from lxml import etree; print(etree.LIBXML_VERSION)"' </dev/null
```

</details>
