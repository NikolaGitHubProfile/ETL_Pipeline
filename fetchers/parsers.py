"""Format parsers: XML, JSON, CSV, XLSX.

All parsers return ``list[dict[str, Any]]`` using supplier field names.
The ``parse_file`` dispatcher selects the right parser from ``source_config["format"]``.
"""

from __future__ import annotations

import csv
import json
import re
from io import BytesIO
from pathlib import Path
from typing import Any

import openpyxl
import structlog
from lxml import etree

logger = structlog.get_logger(__name__)


# ---------------------------------------------------------------------------
# Public parsers
# ---------------------------------------------------------------------------


def parse_xml(
    path: Path,
    product_tag: str = "Product",
    encoding: str | None = None,
) -> list[dict[str, Any]]:
    """Parse an XML feed using lxml iterparse (streaming, memory-efficient).

    Processes one element at a time and immediately discards it from memory.
    Suitable for feeds > 50 MB.

    Args:
        path: Local path to the XML file.
        product_tag: XML tag name that marks each product record (e.g. "Product").
        encoding: Optional encoding override (e.g. ``"windows-1250"``). When set,
            the raw bytes are decoded with this encoding, re-encoded to UTF-8, and
            the XML prolog declaration is normalised to UTF-8 before parsing.
            If omitted, lxml reads the encoding from the XML declaration as usual.

    Returns:
        List of product dicts with supplier field names.
    """
    products: list[dict[str, Any]] = []
    source: str | BytesIO = str(path)
    raw = path.read_bytes()

    if encoding:
        # Decode with the specified encoding, re-encode to UTF-8, fix the prolog.
        decoded = raw.decode(encoding)
        normalised = re.sub(
            r'encoding=["\'][^"\']*["\']', 'encoding="UTF-8"', decoded, count=1, flags=re.IGNORECASE
        )
        source = BytesIO(normalised.encode("utf-8"))
    else:
        # Some feeds (e.g. Würth) declare encoding="UTF-16" in the XML prolog but
        # are actually UTF-8.  A UTF-16 BOM (\xff\xfe or \xfe\xff) would be present
        # if the file were truly UTF-16 — if there is no BOM we fix the declaration.
        if not (raw[:2] in (b"\xff\xfe", b"\xfe\xff")):
            fixed = re.sub(
                rb'encoding=["\']UTF-16["\']', b'encoding="UTF-8"', raw, count=1, flags=re.IGNORECASE
            )
            if fixed != raw:
                source = BytesIO(fixed)

    context = etree.iterparse(source, events=("end",), tag=product_tag)

    for _event, el in context:
        products.append(_parse_element(el))
        # Free memory: discard this element and already-processed siblings
        el.clear()
        while el.getprevious() is not None:
            parent = el.getparent()
            if parent is not None:
                del parent[0]

    logger.debug("parse_xml_done", path=str(path), product_tag=product_tag, row_count=len(products))
    return products


def parse_json(
    path: Path,
    root_key: str | None = None,
    encoding: str = "utf-8",
) -> list[dict[str, Any]]:
    """Parse a JSON feed file.

    Args:
        path: Local path to the JSON file.
        root_key: Optional key to unwrap from the top-level object,
            e.g. ``"products"`` when the response is ``{"products": [...]}``.
        encoding: File encoding (default UTF-8 per JSON spec).

    Returns:
        List of product dicts with supplier field names.
    """
    with open(path, encoding=encoding) as fh:
        data = json.load(fh)

    if root_key is not None:
        data = data[root_key]

    if not isinstance(data, list):
        raise ValueError(f"Expected a JSON list after unwrapping root_key={root_key!r}, got {type(data).__name__}")

    logger.debug("parse_json_done", path=str(path), root_key=root_key, row_count=len(data))
    return data


def parse_csv(
    path: Path,
    delimiter: str = ",",
    encoding: str = "utf-8",
) -> list[dict[str, Any]]:
    """Parse a CSV feed file using the standard csv.DictReader.

    Args:
        path: Local path to the CSV file.
        delimiter: Field separator (default comma).
        encoding: File encoding (default UTF-8).

    Returns:
        List of product dicts with supplier field names.
    """
    with open(path, encoding=encoding, newline="") as fh:
        reader = csv.DictReader(fh, delimiter=delimiter)
        rows = list(reader)

    logger.debug("parse_csv_done", path=str(path), delimiter=delimiter, row_count=len(rows))
    return rows


