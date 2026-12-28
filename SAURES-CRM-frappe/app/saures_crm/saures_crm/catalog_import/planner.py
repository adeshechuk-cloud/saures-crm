"""Pure deterministic preview and mutation plan. No writes or transport."""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
import json
import re
from typing import Mapping
from .parser import CSV_SOURCE, XML_SOURCE, Catalog, Offer, CatalogValidationError, digest_json, require

SOURCE_ID = "custom_saures_source_offer_id"
SKU = "custom_saures_vendor_code"
CATEGORY_ID = "custom_saures_category_id"
CATEGORY = "custom_saures_category"
SOURCE = "custom_saures_import_source"
REVISION = "custom_saures_source_revision"
SNAPSHOT = "custom_saures_source_snapshot"
SOURCE_DATE = "custom_saures_source_date"
PRICE_HASH = "custom_saures_price_snapshot"
PRICE_CURRENCY = "custom_saures_price_currency"
PRICE_ACTOR = "custom_saures_price_actor"
PRICE_AT = "custom_saures_price_at"
ORIGINS = "custom_saures_price_origins"
MASK = "custom_saures_price_mask"
RATES = tuple(f"custom_saures_price_{i}" for i in range(7))
PRICE_DATE = "custom_saures_price_date"
PRICE_SOURCE = "custom_saures_price_source"
PRICE_LABELS = "custom_saures_price_labels"
VAT = "custom_saures_vat"
MANUFACTURER = "custom_saures_manufacturer"
PICTURE = "custom_saures_picture"
PARAMETERS = "custom_saures_parameters"
DISCONTINUED = "custom_saures_discontinued"
EXTRA = (DISCONTINUED, MASK, ORIGINS, PRICE_DATE, PRICE_SOURCE, PRICE_LABELS, VAT, MANUFACTURER, PICTURE, PARAMETERS, *RATES)
FIELDS = (*EXTRA, "name", "modified", "product_code", "product_name", "disabled", "standard_rate", SOURCE_ID, SKU, CATEGORY_ID, CATEGORY, SOURCE, REVISION, SNAPSHOT, SOURCE_DATE, PRICE_HASH, PRICE_CURRENCY, PRICE_ACTOR, PRICE_AT)
_SHA = re.compile(r"[0-9a-f]{64}\Z")


def approved(catalog: Catalog, confirmation: str | None) -> bool:
    if confirmation is None:
        return False
    require(isinstance(confirmation, str) and _SHA.fullmatch(confirmation) is not None and confirmation == catalog.sha256, "Price confirmation must match exact file SHA256")
    return True


def decimal_string(value: object) -> str | None:
    if value is None or value == "":
        return None
    try:
        amount = Decimal(str(value))
        require(amount.is_finite(), "Invalid persisted rate")
        return format(amount.normalize(), "f")
    except (ValueError, InvalidOperation) as exc:
        raise CatalogValidationError("Invalid persisted rate") from exc


def normalize(row: Mapping | None) -> dict | None:
    if row is None:
        return None
    require(all(field in row for field in FIELDS), "CRM Product schema unavailable")
    result = {field: str(row[field] or "") for field in FIELDS}
    result["disabled"] = int(row["disabled"] or 0)
    result["standard_rate"] = decimal_string(row["standard_rate"])
    result[DISCONTINUED] = int(row[DISCONTINUED] or 0)
    for key in RATES:
        result[key] = decimal_string(row[key])
    return result


def product_fields(row: Offer, catalog: Catalog) -> dict:
    fields = {"product_name": row.name, SOURCE_ID: row.offer_id, SKU: row.vendor_code,
              CATEGORY_ID: row.category_id, CATEGORY: row.category, SOURCE: catalog.source, REVISION: row.revision}
    if catalog.source == XML_SOURCE:
        fields.update({MANUFACTURER: row.manufacturer, PICTURE: row.picture, PARAMETERS: row.description})
    return fields


