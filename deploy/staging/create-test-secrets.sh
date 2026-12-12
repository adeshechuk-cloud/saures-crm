#!/bin/sh
# Run once against a new absolute path outside the Git checkout.
set -eu
case "${1:-}" in /*) ;; *) exit 2 ;; esac
if git rev-parse --show-toplevel >/dev/null 2>&1; then
  case "$(realpath -m "$1")/" in "$(git rev-parse --show-toplevel)/"*) exit 2 ;; esac
fi
umask 077
mkdir "$1"
cd "$1"
for credential in db-admin db-runtime db-migrator db-backup demo-admin; do
  openssl rand -hex 24 > "$credential"
done
openssl req -x509 -newkey rsa:3072 -noenc -days 7 \
  -subj '/CN=stage.saures.invalid' -addext 'subjectAltName=DNS:stage.saures.invalid' \
  -keyout tls-key.pem -out tls-cert.pem 2>openssl.log || { cat openssl.log >&2; exit 1; }
rm -f openssl.log
# Compose uses read-only bind mounts for file secrets. Host directory 0700
# protects credentials, while explicitly selected service UIDs can read mounts.
chmod 444 db-admin db-runtime db-migrator db-backup demo-admin tls-key.pem tls-cert.pem
