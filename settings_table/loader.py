"""Loads the per-supplier postavke.xlsx settings table from FTP or local disk.

Supports two load modes:
- FTP mode (default): downloads from the remote path defined in the supplier YAML,
  then reads with openpyxl.
- Local mode: reads directly from a local path (useful for dry-runs and tests).

The settings table is returned as a list of dicts, one per row, keyed by the
exact column header strings from the XLSX file.  Missing cells become empty strings.
"""

from pathlib import Path
from typing import Any

import openpyxl
import structlog

from ftp.client import FTPClient

logger = structlog.get_logger(__name__)


class SettingsTableLoader:
    """Load a supplier's postavke.xlsx from FTP or a local path.

    Usage (FTP)::

        loader = SettingsTableLoader(config)
        rows = loader.load_from_ftp(ftp_client)

    Usage (local / dry-run)::

        rows = loader.load_from_local(Path("data/fixtures/msan_postavke.xlsx"))
    """

    def __init__(self, config: dict[str, Any]) -> None:
        """Initialise with a parsed supplier YAML config.

        Args:
            config: Full parsed YAML for one supplier.  Must contain
                ``ftp_paths.postavke`` for FTP mode.
        """
        self.config = config
        self.supplier = config.get("supplier", "unknown")
        self.logger = structlog.get_logger(__name__).bind(supplier=self.supplier)

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def load_from_ftp(self, ftp_client: FTPClient, local_cache_dir: Path = Path("data/raw")) -> list[dict[str, Any]]:
        """Download the settings XLSX from FTP and return its rows.

        The file is downloaded to *local_cache_dir* under a temp name, read into
        memory, then deleted — we never keep stale local copies.

        Args:
            ftp_client: An already-connected FTPClient instance.
            local_cache_dir: Directory to use for the temporary download.

        Returns:
            List of row dicts with column-header keys.
        """
        remote_path: str = self.config["ftp_paths"]["postavke"]
        local_cache_dir.mkdir(parents=True, exist_ok=True)
        tmp_local = local_cache_dir / f"{self.supplier}_postavke_tmp.xlsx"

        self.logger.info("settings_loader_download_start", remote_path=remote_path)
        try:
            ftp_client.download(remote_path, tmp_local)
            rows = self._read_xlsx(tmp_local)
        finally:
            if tmp_local.exists():
                tmp_local.unlink()

        self.logger.info("settings_loader_loaded", row_count=len(rows))
        return rows

    def load_from_local(self, path: Path) -> list[dict[str, Any]]:
        """Read the settings XLSX directly from a local file.

        Args:
            path: Path to the local .xlsx file.

        Returns:
            List of row dicts with column-header keys.
        """
        self.logger.info("settings_loader_local", path=str(path))
        rows = self._read_xlsx(path)
        self.logger.info("settings_loader_loaded", row_count=len(rows))
        return rows

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    def _read_xlsx(self, path: Path) -> list[dict[str, Any]]:
        """Parse an XLSX file and return rows as a list of dicts.

        The first row is treated as the header. Empty cells become empty strings.
        Rows where every cell is empty are skipped (trailing blank rows from Excel).

        Args:
            path: Path to the .xlsx file to read.

        Returns:
            List of dicts, one per data row.
        """
        wb = openpyxl.load_workbook(str(path), read_only=True, data_only=True)
        # Use the first sheet that is not the "Params" configuration sheet.
        # wb.active would return whichever sheet was last selected when the file was
        # saved in Excel — if Params was active, the merger would receive wrong data.
        ws = next(
            (s for s in wb.worksheets if s.title != "Params"),
            wb.worksheets[0],
        )
        rows: list[dict[str, Any]] = []

        header: list[str] = []
        for i, row in enumerate(ws.iter_rows(values_only=True)):
            if i == 0:
                header = [str(cell) if cell is not None else "" for cell in row]
                continue

            values = [cell if cell is not None else "" for cell in row]

            # Skip fully-empty trailing rows
            if all(v == "" for v in values):
                continue

            rows.append(dict(zip(header, values)))

        wb.close()
        return rows
