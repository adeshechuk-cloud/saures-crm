"""Pure policy: disabled catalog items may remain only as unchanged historical lines."""
from decimal import Decimal, InvalidOperation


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
    try:
        for field in ("qty", "rate", "discount_percentage", "discount_amount"):
            a = Decimal(str(previous.get(field) if previous.get(field) not in (None, "") else 0))
            b = Decimal(str(item.get(field) if item.get(field) not in (None, "") else 0))
            if not a.is_finite() or not b.is_finite() or a != b:
                return False
    except (InvalidOperation, ValueError, TypeError):
        return False
    return True
