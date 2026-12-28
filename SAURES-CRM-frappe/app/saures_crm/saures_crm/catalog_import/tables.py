"""Bounded table adapters. Only explicit sale columns enter the shared catalog planner."""
from collections import Counter
import csv
from datetime import date, datetime
from hashlib import sha256
from io import BytesIO, StringIO
import re
import json
from zipfile import ZipFile, BadZipFile

from .parser import CSV_SOURCE, Catalog, Offer, CatalogValidationError, clean_text, money, require

LABELS = ("Розничная", "1", "2", "3", "4", "5", "D")
HEADER = ("Артикул", "Наименование", "Категория", "Статус", *LABELS)
CSV_HEADER = "IE_NAME;IE_PREVIEW_PICTURE;IE_PREVIEW_TEXT;IE_DETAIL_PICTURE;IE_DETAIL_TEXT;IP_PROP239;IP_PROP246;IP_PROP252;CP_WEIGHT;CP_WIDTH;CP_HEIGHT;CP_LENGTH;CV_PRICE_1;CV_CURRENCY_1"


def workbook(raw):
    from openpyxl import load_workbook
    from xml.etree.ElementTree import fromstring, ParseError
    with ZipFile(BytesIO(raw)) as archive:
        entries = archive.infolist()
        require(len(entries) <= 64 and sum(i.file_size for i in entries) <= 24 * 1024 * 1024, "Workbook size")
        require(len({i.filename for i in entries}) == len(entries), "Duplicate ZIP entry")
        for item in entries:
            require(item.filename.endswith((".xml", ".rels")) and "externalLinks" not in item.filename
                    and not item.flag_bits & 1, "Unexpected workbook content")
            xml = archive.read(item).decode("utf-8-sig")
            require("\x00" not in xml and not re.search(r"<!\s*(?:DOCTYPE|ENTITY)", xml, re.I)
                    and not re.search(r"""<\?xml[^>]+encoding=['"](?!utf-8['"])""", xml, re.I), "Unsafe workbook XML")
            try:
                root = fromstring(xml)
            except ParseError as exc:
                raise CatalogValidationError("Invalid workbook XML") from exc
            require(not any(n.tag.endswith(("}f", "}definedName")) or n.get("TargetMode") == "External"
                            for n in root.iter()), "Formulas and external links forbidden")
            if item.filename.startswith("xl/worksheets/"):
                for node in root.iter():
                    if node.tag.endswith("}row"):
                        require(1 <= int(node.get("r", 0)) <= 503, "Workbook rows")
                    if node.tag.endswith("}c"):
                        require(re.fullmatch(r"[A-K][1-9][0-9]{0,2}", node.get("r", "")) and
                                int(node.get("r")[1:]) <= 503, "Workbook columns")
    book = load_workbook(BytesIO(raw), read_only=True, keep_links=False)
    try:
        sheet, = book.worksheets
        require(sheet.max_row and sheet.max_row <= 503 and sheet.max_column in (len(HEADER) - 1, len(HEADER)), "Workbook dimensions")
        width = sheet.max_column
        sheet.reset_dimensions()
        rows = iter(sheet.iter_rows(min_col=1, max_col=len(HEADER), values_only=True))
        meta = next(rows)
        require(meta[0] == "SAURES" and meta[2] == "RUB" and not any(meta[4:]), "Workbook metadata")
        day = meta[1].date().isoformat() if isinstance(meta[1], datetime) else meta[1]
        header = next(rows)
        require(header == HEADER[:width] + (None,) * (len(HEADER) - width), "Workbook columns")
        items = []
        for row in rows:
            require(width == len(HEADER) or row[-1] is None, "Price without D header")
            items.append(dict(sku=row[0], name=row[1], category=row[2], source_status=row[3], prices=row[4:width]))
        return day, "SAURES", meta[3] or "", LABELS[:width - 4], items
    finally:
        book.close()


