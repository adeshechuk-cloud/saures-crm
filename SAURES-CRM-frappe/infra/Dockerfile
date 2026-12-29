ARG CRM_BASE
FROM ${CRM_BASE} AS ui
USER frappe
WORKDIR /home/frappe/frappe-bench/apps/crm/frontend
COPY --chown=frappe:0 frontend.patch /tmp/frontend.patch
RUN --mount=type=bind,source=js-patches,target=/patches,ro \
    --mount=type=bind,source=js-patches.lock,target=/patches.lock,ro \
    set -eu; (cd /patches && sha256sum -c /patches.lock); \
    for file in /patches/*.tgz; do \
        name=$(basename "$file"); name=${name%-[0-9]*}; \
        test -d "node_modules/$name"; mv "node_modules/$name" "/tmp/$name"; \
        mkdir "node_modules/$name"; tar -xzf "$file" --strip-components=1 -C "node_modules/$name"; \
        node -e 'const p=require("./node_modules/"+process.argv[1]+"/package.json"); if (p.name+"-"+p.version+".tgz" !== process.argv[2]) process.exit(1)' "$name" "$(basename "$file")"; \
    done
RUN git apply --check /tmp/frontend.patch && git apply /tmp/frontend.patch && yarn --offline build

FROM ${CRM_BASE}
USER root
RUN --mount=type=bind,source=os-patches,target=/patches,ro \
    --mount=type=bind,source=os-patches.lock,target=/patches.lock,ro \
    cd /patches && sha256sum -c /patches.lock \
    && cp /etc/nginx/nginx.conf /etc/nginx/mime.types /etc/nginx/snippets/security_headers.conf /tmp/ \
    && dpkg --purge nginx nginx-common \
    && DEBIAN_FRONTEND=noninteractive dpkg -i /patches/*.deb \
    && rm /etc/nginx/conf.d/default.conf \
    && install -m 0644 /tmp/nginx.conf /tmp/mime.types /etc/nginx/ \
    && install -D -m 0644 /tmp/security_headers.conf /etc/nginx/snippets/security_headers.conf \
    && rm /tmp/nginx.conf /tmp/mime.types /tmp/security_headers.conf \
    && install -o frappe -m 0600 /dev/null /run/nginx.pid \
    && chown frappe /etc/nginx/conf.d /var/cache/nginx \
    && ln -sf /dev/stdout /var/log/nginx/access.log && ln -sf /dev/stderr /var/log/nginx/error.log \
    && dpkg --purge postgresql-client postgresql-client-17 postgresql-client-common libpq-dev libpq5 \
        iproute2 libtirpc3t64 libtirpc-common \
    && apt-get check && test -z "$(dpkg --audit)"
WORKDIR /home/frappe/frappe-bench
COPY --chown=frappe:0 framework_json.py apps/frappe/frappe/saures_json.py
RUN --mount=type=bind,source=runtime.py,target=/tmp/runtime.py,ro \
    env/bin/python -B /tmp/runtime.py
COPY media/lib/ /opt/saures/ffmpeg/lib/
COPY media/licenses/ /opt/saures/ffmpeg/licenses/
RUN echo /opt/saures/ffmpeg/lib > /etc/ld.so.conf.d/saures-ffmpeg.conf && /sbin/ldconfig
USER frappe
WORKDIR /home/frappe/frappe-bench
COPY --chown=frappe:0 crm-release-tree.json verify_upstream.py ops.py /opt/saures/
RUN env/bin/python /opt/saures/verify_upstream.py
COPY --chown=frappe:0 decoder.lock renderer.lock messenger.lock /opt/saures/
COPY --chown=frappe:0 vendor/*.whl /opt/saures/vendor/
# Use the same pinned wheel in the isolated decoder and Framework.
RUN env/bin/pip install --disable-pip-version-check --no-index --no-deps --require-hashes \
    --target=/home/frappe/decoder --find-links=/opt/saures/vendor -r /opt/saures/decoder.lock
# Install the real patched Framework distribution. The previous editable
# distribution, orjson extension and old pypdf must all be uninstalled.
RUN export PIP_DISABLE_PIP_VERSION_CHECK=1 PIP_NO_INDEX=1 PIP_NO_CACHE_DIR=1 \
    && env/bin/python -m pip install --no-deps --no-compile /opt/saures/vendor/flit_core-3.12.0-py3-none-any.whl \
    && env/bin/python -m pip install --no-deps --no-compile --require-hashes --find-links=/opt/saures/vendor -r /opt/saures/decoder.lock -r /opt/saures/renderer.lock \
    && env/bin/python -m pip install --no-deps --no-compile --no-build-isolation -e apps/frappe \
    && env/bin/python -m pip uninstall -y orjson psycopg2-binary \
    && env/bin/python -m pip check
COPY media/av-*.whl /opt/saures/media/
RUN env/bin/pip install --disable-pip-version-check --no-index --no-deps /opt/saures/media/av-*.whl
RUN env/bin/pip install --disable-pip-version-check --no-index --no-deps --require-hashes \
    --find-links=/opt/saures/vendor -r /opt/saures/messenger.lock \
    && env/bin/python -c "import telegram, maxapi, av, pypdf"
COPY --chown=frappe:0 saures_crm/ apps/saures_crm/
# Expose the app's plain
# public files through the same bench assets directory used by native apps.
RUN ln -s ../apps/saures_crm/saures_crm/public assets/saures_crm \
    && test -f assets/saures_crm/js/counterparties.js \
    && test -f assets/saures_crm/css/counterparties.css \
    && test -f assets/saures_crm/images/saures-square.webp
RUN env/bin/pip install --disable-pip-version-check --no-index --no-deps --no-build-isolation -e apps/saures_crm \
    && env/bin/python -c "import frappe, crm, saures_crm; assert crm.__version__ == '16.10.0'"
# Keep the original upstream source and only copy the built assets and entry point.
COPY --from=ui --chown=frappe:0 /home/frappe/frappe-bench/apps/crm/crm/public/frontend/ apps/crm/crm/public/frontend/
COPY --from=ui --chown=frappe:0 /home/frappe/frappe-bench/apps/crm/crm/www/crm.html apps/crm/crm/www/crm.html
# Patch the installed Framework packages after the frontend build. Do not
# remove metadata or assume this also updates precompiled upstream bundles.
RUN --mount=type=bind,source=runtime-patches,target=/patches,ro \
    --mount=type=bind,source=runtime-patches.lock,target=/patches.lock,ro \
    set -eu; (cd /patches && sha256sum -c /patches.lock); \
    cd apps/frappe/node_modules; \
    for pkg in lodash lodash-es nanoid; do \
        test -d "$pkg"; mv "$pkg" "/tmp/old-$pkg"; \
        mkdir "$pkg"; tar -xzf /patches/"$pkg"-[0-9]*.tgz --strip-components=1 -C "$pkg"; \
        find "/tmp/old-$pkg" -depth -delete; \
    done; \
    node -e 'const a=require("node:assert/strict"); for (const p of ["lodash","lodash-es"]) a.equal(require("./"+p+"/package.json").version,"4.18.0"); a.equal(require("./nanoid/package.json").version,"3.3.18"); a.equal(require("lodash").sum([1,2]),3); a.equal(require("nanoid").nanoid().length,21); require("socket.io")'

# Rebuild of the signed trixie source with the Noble security fixes. Keep
# the native ABI used by LLVM, Mesa and Chromium. No foreign binary packages.
USER root
RUN --mount=type=bind,source=xml-patches,target=/xml,ro \
    --mount=type=bind,source=xml-patches.lock,target=/xml.lock,ro \
    cd /xml && sha256sum -c /xml.lock \
    && dpkg -i /xml/*.deb \
    && dpkg --purge vim vim-runtime vim-common git git-man libcurl3t64-gnutls curl gpg gpgconf \
    && dpkg --purge libcurl4t64 mount libgssapi-krb5-2 libkrb5-3 libk5crypto3 libkrb5support0 \
    && apt-get check && test -z "$(dpkg --audit)" \
    && test "$(dpkg-query -W -f='${Version}' libxml2)" = '2.12.7+dfsg+really2.9.14-2.1+deb13u3+saures1'
# NGINX now caches upstream sockets by default. Keep the original one-request
# lifetime for Gunicorn, whose idle timeout is 2s. Do not retry POST or change Socket.IO.
RUN template=/templates/nginx/frappe.conf.template \
    && echo "a0e128df26fc31181ad779369cf558cbf0f4872b6b1c55283a01a97038fb81ee  $template" | sha256sum -c - \
    && sed -i '/location @webserver {/a\        proxy_set_header Connection "close";' "$template" \
    && test "$(grep -Fc 'proxy_set_header Connection "close";' "$template")" = 1
# Upgrade util-linux, libexpat1 and the pinned system libraries in a single
# transaction. APT must configure library pre-dependencies before unpacking.
RUN --mount=type=bind,source=util-patches,target=/util,ro \
    --mount=type=bind,source=util-patches.lock,target=/util.lock,ro \
    --mount=type=bind,source=expat-patches,target=/expat,ro \
    --mount=type=bind,source=expat-patches.lock,target=/expat.lock,ro \
    --mount=type=bind,source=x11-patches,target=/x11,ro \
    --mount=type=bind,source=x11-patches.lock,target=/x11.lock,ro \
    --mount=type=bind,source=debian-libs,target=/debian,ro \
    --mount=type=bind,source=debian-libs.lock,target=/debian.lock,ro \
    set -eu; cd /util; sha256sum -c /util.lock; \
    set -- ./*.deb; test "$#" = 8; \
    cd /expat; sha256sum -c /expat.lock; \
    set -- ./*.deb; test "$#" = 1; \
    cd /x11; sha256sum -c /x11.lock; \
    set -- ./*.deb; test "$#" = 7; \
    cd /debian; sha256sum -c /debian.lock; \
    set -- ./*.deb; test "$#" = 5; \
    set -- /util/*.deb /expat/*.deb /x11/*.deb /debian/*.deb; test "$#" = 21; \
    test "$(dpkg-deb -f /expat/*.deb Package)" = libexpat1; \
    before=$(dpkg-query -W -f='${binary:Package}\n' | sha256sum); \
    DEBIAN_FRONTEND=noninteractive apt-get -y --no-install-recommends --no-remove \
        -o Dir::Etc::sourcelist=/dev/null -o Dir::Etc::sourceparts=- install "$@"; \
    apt-get check; test -z "$(dpkg --audit)"; \
    test "$(dpkg-query -W -f='${binary:Package}\n' | sha256sum)" = "$before"; \
    for package in bsdutils util-linux; do \
        test "$(dpkg-query -W -f='${Essential}' "$package")" = yes; \
    done; \
    for deb in "$@"; do \
        package=$(dpkg-deb -f "$deb" Package); \
        test "$(dpkg-query -W -f='${Version}' "$package")" = "$(dpkg-deb -f "$deb" Version)"; \
    done; \
    # The bench services do not track interactive logins. Keep the protected
    # login package and let dpkg refuse removal if a new dependency appears.
    dpkg --purge liblastlog2-2; \
    apt-get check; test -z "$(dpkg --audit)"; \
    test -x /usr/bin/login; \
    test "$(dpkg-query -W -f='${Protected}' login)" = yes; \
    test "$(dpkg-query -W -f='${Version}' libexpat1)" = '2.11.0-2~bpo13+saures2'; \
    test ! -e /usr/bin/lsfd
# Remove both build-time installers. The offline gate runs pip check
# against the runtime interpreter from an ephemeral validation venv.
RUN set -eu; export PIP_DISABLE_PIP_VERSION_CHECK=1 PIP_NO_INDEX=1 PIP_NO_CACHE_DIR=1; \
    for py in env/bin/python /usr/local/bin/python; do \
        "$py" -I -B -m pip uninstall -y pip; \
        "$py" -I -B -c 'from importlib.util import find_spec; assert find_spec("pip") is None'; \
    done
USER frappe
# bench imports GitPython even for the scheduler. This runtime never manages
# repositories. Defer executable lookup until an actual Git operation.
ENV GIT_PYTHON_REFRESH=quiet
RUN nginx -t && test "$(nginx -v 2>&1)" = "nginx version: nginx/1.30.9" \
    && test -w /etc/nginx/conf.d && test -r /etc/nginx/snippets/security_headers.conf \
    && test ! -e /etc/nginx/conf.d/default.conf && test ! -e /usr/lib/x86_64-linux-gnu/libkrb5.so.3
RUN for command in git mount psql; do if command -v "$command"; then exit 1; fi; done \
    && env/bin/python -B -c 'import ctypes; f = ctypes.CDLL("libexpat.so.1").XML_ExpatVersion; f.restype = ctypes.c_char_p; assert f() == b"expat_2.11.0"' \
    && env/bin/python -I -B -c 'import ctypes; [ctypes.CDLL(n) for n in ("libX11.so.6","libX11-xcb.so.1","libXi.so.6","libXrender.so.1","libXtst.so.6","libfontenc.so.1")]' \
    && bench --version && wkhtmltopdf --version && chromium-headless-shell --version
