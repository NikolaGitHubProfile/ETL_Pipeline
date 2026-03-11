"""Row-level validation rules and error reporting for the ETL pipeline.

Validates transformed rows (internal field names) before they are merged into
the settings table.  Invalid rows are collected and logged; they do NOT stop
the pipeline unless more than 10 % of all rows are invalid, in which case the
pipeline aborts to prevent mass corruption of the settings table.

Error log is written to: logs/<supplier>_errors_YYYYMMDD_HHMMSS.csv

Performance note: ``validate()`` uses a Polars boolean mask to identify
invalid rows in a single vectorised pass over all rows.  The slower Python
per-field validators are called only for the (typically very small) invalid
subset, keeping the happy-path cost near zero for 60 000+ row feeds.
"""

from __future__ import annotations

import csv
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import polars as pl
import structlog

logger = structlog.get_logger(__name__)

# Abort threshold: if the invalid-row ratio exceeds this, raise PipelineAborted.
ABORT_THRESHOLD = 0.10


class ValidationError:
    """A single field-level validation failure."""

    __slots__ = ("supplier", "sifra_original", "field", "rule", "value", "timestamp")

    def __init__(
        self,
        supplier: str,
        sifra_original: str,
        field: str,
        rule: str,
        value: Any,
    ) -> None:
        self.supplier = supplier
        self.sifra_original = sifra_original
        self.field = field
        self.rule = rule
        self.value = value
        self.timestamp = datetime.now().isoformat()


class PipelineAborted(RuntimeError):
    """Raised when the invalid-row ratio exceeds ABORT_THRESHOLD."""


# ---------------------------------------------------------------------------
# Individual field rules  (still used for detailed per-field error reporting)
# ---------------------------------------------------------------------------

def _check_sifra_original(value: Any) -> str | None:
    """Must not be null or empty."""
    if value is None or str(value).strip() == "":
        return "not_null_or_empty"
    return None


def _check_naziv(value: Any) -> str | None:
    """String, length 2–500."""
    s = str(value) if value is not None else ""
    if not (2 <= len(s) <= 500):
        return "length_2_500"
    return None


def _check_nabavna_cijena(value: Any) -> str | None:
    """Number > 0. Accepts both dot and comma as decimal separator."""
    try:
        if float(str(value).replace(",", ".")) > 0:
            return None
    except (TypeError, ValueError):
        pass
    return "number_gt_0"


def _check_preporucena_cijena(value: Any) -> str | None:
    """Number >= 0. Accepts both dot and comma as decimal separator."""
    try:
        if float(str(value).replace(",", ".")) >= 0:
            return None
    except (TypeError, ValueError):
        pass
    return "number_gte_0"


def _check_kolicina(value: Any) -> str | None:
    """Integer >= 0."""
    try:
        v = float(value)
        if v >= 0 and v == int(v):
            return None
    except (TypeError, ValueError):
        pass
    return "integer_gte_0"


def _check_ean(value: Any) -> str | None:
    """Null or string of 8–14 characters."""
    if value is None or str(value).strip() == "":
        return None
    s = str(value).strip()
    if 8 <= len(s) <= 14:
        return None
    return "null_or_length_8_14"


# Maps internal field name → validator function
_VALIDATORS: dict[str, Any] = {
    "sifra_original":  _check_sifra_original,
    "naziv":           _check_naziv,
    "nabavna_cijena":  _check_nabavna_cijena,
    "preporucena_cijena":     _check_preporucena_cijena,
    "kolicina":        _check_kolicina,
    "ean":             _check_ean,
}


# ---------------------------------------------------------------------------
# Public validator
# ---------------------------------------------------------------------------

