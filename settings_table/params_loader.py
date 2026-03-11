"""Loads the optional Params sheet from a supplier's postavke.xlsx.

The Params sheet allows commercialists to configure per-supplier (and
optionally per-category or per-brand) transform parameters directly in
the spreadsheet, without touching YAML configs or code.

Sheet format (second sheet, name "Params"):
    | Parametar         | Kategorija | Brand | Vrijednost |
    |-------------------|------------|-------|------------|
    | rabat_nabavna     |            |       | 5          |  <- supplier default
    | rabat_nabavna     | Igračke    |       | 8          |  <- category override
    | rabat_nabavna     |            | LEGO  | 10         |  <- brand override

Empty Kategorija + empty Brand = supplier-wide default.
Priority: brand+kategorija > brand > kategorija > default.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import openpyxl
import structlog

logger = structlog.get_logger(__name__)


class ParamsLoader:
    """Read the 'Params' sheet from a postavke.xlsx file.

    Returns [] if the sheet does not exist — backwards-compatible with
    suppliers that have not yet added a Params sheet.

    Usage (local / dry-run)::

        loader = ParamsLoader()
        params = loader.load_from_local(Path("data/apollo_postavke.xlsx"))

    Usage (FTP)::

        params = loader.load_from_ftp(ftp_client, "/apollo/apollo_postavke.xlsx")
    """

    SHEET_NAME = "Params"
    REQUIRED_COLS = {"Parametar", "Kategorija", "Brand", "Vrijednost"}

    def load_from_local(self, path: Path) -> list[dict[str, Any]]:
        """Read the Params sheet from a local postavke.xlsx.

        Args:
            path: Path to the local .xlsx file.

        Returns:
            List of row dicts with keys Parametar/Kategorija/Brand/Vrijednost,
            or [] if the Params sheet does not exist.
        """
        wb = openpyxl.load_workbook(str(path), read_only=True, data_only=True)
        if self.SHEET_NAME not in wb.sheetnames:
            wb.close()
            logger.debug("params_sheet_missing", path=str(path))
            return []
        ws = wb[self.SHEET_NAME]
        rows = self._parse_sheet(ws)
        wb.close()
        logger.info("params_loaded", path=str(path), row_count=len(rows))
        return rows

    def load_from_ftp(
        self,
        ftp_client: Any,
        remote_path: str,
        local_cache_dir: Path = Path("data/raw"),
    ) -> list[dict[str, Any]]:
        """Download postavke.xlsx from FTP and read its Params sheet.

        Downloads to a temp file, reads, then deletes — no stale copies kept.

        Args:
            ftp_client: A connected FTPClient instance.
            remote_path: Remote path to the postavke.xlsx file.
            local_cache_dir: Local directory for the temporary download.

        Returns:
            List of row dicts, or [] if the Params sheet does not exist.
        """
        local_cache_dir.mkdir(parents=True, exist_ok=True)
        tmp = local_cache_dir / "_params_tmp.xlsx"
        try:
            ftp_client.download(remote_path, tmp)
            return self.load_from_local(tmp)
        finally:
            if tmp.exists():
                tmp.unlink()

    def _parse_sheet(self, ws: Any) -> list[dict[str, Any]]:
        """Parse header + data rows from the Params worksheet.

        The first row is treated as the header. Fully-empty rows are skipped.
        Missing cells become empty strings.

        Args:
            ws: An openpyxl worksheet object (active Params sheet).

        Returns:
            List of dicts keyed by header column names.
        """
        header: list[str] = []
        rows: list[dict[str, Any]] = []

        for i, row in enumerate(ws.iter_rows(values_only=True)):
            if i == 0:
                header = [str(c) if c is not None else "" for c in row]
                continue
            values = [c if c is not None else "" for c in row]
            if all(v == "" for v in values):
                continue
            rows.append(dict(zip(header, values)))

        return rows
