"""Unit tests for fetchers/parsers.py.

Uses the existing fixture msan_feed.xml for parse_xml; creates small in-memory
fixtures written to tmp files for parse_json, parse_csv, and parse_xlsx.
"""

from __future__ import annotations

import csv
import io
import json
import os
import tempfile
from pathlib import Path

import openpyxl
import pytest

from fetchers.parsers import parse_csv, parse_file, parse_json, parse_xlsx, parse_xml

FIXTURE_XML = Path(__file__).parent.parent / "fixtures" / "msan_feed.xml"


# ===========================================================================
# parse_xml
# ===========================================================================


class TestParseXml:
    def test_row_count(self):
        rows = parse_xml(FIXTURE_XML, product_tag="Product")
        assert len(rows) == 5

    def test_product_id_field(self):
        rows = parse_xml(FIXTURE_XML, product_tag="Product")
        ids = [r["ProductID"] for r in rows]
        assert ids == ["MSN001", "MSN002", "MSN003", "MSN004", "MSN005"]

    def test_nested_price(self):
        rows = parse_xml(FIXTURE_XML, product_tag="Product")
        first = rows[0]
        assert isinstance(first["Price"], dict)
        assert first["Price"]["Net"] == "850.00"
        assert first["Price"]["Recommended"] == "1050.00"

    def test_repeated_image_tag_becomes_list(self):
        rows = parse_xml(FIXTURE_XML, product_tag="Product")
        # MSN001 has 2 images → Image is a list
        images = rows[0]["Images"]["Image"]
        assert isinstance(images, list)
        assert len(images) == 2

    def test_single_image_is_dict_not_list(self):
        rows = parse_xml(FIXTURE_XML, product_tag="Product")
        # MSN002 has 1 image → Image is a plain dict, not a list
        images = rows[1]["Images"]["Image"]
        assert isinstance(images, dict)

    def test_stock_fields(self):
        rows = parse_xml(FIXTURE_XML, product_tag="Product")
        assert rows[0]["Stock"]["Quantity"] == "15"
        assert rows[0]["Stock"]["DeliveryDays"] == "2"

    def test_leaf_values_are_strings(self):
        rows = parse_xml(FIXTURE_XML, product_tag="Product")
        assert isinstance(rows[0]["ProductName"], str)

    def test_default_product_tag(self):
        """Calling without explicit product_tag still works (default="Product")."""
        rows = parse_xml(FIXTURE_XML)
        assert len(rows) == 5

    def test_wrong_product_tag_returns_empty(self):
        rows = parse_xml(FIXTURE_XML, product_tag="NonExistent")
        assert rows == []


# ===========================================================================
# parse_json
# ===========================================================================


class TestParseJson:
    def _write_json(self, data, tmp_path: Path) -> Path:
        p = tmp_path / "feed.json"
        p.write_text(json.dumps(data), encoding="utf-8")
        return p

    def test_flat_list(self, tmp_path):
        data = [{"id": "1", "name": "A"}, {"id": "2", "name": "B"}]
        p = self._write_json(data, tmp_path)
        rows = parse_json(p)
        assert len(rows) == 2
        assert rows[0]["id"] == "1"

    def test_root_key_unwrap(self, tmp_path):
        data = {"products": [{"id": "X"}, {"id": "Y"}]}
        p = self._write_json(data, tmp_path)
        rows = parse_json(p, root_key="products")
        assert len(rows) == 2
        assert rows[1]["id"] == "Y"

    def test_no_root_key_on_dict_raises(self, tmp_path):
        data = {"products": [{"id": "X"}]}
        p = self._write_json(data, tmp_path)
        with pytest.raises((ValueError, TypeError, KeyError)):
            parse_json(p)  # top-level dict, no root_key

    def test_empty_list(self, tmp_path):
        p = self._write_json([], tmp_path)
        assert parse_json(p) == []


# ===========================================================================
# parse_csv
# ===========================================================================


