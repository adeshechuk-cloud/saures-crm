set -eu
get() {
  curl -fsSL "https://github.com/$1" -o "$2.tar.gz"
  echo "$3  $2.tar.gz" | sha256sum -c -
  tar -xOzf "$2.tar.gz" "$4" >"bin/$2"
  chmod 755 "bin/$2"
  if [ "$2" = mailpit ]; then "bin/$2" version; else "bin/$2" --version; fi
}
get rtk-ai/rtk/releases/download/v1.4.0/rtk-x86_64-unknown-linux-musl.tar.gz rtk de84bd34266d0bcf78b7a33c94e603611ad29df3eacf8cc24cec411466d141c9 rtk
get grafana/k6/releases/download/v2.4.0/k6-v2.4.0-linux-amd64.tar.gz k6 5a5ecf23529ccf93135bc7e5b0c1cd5126ecf5f2672e22eed1556a0ab74abb87 k6-v2.4.0-linux-amd64/k6
get axllent/mailpit/releases/download/v1.35.1/mailpit-linux-amd64.tar.gz mailpit f4c0d62fcb32faa9747037990dc7667a255224055c9ed482511448fd85e94e20 mailpit
