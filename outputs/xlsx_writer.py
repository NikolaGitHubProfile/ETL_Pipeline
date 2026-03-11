"""Generates the final XLSX output file from locked rows in the settings table.

Takes the full settings table after merge and produces the upload-ready XLSX:
  - Keeps only rows where ZakljucajArtikl == 'x' (or 'X')
  - Copies only columns from "Šifra" onward (strips ŠifraOriginal + all Zakljucaj* columns)
  - Writes atomically: temp file → os.replace() locally, then FTP upload_atomic()

The resulting file is what gets uploaded to FTP as e.g. msan.xlsx and consumed
by the ekupi.hr platform.

Performance note: filtering and column selection use Polars vectorised operations;
``df.write_excel()`` (backed by xlsxwriter) writes the final XLSX roughly
10–20× faster than an openpyxl row-by-row loop for large locked-row sets.
"""

import os
from datetime import datetime
from pathlib import Path
from typing import Any

import polars as pl
import structlog

from ftp.client import FTPClient

logger = structlog.get_logger(__name__)

# Lock column that marks a product as selected for listing
LOCK_ARTICLE_COL = "ZakljucajArtikl"

# First column to include in the output (everything before it is stripped)
OUTPUT_START_COL = "Šifra"

# Column prefixes/names that are always excluded from the output sheet
_EXCLUDED_PREFIXES = ("Zakljucaj",)
_EXCLUDED_EXACT = {"ŠifraOriginal"}


class FinalXlsxWriter:
    """Filter locked rows and write the final supplier XLSX.

    Usage::

        writer = FinalXlsxWriter(config)
        local_path = writer.write_local(settings_rows, Path("data/out/msan.xlsx"))
        writer.upload_to_ftp(local_path, ftp_client)
    """

    def __init__(self, config: dict[str, Any]) -> None:
        """Initialise with a parsed supplier YAML config.

        Args:
            config: Full parsed YAML for one supplier. Must contain
                ``ftp_paths.output`` for FTP upload.
        """
        self.config = config
        self.supplier = config.get("supplier", "unknown")
        self.logger = structlog.get_logger(__name__).bind(supplier=self.supplier)

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def write_local(self, settings_rows: list[dict[str, Any]], output_path: Path) -> Path:
        """Filter and write the final XLSX to a local path atomically.

        Args:
            settings_rows: Full settings table after merge (all rows, all cols).
            output_path: Desired final local path for the output XLSX.

        Returns:
            The final path (same as *output_path* after atomic rename).
        """
        if not settings_rows:
            self.logger.warning("final_xlsx_write_empty", output_path=str(output_path))
            # Still create the file so upload_to_ftp can open it.
            output_path.parent.mkdir(parents=True, exist_ok=True)
            pl.DataFrame().write_excel(output_path)
            return output_path

        df = pl.DataFrame(settings_rows)
        locked_df = self._filter_locked(df)
        out_cols = self._output_columns(locked_df)
        stripped_df = locked_df.select(out_cols) if out_cols else locked_df.clear()

        self.logger.info(
            "final_xlsx_write_start",
            locked_row_count=locked_df.height,
            output_path=str(output_path),
        )

        output_path.parent.mkdir(parents=True, exist_ok=True)
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S%f")
        tmp_path = output_path.with_suffix(f".tmp_{timestamp}.xlsx")

        stripped_df.write_excel(tmp_path)
        os.replace(tmp_path, output_path)

        self.logger.info("final_xlsx_write_complete", output_path=str(output_path))
        return output_path

    def upload_to_ftp(self, local_path: Path, ftp_client: FTPClient) -> None:
        """Upload the local final XLSX to FTP atomically.

        Args:
            local_path: The local file produced by write_local().
            ftp_client: An already-connected FTPClient instance.
        """
        remote_path: str = self.config["ftp_paths"]["output"]
        self.logger.info(
            "final_xlsx_upload_start",
            local_path=str(local_path),
            remote_path=remote_path,
        )
        ftp_client.upload_atomic(local_path, remote_path)
        self.logger.info("final_xlsx_upload_complete", remote_path=remote_path)

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    def _filter_locked(self, df: pl.DataFrame) -> pl.DataFrame:
        """Keep only rows where ZakljucajArtikl is 'x' or 'X'.

        Args:
            df: Full settings table as a Polars DataFrame.

        Returns:
            Subset of rows selected for output.
        """
        if LOCK_ARTICLE_COL not in df.columns:
            self.logger.warning("lock_column_missing", column=LOCK_ARTICLE_COL)
            return df.clear()

        return df.filter(
            pl.col(LOCK_ARTICLE_COL)
            .cast(pl.String)
            .fill_null("")
            .str.to_lowercase()
            .str.strip_chars()
            == "x"
        )

    def _output_columns(self, df: pl.DataFrame) -> list[str]:
        """Determine the ordered list of columns to include in the output.

        Starts from OUTPUT_START_COL ("Šifra") and excludes ŠifraOriginal and
        all Zakljucaj* columns.  Column order mirrors the settings table layout.

        Args:
            df: Filtered (locked-only) DataFrame; only its column names are used.

        Returns:
            Ordered list of column names for the output XLSX.
        """
        all_cols = df.columns

        try:
            start_idx = all_cols.index(OUTPUT_START_COL)
        except ValueError:
            start_idx = 0

        return [
            col for col in all_cols[start_idx:]
            if col not in _EXCLUDED_EXACT
            and not any(col.startswith(prefix) for prefix in _EXCLUDED_PREFIXES)
        ]
