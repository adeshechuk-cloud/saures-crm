"""Strict importer for the observed SAURES YML feed. CSV mapping is deliberately not guessed."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from hashlib import sha256
import json
import re
from xml.etree import ElementTree as ET

XML_SOURCE = "https://www.saures.ru/files/saures_catalog.xml"
CSV_SOURCE = "https://www.saures.ru/files/saures_catalog.csv"
MAX_BYTES = 8 * 1024 * 1024
MAX_OFFERS = 5000
MAX_NODES = 100000
MAX_DEPTH = 8
_ID = re.compile(r"[1-9][0-9]{0,17}\Z")
_MONEY = re.compile(r"(?:0|[1-9][0-9]{0,9})(?:\.[0-9]{1,2})?\Z")
_EXACT_DTD = '<!DOCTYPE yml_catalog SYSTEM "shops.dtd">'


class CatalogValidationError(ValueError):
    """Rejected feed; no import changes can be made."""


def require(condition: bool, message: str) -> None:
    if not condition:
        raise CatalogValidationError(message)


def digest_json(value: object) -> str:
    return sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


def clean_text(value: str | None, label: str, *, optional: bool = False, limit: int = 140) -> str:
    text = (value or "").strip()
    require(optional or bool(text), f"Missing {label}")
    require(len(text) <= limit and all(ord(ch) >= 32 and ord(ch) != 127 for ch in text), f"Invalid {label}")
    # Data fields are plain text. XML descriptions/HTML are not imported.
    require("<" not in text and ">" not in text, f"Markup in {label}")
    return text


def ident(value: str | None, label: str) -> str:
    require(isinstance(value, str) and _ID.fullmatch(value) is not None, f"Invalid {label}")
    return value  # type: ignore[return-value]


def money(value: str, label: str = "price") -> Decimal:
    require(_MONEY.fullmatch(value) is not None, f"Invalid {label}")
    return Decimal(value).quantize(Decimal("0.01"))


def one(node: ET.Element, tag: str, *, optional: bool = False) -> ET.Element | None:
    children = node.findall(tag)
    require(len(children) == 1 or optional and len(children) == 0, f"Invalid occurrence of {tag}")
    return children[0] if children else None


def scalar(node: ET.Element, tag: str, *, optional: bool = False, limit: int = 140) -> str:
    item = one(node, tag, optional=optional)
    if item is None:
        return ""
    require(not item.attrib and not len(item), f"Non-scalar {tag}")
    return clean_text(item.text, tag, optional=optional, limit=limit)


def validate_category_hierarchy(names: dict[str, str], parents: dict[str, str]) -> None:
    """Each category enters the resolved set once; no repeated ancestor walk."""
    require(parents.keys() <= names.keys(), "Invalid category hierarchy")
    resolved = set(names) - set(parents)
    for key in parents:
        path: set[str] = set()
        current = key
        while current not in resolved:
            require(current in names and current not in path, "Invalid category hierarchy")
            path.add(current)
            current = parents[current]
        resolved.update(path)


@dataclass(frozen=True)
class Offer:
    offer_id: str
    name: str
    vendor_code: str
    category_id: str
    category: str
    price: Decimal | None
    currency: str
    prices: tuple = ()
    inactive: bool = False
    manufacturer: str = ""
    picture: str = ""
    description: str = ""
    unit: str = ""

    @property
    def product_code(self) -> str:
        return f"SAURES:{self.offer_id}"

    def data(self) -> dict[str, str]:
        data = {"offer_id": self.offer_id, "product_code": self.product_code, "name": self.name,
                "vendor_code": self.vendor_code, "category_id": self.category_id, "category": self.category,
                "proposed_price": str(self.price) if self.price is not None else None, "currency": self.currency}
        if self.prices:
            data.update(prices=[str(v) if v is not None else None for v in self.prices], inactive=self.inactive)
        if self.manufacturer or self.picture or self.description or self.unit:
            data.update(manufacturer=self.manufacturer, picture=self.picture, description=self.description, unit=self.unit)
        return data

    @property
    def revision(self) -> str:
        # Includes proposed price and currency, not untrusted HTML or remote imagery.
        return digest_json(self.data())


@dataclass(frozen=True)
class Catalog:
    source: str
    source_date: str
    sha256: str
    offers: tuple[Offer, ...]
    issues: tuple = ()
    price_source: str = ""
    labels: tuple = ()
    vat: str = ""
    preview_only: bool = False


def parse_catalog(data: bytes, source: str, *, partial=False) -> Catalog:
    require(isinstance(data, bytes) and 0 < len(data) <= MAX_BYTES, "Invalid feed size")
    if source in (CSV_SOURCE, "xlsx", "json"):
        from .tables import parse_table
        return parse_table(data, source)
    require(source == XML_SOURCE, "Unapproved catalog source")
    try:
        text = data.decode("utf-8-sig", errors="strict")
    except UnicodeError as exc:
        raise CatalogValidationError("XML must be UTF-8") from exc
    # The actual feed includes this exact external DTD reference. Remove it as
    # inert text; never load it. Reject all other DTD/ENTITY declarations before parser.
    if _EXACT_DTD in text:
        require(text.count(_EXACT_DTD) == 1, "Repeated DTD")
        prefix, suffix = text.split(_EXACT_DTD)
        require(re.fullmatch(r'\s*(?:<\?xml\s+version=["\']1\.0["\']\s+encoding=["\']utf-8["\']\s*\?>\s*)?', prefix, re.I) is not None, "Unexpected DTD location")
        text = prefix + suffix
    require(re.search(r"<!\s*(?:DOCTYPE|ENTITY)", text, re.I) is None, "DTD or entity declaration forbidden")
    try:
        node = ET.fromstring(text)
    except (ET.ParseError, ValueError) as exc:
        raise CatalogValidationError("Malformed XML") from exc
    stack = [(node, 1)]
    count = 0
    while stack:
        item, depth = stack.pop()
        count += 1
        require(count <= MAX_NODES and depth <= MAX_DEPTH, "XML structure limit exceeded")
        stack.extend((child, depth + 1) for child in item)
    require(node.tag == "yml_catalog" and set(node.attrib) == {"date"} and len(node) == 1, "Unexpected YML root")
    source_date = clean_text(node.get("date"), "catalog date", limit=64)
    try:
        timestamp = datetime.fromisoformat(source_date)
        require(timestamp.tzinfo is not None and timestamp.utcoffset() is not None, "Catalog date needs timezone")
    except ValueError as exc:
        raise CatalogValidationError("Invalid catalog date") from exc
    shop = one(node, "shop")
    assert shop is not None
    require(not shop.attrib and set(child.tag for child in shop) == {"name", "company", "url", "platform", "version", "currencies", "categories", "offers"}, "Unexpected shop schema")
    require(scalar(shop, "name") == "SAURES" and scalar(shop, "company") == "SAURES" and scalar(shop, "url") == "https://www.saures.ru", "Unexpected shop identity")
    scalar(shop, "platform"); scalar(shop, "version")
    currencies, categories, offers = (one(shop, tag) for tag in ("currencies", "categories", "offers"))
    assert currencies is not None and categories is not None and offers is not None
    # Observed RUR is legacy ruble denomination, not an FX conversion. Refuse all
    # other currencies until a separately verified schema/approved mapping exists.
    require(not currencies.attrib and len(currencies) == 1 and currencies[0].tag == "currency" and currencies[0].attrib == {"id": "RUR", "rate": "1"} and not len(currencies[0]), "Unsupported currency schema")
    require(not categories.attrib and bool(len(categories)), "Missing categories")
    names: dict[str, str] = {}
    parents: dict[str, str] = {}
    for category in categories:
        require(category.tag == "category" and not len(category) and set(category.attrib) in ({"id"}, {"id", "parentId"}), "Unexpected category schema")
        key = ident(category.get("id"), "category ID")
        require(key not in names, "Duplicate category ID")
        names[key] = clean_text(category.text, "category name")
        if category.get("parentId") is not None:
            parents[key] = ident(category.get("parentId"), "parent category ID")
    validate_category_hierarchy(names, parents)
    require(not offers.attrib and 0 < len(offers) <= MAX_OFFERS, "Invalid offer count")
    parsed: list[Offer] = []
    seen: set[str] = set()
    allowed = {"url", "price", "currencyId", "categoryId", "picture", "name", "vendor", "model", "vendorCode", "description", "param", "weight"}
    issues = []
    from collections import Counter
    ids = Counter(o.get("id") for o in offers)
    for number, offer in enumerate(offers, 1):
        require(offer.tag == "offer" and set(offer.attrib) == {"id"}, "Unexpected offer schema")
        key = ident(offer.get("id"), "offer ID")
        if partial and ids[key] > 1:
            issues.append((number, "duplicate"))
            continue
        require(key not in seen, "Duplicate offer ID")
        seen.add(key)
        require(all(child.tag in allowed for child in offer), "Unrecognized offer field")
        for field in allowed - {"param"}:
            one(offer, field, optional=field not in {"name", "price", "currencyId", "categoryId"})
        for child in offer:
            require(not len(child) and (set(child.attrib) == {"name"} if child.tag == "param" else not child.attrib), "Unexpected field structure")
        category_id = ident(scalar(offer, "categoryId"), "offer category")
        require(category_id in names, "Unmapped category ID")
        require(scalar(offer, "currencyId") == "RUR", "Unsupported offer currency")
        try:
            picture = scalar(offer, "picture", optional=True, limit=500)
            require(not picture or re.fullmatch(r"https://www[.]saures[.]ru/upload/[a-zA-Z0-9_./%-]+", picture), "Invalid image")
            params = [p.get("name") + ": " + (p.text or "") for p in offer.findall("param")]
            description = clean_text(" ".join(" ".join(params).split()), "parameters", optional=True, limit=2000)
            parsed.append(Offer(key, scalar(offer, "name"), scalar(offer, "vendorCode", optional=True),
                                category_id, names[category_id], money(scalar(offer, "price")), "RUB",
                                manufacturer=scalar(offer, "vendor", optional=True), picture=picture,
                                description=description))
        except CatalogValidationError as exc:
            if not partial:
                raise
            issues.append((number, str(exc)))
    return Catalog(XML_SOURCE, source_date, sha256(data).hexdigest(),
                   tuple(sorted(parsed, key=lambda offer: int(offer.offer_id))), tuple(issues))
