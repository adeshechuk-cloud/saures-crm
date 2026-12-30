# Local experiment on the exact installed synthetic application image.
# Never use as a deployment source. Build with no network and a two-file context.
ARG LOCAL_APP
FROM ${LOCAL_APP}
USER root
RUN --network=none --mount=type=bind,source=e1-client-4fc378e.sh,target=/tmp/native.sh,ro \
    echo "787c5ce884f65c9cac9071dd7830df9757cf2d9d41fa45e6954388c193e16949  /tmp/native.sh" | sha256sum -c - \
    && sh /tmp/native.sh
USER frappe
RUN --network=none set -eu; \
    test "$(id -un)" = frappe; \
    echo "3ffa1ff75cb823b8a965d7b10a16917787953e994fbd3c81b0d686094ec1a603  /usr/lib/x86_64-linux-gnu/libxml2.so.2.9.14" | sha256sum -c -; \
    for tool in mysql mariadb mariadb-dump mysqldump mariadb-admin mysqladmin mariadb-binlog; do \
        "$tool" --no-defaults --version; \
    done; \
    bench --version; bench backup --help >/dev/null; bench restore --help >/dev/null