def parse_xlsx(path: Path, sheet: int = 0) -> list[dict[str, Any]]:
    """Parse an XLSX feed file using openpyxl in read-only mode.

    The first row is treated as the header. Empty cells become empty strings.
    Trailing fully-empty rows are skipped.

    Args:
        path: Local path to the XLSX file.
        sheet: Sheet index (0-based, default 0 = first sheet).

    Returns:
        List of product dicts with supplier field names.
    """
    wb = openpyxl.load_workbook(str(path), read_only=True, data_only=True)
    ws = wb.worksheets[sheet]

    rows: list[dict[str, Any]] = []
    header: list[str] = []

    for i, row in enumerate(ws.iter_rows(values_only=True)):
        if i == 0:
            header = [str(cell) if cell is not None else "" for cell in row]
            continue
        values = [cell if cell is not None else "" for cell in row]
        if all(v == "" for v in values):
            continue
        rows.append(dict(zip(header, values)))

    wb.close()
    logger.debug("parse_xlsx_done", path=str(path), sheet=sheet, row_count=len(rows))
    return rows


def parse_file(path: Path, source_config: dict[str, Any]) -> list[dict[str, Any]]:
    """Dispatch to the correct parser based on ``source_config["format"]``.

    Optional keys read from source_config:
        - ``product_tag`` (xml): XML element tag per product record
        - ``encoding`` (xml, json, csv): file encoding override
        - ``json_root_key`` (json): key to unwrap in top-level JSON object
        - ``delimiter`` (csv): field separator character
        - ``sheet`` (xlsx): 0-based sheet index

    Args:
        path: Local path to the downloaded feed file.
        source_config: The ``source`` section of the supplier YAML config.

    Returns:
        List of product dicts with supplier field names.

    Raises:
        ValueError: If the format is not one of xml | json | csv | xlsx.
    """
    fmt = source_config.get("format", "").lower()

    if fmt == "xml":
        return parse_xml(
            path,
            product_tag=source_config.get("product_tag", "Product"),
            encoding=source_config.get("encoding"),
        )
    if fmt == "json":
        return parse_json(
            path,
            root_key=source_config.get("json_root_key"),
            encoding=source_config.get("encoding", "utf-8"),
        )
    if fmt == "csv":
        return parse_csv(
            path,
            delimiter=source_config.get("delimiter", ","),
            encoding=source_config.get("encoding", "utf-8"),
        )
    if fmt == "xlsx":
        return parse_xlsx(path, sheet=source_config.get("sheet", 0))

    raise ValueError(f"Unsupported feed format: {fmt!r}. Expected one of: xml, json, csv, xlsx.")


# ---------------------------------------------------------------------------
# Private helpers
# ---------------------------------------------------------------------------


def _parse_element(el: etree._Element) -> dict[str, Any] | str:
    """Recursively convert an lxml element into a nested dict or plain string.

    - Leaf element (no children): returns el.text or empty string.
    - Element with children: groups children by tag name.
      If a tag appears more than once (e.g. <Image>), its values are
      collected into a list automatically.

    Example output for a <Product> element::

        {
            "ProductID": "MSN001",
            "Price": {"Net": "850.00", "Recommended": "1050.00"},
            "Images": [{"URL": "https://..."}, {"URL": "https://..."}],
        }

    Args:
        el: The lxml element to convert.

    Returns:
        A nested dict for elements with children, or a plain string for leaves.
    """
    children = list(el)
    if not children:
        return el.text or ""

    grouped: dict[str, Any] = {}
    for child in children:
        parsed = _parse_element(child)
        tag = child.tag
        if tag in grouped:
            existing = grouped[tag]
            if isinstance(existing, list):
                existing.append(parsed)
            else:
                grouped[tag] = [existing, parsed]
        else:
            grouped[tag] = parsed

    return grouped
