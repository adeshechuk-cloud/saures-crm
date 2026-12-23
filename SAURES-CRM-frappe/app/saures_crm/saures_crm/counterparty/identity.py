"""Pure policy for identities referenced by SAURES links and receipts."""

CP_LINK = "custom_saures_counterparty"
PRODUCT_SOURCE_ID = "custom_saures_source_offer_id"
_ALWAYS = {"Saures Counterparty", "Saures Lead Conversion"}
_NATIVE = {"CRM Organization", "Contact", "CRM Lead", "CRM Deal"}


def protected_identity(doctype, record, name=None):
    if doctype in _ALWAYS:
        return True
    if doctype in _NATIVE:
        return bool(record and record.get(CP_LINK))
    if doctype == "CRM Product":
        return bool((record and (record.get(PRODUCT_SOURCE_ID) or str(record.get("product_code") or "").startswith("SAURES:"))) or str(name or "").startswith("SAURES:"))
    return False


def linked_org_name_changed(doctype, previous, current):
    return bool(doctype == "CRM Organization" and previous and previous.get(CP_LINK)
                and previous.get("organization_name") != current.get("organization_name"))