class RowValidator:
    """Validate a list of transformed rows and separate valid from invalid.

    Usage::

        validator = RowValidator(supplier="msan")
        valid_rows, error_log_path = validator.validate(rows)
    """

    def __init__(self, supplier: str, log_dir: Path | None = None, country: str | None = None) -> None:
        """Initialise for a specific supplier.

        Logs are written to logs/<country>/<supplier>/ when country is provided,
        or logs/<supplier>/ for backward-compatible callers.  Older logs are
        pruned automatically after each run.

        Args:
            supplier: Supplier identifier used in error log filenames.
            log_dir: Override the default log directory.
            country: Country code (e.g. "hr").  Used to scope the log directory.
        """
        self.supplier = supplier
        if log_dir is not None:
            self.log_dir = log_dir
        elif country:
            self.log_dir = Path("logs") / country / supplier
        else:
            self.log_dir = Path("logs") / supplier
        self.logger = structlog.get_logger(__name__).bind(supplier=supplier)

    def validate(self, rows: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], Path | None]:
        """Validate all rows; write an error log if any are invalid.

        A Polars boolean mask identifies invalid rows in one vectorised pass.
        Python per-field validators run only on the (typically small) invalid
        subset to generate detailed error entries for the CSV log.

        Rows with at least one validation failure are excluded from the returned
        valid list.  If the invalid fraction exceeds ABORT_THRESHOLD the method
        raises PipelineAborted before writing any output.

        Args:
            rows: Transformed rows with internal field names.

        Returns:
            Tuple of (valid_rows, error_log_path).  error_log_path is None when
            there are no errors.

        Raises:
            PipelineAborted: When more than 10 % of rows are invalid.
        """
        if not rows:
            return [], None

        df = pl.DataFrame(rows)
        error_mask = self._build_error_mask(df)

        invalid_df = df.filter(error_mask)
        valid_df = df.filter(~error_mask)

        invalid_count = invalid_df.height
        ratio = invalid_count / len(rows)

        self.logger.info(
            "validation_complete",
            rows_total=len(rows),
            rows_valid=valid_df.height,
            rows_invalid=invalid_count,
            invalid_ratio=round(ratio, 4),
        )

        # Generate detailed per-field errors for ALL invalid rows (even if aborting)
        errors: list[ValidationError] = []
        for row in invalid_df.to_dicts():
            errors.extend(self._validate_row(row))

        # Always write CSV if there are errors — even when about to abort
        log_path: Path | None = None
        if errors:
            log_path = self._write_error_log(errors)

        if ratio > ABORT_THRESHOLD:
            from collections import Counter
            field_counts = Counter(e.field for e in errors)
            self.logger.error(
                "pipeline_aborted_validation",
                invalid_count=invalid_count,
                ratio=round(ratio, 4),
                error_log=str(log_path) if log_path else None,
                fields_failing=dict(field_counts.most_common()),
            )
            msg = (
                f"[{self.supplier}] Validation aborted: {invalid_count}/{len(rows)} rows invalid "
                f"({ratio:.1%} > {ABORT_THRESHOLD:.0%} threshold). "
                f"Details: {log_path}"
            )
            raise PipelineAborted(msg)

        return valid_df.to_dicts(), log_path

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    def _build_error_mask(self, df: pl.DataFrame) -> pl.Expr:
        """Build a boolean Polars expression that is True for invalid rows.

        Each rule maps to one vectorised column expression; they are combined
        with OR so a single invalid field marks the whole row as invalid.

        Args:
            df: DataFrame of transformed rows (all rows, all columns).

        Returns:
            A Polars expression evaluating to a boolean Series where True
            means the row has at least one validation failure.
        """
        masks: list[pl.Expr] = []

        if "sifra_original" in df.columns:
            col = pl.col("sifra_original").cast(pl.String).fill_null("").str.strip_chars()
            masks.append(col.str.len_chars() == 0)

        if "naziv" in df.columns:
            col = pl.col("naziv").cast(pl.String).fill_null("")
            masks.append(col.str.len_chars().is_between(2, 500).not_())

        if "nabavna_cijena" in df.columns:
            v = (
                pl.col("nabavna_cijena").cast(pl.String, strict=False)
                .str.replace(",", ".", literal=True)
                .cast(pl.Float64, strict=False)
            )
            masks.append(v.is_null() | (v <= 0))

        if "preporucena_cijena" in df.columns:
            v = (
                pl.col("preporucena_cijena").cast(pl.String, strict=False)
                .str.replace(",", ".", literal=True)
                .cast(pl.Float64, strict=False)
            )
            masks.append(v.is_null() | (v < 0))

        if "kolicina" in df.columns:
            v = pl.col("kolicina").cast(pl.Float64, strict=False)
            # Invalid if null, negative, or not a whole number
            masks.append(v.is_null() | (v < 0) | (v != v.round(0)))

        if "ean" in df.columns:
            ean = pl.col("ean").cast(pl.String).fill_null("").str.strip_chars()
            valid_ean = (ean.str.len_chars() == 0) | ean.str.len_chars().is_between(8, 14)
            masks.append(~valid_ean)

        if not masks:
            return pl.lit(False)

        combined = masks[0]
        for m in masks[1:]:
            combined = combined | m
        return combined

    def _validate_row(self, row: dict[str, Any]) -> list[ValidationError]:
        """Run all field validators against one row.

        Called only for rows already identified as invalid by the Polars mask,
        so this Python loop runs on a small subset of the total feed.

        Args:
            row: Single transformed row.

        Returns:
            List of ValidationError objects (empty when the row is fully valid).
        """
        sifra = str(row.get("sifra_original", "")).strip()
        row_errors: list[ValidationError] = []

        for field, check_fn in _VALIDATORS.items():
            value = row.get(field)
            broken_rule = check_fn(value)
            if broken_rule is not None:
                row_errors.append(
                    ValidationError(
                        supplier=self.supplier,
                        sifra_original=sifra,
                        field=field,
                        rule=broken_rule,
                        value=value,
                    )
                )

        return row_errors

    def _write_error_log(self, errors: list[ValidationError]) -> Path:
        """Write validation errors to a timestamped CSV file.

        Args:
            errors: All collected ValidationError instances.

        Returns:
            Path to the written CSV file.
        """
        self.log_dir.mkdir(parents=True, exist_ok=True)
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        log_path = self.log_dir / f"{self.supplier}_errors_{timestamp}.csv"

        fields = ["supplier", "sifra_original", "field", "rule", "value", "timestamp"]
        with open(log_path, "w", newline="", encoding="utf-8") as fh:
            writer = csv.DictWriter(fh, fieldnames=fields)
            writer.writeheader()
            for e in errors:
                writer.writerow({f: getattr(e, f) for f in fields})

        self.logger.info("validation_error_log_written", path=str(log_path), error_count=len(errors))
        self._cleanup_old_logs()
        return log_path

    def _cleanup_old_logs(self, max_files: int = 20, max_days: int = 14) -> None:
        """Remove old error log files to prevent unbounded accumulation.

        Retention policy: keep the most recent *max_files* files AND discard
        anything older than *max_days* days — whichever limit is hit first.
        For a pipeline running multiple times per day this caps the directory
        at ~20 files regardless of run frequency.

        Args:
            max_files: Maximum number of CSV log files to retain per supplier.
            max_days:  Maximum age in days; older files are deleted even if
                       fewer than max_files exist.
        """
        files = sorted(
            self.log_dir.glob(f"{self.supplier}_errors_*.csv"),
            key=lambda p: p.stat().st_mtime,
            reverse=True,  # newest first
        )
        cutoff = datetime.now() - timedelta(days=max_days)
        for i, f in enumerate(files):
            too_old = datetime.fromtimestamp(f.stat().st_mtime) < cutoff
            if i >= max_files or too_old:
                f.unlink(missing_ok=True)
