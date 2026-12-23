ARG CRM_BASE
FROM ${CRM_BASE}
USER frappe
WORKDIR /home/frappe/frappe-bench
COPY --chown=frappe:0 crm-release-tree.json verify_upstream.py ops.py /opt/saures/
RUN env/bin/python /opt/saures/verify_upstream.py
COPY --chown=frappe:0 saures_crm/ apps/saures_crm/
# The runtime image has no Node/bench asset builder. Expose the app's plain
# public files through the same bench assets directory used by native apps.
RUN ln -s ../apps/saures_crm/saures_crm/public assets/saures_crm \
    && test -f assets/saures_crm/js/counterparties.js \
    && test -f assets/saures_crm/css/counterparties.css \
    && test -f assets/saures_crm/images/saures-square.webp
COPY --chown=frappe:0 vendor/flit_core-3.12.0-py3-none-any.whl /opt/saures/vendor/
RUN env/bin/pip install --disable-pip-version-check --no-index --no-deps /opt/saures/vendor/flit_core-3.12.0-py3-none-any.whl \
    && env/bin/pip install --disable-pip-version-check --no-index --no-deps --no-build-isolation -e apps/saures_crm \
    && env/bin/python -c "import frappe, crm, saures_crm; assert crm.__version__ == '16.10.0'"
# Native custom DocTypes/pages and unbundled static resources only. Do not fetch
# npm/pip packages in this extension layer. An app with additional asset/build
# requirements must be independently reviewed before modifying this image.
