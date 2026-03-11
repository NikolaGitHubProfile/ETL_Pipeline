"""Writes the updated settings table back to FTP atomically.

Local atomic write pattern:
    write to <path>.tmp_<timestamp> → os.replace() → final path

FTP atomic write pattern:
    upload to <remote>.tmp → ftp.rename() → <remote>

Both patterns ensure that consumers (e.g. commercialists with the file open)
never see a partially-written file.

User data preservation (Point 6):
    When an existing output file is found at the destination path, the writer
    reads any extra columns (not in SETTINGS_TABLE_COLUMNS) and extra sheets
    from that file, and carries them forward into the new output.  This means
    columns added by the commercialist between runs are never silently deleted.

    Edge cases:
    - First run (no base file): written from scratch — identical to old behaviour.
    - Extra column has same name as ETL column: treated as ETL-owned; user values
      are overwritten.  Documented as a known limitation.
    - Extra sheets other than "Postavke" / "Params": copied verbatim.
"""

import os
import re
from datetime import datetime
from pathlib import Path
from typing import Any

import openpyxl
import structlog

from ftp.client import FTPClient
from settings_table.merger import SETTINGS_TABLE_COLUMNS

# Characters illegal in XML 1.0 that openpyxl will silently embed, producing
# a file Excel cannot fully open ("we found a problem with some content").
# Keeps tab (0x09), LF (0x0A) and CR (0x0D) which are valid in XML strings.
_ILLEGAL_XML_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")

logger = structlog.get_logger(__name__)


def _sanitize(value: Any) -> Any:
    """Strip illegal XML 1.0 characters from string values and prevent formula injection.

    openpyxl embeds cell values verbatim into the sheet XML.  Control
    characters outside the allowed XML 1.0 set produce a file that Excel
    opens with "we found a problem with some content" and auto-repairs by
    dropping the offending cells.

    Additionally, openpyxl treats strings starting with '=' as Excel formulas.
    If the string is not a valid formula, Excel auto-repairs the file and logs
    a recovery error ("Removed Records: Formula from /xl/worksheets/sheet1.xml").
    Any leading '=' characters are stripped to prevent this.

    Non-string values (int, float, None, …) are returned unchanged.
    """
    if not isinstance(value, str):
        return value
    cleaned = _ILLEGAL_XML_RE.sub("", value)
    # openpyxl writes strings starting with '=' as formula cells; strip them.
    if cleaned.startswith("="):
        cleaned = cleaned.lstrip("=")
    return cleaned


