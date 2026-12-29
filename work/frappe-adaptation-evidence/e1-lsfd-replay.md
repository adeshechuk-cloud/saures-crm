# Проверка lsfd под ядром x86-64

Команды Bash для двух одноразовых изолированных контейнеров. Задайте builder и vm полными идентификаторами собственных контейнеров. [Рецепт util-linux](e1-continuation.md#sec-01--эксперимент-util-linux) оставляет в builder дерево /tmp/u/src. Для тестов скопируйте его без debian в /tmp/testonly от nobody. В рецепте аналогичная копия называется /tmp/nonroot. Тесты выполняются после упаковки, до удаления контейнера.

Контейнер vm на базе python:3.12-slim-bookworm arm64 содержит пакеты qemu-system-x86 и cpio. Из подписанных индексов Debian после dpkg --add-architecture amd64 получены [пакеты ядра и busybox](e1-588e22e/lsfd.json). После проверки SHA-256 распакуйте их через dpkg-deb -x в /kernel и /guest соответственно. Создайте /data в контейнере и отключите сеть до переноса файлов. Не подключайте каталоги хоста. Файл /guest/init используется только внутри гостевой системы. QEMU запускается без KVM, сети и образов дисков.

Для первого прохода вместо цикла копирования трёх библиотек используйте `cp -L .libs/{libmount,libsmartcols,libblkid}.so.1 "$dir/lib/"` и включите в checks из библиотек только lib/libsmartcols.so.1. Второй проход использует библиотеки из пакетов. Для зачёта необходимы сверка [контрольных сумм](e1-588e22e/lsfd-inputs.sha256), три статуса 0, четыре успешных подтеста и отсутствие SKIP.

```bash
set -eu
test "$(docker inspect "$builder" --format '{{.HostConfig.NetworkMode}}')" = none
test "$(docker inspect "$vm" --format '{{len .NetworkSettings.Networks}}')" = 0
docker exec -u nobody -i "$builder" /bin/bash -se > release.tar <<'INSIDE'
set -eu
cd "${1:-/tmp/testonly}"
dir=$(mktemp -d)
mkdir -p "$dir"/{lib64,lib,bin,work/tests/{ts,expected}/lsfd}
cp -L .libs/{lsfd,findmnt} test_mkfds "$dir/work"
for package in libmount1 libsmartcols1 libblkid1; do
  cp -L /tmp/u/src/debian/$package/usr/lib/x86_64-linux-gnu/*.so.1 "$dir/lib/"
done
cp -L /lib64/ld-linux-x86-64.so.2 "$dir/lib64"
cp tests/ts/lsfd/mkfds-{directory,symlink,multiplexing} "$dir/work/tests/ts/lsfd/"
cp tests/expected/lsfd/mkfds-{directory,symlink,multiplexing-*} "$dir/work/tests/expected/lsfd/"
cp tests/{functions,commands,run}.sh "$dir/work/tests/"
for x in bash sed grep id cat cut awk sort xargs basename dirname tr head tail cmp diff realpath readlink stat uname wc chmod chown find ls setpriv getent timeout seq sleep touch dd date nproc env printf ps mkdir rm mktemp tee mv cp ln expr sync paste sh; do
 if test -x "/usr/bin/$x"; then cp -L "/usr/bin/$x" "$dir/bin/$x";fi
done
for i in $(ldd "$dir"/bin/* "$dir"/work/{lsfd,findmnt,test_mkfds} "$dir"/lib/* |awk '/=> \//{print $3}'|sort -u); do
 if ! test -e "$dir/lib/${i##*/}"; then cp -L "$i" "$dir/lib/";fi
done
cd "$dir"
sha256sum work/{lsfd,test_mkfds,findmnt} lib/lib*.so.1 work/tests/{functions.sh,commands.sh,ts/lsfd/*,expected/lsfd/*} > checks
tar cf - bin lib lib64 checks work
INSIDE
docker exec -i "$vm" tar xf - -C /guest < release.tar
docker exec -i "$vm" sh -se <<'BUILD'
cd /guest
mkdir -p etc dev proc sys tmp usr/bin usr/sbin run sbin
ln -sfn /bin/bash bin/sh
ln -sfn /proc/self/fd/0 dev/stdin
ln -sfn /proc/self/fd/1 dev/stdout
ln -sfn /proc/self/fd/2 dev/stderr
ln -sfn /proc/self/fd dev/fd
printf 'root:x:0:0:root:/root:/bin/sh\nnobody:x:65534:65534:nobody:/tmp:/bin/sh\n' > etc/passwd
printf 'root:x:0:\nnogroup:x:65534:\n' > etc/group
printf 'passwd: files\ngroup: files\n' > etc/nsswitch.conf
cat > init <<'INIT'
#!/bin/bash
export PATH=/bin:/sbin:/work:/usr/bin:/usr/sbin LC_ALL=C SHELL=/bin/sh HOME=/tmp
/bin/busybox --install -s /bin
mount -t proc proc /proc
mount -t sysfs sys /sys
mount -t devtmpfs dev /dev
ln -sfn /proc/self/fd/0 /dev/stdin
ln -sfn /proc/self/fd/1 /dev/stdout
ln -sfn /proc/self/fd/2 /dev/stderr
ln -sfn /proc/self/fd /dev/fd
ln -sfn /proc/mounts /etc/mtab
echo 'BEGIN-LSFD'
uname -m -r
if test -f /proc/sys/kernel/yama/ptrace_scope;then echo "Yama $(cat /proc/sys/kernel/yama/ptrace_scope)";fi
sha256sum -c /checks || { echo 'WRONG INPUTS';poweroff -f; }
chmod 1777 /tmp
mkdir -p /work/tests/{output,diff}/lsfd
chown -R 65534:65534 /work/tests/{output,diff}
cd /work
setpriv --reuid=nobody --regid=nogroup --clear-groups --no-new-privs /bin/bash -c '
id
for t in directory symlink multiplexing; do
  /bin/bash ./tests/ts/lsfd/mkfds-$t --srcdir=/work --builddir=/work --show-diff
  echo "$t status=$?"
done
'
echo 'END-LSFD'
poweroff -f
INIT
chmod 755 init
find . | cpio --quiet -o -H newc > /data/vm.cpio
ls -l /kernel/boot/vmlinuz* /data/vm.cpio
BUILD
docker exec -u nobody "$vm" sh -c 'timeout 145 qemu-system-x86_64 -machine pc,accel=tcg -cpu max -smp 1 -m 384M -nodefaults -display none -nic none -no-reboot -serial stdio -kernel /kernel/boot/vmlinuz* -initrd /data/vm.cpio -append "console=ttyS0 panic=-1 quiet random.trust_cpu=on"'
```

## Сверка исходников и кода библиотек

Сверка раздела .text учитывает повторную компоновку libtool и удаление отладочной информации. В [запись](e1-588e22e/util-provenance.json) также включены SHA-256 пяти файлов из отдельного запуска точного образа без сети с файловой системой только для чтения и вывод dpkg-query по восьми именам.

```bash
docker exec -u nobody -i "$builder" python3 -B - <<'PY'
from pathlib import Path
import re,hashlib,tarfile,json,subprocess,tempfile
root=Path('/tmp/u/src')
arc=Path('/inputs/util-linux_2.42.4.orig.tar.xz')
hashes={}
summ=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
with tarfile.open(arc) as data:
 for p in [*sorted((root/'libmount/src').glob('*.c')),root/'sys-utils/nsenter.c',root/'sys-utils/unshare.c',root/'tests/helpers/test_mkfds.c',root/'lsfd-cmd/decode-file-flags.c',root/'lsfd-cmd/lsfd.c',root/'Documentation/releases/v2.42.3-ReleaseNotes',root/'Documentation/releases/v2.42.4-ReleaseNotes']:
  name=str(p.relative_to(root))
  assert data.extractfile('util-linux-2.42.4/'+name).read()==p.read_bytes(), name
  hashes[name]=summ(p)
def elf(entry):
 buildid=re.search(r'Build ID: (\w+)',subprocess.check_output(['readelf','-n',entry],text=True)).group(1)
 with tempfile.TemporaryDirectory() as d:
  dump=Path(d)/'text'
  subprocess.run(['objcopy','--dump-section','.text='+str(dump),entry,Path(d)/'copy'],check=True)
  return dict(build_id=buildid,text_sha256=summ(dump))
res={}
for src,target in [('nsenter','util-linux/usr/bin/nsenter'),('unshare','util-linux/usr/bin/unshare'),('.libs/libmount.so.1.1.0T','libmount1/usr/lib/x86_64-linux-gnu/libmount.so.1.1.0'),('.libs/libsmartcols.so.1.1.0','libsmartcols1/usr/lib/x86_64-linux-gnu/libsmartcols.so.1.1.0'),('.libs/libblkid.so.1.1.0','libblkid1/usr/lib/x86_64-linux-gnu/libblkid.so.1.1.0')]:
 t=root/'debian'/target
 v=elf(t)
 if v!=elf(root/src) and (root/(src+'T')).exists():src+='T'
 assert v==elf(root/src),src
 res['/'+target.split('/',1)[1]]=dict(**v,build_path=src,staged_sha256=summ(t))
print(json.dumps(dict(archive=summ(arc),sources=hashes,binaries=res),indent=2))
PY
```