def unique_keys(pairs):
    require(len(dict(pairs)) == len(pairs), "Duplicate JSON key")
    return dict(pairs)


def normalized(raw):
    obj = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=unique_keys)
    require(obj["source_mode"] in ("synthetic", "real_preflight"), "Source mode")
    columns = obj["proposed_columns"]
    labels = tuple(clean_text(c["source_column"], "price column", limit=200) for c in columns)
    require(len(labels) in (6, 7) and labels[1:] == LABELS[1:len(labels)]
            and "рознич" in labels[0].lower(), "Check column mapping")
    require(all(c["currency"] == "RUB" and c["vat_mode"] == "included" and c["vat_rate"] == "22"
                and c["column_id"] is None and c["column_revision"] is None for c in columns), "Price metadata")
    return obj["effective_date"], obj["source_label"], "НДС включён 22%", labels, obj["rows"], obj["source_mode"] == "real_preflight"


def parse_table(raw, source):
    try:
        preview = False
        if source == CSV_SOURCE:
            stream = StringIO(raw.decode("utf-8-sig"), newline="")
            require(stream.readline().strip() == CSV_HEADER, "CSV columns")
            rows = []
            for row in csv.reader(stream, delimiter=";", strict=True):
                require(len(row) == 14 and len(rows) < 5000, "CSV shape")
                rows.append(dict(sku=row[6], name=row[0], category="", source_status="",
                                 prices=(), currency=row[13], price=row[12]))
            day, label, vat, labels = "", "", "", ()
        else:
            day, label, vat, labels, rows, *mode = workbook(raw) if source == "xlsx" else normalized(raw)
            preview = bool(mode and mode[0])
            require(date.fromisoformat(day).isoformat() == day and 0 < len(rows) <= 500, "Date or row count")
            width = len(labels)
            if width == 6:
                labels += ("D",)
            label = clean_text(label, "price source")
            vat = clean_text(vat, "VAT", optional=True)
        require(rows and all(isinstance(r, dict) and isinstance(r["sku"], str) for r in rows), "Invalid rows")
        counts = Counter(r["sku"].strip().casefold() for r in rows)
        offers, issues = [], []
        for i, row in enumerate(rows, 1):
            try:
                sku = clean_text(row["sku"], "SKU", limit=100)
                require(counts[sku.casefold()] == 1, "duplicate")
                name = clean_text(" ".join(row["name"].split()), "name")
                category = clean_text(row["category"], "category", optional=True)
                require(not any(v.startswith(("=", "+", "-", "@")) for v in (sku, name, category)), "Formula prefix")
                status = row["source_status"]
                if source == CSV_SOURCE:
                    require(row["currency"] == "RUB", "Currency")
                    prices = ()
                    price = money(re.sub(r"(\.\d{2})0+$", r"\1", row["price"]))
                    category = ""
                else:
                    require(status in ("LISTED", "DISCONTINUED") and isinstance(row["prices"], (list, tuple))
                            and len(row["prices"]) == width, "Status or price count")
                    prices = tuple(None if v is None or v == "" else money(str(v)) for v in row["prices"])
                    if width == 6:
                        prices += (None,)
                    price = prices[0]
                key = "sku-" + sha256(sku.casefold().encode()).hexdigest()
                offers.append(Offer(key, name, sku, "", category, price, "RUB", prices, status == "DISCONTINUED"))
            except (ValueError, TypeError, KeyError, AttributeError) as exc:
                issues.append((i, str(exc) if isinstance(exc, CatalogValidationError) else "Invalid row"))
        return Catalog(source, day, sha256(raw).hexdigest(), tuple(offers), tuple(issues), label, labels, vat, preview)
    except (BadZipFile, ValueError, TypeError, KeyError, AttributeError, IndexError, csv.Error, RecursionError, StopIteration, OSError, OverflowError) as exc:
        if isinstance(exc, CatalogValidationError):
            raise
        raise CatalogValidationError("Invalid catalog table") from exc
