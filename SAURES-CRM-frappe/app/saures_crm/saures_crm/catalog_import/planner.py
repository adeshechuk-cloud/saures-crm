"""Pure deterministic preview and mutation plan. No writes or transport."""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
import re
from typing import Mapping
from .parser import Catalog, Offer, CatalogValidationError, digest_json, require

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
FIELDS = ("name", "modified", "product_code", "product_name", "disabled", "standard_rate", SOURCE_ID, SKU, CATEGORY_ID, CATEGORY, SOURCE, REVISION, SNAPSHOT, SOURCE_DATE, PRICE_HASH, PRICE_CURRENCY, PRICE_ACTOR, PRICE_AT)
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
        return str(amount)
    except (ValueError, InvalidOperation) as exc:
        raise CatalogValidationError("Invalid persisted rate") from exc


def normalize(row: Mapping | None) -> dict | None:
    if row is None:
        return None
    require(all(field in row for field in FIELDS), "CRM Product schema unavailable")
    result = {field: str(row[field] or "") for field in FIELDS}
    result["disabled"] = int(row["disabled"] or 0)
    result["standard_rate"] = decimal_string(row["standard_rate"])
    return result


def product_fields(row: Offer, catalog: Catalog) -> dict:
    return {"product_name": row.name, SOURCE_ID: row.offer_id, SKU: row.vendor_code, CATEGORY_ID: row.category_id, CATEGORY: row.category, SOURCE: catalog.source, REVISION: row.revision}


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
        return {**self.offer.data(), "action": self.action, "native_name": self.before["name"] if self.before else None,
                "current_rate": self.before["standard_rate"] if self.before else None,
                "current_price_snapshot": self.before[PRICE_HASH] if self.before else None,
                "will_write_price": self.write_price, "will_enable_product": False,
                "price_status": "explicitly_confirmed_snapshot" if self.write_price else "proposal_only"}


@dataclass(frozen=True)
class Plan:
    catalog: Catalog
    changes: tuple[Change, ...]
    prices_confirmed: bool
    preview_sha256: str

    def public(self) -> dict:
        counts = {action: sum(change.action == action for change in self.changes) for action in ("create", "update", "unchanged")}
        return {"source": self.catalog.source, "source_date": self.catalog.source_date, "sha256": self.catalog.sha256,
                "preview_sha256": self.preview_sha256, "prices_confirmed": self.prices_confirmed,
                "source_verified_by_importer": False, "counts": counts, "rows": [change.public() for change in self.changes]}


def build_plan(catalog: Catalog, existing: Mapping[str, Mapping], actor: str, price_confirmation: str | None = None) -> Plan:
    prices = approved(catalog, price_confirmation)
    changes: list[Change] = []
    for offer in catalog.offers:
        before = normalize(existing.get(offer.product_code))
        desired = product_fields(offer, catalog)
        if before is None:
            # Imported items are candidates until a human confirms price AND
            # manually enables the native product. Absence of availability != in stock.
            fields = {**desired, "product_code": offer.product_code, "disabled": 1,
                      SNAPSHOT: catalog.sha256, SOURCE_DATE: catalog.source_date}
        else:
            require(before["product_code"] == offer.product_code and before[SOURCE_ID] == offer.offer_id and before[SOURCE] == catalog.source, "Product code collides with unmanaged or other source record")
            fields = {key: value for key, value in desired.items() if before[key] != value}
            if fields:
                fields.update({SNAPSHOT: catalog.sha256, SOURCE_DATE: catalog.source_date})
        same_rate = before is not None and before["standard_rate"] is not None and Decimal(before["standard_rate"]) == offer.price
        write_price = prices and (before is None or not same_rate or before[PRICE_HASH] != catalog.sha256 or before[PRICE_CURRENCY] != offer.currency)
        if write_price:
            fields.update({"standard_rate": str(offer.price), PRICE_HASH: catalog.sha256, PRICE_CURRENCY: offer.currency, PRICE_ACTOR: actor})
        changes.append(Change(offer, before, fields, write_price))
    identity = {"version": 1, "actor": actor, "source": catalog.source, "source_sha256": catalog.sha256, "prices": prices,
                "changes": [{"offer": c.offer.data(), "before": c.before, "fields": c.fields, "write_price": c.write_price} for c in changes]}
    return Plan(catalog, tuple(changes), prices, digest_json(identity))
