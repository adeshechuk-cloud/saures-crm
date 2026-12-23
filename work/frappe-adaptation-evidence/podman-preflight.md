# Podman Desktop / Frappe CRM — read-only preflight 22.12.2026

**BLOCKED — установлен Windows-клиент, но работающий Linux Podman Engine недоступен.** Контейнеры не запускались, машины не создавались/не стартовали, настройки Windows/WSL/Hyper-V и старые CRM не менялись.

## Фактический результат

`Get-Command podman` в рабочей оболочке ничего не вернул (PATH ещё не содержит CLI). Бинарный файл найден в `%LOCALAPPDATA%\Programs\Podman\podman.exe`; `%LOCALAPPDATA%\Programs\Podman Desktop\Podman Desktop.exe` существует. Проверенные стандартные Program Files пути RedHat/Podman/Podman Desktop не содержали CLI.

Проверки выполнены прямым вызовом найденного `podman.exe`:

| Команда | Exit | Результат |
|---|---:|---|
| `podman version` | 125 | Client 6.2.0, API 6.2.0, windows/amd64; server inaccessible: `unable to connect to Podman socket`, `/run/podman/podman.sock`, `A socket operation encountered a dead network`. |
| `podman info --format ...` | 125 | OS windows/amd64, provider `wsl`, client 6.2.0; та же ошибка socket. |
| `podman machine list` | 125 | `mkdir %USERPROFILE%\.config: Cannot create a file when that file already exists.` Не установлено, является ли это ограничением рабочего окружения или состоянием пользовательской конфигурации. Не удалять и не переименовывать `.config` по этому сообщению. |
| `podman system connection list --format ...` | 0 | Нет выведенных соединений. |
| `podman compose version` | 125 | Engine/socket недоступен; версия фактического Compose provider не подтверждена. |
| `netstat -ano -p tcp` | 0 | `127.0.0.1:55432` PID 8900 — ранее известный PostgreSQL R31; порт 18800 не слушал на момент проверки. Список не является бронированием порта. |

Ни `machine init`, ни `machine start`, ни `system reset`, ни установка/загрузка образов не выполнялись. К R31/R32 не подключались, процессы не завершали.

## Что подтверждено и что нет

На Windows Podman Desktop требует Linux VM, работающей через WSL 2 либо Hyper-V (официальная инструкция [Windows install](https://podman-desktop.io/docs/installation/windows-install/installing-podman-with-podman-desktop/), [Creating a Podman machine](https://podman-desktop.io/docs/podman/creating-a-podman-machine)). Факт наличия установленного интерфейса и CLI не доказывает наличие/запуск VM. `podman compose` использует внешний Compose provider (docker-compose или podman-compose), поэтому его поддержка опций должна проверяться отдельно ([официальное руководство](https://docs.podman.io/en/v5.8.3/markdown/podman-compose.1.html)).

Подготовленный `SAURES-CRM-frappe/infra/local.py` намеренно допускает только проверенный локальный Docker named-pipe context, отклоняет произвольные remote/context overrides. Подмена endpoint или ослабление проверки ради Podman недопустима. При работающей локальной Podman VM предстоит подтвердить Windows-local connection identity и фактическую поддержку Compose, named volumes, labels, `--wait`, `pull_policy: never`, isolated internal network, root secret volume and readonly mounts, публикацию строго `127.0.0.1:18800`, отсутствие внешнего egress, остановку только принадлежащих проекту контейнеров. Возможен небольший адаптер вызовов CLI при сохранении этих проверок; сейчас он не реализуется и совместимость не доказана. Запуск неизвестного контейнера или подключение к существующим данным не требуется.

## Следующий шаг владельца

1. Открыть **Podman Desktop → Settings → Resources → Podman**. Если машина отсутствует — создать локальную машину в самом Desktop, если уже есть — запустить её. Предпочтителен штатный WSL provider; Hyper-V возможен только при поддержке Windows/виртуализации и полномочиях владельца. Системные требования/установщик должен подтвердить владелец, не агент.
2. Если Desktop показывает ошибку `.config` или прав, не удалять папки, не выполнять reset. Сохранить сообщение/скриншот; отдельно выяснить состояние обычной пользовательской консоли, поскольку текущая автоматизированная оболочка ограничена правами.
3. После запуска машины в обычной Windows PowerShell проверить только:

```powershell
$podman = "$env:LOCALAPPDATA\Programs\Podman\podman.exe"
& $podman machine list
& $podman system connection list
& $podman version
& $podman info
& $podman compose version
```

Нужно увидеть Running у конкретной локальной VM, действующее соединение, успешный server-side `version/info`, Linux host и действующий Compose provider. Только после этого отдельно проверить минимальный Podman adapter в **новом** изолированном контуре. Порты R31/55432, его DB и данные не переиспользуются. Не начинать загрузку CRM-образов до подтверждения engine/provider и официальных digest.

**Локальный запуск Frappe CRM через Podman пока не выполнен, PASS не присваивается.**
