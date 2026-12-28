ARG CRM_BASE
FROM ${CRM_BASE} AS ui
USER frappe
WORKDIR /home/frappe/frappe-bench/apps/crm/frontend
COPY --chown=frappe:0 frontend.patch /tmp/frontend.patch
RUN git apply --check /tmp/frontend.patch && git apply /tmp/frontend.patch && yarn --offline build

FROM ${CRM_BASE}
USER root
COPY media/lib/ /opt/saures/ffmpeg/lib/
COPY media/licenses/ /opt/saures/ffmpeg/licenses/
RUN echo /opt/saures/ffmpeg/lib > /etc/ld.so.conf.d/saures-ffmpeg.conf && /sbin/ldconfig
USER frappe
WORKDIR /home/frappe/frappe-bench
COPY --chown=frappe:0 crm-release-tree.json verify_upstream.py ops.py /opt/saures/
RUN env/bin/python /opt/saures/verify_upstream.py
COPY --chown=frappe:0 decoder.lock messenger.lock /opt/saures/
COPY --chown=frappe:0 vendor/*.whl /opt/saures/vendor/
# Keep Frappe's exact pypdf pin. Only the isolated attachment interpreter sees this target.
RUN env/bin/pip install --disable-pip-version-check --no-index --no-deps --require-hashes \
    --target=/home/frappe/decoder --find-links=/opt/saures/vendor -r /opt/saures/decoder.lock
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
RUN env/bin/pip install --disable-pip-version-check --no-index --no-deps /opt/saures/vendor/flit_core-3.12.0-py3-none-any.whl \
    && env/bin/pip install --disable-pip-version-check --no-index --no-deps --no-build-isolation -e apps/saures_crm \
    && env/bin/python -c "import frappe, crm, saures_crm; assert crm.__version__ == '16.10.0'"
# Keep the original upstream source and only copy the built assets and entry point.
COPY --from=ui --chown=frappe:0 /home/frappe/frappe-bench/apps/crm/crm/public/frontend/ apps/crm/crm/public/frontend/
COPY --from=ui --chown=frappe:0 /home/frappe/frappe-bench/apps/crm/crm/www/crm.html apps/crm/crm/www/crm.html