class TestParseCsv:
    def _write_csv(self, rows: list[dict], tmp_path: Path, delimiter: str = ",") -> Path:
        p = tmp_path / "feed.csv"
        if rows:
            with open(p, "w", newline="", encoding="utf-8") as fh:
                writer = csv.DictWriter(fh, fieldnames=list(rows[0].keys()), delimiter=delimiter)
                writer.writeheader()
                writer.writerows(rows)
        return p

    def test_basic_rows(self, tmp_path):
        data = [{"id": "1", "name": "Alpha"}, {"id": "2", "name": "Beta"}]
        p = self._write_csv(data, tmp_path)
        rows = parse_csv(p)
        assert len(rows) == 2
        assert rows[0]["name"] == "Alpha"

    def test_semicolon_delimiter(self, tmp_path):
        data = [{"id": "1", "price": "9.99"}]
        p = self._write_csv(data, tmp_path, delimiter=";")
        rows = parse_csv(p, delimiter=";")
        assert rows[0]["price"] == "9.99"

    def test_empty_file_returns_empty(self, tmp_path):
        p = tmp_path / "empty.csv"
        p.write_text("id,name\n", encoding="utf-8")  # header only
        rows = parse_csv(p)
        assert rows == []


# ===========================================================================
# parse_xlsx
# ===========================================================================


class TestParseXlsx:
    def _write_xlsx(self, rows: list[dict], tmp_path: Path) -> Path:
        p = tmp_path / "feed.xlsx"
        wb = openpyxl.Workbook()
        ws = wb.active
        if rows:
            ws.append(list(rows[0].keys()))
            for row in rows:
                ws.append(list(row.values()))
        wb.save(str(p))
        return p

    def test_basic_rows(self, tmp_path):
        data = [{"id": "1", "name": "Alpha"}, {"id": "2", "name": "Beta"}]
        p = self._write_xlsx(data, tmp_path)
        rows = parse_xlsx(p)
        assert len(rows) == 2
        assert rows[1]["name"] == "Beta"

    def test_empty_trailing_rows_skipped(self, tmp_path):
        p = tmp_path / "trailing.xlsx"
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.append(["id", "name"])
        ws.append(["1", "Alpha"])
        ws.append([None, None])  # trailing empty row
        wb.save(str(p))
        rows = parse_xlsx(p)
        assert len(rows) == 1

    def test_no_data_rows(self, tmp_path):
        p = tmp_path / "header_only.xlsx"
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.append(["id", "name"])
        wb.save(str(p))
        rows = parse_xlsx(p)
        assert rows == []


# ===========================================================================
# parse_file dispatcher
# ===========================================================================


class TestParseFile:
    def test_dispatches_xml(self, tmp_path):
        src_cfg = {"format": "xml", "product_tag": "Product"}
        rows = parse_file(FIXTURE_XML, src_cfg)
        assert len(rows) == 5

    def test_dispatches_json(self, tmp_path):
        data = [{"id": "1"}]
        p = tmp_path / "f.json"
        p.write_text(json.dumps(data), encoding="utf-8")
        rows = parse_file(p, {"format": "json"})
        assert rows == data

    def test_dispatches_csv(self, tmp_path):
        p = tmp_path / "f.csv"
        p.write_text("id,name\n1,A\n", encoding="utf-8")
        rows = parse_file(p, {"format": "csv"})
        assert rows == [{"id": "1", "name": "A"}]

    def test_dispatches_xlsx(self, tmp_path):
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.append(["id"])
        ws.append(["42"])
        p = tmp_path / "f.xlsx"
        wb.save(str(p))
        rows = parse_file(p, {"format": "xlsx"})
        assert rows == [{"id": "42"}]

    def test_unknown_format_raises(self, tmp_path):
        p = tmp_path / "f.parquet"
        p.write_bytes(b"fake")
        with pytest.raises(ValueError, match="Unsupported feed format"):
            parse_file(p, {"format": "parquet"})
