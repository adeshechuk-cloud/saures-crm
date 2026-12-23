ARG CRM_BASE
FROM ${CRM_BASE}
USER frappe
WORKDIR /home/frappe/frappe-bench
COPY --chown=frappe:0 crm-release-tree.json verify_upstream.py ops.py /opt/saures/
RUN env/bin/python /opt/saures/verify_upstream.py
COPY --chown=frappe:0 saures_crm/ apps/saures_crm/
RUN env/bin/pip install --disable-pip-version-check --no-deps --no-build-isolation -e apps/saures_crm \
    && env/bin/python -c "import frappe, crm, saures_crm; assert crm.__version__ == '16.10.0'"
# Native custom DocTypes/pages and unbundled static resources only. Do not fetch
# npm/pip packages in this extension layer. An app with additional asset/build
# requirements must be independently reviewed before modifying this image.