@dataclass(frozen=True)
class Change:
    offer: Offer
    before: dict | None
    fields: dict
    write_price: bool

    @property
    def action(self) -> str:
        return "create" if self.before is None else "update" if self.fields else "unchanged"

    def public(self) -> dict:
        retail = self.before and self.before[PRICE_HASH] and (
            not self.before[MASK] or self.before[MASK].startswith("1"))
        return {**self.offer.data(), "action": self.action, "native_name": self.before["name"] if self.before else None,
                "current_rate": self.before["standard_rate"] if retail else None,
                "current_price_snapshot": price_snapshot(self.before, 0) if retail else None,
                "will_write_price": self.write_price, "will_enable_product": False,
                "price_status": "explicitly_confirmed_snapshot" if self.write_price else "proposal_only"}


@dataclass(frozen=True)
class Plan:
    catalog: Catalog
    changes: tuple[Change, ...]
    prices_confirmed: bool
    preview_sha256: str
    issues: tuple = ()

    def public(self) -> dict:
        counts = {action: sum(change.action == action for change in self.changes) for action in ("create", "update", "unchanged")}
        if self.issues or self.catalog.labels or self.catalog.source == CSV_SOURCE:
            counts.update(rows=len(self.catalog.offers) + len(self.catalog.issues),
                      duplicates=sum(reason == "duplicate" for _, reason in self.issues),
                      conflicts=sum(reason == "conflict" for _, reason in self.issues),
                      invalid=sum(reason not in ("conflict", "duplicate") for _, reason in self.issues),
                      missing_prices=sum(v is None for o in self.catalog.offers for v in o.prices),
                      inactive=sum(o.inactive for o in self.catalog.offers))
        return {"issues": self.issues, "preview_only": self.catalog.preview_only, "labels": self.catalog.labels,
                "source": self.catalog.source, "source_date": self.catalog.source_date, "sha256": self.catalog.sha256,
                "preview_sha256": self.preview_sha256, "prices_confirmed": self.prices_confirmed,
                "source_verified_by_importer": False, "counts": counts, "rows": [change.public() for change in self.changes]}


def price_origins(product):
    """Only exceptions to the latest file are stored, bounded by the seven slots."""
    raw = product.get(ORIGINS)
    if not raw:
        return {}
    try:
        origins = json.loads(raw)
    except (TypeError, ValueError, RecursionError) as exc:
        raise CatalogValidationError("Invalid price origins") from exc
    require(isinstance(origins, dict) and all(
        key in "0123456" and len(key) == 1 and isinstance(origin, dict)
        and isinstance(origin.get("sha256"), str) and _SHA.fullmatch(origin["sha256"])
        for key, origin in origins.items()), "Invalid price origins")
    return origins


def price_snapshot(product, index):
    return price_origins(product).get(str(index), {}).get("sha256", product.get(PRICE_HASH))


def price_fields(offer, catalog, actor, before):
    if offer.prices and all(v is None for v in offer.prices):
        return {}
    values = {PRICE_HASH: catalog.sha256, PRICE_CURRENCY: offer.currency, PRICE_ACTOR: actor,
              PRICE_DATE: catalog.source_date, PRICE_SOURCE: catalog.price_source or catalog.source,
              PRICE_LABELS: " | ".join(catalog.labels), VAT: catalog.vat}
    if offer.prices:
        mask = before[MASK] if before else ""
        require(not mask or re.fullmatch(r"[01]{7}", mask), "Invalid stored price mask")
        # A legacy confirmed standard_rate predates the seven price slots.
        legacy = before and not mask and before[PRICE_HASH] and before["standard_rate"] is not None
        mask = mask or ("1000000" if legacy else "0000000")
        previous = price_origins(before) if before else {}
        origins = {}
        for i, (key, price) in enumerate(zip(RATES, offer.prices)):
            if price is not None:
                values[key] = str(price)
            elif not before:
                values[key] = None
            elif mask[i] == "1":
                if legacy:
                    values[key] = before["standard_rate"]
                require(_SHA.fullmatch(before[PRICE_HASH]) and before[PRICE_CURRENCY] == offer.currency
                        and (legacy or before[key] is not None), "Invalid retained price")
                origin = previous.get(str(i)) or {
                    "sha256": before[PRICE_HASH], "date": before[PRICE_DATE], "source": before[PRICE_SOURCE],
                    "vat": before[VAT], "actor": before[PRICE_ACTOR], "at": before[PRICE_AT]}
                if origin["sha256"] != catalog.sha256:
                    origins[str(i)] = origin
        values[ORIGINS] = json.dumps(origins, ensure_ascii=False, sort_keys=True) if origins else ""
        values[MASK] = "".join("1" if v is not None else mask[i] for i, v in enumerate(offer.prices))
    if offer.price is not None:
        values["standard_rate"] = str(offer.price)
    return values