class SettingsTableWriter:
    """Write an updated settings table to a local path and/or FTP atomically.

    Usage::

        writer = SettingsTableWriter(config)
        local_path = writer.write_local(rows, Path("data/out/msan_postavke.xlsx"))
        writer.upload_to_ftp(local_path, ftp_client)
    """

    def __init__(self, config: dict[str, Any]) -> None:
        """Initialise with a parsed supplier YAML config.

        Args:
            config: Full parsed YAML for one supplier. Must contain
                ``ftp_paths.postavke`` for FTP upload.
        """
        self.config = config
        self.supplier = config.get("supplier", "unknown")
        self.logger = structlog.get_logger(__name__).bind(supplier=self.supplier)

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def write_local(
        self,
        rows: list[dict[str, Any]],
        output_path: Path,
        params_rows: list[dict[str, Any]] | None = None,
    ) -> Path:
        """Write rows to an XLSX file atomically (temp → rename).

        When *params_rows* is provided (even as an empty list), a second sheet
        named "Params" is written so that the configuration sheet persists across
        every pipeline run.  When *params_rows* is None, the Params sheet is
        still written as an empty template whenever the supplier config contains
        ``dynamic_param`` transforms or a ``params_lookup`` section — ensuring
        the sheet is always present for suppliers that use this feature.

        If *output_path* already exists, extra user columns and extra sheets are
        extracted from it and merged back into the new file (load-modify-save).

        Args:
            rows: Settings-table rows as list of dicts (column-header keys).
            output_path: Desired final local path for the XLSX.
            params_rows: Rows from the Params sheet (may be empty list).
                Pass None only when the supplier does not use dynamic params at all.

        Returns:
            The final path (same as *output_path* after atomic rename).
        """
        effective_params = params_rows if params_rows is not None else (
            [] if self._has_dynamic_params() else None
        )

        # Extract user-added data from existing file before overwriting
        user_columns: dict[str, dict[str, Any]] = {}
        extra_sheets: list[tuple[str, list[Any]]] = []
        if output_path.exists():
            user_columns, extra_sheets = self._extract_user_data(output_path)

        output_path.parent.mkdir(parents=True, exist_ok=True)
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S%f")
        tmp_path = output_path.with_suffix(f".tmp_{timestamp}.xlsx")

        self.logger.info("settings_writer_write_start", output_path=str(output_path))
        self._write_xlsx(
            rows, tmp_path,
            params_rows=effective_params,
            user_columns=user_columns,
            extra_sheets=extra_sheets,
        )
        os.replace(tmp_path, output_path)
        self.logger.info("settings_writer_write_complete", output_path=str(output_path))
        return output_path

    def upload_to_ftp(self, local_path: Path, ftp_client: FTPClient) -> None:
        """Upload the local settings XLSX to FTP atomically.

        Args:
            local_path: The local file to upload (produced by write_local).
            ftp_client: An already-connected FTPClient instance.
        """
        remote_path: str = self.config["ftp_paths"]["postavke"]
        self.logger.info(
            "settings_writer_upload_start",
            local_path=str(local_path),
            remote_path=remote_path,
        )
        ftp_client.upload_atomic(local_path, remote_path)
        self.logger.info("settings_writer_upload_complete", remote_path=remote_path)

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    def _has_dynamic_params(self) -> bool:
        """Return True if the supplier config uses dynamic_param transforms or params_lookup."""
        if self.config.get("params_lookup"):
            return True
        # Legacy top-level transforms: section
        for steps in self.config.get("transforms", {}).values():
            for step in steps:
                if step.get("type") == "dynamic_param":
                    return True
        # Inline transforms inside field_mapping
        for field_def in self.config.get("field_mapping", {}).values():
            if isinstance(field_def, dict):
                for step in field_def.get("transforms", []):
                    if isinstance(step, dict) and step.get("type") == "dynamic_param":
                        return True
        return False

    def _extract_user_data(
        self, path: Path
    ) -> tuple[dict[str, dict[str, Any]], list[tuple[str, list[Any]]]]:
        """Read user-added columns and extra sheets from an existing XLSX file.

        User columns are any columns whose header is NOT in SETTINGS_TABLE_COLUMNS.
        They are keyed by ŠifraOriginal so they can be re-attached to the correct
        row in the new output.

        Extra sheets are any sheets other than "Postavke" and "Params".  They are
        stored as raw row lists (including headers) for verbatim copy.

        Args:
            path: Path to the existing settings XLSX.

        Returns:
            Tuple of:
            - user_columns: dict mapping ŠifraOriginal → {col_name: value, ...}
            - extra_sheets: list of (sheet_name, [[cell_values, ...], ...])
        """
        user_columns: dict[str, dict[str, Any]] = {}
        extra_sheets: list[tuple[str, list[Any]]] = []

        try:
            wb = openpyxl.load_workbook(str(path), read_only=True, data_only=True)
        except Exception as exc:
            self.logger.warning(
                "settings_writer_base_load_failed",
                path=str(path),
                error=str(exc),
            )
            return user_columns, extra_sheets

        etl_col_set = set(SETTINGS_TABLE_COLUMNS)

        for sheet_name in wb.sheetnames:
            ws = wb[sheet_name]

            if sheet_name in ("Postavke", "Params"):
                if sheet_name != "Postavke":
                    continue
                # Read extra user columns from Postavke
                rows_iter = ws.iter_rows(values_only=True)
                try:
                    headers = list(next(rows_iter))
                except StopIteration:
                    continue

                extra_col_indices: list[int] = [
                    i for i, h in enumerate(headers)
                    if h is not None and str(h) not in etl_col_set
                ]
                if not extra_col_indices:
                    continue

                key_idx = next(
                    (i for i, h in enumerate(headers) if str(h) == "ŠifraOriginal"),
                    None,
                )
                if key_idx is None:
                    continue

                for data_row in rows_iter:
                    key = str(data_row[key_idx]) if data_row[key_idx] is not None else ""
                    if not key:
                        continue
                    user_columns.setdefault(key, {})
                    for i in extra_col_indices:
                        col_name = str(headers[i])
                        user_columns[key][col_name] = data_row[i]
            else:
                # Non-ETL sheet — copy verbatim
                sheet_data = [
                    list(row) for row in ws.iter_rows(values_only=True)
                ]
                extra_sheets.append((sheet_name, sheet_data))

        wb.close()
        return user_columns, extra_sheets

    def _write_xlsx(
        self,
        rows: list[dict[str, Any]],
        path: Path,
        params_rows: list[dict[str, Any]] | None = None,
        user_columns: dict[str, dict[str, Any]] | None = None,
        extra_sheets: list[tuple[str, list[Any]]] | None = None,
    ) -> None:
        """Write rows to an XLSX file at *path*, preserving user data.

        The first sheet ("Postavke") contains the settings table data, with any
        user-added columns appended to the right of the ETL columns.  When
        *params_rows* is not None, a "Params" sheet is appended.  Extra sheets
        from the previous file are copied at the end.

        Args:
            rows: List of dicts to write (must all share the same keys).
            path: Destination path for the XLSX file.
            params_rows: Rows for the Params sheet, or None to skip it.
            user_columns: Dict of {ŠifraOriginal: {col: value}} for user extras.
            extra_sheets: List of (sheet_name, rows) for non-ETL sheets.
        """
        if user_columns is None:
            user_columns = {}
        if extra_sheets is None:
            extra_sheets = []

        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Postavke"

        if rows:
            all_keys = set().union(*(r.keys() for r in rows))
            extra_etl = [k for k in all_keys if k not in SETTINGS_TABLE_COLUMNS]
            etl_headers = [c for c in SETTINGS_TABLE_COLUMNS if c in all_keys] + sorted(extra_etl)

            # Determine user column names (union across all rows in base file)
            user_col_names: list[str] = []
            for col_dict in user_columns.values():
                for col in col_dict:
                    if col not in user_col_names:
                        user_col_names.append(col)

            headers = etl_headers + user_col_names
            ws.append(headers)

            for row in rows:
                key = str(row.get("ŠifraOriginal", ""))
                user_data = user_columns.get(key, {})
                etl_values = [row.get(h, "") for h in etl_headers]
                user_values = [user_data.get(col, "") for col in user_col_names]
                ws.append([_sanitize(v) for v in etl_values + user_values])

        if params_rows is not None:
            ps = wb.create_sheet("Params")
            ps.append(["Parametar", "Kategorija", "Brand", "Vrijednost"])
            for r in params_rows:
                ps.append([
                    _sanitize(r.get("Parametar", "")),
                    _sanitize(r.get("Kategorija", "")),
                    _sanitize(r.get("Brand", "")),
                    _sanitize(r.get("Vrijednost", "")),
                ])

        # Copy extra user-added sheets verbatim
        for sheet_name, sheet_data in extra_sheets:
            xs = wb.create_sheet(sheet_name)
            for data_row in sheet_data:
                xs.append([_sanitize(v) for v in data_row])

        wb.save(str(path))
        wb.close()
