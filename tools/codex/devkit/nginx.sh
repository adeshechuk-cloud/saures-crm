set -eu
if ! test -f nginx.deb; then
 curl -fsSL 'https://deb.debian.org/debian/pool/main/n/nginx/nginx_1.26.3-3+deb13u10_amd64.deb' -o nginx.deb
fi
echo '222f1f296cb91a67323fdca0e37c4f34a7be78d14de043f15b2f76acdd8750a9  nginx.deb' | sha256sum -c -
dpkg-deb -x nginx.deb nginx
nginx/usr/sbin/nginx -v