def differs(key, value, before):
    if key in (*RATES, "standard_rate"):
        return Decimal(before[key] or "0") != Decimal(value or "0")
    return (before[key] or "") != (value or "")


def build_plan(catalog: Catalog, existing: Mapping[str, Mapping], actor: str, price_confirmation: str | None = None,
               *, partial=False) -> Plan:
    from collections import Counter, defaultdict
    prices = approved(catalog, price_confirmation)
    require(not prices or not catalog.preview_only and catalog.source != CSV_SOURCE, "Price source is preview only")
    changes = []
    issues = list(catalog.issues)
    by_sku = defaultdict(list)
    for record in existing.values():
        if record.get(SKU):
            by_sku[record[SKU].casefold()].append(record)
    sku_count = Counter(o.vendor_code.casefold() for o in catalog.offers if o.vendor_code)
    for offer in catalog.offers:
        sku = offer.vendor_code.casefold()
        matches = by_sku[sku] if sku else []
        record = existing.get(offer.product_code)
        if not record and matches and (offer.prices or catalog.source == CSV_SOURCE):
            record = matches[0]
        before = normalize(record)
        conflict = (sku_count[sku] > 1 or len(matches) > 1 or
                    matches and matches[0] is not record or
                    before and (not before[SOURCE_ID] or before[SKU] != offer.vendor_code or
                                before["product_code"] != offer.product_code and catalog.source == XML_SOURCE or
                                before[SOURCE_ID] != offer.offer_id and catalog.source == XML_SOURCE or
                                catalog.source == XML_SOURCE and before[SOURCE] != catalog.source or
                                catalog.source != XML_SOURCE and before["product_name"] != offer.name))
        if conflict or catalog.source == CSV_SOURCE and not before or prices and before and before[MASK] and not offer.prices:
            require(partial, "Product identity or price conflict")
            issues.append((offer.offer_id, "conflict"))
            continue
        desired = product_fields(offer, catalog)
        if before is None:
            fields = {**desired, "product_code": offer.product_code, "disabled": 1,
                      SNAPSHOT: catalog.sha256, SOURCE_DATE: catalog.source_date}
        else:
            if catalog.source == CSV_SOURCE:
                desired = {}
            elif offer.prices:
                desired = {CATEGORY: offer.category} if offer.category and not before[CATEGORY] else {}
            fields = {key: value for key, value in desired.items() if differs(key, value, before)}
            if fields:
                fields.update({SNAPSHOT: catalog.sha256, SOURCE_DATE: catalog.source_date})
        write_price = False
        if prices:
            rates = price_fields(offer, catalog, actor, before)
            write_price = bool(rates) and (not before or any(
                differs(k, v, before) for k, v in rates.items() if k != PRICE_ACTOR))
            if write_price:
                fields.update(rates)
            if offer.prices and (offer.inactive or rates) and (not before or before[DISCONTINUED] != int(offer.inactive)):
                fields[DISCONTINUED] = int(offer.inactive)
            if offer.inactive and before and not before["disabled"]:
                fields["disabled"] = 1
        changes.append(Change(offer, before, fields, write_price))
    identity = {"version": 3, "actor": actor, "source": catalog.source, "source_sha256": catalog.sha256,
                "prices": prices, "issues": issues,
                "changes": [{"offer": c.offer.data(), "before": c.before, "fields": c.fields,
                             "write_price": c.write_price} for c in changes]}
    return Plan(catalog, tuple(changes), prices, digest_json(identity), tuple(issues))
