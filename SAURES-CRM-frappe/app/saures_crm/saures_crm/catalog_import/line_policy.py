"""Pure policy: disabled catalog items may remain only as unchanged historical lines."""
from decimal import Decimal, InvalidOperation
from .planner import MASK, RATES, PRICE_HASH, PRICE_CURRENCY, price_origins
from .tables import LABELS

TYPE = "custom_saures_price_type"


def index_previous_lines(rows):
    by_name = {}
    for row in rows:
        name = row.get("name")
        if name:
            if name in by_name:
                raise ValueError("Duplicate sales product line identifier")
            by_name[name] = row
    return by_name


def unchanged_historical_line(item, previous_by_name):
    name = item.get("name")
    previous = previous_by_name.get(name) if name else None
    if not previous or not item.get("product_code") or previous.get("product_code") != item.get("product_code"):
        return False
    if any((previous.get(k) or "") != (item.get(k) or "") for k in (TYPE, PRICE_HASH)):
        return False
    try:
        for field in ("qty", "rate", "discount_percentage", "discount_amount"):
            a = Decimal(str(previous.get(field) if previous.get(field) not in (None, "") else 0))
            b = Decimal(str(item.get(field) if item.get(field) not in (None, "") else 0))
            if not a.is_finite() or not b.is_finite() or a != b:
                return False
    except (InvalidOperation, ValueError, TypeError):
        return False
    return True

def check_price(item, previous, product, currency):
    """Keep the accepted rate on existing rows, even when the current price list changes."""
    kind = item.get(TYPE)
    mask = product.get(MASK)
    if not kind and not mask and not item.get(PRICE_HASH):
        return
    if previous and all((previous.get(k) or "") == (item.get(k) or "")
                        for k in ("product_code", "rate", TYPE, PRICE_HASH)):
        return
    if kind == "Индивидуальная" and not item.get(PRICE_HASH) and item.get("rate") > 0:
        return
    if kind not in LABELS or not mask or len(mask) != 7 or currency != product.get(PRICE_CURRENCY):
        raise ValueError("Select an available price type")
    i = LABELS.index(kind)
    digest = price_origins(product).get(str(i), {}).get("sha256", product.get(PRICE_HASH))
    if (mask[i] != "1" or not product.get(PRICE_HASH) or item.get(PRICE_HASH) != digest
            or Decimal(str(item.get("rate"))) != Decimal(str(product.get(RATES[i])))):
        raise ValueError("Price missing or changed; select it again")
