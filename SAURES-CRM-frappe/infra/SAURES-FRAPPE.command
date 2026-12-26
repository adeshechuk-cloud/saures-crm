#!/bin/zsh
set -eu
export PATH="$HOME/.docker/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
cd -P -- "${0:A:h}"

state=$(/usr/bin/python3 local.py status)
case "$state" in
  '{"stage": "ready", "running": 0}') /usr/bin/python3 local.py start ;;
  '{"stage": "ready", "running": 6}') ;;
  *) print -u2 "Проверьте состояние SAURES CRM: $state"; exit 1 ;;
esac

url=http://127.0.0.1:18800
for attempt in {1..60}; do
  code=$(/usr/bin/curl -q --noproxy '*' -s --max-time 2 -o /dev/null -w '%{http_code}' "$url/login") || code=000
  if [[ $code == 200 ]]; then
    exec /usr/bin/open "$url/saures"
  fi
  sleep 2
done
print -u2 "SAURES CRM не ответила на $url/login (HTTP $code)."
exit 1
