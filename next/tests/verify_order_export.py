"""Independent parser for files emitted by the synthetic OrderExportController."""
import csv
import json
import sys
from pathlib import Path

import openpyxl

HEADER = ("id", "status", "created", "total_kopeks")


def read_csv(path):
    with path.open(encoding="utf-8", newline="") as stream:
        return [tuple(row) for row in csv.reader(stream, strict=True)]


def read_xlsx(path):
    workbook = openpyxl.load_workbook(path, data_only=False, read_only=True, keep_links=False)
    try:
        assert workbook.sheetnames == ["Orders"]
        rows = []
        for row in workbook.active.iter_rows():
            assert all(cell.data_type == "s" for cell in row), "XLSX cells must be literal strings"
            rows.append(tuple(cell.value for cell in row))
        return rows
    finally:
        workbook.close()


def by_id(rows):
    assert rows[0] == HEADER
    assert all(len(row) == len(HEADER) for row in rows), "Unexpected exported columns"
    records = {row[0]: row[1:] for row in rows[1:]}
    assert len(records) == len(rows) - 1, "Unexpected repeated ID"
    return records


def verify(directory):
    expected = json.loads((directory / "expected.json").read_text(encoding="utf-8"))
    csv_path, xlsx_path = directory / "orders.csv", directory / "orders.xlsx"
    csv_rows, xlsx_rows = by_id(read_csv(csv_path)), by_id(read_xlsx(xlsx_path))
    assert csv_rows.keys() == xlsx_rows.keys()
    assert expected["visible_id"] in csv_rows
    assert not set(expected["hidden_ids"]) & csv_rows.keys(), "Foreign object included in export"
    for record in expected["fixtures"]:
        key = record["id"]
        assert csv_rows[key] == (record["csv_status"], record["created"], record["total"])
        assert xlsx_rows[key] == (record["status"], record["created"], record["total"])
    for rows in (csv_rows, xlsx_rows):
        assert all(expected["hidden_value"] not in cell for row in rows.values() for cell in row)
    print(f"CSV and openpyxl accepted {len(expected['fixtures'])} literal-field cases. XLSX has no formulas.")


if __name__ == "__main__":
    verify(Path(sys.argv[1]))
