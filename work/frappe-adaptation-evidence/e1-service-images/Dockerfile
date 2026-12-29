FROM mariadb@sha256:2b25eed044d8a905fc485627cd479a424b44561ae5f5a39b63cc3e89edbb20d8 AS db
RUN --mount=type=bind,target=/updates,ro cd /updates && sha256sum -c packages.lock \
    && DEBIAN_FRONTEND=noninteractive dpkg -i deb/*.deb \
    && test -z "$(dpkg --audit)" \
    && test "$(id -u mysql)" = 999 && test -f /usr/local/bin/gosu && rm /usr/local/bin/gosu
USER mysql
RUN test "$(id -u)" = 999 && test -w /var/lib/mysql && test -w /run/mysqld && ! command -v gosu && mariadbd --version

FROM redis@sha256:2f66de68111e64c3927859f158f8e666066dae2b97d9f82770a6f37a5aa1c335 AS cache
RUN --mount=type=bind,target=/updates,ro cd /updates && sha256sum -c packages.lock \
    && apk --repositories-file /dev/null --no-network verify apk/*.apk \
    && apk --repositories-file /dev/null --no-network add apk/*.apk && redis-server --version
